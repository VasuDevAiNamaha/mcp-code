"""LangGraph & LangChain ``create_agent`` integration for ``mcp-code``.

Provides both the dedicated :class:`MCPCodeLangGraph` integration class
(owning an :class:`~mcp_code.broker.MCPHostBroker` + pluggable :class:`~mcp_code.sandbox.Sandbox`)
and the lower-level :func:`create_langgraph_tools` helper.

Requires ``pip install "mcp-code[langgraph]"``.
"""

from pathlib import Path
from types import TracebackType
from typing import Annotated, Any

from mcp_code.middleware import PolicyGate
from mcp_code.registry import MCPRegistry
from mcp_code.runner import ScriptRunner
from mcp_code.sandbox import Sandbox, SubprocessSandbox
from mcp_code.types import ToolCallRecord

__all__ = ["MCPCodeLangGraph", "create_langgraph_tools"]


class MCPCodeLangGraph:
    """First-class LangChain ``create_agent`` & LangGraph ``StateGraph`` integration.

    Usage::

        with MCPCodeLangGraph(registry, sandbox=SubprocessSandbox()) as mcp_lg:
            agent = create_agent(
                model="openai:gpt-4o",
                tools=mcp_lg.tools(inline_api=True),
                system_prompt=mcp_lg.system_prompt("You are an engineering ops assistant."),
            )
    """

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

    def start(self) -> "MCPCodeLangGraph":
        self.runner.start()
        return self

    def close(self) -> None:
        self.runner.close()

    def __enter__(self) -> "MCPCodeLangGraph":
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
        """Authoritative host-side audit trail of every MCP call made by the agent."""
        return list(self.runner.broker.trace.records)

    def broker_env(self) -> dict[str, str]:
        """Return zero-secret bridge env vars to inject into external LangChain sandboxes."""
        return self.runner.broker.sandbox_env()

    def system_prompt(self, base_prompt: str = "") -> str:
        """Append the live rendered Python MCP classes to ``base_prompt``."""
        api = self.runner.render_api()
        block = (
            "You have access to connected MCP servers as Python classes via `run_mcp_code`.\n"
            "Write Python with these pre-bound classes (or `from mcp_code import connect`), "
            "save large outputs to `scratch_dir`, and call `ctx.return_result(...)` with only the "
            "final answer.\n\n"
            f"```python\n{api}\n```"
        )
        return f"{base_prompt.rstrip()}\n\n{block}" if base_prompt.strip() else block

    def tools(
        self,
        *,
        inline_api: bool = True,
        return_command: bool = False,
        approval_node: str = "human_review",
    ) -> list[Any]:
        """Build LangChain/LangGraph tools backed by this integration's sandbox & broker."""
        return create_langgraph_tools(
            self.runner,
            inline_api=inline_api,
            return_command=return_command,
            approval_node=approval_node,
        )


def create_langgraph_tools(
    runner: ScriptRunner,
    *,
    return_command: bool = False,
    approval_node: str = "human_review",
    inline_api: bool = False,
) -> list[Any]:
    """Build LangChain/LangGraph tools backed by ``runner``."""
    try:
        from langchain_core.tools import StructuredTool
    except ImportError as exc:
        raise ImportError(
            "LangGraph adapter requires langchain-core / langgraph. "
            'Install with `pip install "mcp-code[langgraph]"`.'
        ) from exc

    def list_mcp_connectors() -> str:
        """List all available MCP connectors and their method names."""
        return runner.list_connectors()

    def inspect_mcp_connector(connector_name: str) -> str:
        """Inspect Python method signatures and parameters for one MCP connector."""
        return runner.inspect_connector(connector_name)

    list_tool = StructuredTool.from_function(
        func=list_mcp_connectors,
        name="list_mcp_connectors",
        description="List all connected MCP servers and a brief preview of their methods.",
    )
    inspect_tool = StructuredTool.from_function(
        func=inspect_mcp_connector,
        name="inspect_mcp_connector",
        description=("Inspect Python method signatures for one MCP connector before writing code."),
    )

    exec_description = (
        "Run Python code using pre-bound MCP connector classes, `ToolCaller`, and `ctx` "
        "(`ctx.return_result(...)`, `ctx.register_artifact(...)`)."
    )
    if inline_api:
        api_block = runner.render_api()
        exec_description = (
            f"{exec_description}\n\nConnected MCP Python API:\n```python\n{api_block}\n```"
        )

    if not return_command:

        def run_mcp_code(code: str) -> tuple[str, dict[str, Any]]:
            """Execute Python code with MCP connectors, ToolCaller, and ctx pre-bound."""
            env = runner.run(code)
            artifact = {
                "artifacts": [a.to_dict() for a in env.artifacts],
                "state_updates": env.state_updates,
                "trace": [
                    {
                        "server": r.server,
                        "tool": r.tool,
                        "ok": r.ok,
                        "duration_ms": round(r.duration_ms, 2),
                        "error": r.error,
                    }
                    for r in env.trace
                ],
                "control": env.control.to_dict() if env.control else None,
            }
            return env.to_llm_text(), artifact

        exec_tool = StructuredTool.from_function(
            func=run_mcp_code,
            name="run_mcp_code",
            description=exec_description,
            response_format="content_and_artifact",
        )
        return [exec_tool] if inline_api else [list_tool, inspect_tool, exec_tool]

    from langchain_core.messages import ToolMessage
    from langchain_core.tools import InjectedToolCallId, tool
    from langgraph.types import Command

    @tool("run_mcp_code", description=exec_description)
    def run_mcp_code_cmd(
        code: str,
        tool_call_id: Annotated[str, InjectedToolCallId],
    ) -> Command[Any]:
        """Run Python code using pre-bound MCP connectors, ToolCaller, and ctx."""
        env = runner.run(code)
        msg = ToolMessage(
            content=env.to_llm_text(),
            artifact=[a.to_dict() for a in env.artifacts],
            tool_call_id=tool_call_id,
        )
        update: dict[str, Any] = {**env.state_updates, "messages": [msg]}
        if env.control is not None and env.control.type == "approval_required":
            update["pending_action"] = env.control.payload
            return Command(goto=approval_node, update=update)
        if env.control is not None and env.control.type == "goto":
            target = str(env.control.payload.get("node", ""))
            if target:
                return Command(goto=target, update=update)
        return Command(update=update)

    return [run_mcp_code_cmd] if inline_api else [list_tool, inspect_tool, run_mcp_code_cmd]
