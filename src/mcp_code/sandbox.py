"""Pluggable ``Sandbox`` execution layer bridged to :class:`~mcp_code.broker.MCPHostBroker`.

Every sandbox executes normal Python code and talks back to the host's
``MCPRegistry`` strictly through ``MCP_CODE_BRIDGE_URL`` + ``MCP_CODE_BRIDGE_TOKEN``.
"""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import traceback
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from mcp_code.broker import MCPHostBroker
from mcp_code.caller import ToolCaller
from mcp_code.context import ENV_RESULT_FILE, AgentContext
from mcp_code.middleware import Middleware

__all__ = [
    "DockerSandbox",
    "InProcessSandbox",
    "Sandbox",
    "SandboxResult",
    "SubprocessSandbox",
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
    """Anything that executes a Python script with bridge env vars and a scratch dir."""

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


def _build_prelude(prebind_connectors: Sequence[str], scratch_dir: Path) -> str:
    """Optional prelude that binds ``ctx``, ``ToolCaller``, ``scratch_dir``, and connectors."""
    lines = [
        "from pathlib import Path as _MCPPath",
        "from mcp_code import AgentContext, ToolCaller, connect",
        "ctx = AgentContext.current()",
        f"scratch_dir = _MCPPath({str(scratch_dir)!r})",
    ]
    for name in prebind_connectors:
        if name.isidentifier():
            lines.append(f"{name} = connect({name!r})")
    return "\n".join(lines) + "\n\n"


class SubprocessSandbox:
    """Runs Python in a real separate OS subprocess bridged to :class:`MCPHostBroker`.

    Normal Python interpreter — zero syntax restrictions, full stdlib & installed
    packages, wall-clock timeout, and zero MCP secrets in the child environment.
    """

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
        full_code = (
            _build_prelude(prebind_connectors, scratch_dir) + code if prebind_connectors else code
        )
        script_path.write_text(full_code, encoding="utf-8")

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
            out = (
                exc.stdout.decode("utf-8", errors="replace")
                if isinstance(exc.stdout, bytes)
                else (exc.stdout or "")
            )
            return SandboxResult(
                ok=False,
                stdout=out,
                stderr=f"TimeoutError: script exceeded {timeout_seconds}s limit",
                exit_code=-1,
                timed_out=True,
            )


class DockerSandbox:
    """Runs Python inside an isolated Docker container bridged to :class:`MCPHostBroker`.

    Mounts ``scratch_dir`` at ``/scratch`` and reaches the host broker via
    ``host.docker.internal`` (Linux adds ``--add-host=host.docker.internal:host-gateway``).
    Ensure ``MCPHostBroker`` binds to ``0.0.0.0`` when using Docker on Linux.
    """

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

        full_code = (
            _build_prelude(prebind_connectors, Path("/scratch")) + code
            if prebind_connectors
            else code
        )
        host_script.write_text(full_code, encoding="utf-8")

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
            out = (
                exc.stdout.decode("utf-8", errors="replace")
                if isinstance(exc.stdout, bytes)
                else (exc.stdout or "")
            )
            return SandboxResult(
                ok=False,
                stdout=out,
                stderr=f"TimeoutError: container exceeded {timeout_seconds}s limit",
                exit_code=-1,
                timed_out=True,
            )


class InProcessSandbox:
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
                exec(compile(code, "<mcp-code>", "exec"), namespace)
            except Exception:
                ok = False
                stderr_buf.write(traceback.format_exc())

        return SandboxResult(
            ok=ok,
            stdout=stdout_buf.getvalue(),
            stderr=stderr_buf.getvalue(),
            exit_code=0 if ok else 1,
        )
