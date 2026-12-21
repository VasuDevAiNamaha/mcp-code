"""Script execution runner producing a budget-guarded :class:`ExecutionEnvelope`.

Orchestrates an :class:`~mcp_code.MCPRegistry`, :class:`~mcp_code.broker.MCPHostBroker`,
pluggable :class:`~mcp_code.sandbox.Sandbox`, :class:`~mcp_code.render.PythonClassRenderer`,
:class:`~mcp_code.search.ToolSearcher`, and :class:`~mcp_code.envelope.ContextBudgetGuard`.
"""

from __future__ import annotations

import contextlib
import inspect
import json
import os
import re
import socket
import tempfile
import uuid
import weakref
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from types import TracebackType
from typing import Any
from urllib.parse import urlsplit
from urllib.request import url2pathname

from mcp_code._env import ENV_RUN_ID, resolve_contained_path
from mcp_code.broker import MCPHostBroker
from mcp_code.context import register_artifact_inspector
from mcp_code.envelope import ArtifactRef, ContextBudgetGuard, ControlSignal, ExecutionEnvelope
from mcp_code.extensions import RuntimeExtension
from mcp_code.middleware import (
    CacheMiddleware,
    Middleware,
    PolicyGate,
    register_file_writer,
)
from mcp_code.registry import MCPRegistry
from mcp_code.render import PythonClassRenderer
from mcp_code.sandbox import DockerSandbox, InProcessSandbox, MontySandbox, Sandbox
from mcp_code.search import BM25ToolSearcher, ToolSearcher
from mcp_code.types import ToolCallRecord, ToolSpec

__all__ = ["ScriptRunner"]

_SAFE_RUN_ID_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _format_connector_summary(registry: MCPRegistry) -> str:
    lines: list[str] = []
    for name in registry.names:
        tools = registry.connector(name).tools()
        preview = ", ".join(t.method_name for t in tools[:6])
        more = f", +{len(tools) - 6} more" if len(tools) > 6 else ""
        lines.append(f"- {name} ({len(tools)} tools): {preview}{more}")
    return "\n".join(lines) or "(no connectors registered)"


