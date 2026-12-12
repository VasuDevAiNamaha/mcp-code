"""Script execution runner producing a budget-guarded :class:`ExecutionEnvelope`.

Orchestrates an :class:`~mcp_code.MCPRegistry`, :class:`~mcp_code.broker.MCPHostBroker`,
pluggable :class:`~mcp_code.sandbox.Sandbox`, :class:`~mcp_code.render.PythonClassRenderer`,
and :class:`~mcp_code.envelope.ContextBudgetGuard`.
"""

from __future__ import annotations

import json
import tempfile
import uuid
import weakref
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import TracebackType
from typing import Any

from mcp_code.broker import MCPHostBroker
from mcp_code.envelope import ArtifactRef, ContextBudgetGuard, ControlSignal, ExecutionEnvelope
from mcp_code.middleware import CacheMiddleware, Middleware, PolicyGate
from mcp_code.registry import MCPRegistry
from mcp_code.render import PythonClassRenderer
from mcp_code.sandbox import InProcessSandbox, Sandbox

__all__ = ["ScriptRunner"]


def _format_connector_summary(registry: MCPRegistry) -> str:
    lines: list[str] = []
    for name in registry.names:
        tools = registry.connector(name).tools()
        preview = ", ".join(t.method_name for t in tools[:6])
        more = f", +{len(tools) - 6} more" if len(tools) > 6 else ""
        lines.append(f"- {name} ({len(tools)} tools): {preview}{more}")
    return "\n".join(lines) or "(no connectors registered)"


class ScriptRunner:
    """Executes agent-written Python scripts inside a pluggable :class:`Sandbox`.

    * Defaults to :class:`InProcessSandbox` when ``sandbox`` is omitted for fast
      local execution; pass :class:`SubprocessSandbox` or :class:`DockerSandbox`
      for real isolated execution over :class:`MCPHostBroker`.
    * Inject custom ``guard`` or ``renderer`` subclasses to customize eviction
      rules or LLM prompt formatting.
    """

    def __init__(
        self,
        registry: MCPRegistry,
        *,
        sandbox: Sandbox | None = None,
        broker: MCPHostBroker | None = None,
        scratch_dir: str | Path | None = None,
        max_context_chars: int = 16_000,
        preview_chars: int = 800,
        guard: ContextBudgetGuard | None = None,
        renderer: PythonClassRenderer | None = None,
        policy: PolicyGate | None = None,
        cache: CacheMiddleware | bool = False,
        extra_middlewares: Sequence[Middleware] = (),
        timeout_seconds: float = 30.0,
        prebind_connectors: bool = True,
    ) -> None:
        self.registry = registry
        self.sandbox: Sandbox = sandbox or InProcessSandbox()
        self._external_broker = broker
        self._owned_broker: MCPHostBroker | None = None
        self._broker_finalizer: weakref.finalize[Any, Any] | None = None
        self.scratch_dir = (
            Path(scratch_dir) if scratch_dir else Path(tempfile.gettempdir()) / "mcp-code-scratch"
        )
        self.guard = guard or ContextBudgetGuard(
            scratch_dir=self.scratch_dir,
            max_chars=max_context_chars,
            preview_chars=preview_chars,
        )
        self.renderer = renderer or PythonClassRenderer()
        self.policy = policy
        self.cache = cache
        self.extra_middlewares = tuple(extra_middlewares)
        self.timeout_seconds = timeout_seconds
        self.prebind_connectors = prebind_connectors

    # ------------------------------------------------------------------ broker lifecycle
    def _get_or_create_broker(self, *, start_http: bool) -> MCPHostBroker:
        if self._external_broker is not None:
            return self._external_broker
        if self._owned_broker is None:
            self._owned_broker = MCPHostBroker(
                self.registry,
                policy=self.policy,
                cache=self.cache,
                middlewares=self.extra_middlewares,
            )
            self._broker_finalizer = weakref.finalize(self, self._owned_broker.stop)
        if start_http and self._owned_broker._server is None:
            self._owned_broker.start()
        return self._owned_broker

    def start(self) -> ScriptRunner:
        self._get_or_create_broker(start_http=True)
        return self

    def close(self) -> None:
        if self._broker_finalizer is not None:
            self._broker_finalizer.detach()
            self._broker_finalizer = None
        if self._owned_broker is not None:
            self._owned_broker.stop()
            self._owned_broker = None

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
    def list_connectors(self) -> str:
        """Return a compact 1-line-per-connector catalog for progressive discovery."""
        return _format_connector_summary(self.registry)

    def inspect_connector(self, name: str, *, include_helpers: bool = True) -> str:
        """Render connector ``name`` as a live Python class definition for the LLM."""
        return self.renderer.render_connector(
            name,
            self.registry.connector(name).tools(),
            include_helpers=include_helpers,
        )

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
        rid = run_id or uuid.uuid4().hex[:10]
        run_dir = self.scratch_dir / f"run_{rid}"
        run_dir.mkdir(parents=True, exist_ok=True)
        result_file = run_dir / "envelope.json"

        broker = self._get_or_create_broker(
            start_http=not isinstance(self.sandbox, InProcessSandbox)
        )
        trace_before = len(broker.trace.records)
        res = self.sandbox.execute(
            code,
            broker=broker,
            scratch_dir=self.scratch_dir,
            result_file=result_file,
            prebind_connectors=self.registry.names if self.prebind_connectors else (),
            timeout_seconds=(
                timeout_seconds if timeout_seconds is not None else self.timeout_seconds
            ),
            extra_env=extra_env,
        )
        run_trace = list(broker.trace.records[trace_before:])

        env = _load_side_channel(result_file)
        env.stdout = res.stdout
        env.stderr = res.stderr
        env.trace = run_trace
        env.ok = res.ok and env.ok
        return self.guard.apply(env, run_id=rid)


def _load_side_channel(result_path: Path) -> ExecutionEnvelope:
    if not result_path.exists():
        return ExecutionEnvelope()
    try:
        raw = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ExecutionEnvelope()
    artifacts = [
        ArtifactRef(
            name=str(a.get("name", "")),
            path=str(a.get("path", "")),
            mime_type=str(a.get("mime_type", "application/json")),
            size_bytes=int(a.get("size_bytes", 0)),
            summary=str(a.get("summary", "")),
            schema=list(a.get("schema", [])),
            preview=str(a.get("preview", "")),
        )
        for a in raw.get("artifacts", [])
        if isinstance(a, Mapping)
    ]
    ctrl_raw = raw.get("control")
    control = (
        ControlSignal(type=ctrl_raw["type"], payload=dict(ctrl_raw.get("payload", {})))
        if isinstance(ctrl_raw, Mapping) and "type" in ctrl_raw
        else None
    )
    return ExecutionEnvelope(
        llm_content=raw.get("llm_content"),
        artifacts=artifacts,
        state_updates=dict(raw.get("state_updates", {})),
        control=control,
        ok=bool(raw.get("ok", True)),
    )
