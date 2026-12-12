"""LangChain DeepAgents integration for ``mcp-code``.

Provides :class:`MCPCodeDeepAgent`, which integrates directly into DeepAgents'
native ``SandboxBackendProtocol`` (wrapping ``LocalShellBackend``, Docker,
Modal, Daytona, or E2B) so DeepAgents' own ``write_file`` + ``execute`` tools
seamlessly talk to your host MCP servers via :class:`~mcp_code.broker.MCPHostBroker`.
"""

from __future__ import annotations

import os
import shlex
from pathlib import Path
from types import TracebackType
from typing import Any

from mcp_code.adapters.langgraph import create_langgraph_tools
from mcp_code.broker import MCPHostBroker
from mcp_code.middleware import PolicyGate
from mcp_code.registry import MCPRegistry
from mcp_code.runner import ScriptRunner
from mcp_code.sandbox import Sandbox, SubprocessSandbox
from mcp_code.types import ToolCallRecord

__all__ = ["MCPCodeDeepAgent", "MCPCodeSandboxBackend", "create_deepagents_tools"]

_VIRTUAL_API_PATH = "/mcp/API.py"


def _prefix_env_command(command: str, env: dict[str, str], *, shell: str = "auto") -> str:
    """Prefix ``command`` with zero-secret bridge env vars for POSIX or Windows shells."""
    resolved = ("windows" if os.name == "nt" else "posix") if shell == "auto" else shell
    if resolved == "windows":
        assigns = " && ".join(f'set "{k}={v}"' for k, v in env.items())
        return f"{assigns} && {command}"
    assigns = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())
    return f"env {assigns} sh -c {shlex.quote(command)}"


class MCPCodeSandboxBackend:
    """Wraps any DeepAgents ``SandboxBackendProtocol`` to inject live MCP bridge access."""

    def __init__(
        self,
        inner: Any,
        broker: MCPHostBroker,
        *,
        shell: str = "auto",
        host_override: str | None = None,
    ) -> None:
        self._inner = inner
        self._broker = broker
        self._shell = shell
        self._host_override = host_override

    def execute(self, command: str, *args: Any, **kwargs: Any) -> Any:
        env = self._broker.sandbox_env(host_override=self._host_override)
        wrapped = _prefix_env_command(command, env, shell=self._shell)
        return self._inner.execute(wrapped, *args, **kwargs)

    def read(self, file_path: str, *args: Any, **kwargs: Any) -> Any:
        if file_path.rstrip("/") == _VIRTUAL_API_PATH:
            from mcp_code.render import render_registry_api

            return render_registry_api(self._broker.registry)
        return self._inner.read(file_path, *args, **kwargs)

    def __getattr__(self, item: str) -> Any:
        return getattr(self._inner, item)


class MCPCodeDeepAgent:
    """First-class integration for LangChain ``deepagents``."""

    def __init__(
        self,
        registry: MCPRegistry,
        *,
        sandbox: Sandbox | None = None,
        scratch_dir: str | Path | None = None,
        policy: PolicyGate | None = None,
        max_context_chars: int = 16_000,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.registry = registry
        self.runner = ScriptRunner(
            registry,
            sandbox=sandbox or SubprocessSandbox(),
            scratch_dir=scratch_dir,
            policy=policy,
            max_context_chars=max_context_chars,
            timeout_seconds=timeout_seconds,
        )

    def start(self) -> MCPCodeDeepAgent:
        self.runner.start()
        return self

    def close(self) -> None:
        self.runner.close()

    def __enter__(self) -> MCPCodeDeepAgent:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    @property
    def trace(self) -> list[ToolCallRecord]:
        return list(self.runner.broker.trace.records)

    def wrap_backend(
        self,
        inner_backend: Any,
        *,
        shell: str = "auto",
        host_override: str | None = None,
    ) -> MCPCodeSandboxBackend:
        """Wrap any DeepAgents ``SandboxBackendProtocol`` (LocalShell, Docker, Modal, E2B)."""
        return MCPCodeSandboxBackend(
            inner_backend,
            self.runner.broker,
            shell=shell,
            host_override=host_override,
        )

    def system_prompt(self, base_prompt: str = "") -> str:
        """Append live rendered Python MCP classes + ``connect()`` guide for DeepAgents."""
        api = self.runner.render_api()
        block = (
            "Connected MCP servers are available inside your shell/Python sandbox via:\n"
            "  `from mcp_code import connect, ToolCaller, AgentContext`\n"
            "  `server = connect('<server_name>')`\n"
            f"(You can also inspect `{_VIRTUAL_API_PATH}` at any time.)\n\n"
            f"```python\n{api}\n```"
        )
        return f"{base_prompt.rstrip()}\n\n{block}" if base_prompt.strip() else block

    def tools(self, *, inline_api: bool = True) -> list[Any]:
        """Optional tool-based fallback when DeepAgents uses a non-shell ``StateBackend``."""
        return create_deepagents_tools(self.runner, inline_api=inline_api)


def create_deepagents_tools(
    runner: ScriptRunner,
    *,
    inline_api: bool = False,
) -> list[Any]:
    """Return DeepAgents-ready tools backed by ``runner``."""
    return create_langgraph_tools(runner, return_command=False, inline_api=inline_api)
