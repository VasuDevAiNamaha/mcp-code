"""Pluggable ``Sandbox`` execution layer bridged to :class:`~mcp_code.broker.MCPHostBroker`.

Every sandbox runs normal Python code and talks back to the host's
``MCPRegistry`` strictly through ``MCP_CODE_BRIDGE_URL`` + ``MCP_CODE_BRIDGE_TOKEN``.
Subclass :class:`BaseSandbox` to add custom runtimes (e.g. E2B, Modal, Firecracker).
"""

from __future__ import annotations

import ast
import contextlib
import io
import os
import subprocess
import sys
import traceback
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from mcp_code.broker import MCPHostBroker
from mcp_code.caller import ToolCaller
from mcp_code.context import ENV_RESULT_FILE, AgentContext
from mcp_code.middleware import Middleware
from mcp_code.types import ToolResult

__all__ = [
    "BaseSandbox",
    "DockerSandbox",
    "InProcessSandbox",
    "Sandbox",
    "SandboxResult",
    "SubprocessSandbox",
    "exec_script_source",
]


@dataclass(frozen=True)
class SandboxResult:
    """Raw output of executing one Python script inside a :class:`Sandbox`."""

    ok: bool
    stdout: str = ""
    stderr: str = ""
    exit_code: int = 0
    timed_out: bool = False


@runtime_checkable
class Sandbox(Protocol):
    """Minimal protocol for executing a Python script bridged to a host broker."""

    def execute(
        self,
        code: str,
        *,
        broker: MCPHostBroker,
        scratch_dir: Path,
        result_file: Path,
        prebind_connectors: Sequence[str] = (),
        timeout_seconds: float = 30.0,
        extra_env: Mapping[str, str] | None = None,
    ) -> SandboxResult: ...


def _decode_stream(data: str | bytes | None) -> str:
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data or ""


