"""Script execution runner producing a budget-guarded :class:`ExecutionEnvelope`.

Supports two execution modes:

* :meth:`ScriptRunner.run` — runs Python code against an already-connected
  :class:`~mcp_code.MCPRegistry`, pre-binding every registered connector by name
  plus ``registry``, ``ToolCaller``, and ``ctx`` (:class:`~mcp_code.AgentContext`).
  Every call is traced automatically and guarded by :class:`ContextBudgetGuard`.
* :meth:`ScriptRunner.run_subprocess` — runs Python code in a separate OS
  subprocess with ``MCP_CODE_RESULT_FILE`` set as the side-channel and a wall-clock
  timeout. Use container/MicroVM isolation for untrusted code in production.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import traceback
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from mcp_code.caller import ToolCaller
from mcp_code.context import ENV_RESULT_FILE, AgentContext
from mcp_code.envelope import ArtifactRef, ContextBudgetGuard, ControlSignal, ExecutionEnvelope
from mcp_code.middleware import Middleware, PolicyGate, Trace
from mcp_code.registry import MCPRegistry

__all__ = ["ScriptRunner"]


def _format_connector_summary(registry: MCPRegistry) -> str:
    lines: list[str] = []
    for name in registry.names:
        tools = registry.connector(name).tools()
        preview = ", ".join(t.method_name for t in tools[:6])
        more = f", +{len(tools) - 6} more" if len(tools) > 6 else ""
        lines.append(f"- {name} ({len(tools)} tools): {preview}{more}")
    return "\n".join(lines) or "(no connectors registered)"


def _format_connector_signature(registry: MCPRegistry, name: str) -> str:
    """Compact Pythonic signature guide for one connector (token-efficient for LLMs)."""
    connector = registry.connector(name)
    tools = connector.tools()
    lines = [f"# Connector: `{name}` (available in scope as `{name}`)\n"]
    for spec in tools:
        required = set(spec.required)
        params: list[str] = []
        for pname, pinfo in spec.parameters.items():
            ptype = pinfo.get("type", "Any") if isinstance(pinfo, Mapping) else "Any"
            suffix = "" if pname in required else " = ..."
            params.append(f"{pname}: {ptype}{suffix}")
        sig = f"{name}.{spec.method_name}({', '.join(params)}) -> ToolResult"
        flags: list[str] = []
        if spec.read_only:
            flags.append("read-only")
        if spec.destructive:
            flags.append("DESTRUCTIVE")
        flag_str = f" [{', '.join(flags)}]" if flags else ""
        lines.append(f"- `{sig}`{flag_str}")
        if spec.description:
            first_line = spec.description.strip().splitlines()[0]
            lines.append(f"  {first_line}")
    return "\n".join(lines)


class ScriptRunner:
    """Executes agent-written Python scripts and returns a clean :class:`ExecutionEnvelope`."""

    def __init__(
        self,
        registry: MCPRegistry,
        *,
        scratch_dir: str | Path | None = None,
        max_context_chars: int = 16_000,
        preview_chars: int = 800,
        policy: PolicyGate | None = None,
        extra_middlewares: tuple[Middleware, ...] = (),
        config_path: str | Path | None = None,
    ) -> None:
        self.registry = registry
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

    # ------------------------------------------------------------------ discovery helpers
    def list_connectors(self) -> str:
        """Return a compact 1-line-per-connector catalog for progressive discovery."""
        return _format_connector_summary(self.registry)

    def inspect_connector(self, name: str) -> str:
        """Return compact Pythonic method signatures for connector ``name``."""
        return _format_connector_signature(self.registry, name)

    # ------------------------------------------------------------------ execution
    def run(self, code: str, *, run_id: str | None = None) -> ExecutionEnvelope:
        """Run ``code`` against the live :class:`MCPRegistry` with pre-bound connectors.

        Pre-bound names in script scope:
        * every registered connector by name (e.g. ``atlassian``)
        * ``registry`` (:class:`MCPRegistry`)
        * ``ToolCaller`` (:class:`~mcp_code.ToolCaller`)
        * ``ctx`` (:class:`~mcp_code.AgentContext`)
        * ``scratch_dir`` (:class:`~pathlib.Path`)
        """
        rid = run_id or uuid.uuid4().hex[:10]
        self.scratch_dir.mkdir(parents=True, exist_ok=True)
        trace = Trace()
        ctx = AgentContext()

        middlewares: list[Middleware] = [trace, *self.extra_middlewares]
        if self.policy is not None:
            middlewares.append(self.policy)

        namespace: dict[str, Any] = {
            "__name__": "__mcp_code_script__",
            "registry": self.registry,
            "ToolCaller": ToolCaller,
            "ctx": ctx,
            "scratch_dir": self.scratch_dir,
        }
        for cname in self.registry.names:
            namespace[cname] = self.registry.connector(cname).use(*middlewares)

        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        ok = True

        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            try:
                exec(compile(code, f"<mcp-code:{rid}>", "exec"), namespace)
            except Exception:
                ok = False
                stderr_buf.write(traceback.format_exc())

        env = ctx.envelope
        env.stdout = stdout_buf.getvalue()
        env.stderr = stderr_buf.getvalue()
        env.trace = list(trace.records)
        env.ok = ok and env.ok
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