class ScriptRunner:
    """Executes Python scripts inside a pluggable :class:`Sandbox`.

    Defaults to :class:`InProcessSandbox` when ``sandbox`` is omitted; pass
    :class:`SubprocessSandbox`, :class:`DockerSandbox`, or :class:`MontySandbox`
    for isolated execution. Each ``run()`` allocates an isolated attempt
    directory, validates returned artifact paths against ``scratch_dir``,
    correlates trace records by attempt ID, and applies
    :class:`ContextBudgetGuard` to model-facing outputs.
    """

    def __init__(
        self,
        registry: MCPRegistry,
        *,
        sandbox: Sandbox | None = None,
        broker: MCPHostBroker | None = None,
        broker_host: str | None = None,
        broker_unix_socket: str | Path | None = None,
        scratch_dir: str | Path | None = None,
        max_context_chars: int = 16_000,
        preview_chars: int = 800,
        evict_stderr: bool = True,
        retain_evicted_stderr: bool = True,
        guard: ContextBudgetGuard | None = None,
        renderer: PythonClassRenderer | None = None,
        searcher: ToolSearcher | None = None,
        policy: PolicyGate | None = None,
        cache: CacheMiddleware | bool = False,
        extra_middlewares: Sequence[Middleware] = (),
        extensions: Sequence[RuntimeExtension] = (),
        timeout_seconds: float = 30.0,
        prebind_connectors: bool = True,
    ) -> None:
        self.registry = registry
        self.sandbox: Sandbox = sandbox or InProcessSandbox()
        self._external_broker = broker
        self._broker_host = broker_host
        self._broker_unix_socket = (
            Path(broker_unix_socket) if broker_unix_socket is not None else None
        )
        self._owned_broker: MCPHostBroker | None = None
        self._broker_finalizer: weakref.finalize[Any, Any] | None = None
        self.scratch_dir = (
            Path(scratch_dir) if scratch_dir else Path(tempfile.gettempdir()) / "mcp-code-scratch"
        )
        self.guard = guard or ContextBudgetGuard(
            scratch_dir=self.scratch_dir,
            max_chars=max_context_chars,
            preview_chars=preview_chars,
            evict_stderr=evict_stderr,
            retain_evicted_stderr=retain_evicted_stderr,
        )
        self.renderer = renderer or PythonClassRenderer()
        self.searcher: ToolSearcher = searcher or BM25ToolSearcher()
        self.policy = policy
        self.cache = cache
        self.extra_middlewares = tuple(extra_middlewares)
        self.extensions: tuple[RuntimeExtension, ...] = tuple(extensions)
        self._extensions_started = False
        self._started_extensions: list[RuntimeExtension] = []
        self._ext_finalizer: weakref.finalize[Any, Any] | None = None
        self.timeout_seconds = timeout_seconds
        self.prebind_connectors = prebind_connectors

    # ------------------------------------------------------------------ broker lifecycle
    def _resolve_broker_bind(self) -> tuple[str, Path | None]:
        if self._broker_unix_socket is not None:
            return "127.0.0.1", self._broker_unix_socket
        if self._broker_host is not None:
            return self._broker_host, None
        if isinstance(self.sandbox, DockerSandbox):
            if os.name != "nt" and hasattr(socket, "AF_UNIX"):
                sock_name = f"mcpc-{uuid.uuid4().hex[:12]}.sock"
                sock_path = Path(tempfile.gettempdir()) / sock_name
                if len(str(sock_path).encode("utf-8")) > 96:
                    sock_path = Path("/tmp") / sock_name  # noqa: S108
                return "127.0.0.1", sock_path
            return "0.0.0.0", None  # noqa: S104
        return "127.0.0.1", None

    @staticmethod
    def _stop_extensions_list(exts: list[RuntimeExtension]) -> None:
        for ext in reversed(exts):
            with contextlib.suppress(Exception):
                ext.stop()
        exts.clear()

    def _ensure_extensions_started(self) -> None:
        if self._extensions_started or not self.extensions:
            return
        self.scratch_dir.mkdir(parents=True, exist_ok=True)
        for ext in self.extensions:
            ext.validate_sandbox(self.sandbox)
        started: list[RuntimeExtension] = []
        try:
            for ext in self.extensions:
                ext.start(scratch_dir=self.scratch_dir)
                started.append(ext)
                for backend in ext.backends():
                    if backend.name not in self.registry.names:
                        self.registry.add_backend(backend)
                for key, inspector in ext.artifact_inspectors().items():
                    register_artifact_inspector(key, inspector)
                for fmt, writer in ext.file_writers().items():
                    register_file_writer(fmt, writer)
        except Exception:
            self._stop_extensions_list(started)
            raise
        self._started_extensions = started
        self._extensions_started = True
        self._ext_finalizer = weakref.finalize(
            self, self._stop_extensions_list, self._started_extensions
        )

    def _extension_middlewares(self) -> tuple[Middleware, ...]:
        mws: list[Middleware] = []
        for ext in self.extensions:
            mws.extend(ext.middlewares())
        return tuple(mws)

    def _allowed_handle_schemes(self) -> frozenset[str]:
        schemes: set[str] = set()
        for ext in self.extensions:
            for s in ext.allowed_handle_schemes():
                cleaned = s.strip().lower().rstrip(":")
                if cleaned:
                    schemes.add(cleaned)
        return frozenset(schemes)

    def _get_or_create_broker(self, *, start_http: bool) -> MCPHostBroker:
        self._ensure_extensions_started()
        if self._external_broker is not None:
            return self._external_broker
        if self._owned_broker is None:
            host, unix_sock = self._resolve_broker_bind()
            all_middlewares = (*self.extra_middlewares, *self._extension_middlewares())
            self._owned_broker = MCPHostBroker(
                self.registry,
                host=host,
                unix_socket=unix_sock,
                policy=self.policy,
                cache=self.cache,
                middlewares=all_middlewares,
            )
            self._broker_finalizer = weakref.finalize(self, self._owned_broker.stop)
        if start_http and self._owned_broker._server is None:
            self._owned_broker.start()
        return self._owned_broker

    def start(self) -> ScriptRunner:
        self._ensure_extensions_started()
        self._get_or_create_broker(start_http=True)
        return self

    def close(self) -> None:
        if self._broker_finalizer is not None:
            self._broker_finalizer.detach()
            self._broker_finalizer = None
        if self._owned_broker is not None:
            self._owned_broker.stop()
            self._owned_broker = None
        if self._ext_finalizer is not None:
            self._ext_finalizer.detach()
            self._ext_finalizer = None
        if self._started_extensions:
            self._stop_extensions_list(self._started_extensions)
        self._extensions_started = False

    def __enter__(self) -> ScriptRunner:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    @property
    def broker(self) -> MCPHostBroker:
        return self._get_or_create_broker(start_http=True)

    # ------------------------------------------------------------------ discovery helpers
    def total_tool_count(self) -> int:
        """Total number of tools across all registered MCP servers."""
        return sum(len(self.registry.connector(name).tools()) for name in self.registry.names)

    def list_connectors(self) -> str:
        """Return a compact 1-line-per-connector catalog for progressive discovery."""
        return _format_connector_summary(self.registry)

    def inspect_connector(
        self,
        name: str,
        *,
        pattern: str | None = None,
        offset: int = 0,
        limit: int | None = None,
        include_helpers: bool = True,
    ) -> str:
        """Render connector ``name`` as a live Python class definition for the LLM.

        Supports optional ``pattern`` substring/regex filtering and ``offset``/``limit``
        pagination for large servers with 100+ tools.
        """
        specs = list(self.registry.connector(name).tools())
        total = len(specs)
        if pattern:
            matches = self.searcher.search(specs, pattern, server=name, top_k=limit or total or 10)
            specs = [m.spec for m in matches]
        if offset > 0 or limit is not None:
            end = (offset + limit) if limit is not None else None
            specs = specs[offset:end]
        rendered = self.renderer.render_connector(
            name,
            specs,
            include_helpers=include_helpers,
        )
        if limit is not None and total > (offset + len(specs)):
            rendered += (
                f"\n# Showing {len(specs)} of {total} tools on {name!r} "
                f"(offset={offset}). Use `search_mcp_tools(query, server={name!r})` "
                "or pass a higher `offset` to see more."
            )
        return rendered

    def search_tools(
        self,
        query: str,
        *,
        server: str | None = None,
        top_k: int = 10,
        read_only_only: bool = False,
        exclude_destructive: bool = False,
        include_helpers: bool = False,
        standalone: bool = False,
    ) -> str:
        """Search all connected MCP tools by keyword/BM25 or ``regex:`` and render only matches."""
        server_names = [server] if server is not None else self.registry.names
        all_specs: list[ToolSpec] = []
        for sname in server_names:
            all_specs.extend(self.registry.connector(sname).tools())

        matches = self.searcher.search(
            all_specs,
            query,
            server=server,
            read_only_only=read_only_only,
            exclude_destructive=exclude_destructive,
            top_k=top_k,
        )
        if not matches:
            return f"# No MCP tools matched query {query!r}."

        grouped: dict[str, list[ToolSpec]] = defaultdict(list)
        for match in matches:
            grouped[match.spec.server].append(match.spec)

        header = (
            f"# Top {len(matches)} MCP tool match(es) for {query!r} "
            f"(out of {len(all_specs)} total tools):"
        )
        rendered = self.renderer.render_tool_subset(
            grouped,
            include_helpers=include_helpers,
            standalone=standalone,
        )
        return f"{header}\n\n{rendered}"

    def render_api(
        self,
        *,
        connectors: Sequence[str] | None = None,
        include_helpers: bool = True,
    ) -> str:
        """Render all (or selected) connected MCP servers as live Python classes."""
        return self.renderer.render_registry(
            self.registry,
            connectors=connectors,
            include_helpers=include_helpers,
        )

    # ------------------------------------------------------------------ execution
    def run(
        self,
        code: str,
        *,
        run_id: str | None = None,
        timeout_seconds: float | None = None,
        extra_env: Mapping[str, str] | None = None,
    ) -> ExecutionEnvelope:
        """Execute ``code`` in the configured :class:`Sandbox` and return an envelope."""
        logical_id = run_id or uuid.uuid4().hex[:10]
        safe_logical = _SAFE_RUN_ID_RE.sub("_", logical_id)[:40] or "run"
        attempt_id = f"{safe_logical}_{uuid.uuid4().hex[:8]}"
        run_dir = self.scratch_dir / f"run_{attempt_id}"
        run_dir.mkdir(parents=True, exist_ok=True)
        result_file = run_dir / "envelope.json"

        needs_http = not isinstance(self.sandbox, (InProcessSandbox, MontySandbox))
        broker = self._get_or_create_broker(start_http=needs_http)
        merged_extra_env: dict[str, str] = {
            **(dict(extra_env) if extra_env else {}),
            ENV_RUN_ID: attempt_id,
        }
        exec_kwargs: dict[str, Any] = {
            "broker": broker,
            "scratch_dir": self.scratch_dir,
            "result_file": result_file,
            "prebind_connectors": self.registry.names if self.prebind_connectors else (),
            "timeout_seconds": (
                timeout_seconds if timeout_seconds is not None else self.timeout_seconds
            ),
            "extra_env": merged_extra_env,
        }
        if self.extensions and _sandbox_accepts_extensions(self.sandbox):
            exec_kwargs["extensions"] = self.extensions

        ext_trace: list[ToolCallRecord] = []
        res = self.sandbox.execute(code, **exec_kwargs)
        for ext in self.extensions:
            with contextlib.suppress(Exception):
                ext_trace.extend(ext.on_run_end(run_id=attempt_id, timed_out=res.timed_out))

        run_trace = [r for r in broker.trace.records if r.run_id == attempt_id]
        run_trace.extend(ext_trace)

        container_prefix = getattr(self.sandbox, "container_scratch_prefix", None)
        env = _load_side_channel(
            result_file,
            scratch_dir=self.scratch_dir,
            container_scratch_prefix=container_prefix,
            allowed_handle_schemes=self._allowed_handle_schemes(),
        )
        env.stdout = res.stdout
        env.stderr = res.stderr
        env.trace = run_trace
        env.ok = res.ok and env.ok
        return self.guard.apply(env, run_id=attempt_id)