class _TrackingStdout:
    """Forwards writes to the underlying stdout while tracking non-empty output."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.wrote_non_empty = False

    def write(self, s: str) -> int:
        if s and s.strip():
            self.wrote_non_empty = True
        return int(self._inner.write(s))

    def flush(self) -> None:
        self._inner.flush()

    def __getattr__(self, item: str) -> Any:
        return getattr(self._inner, item)


def exec_script_source(code: str, namespace: dict[str, Any], ctx: AgentContext) -> None:
    """Execute ``code`` in ``namespace`` with REPL-style last-expression capture.

    If the final top-level statement is a bare expression (e.g.
    ``deepwiki.ask_wiki_question(...)``) and the script neither calls
    ``ctx.return_result(...)`` nor prints to ``stdout``, its value is captured
    automatically (unwrapping :class:`ToolResult` instances) and forwarded to
    ``ctx.return_result(...)``.
    """
    tree = ast.parse(code, "<mcp-code>", "exec")
    captured_expr = False
    if tree.body and isinstance(tree.body[-1], ast.Expr):
        last_expr = tree.body[-1]
        is_bare_docstring = isinstance(last_expr.value, ast.Constant) and isinstance(
            last_expr.value.value, str
        )
        if not is_bare_docstring:
            assign = ast.Assign(
                targets=[ast.Name(id="_mcp_code_last_expr_", ctx=ast.Store())],
                value=last_expr.value,
            )
            ast.copy_location(assign, last_expr)
            ast.fix_missing_locations(assign)
            tree.body[-1] = assign
            captured_expr = True

    compiled = compile(tree, "<mcp-code>", "exec")
    tracker = _TrackingStdout(sys.stdout)
    with contextlib.redirect_stdout(tracker):
        exec(compiled, namespace)

    if captured_expr and ctx.envelope.llm_content is None and not tracker.wrote_non_empty:
        val = namespace.get("_mcp_code_last_expr_")
        if val is not None:
            if isinstance(val, ToolResult):
                val = val.data if val.ok else {"ok": False, "error": val.error}
            ctx.return_result(val)


class BaseSandbox(ABC):
    """Extensible base class for custom sandboxes (subprocess, Docker, E2B, Modal, etc.)."""

    def build_prelude(self, prebind_connectors: Sequence[str], scratch_dir: Path) -> str:
        """Build the Python prelude injected before agent code. Override to customize."""
        lines = [
            "from pathlib import Path as _MCPPath",
            "from mcp_code import AgentContext, ToolCaller, connect",
            "from mcp_code.sandbox import exec_script_source as _mcp_exec_script_source",
            "ctx = AgentContext.current()",
            f"scratch_dir = _MCPPath({str(scratch_dir)!r})",
        ]
        for name in prebind_connectors:
            if name.isidentifier():
                lines.append(f"{name} = connect({name!r})")
        return "\n".join(lines) + "\n\n"

    def prepare_code(self, code: str, prebind_connectors: Sequence[str], scratch_dir: Path) -> str:
        prelude = self.build_prelude(prebind_connectors, scratch_dir)
        return f"{prelude}_mcp_exec_script_source({code!r}, globals(), ctx)\n"

    @abstractmethod
    def execute(
        self,
        code: str,
        *,
        broker: MCPHostBroker,
        scratch_dir: Path,
        result_file: Path,
        prebind_connectors: Sequence[str] = (),
        timeout_seconds: float = 30.0,
        extra_env: Mapping[str, str] | None = None,
    ) -> SandboxResult: ...


class SubprocessSandbox(BaseSandbox):
    """Runs Python in a separate OS subprocess bridged to :class:`MCPHostBroker`."""

    def __init__(self, *, python_executable: str | None = None) -> None:
        self.python_executable = python_executable or sys.executable

    def execute(
        self,
        code: str,
        *,
        broker: MCPHostBroker,
        scratch_dir: Path,
        result_file: Path,
        prebind_connectors: Sequence[str] = (),
        timeout_seconds: float = 30.0,
        extra_env: Mapping[str, str] | None = None,
    ) -> SandboxResult:
        scratch_dir.mkdir(parents=True, exist_ok=True)
        result_file.parent.mkdir(parents=True, exist_ok=True)
        script_path = result_file.with_suffix(".py")
        script_path.write_text(
            self.prepare_code(code, prebind_connectors, scratch_dir),
            encoding="utf-8",
        )

        env = {
            **os.environ,
            **broker.sandbox_env(),
            ENV_RESULT_FILE: str(result_file),
            "MCP_CODE_SCRATCH_DIR": str(scratch_dir),
            **(dict(extra_env) if extra_env else {}),
        }
        try:
            proc = subprocess.run(
                [self.python_executable, str(script_path)],
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                env=env,
                cwd=str(scratch_dir),
                check=False,
            )
            return SandboxResult(
                ok=proc.returncode == 0,
                stdout=proc.stdout,
                stderr=proc.stderr,
                exit_code=proc.returncode,
            )
        except subprocess.TimeoutExpired as exc:
            return SandboxResult(
                ok=False,
                stdout=_decode_stream(exc.stdout),
                stderr=f"TimeoutError: script exceeded {timeout_seconds}s limit",
                exit_code=-1,
                timed_out=True,
            )


class DockerSandbox(BaseSandbox):
    """Runs Python inside an isolated Docker container bridged to :class:`MCPHostBroker`."""

    def __init__(
        self,
        *,
        image: str = "python:3.12-slim",
        memory_limit: str = "512m",
        cpus: str = "1.0",
        host_gateway: str = "host.docker.internal",
        extra_docker_args: Sequence[str] = (),
    ) -> None:
        self.image = image
        self.memory_limit = memory_limit
        self.cpus = cpus
        self.host_gateway = host_gateway
        self.extra_docker_args = tuple(extra_docker_args)

    def execute(
        self,
        code: str,
        *,
        broker: MCPHostBroker,
        scratch_dir: Path,
        result_file: Path,
        prebind_connectors: Sequence[str] = (),
        timeout_seconds: float = 30.0,
        extra_env: Mapping[str, str] | None = None,
    ) -> SandboxResult:
        scratch_dir.mkdir(parents=True, exist_ok=True)
        result_file.parent.mkdir(parents=True, exist_ok=True)
        rel_result = result_file.relative_to(scratch_dir)
        container_result = Path("/scratch") / rel_result
        container_script = container_result.with_suffix(".py")
        host_script = result_file.with_suffix(".py")
        host_script.write_text(
            self.prepare_code(code, prebind_connectors, Path("/scratch")),
            encoding="utf-8",
        )

        env = {
            **broker.sandbox_env(host_override=self.host_gateway),
            ENV_RESULT_FILE: container_result.as_posix(),
            "MCP_CODE_SCRATCH_DIR": "/scratch",
            **(dict(extra_env) if extra_env else {}),
        }
        cmd = [
            "docker",
            "run",
            "--rm",
            "--memory",
            self.memory_limit,
            "--cpus",
            self.cpus,
            "--add-host",
            f"{self.host_gateway}:host-gateway",
            "-v",
            f"{scratch_dir.resolve()}:/scratch",
            "-w",
            "/scratch",
            *self.extra_docker_args,
        ]
        for k, v in env.items():
            cmd.extend(["-e", f"{k}={v}"])
        cmd.extend([self.image, "python", container_script.as_posix()])

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
            return SandboxResult(
                ok=proc.returncode == 0,
                stdout=proc.stdout,
                stderr=proc.stderr,
                exit_code=proc.returncode,
            )
        except subprocess.TimeoutExpired as exc:
            return SandboxResult(
                ok=False,
                stdout=_decode_stream(exc.stdout),
                stderr=f"TimeoutError: container exceeded {timeout_seconds}s limit",
                exit_code=-1,
                timed_out=True,
            )


class InProcessSandbox(BaseSandbox):
    """Fast in-process sandbox for trusted local scripts and unit tests."""

    def execute(
        self,
        code: str,
        *,
        broker: MCPHostBroker,
        scratch_dir: Path,
        result_file: Path,
        prebind_connectors: Sequence[str] = (),
        timeout_seconds: float = 30.0,
        extra_env: Mapping[str, str] | None = None,
    ) -> SandboxResult:
        del timeout_seconds, extra_env
        scratch_dir.mkdir(parents=True, exist_ok=True)
        ctx = AgentContext(result_file=result_file)
        mws: list[Middleware] = [broker.trace]
        if broker.policy is not None:
            mws.append(broker.policy)

        namespace: dict[str, Any] = {
            "__name__": "__mcp_code_script__",
            "registry": broker.registry,
            "ToolCaller": ToolCaller,
            "ctx": ctx,
            "scratch_dir": scratch_dir,
        }
        for cname in prebind_connectors or broker.registry.names:
            namespace[cname] = broker.registry.connector(cname).use(*mws)

        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        ok = True
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            try:
                exec_script_source(code, namespace, ctx)
            except Exception:
                ok = False
                stderr_buf.write(traceback.format_exc())

        return SandboxResult(
            ok=ok,
            stdout=stdout_buf.getvalue(),
            stderr=stderr_buf.getvalue(),
            exit_code=0 if ok else 1,
        )
