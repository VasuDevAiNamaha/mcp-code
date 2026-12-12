"""LangChain DeepAgents integration for ``mcp-code``.

Wraps DeepAgents' native ``SandboxBackendProtocol`` (``LocalShellBackend``,
Docker, Modal, Daytona, E2B) so the DeepAgent's own ``write_file`` + ``execute``
tools talk securely to host MCP servers via :class:`~mcp_code.broker.MCPHostBroker`.
"""

from __future__ import annotations

import os
import shlex
from typing import Any

from mcp_code.adapters.base import BaseSDKIntegration
from mcp_code.adapters.langgraph import create_langgraph_tools
from mcp_code.broker import MCPHostBroker

__all__ = ["MCPCodeDeepAgent", "MCPCodeSandboxBackend"]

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

    virtual_api_path: str = _VIRTUAL_API_PATH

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
        if file_path.rstrip("/") == self.virtual_api_path:
            from mcp_code.render import render_registry_api

            return render_registry_api(self._broker.registry)
        return self._inner.read(file_path, *args, **kwargs)

    def __getattr__(self, item: str) -> Any:
        return getattr(self._inner, item)


class MCPCodeDeepAgent(BaseSDKIntegration):
    """First-class integration for LangChain ``deepagents``.

    Usage::

        with MCPCodeDeepAgent.from_config("mcp.json") as mcp_da:
            agent = create_deep_agent(
                model="anthropic:claude-sonnet-4-5",
                backend=mcp_da.wrap_backend(LocalShellBackend(root_dir="./workspace")),
                system_prompt=mcp_da.system_prompt("Help triage Sprint 14 blockers."),
            )
    """

    backend_wrapper_cls: type[MCPCodeSandboxBackend] = MCPCodeSandboxBackend

    def wrap_backend(
        self,
        inner_backend: Any,
        *,
        shell: str = "auto",
        host_override: str | None = None,
    ) -> MCPCodeSandboxBackend:
        """Wrap any DeepAgents ``SandboxBackendProtocol`` (LocalShell, Docker, Modal, E2B)."""
        return self.backend_wrapper_cls(
            inner_backend,
            self.runner.broker,
            shell=shell,
            host_override=host_override,
        )

    def system_prompt(self, base_prompt: str = "") -> str:
        """Append live rendered Python MCP classes + ``connect()`` guide for DeepAgents."""
        return self.build_prompt(
            base_prompt,
            "Connected MCP servers are available inside your shell/Python sandbox via:\n"
            "  `from mcp_code import connect, ToolCaller, AgentContext`\n"
            "  `server = connect('<server_name>')`\n"
            f"(You can also read `{self.backend_wrapper_cls.virtual_api_path}` at any time.)",
        )

    def tools(self, *, inline_api: bool = True) -> list[Any]:
        """Optional tool-based fallback when DeepAgents uses a non-shell ``StateBackend``."""
        return create_langgraph_tools(self.runner, return_command=False, inline_api=inline_api)