def _sandbox_accepts_extensions(sandbox: Sandbox) -> bool:
    try:
        sig = inspect.signature(sandbox.execute)
    except (TypeError, ValueError):
        return False
    return "extensions" in sig.parameters or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )


def _load_side_channel(
    result_path: Path,
    *,
    scratch_dir: Path | None = None,
    container_scratch_prefix: str | None = None,
    allowed_handle_schemes: Collection[str] = (),
) -> ExecutionEnvelope:
    if not result_path.exists():
        return ExecutionEnvelope()
    try:
        raw = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ExecutionEnvelope()
    if not isinstance(raw, Mapping):
        return ExecutionEnvelope()

    allowed_schemes = frozenset(s.lower() for s in allowed_handle_schemes)
    artifacts: list[ArtifactRef] = []
    for a in raw.get("artifacts", []):
        if not isinstance(a, Mapping):
            continue
        parsed_ref = ArtifactRef.from_dict(a)
        if parsed_ref.kind == "file":
            raw_path = parsed_ref.path
            if not raw_path:
                continue
            if scratch_dir is not None:
                try:
                    safe_path = resolve_contained_path(
                        raw_path,
                        scratch_dir,
                        container_prefix=container_scratch_prefix,
                    )
                except ValueError:
                    continue
                final_path = str(safe_path)
            else:
                final_path = raw_path
            artifacts.append(
                ArtifactRef(
                    name=parsed_ref.name,
                    path=final_path,
                    mime_type=parsed_ref.mime_type,
                    size_bytes=parsed_ref.size_bytes,
                    summary=parsed_ref.summary,
                    schema=parsed_ref.schema,
                    preview=parsed_ref.preview,
                    uri=parsed_ref.uri,
                    kind="file",
                    row_count=parsed_ref.row_count,
                    metadata=parsed_ref.metadata,
                )
            )
            continue

        # Non-file data handles (table, dataset, handle): enforce URI scheme allowlist.
        uri = parsed_ref.uri or ""
        parsed_uri = urlsplit(uri)
        scheme = parsed_uri.scheme.lower()
        if not scheme:
            continue
        if scheme == "file":
            raw_local = parsed_ref.path or url2pathname(parsed_uri.path)
            if not raw_local:
                continue
            if scratch_dir is not None:
                try:
                    safe_path = resolve_contained_path(
                        raw_local,
                        scratch_dir,
                        container_prefix=container_scratch_prefix,
                    )
                except ValueError:
                    continue
                artifacts.append(
                    ArtifactRef(
                        name=parsed_ref.name,
                        path=str(safe_path),
                        mime_type=parsed_ref.mime_type,
                        size_bytes=parsed_ref.size_bytes,
                        summary=parsed_ref.summary,
                        schema=parsed_ref.schema,
                        preview=parsed_ref.preview,
                        uri=safe_path.as_uri(),
                        kind=parsed_ref.kind,
                        row_count=parsed_ref.row_count,
                        metadata=parsed_ref.metadata,
                    )
                )
            else:
                artifacts.append(parsed_ref)
            continue
        if scheme not in allowed_schemes:
            continue
        artifacts.append(parsed_ref)

    ctrl_raw = raw.get("control")
    control = (
        ControlSignal(type=ctrl_raw["type"], payload=dict(ctrl_raw.get("payload", {})))
        if isinstance(ctrl_raw, Mapping) and "type" in ctrl_raw
        else None
    )
    state_raw = raw.get("state_updates", {})
    return ExecutionEnvelope(
        llm_content=raw.get("llm_content"),
        artifacts=artifacts,
        state_updates=dict(state_raw) if isinstance(state_raw, Mapping) else {},
        control=control,
        ok=bool(raw.get("ok", True)),
    )
