"""Script execution runner producing a budget-guarded :class:`ExecutionEnvelope`.

Bridges an :class:`~mcp_code.MCPRegistry` to any pluggable :class:`~mcp_code.sandbox.Sandbox`
(:class:`SubprocessSandbox`, :class:`DockerSandbox`, or :class:`InProcessSandbox`) via
:class:`~mcp_code.broker.MCPHostBroker`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Mapping
from pathlib import Path
from types import TracebackType

from mcp_code.broker import MCPHostBroker
from mcp_code.context import ENV_RESULT_FILE
from mcp_code.envelope import ArtifactRef, ContextBudgetGuard, ControlSignal, ExecutionEnvelope
from mcp_code.middleware import Middleware, PolicyGate
from mcp_code.registry import MCPRegistry
from mcp_code.render import render_connector_class, render_registry_api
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

    * Defaults to :class:`InProcessSandbox` when ``sandbox`` is omitted for
      instant local calls; pass :class:`SubprocessSandbox` or :class:`DockerSandbox`
      for real isolated execution over :class:`MCPHostBroker`.
    * Use as a context manager (``with ScriptRunner(...) as runner:``) to keep
      the host broker alive across multiple runs, or call :meth:`run` directly
      (starts/stops an ephemeral broker per run if not already started).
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
        policy: PolicyGate | None = None,
        extra_middlewares: tuple[Middleware, ...] = (),
        config_path: str | Path | None = None,
        timeout_seconds: float = 30.0,
        prebind_connectors: bool = True,
    ) -> None:
        self.registry = registry
        self.sandbox: Sandbox = sandbox or InProcessSandbox()
        self._external_broker = broker
        self._owned_broker: MCPHostBroker | None = None
        self.scratch_dir = (
            Path(scratch_dir) if scratch_dir else Path(tempfile.gettempdir()) / "mcp-code-scratch"
        )
        self.guard = ContextBudgetGuard(
            scratch_dir=self.scratch_dir,
            max_chars=max_context_chars,
            preview_chars=preview_chars,
        )
        self.policy = policy
        self.extra_middlewares = extra_middlewares
        self.config_path = Path(config_path) if config_path else None
        self.timeout_seconds = timeout_seconds
        self.prebind_connectors = prebind_connectors

    # ------------------------------------------------------------------ broker lifecycle
    def _ensure_broker(self) -> tuple[MCPHostBroker, bool]:
        """Return ``(broker, ephemeral)`` — starts an ephemeral broker if not entered."""
        if self._external_broker is not None:
            return self._external_broker, False
        if self._owned_broker is not None:
            return self._owned_broker, False
        ephemeral = MCPHostBroker(
            self.registry,
            policy=self.policy,
            middlewares=self.extra_middlewares,
        )
        if not isinstance(self.sandbox, InProcessSandbox):
            ephemeral.start()
        return ephemeral, True

    def start(self) -> ScriptRunner:
        if self._external_broker is None and self._owned_broker is None:
            broker = MCPHostBroker(
                self.registry,
                policy=self.policy,
                middlewares=self.extra_middlewares,
            )
            broker.start()
            self._owned_broker = broker
        return self

    def close(self) -> None:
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
        if self._external_broker is not None:
            return self._external_broker
        if self._owned_broker is None:
            self.start()
        assert self._owned_broker is not None
        return self._owned_broker

    # ------------------------------------------------------------------ discovery helpers
    def list_connectors(self) -> str:
        """Return a compact 1-line-per-connector catalog for progressive discovery."""
        return _format_connector_summary(self.registry)

    def inspect_connector(self, name: str, *, include_helpers: bool = True) -> str:
        """Render connector ``name`` as a live Python class definition for the LLM."""
        return render_connector_class(
            name,
            self.registry.connector(name).tools(),
            include_helpers=include_helpers,
        )

    def render_api(
        self,
        *,
        connectors: list[str] | None = None,
        include_helpers: bool = True,
    ) -> str:
        """Render all (or selected) connected MCP servers as live Python classes."""
        return render_registry_api(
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

        broker, ephemeral = self._ensure_broker()
        trace_before = len(broker.trace.records)
        try:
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
        finally:
            if ephemeral:
                broker.stop()

        env = _load_side_channel(result_file)
        env.stdout = res.stdout
        env.stderr = res.stderr
        env.trace = run_trace
        env.ok = res.ok and env.ok
        return self.guard.apply(env, run_id=rid)

    def run_subprocess(
        self,
        code: str,
        *,
        timeout_seconds: float = 30.0,
        run_id: str | None = None,
        extra_env: Mapping[str, str] | None = None,
    ) -> ExecutionEnvelope:
        """Run ``code`` in a separate Python subprocess using the side-channel result file."""
        rid = run_id or uuid.uuid4().hex[:10]
        run_dir = self.scratch_dir / f"run_{rid}"
        run_dir.mkdir(parents=True, exist_ok=True)
        script_path = run_dir / "script.py"
        result_path = run_dir / "envelope.json"
        script_path.write_text(code, encoding="utf-8")

        env_vars = {
            **os.environ,
            ENV_RESULT_FILE: str(result_path),
            "MCP_CODE_SCRATCH_DIR": str(self.scratch_dir),
            **(dict(extra_env) if extra_env else {}),
        }
        if self.config_path is not None:
            env_vars["MCP_CODE_CONFIG"] = str(self.config_path)

        try:
            proc = subprocess.run(
                [sys.executable, str(script_path)],
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                env=env_vars,
                check=False,
            )
            ok = proc.returncode == 0
            stdout = proc.stdout
            stderr = proc.stderr
        except subprocess.TimeoutExpired as exc:
            ok = False
            stdout = (
                exc.stdout.decode("utf-8", errors="replace")
                if isinstance(exc.stdout, bytes)
                else (exc.stdout or "")
            )
            stderr = f"TimeoutError: script exceeded {timeout_seconds}s wall-clock limit"

        envelope = _load_side_channel(result_path)
        envelope.stdout = stdout
        envelope.stderr = stderr
        envelope.ok = ok and envelope.ok
        return self.guard.apply(envelope, run_id=rid)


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
