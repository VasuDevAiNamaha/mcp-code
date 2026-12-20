"""LangGraph & LangChain ``create_agent`` integration for ``mcp-code``.

Requires ``pip install "mcp-code[langgraph]"``.
"""

from collections.abc import Collection
from typing import Annotated, Any

from mcp_code.adapters.base import BaseSDKIntegration
from mcp_code.runner import ScriptRunner

__all__ = ["MCPCodeLangGraph", "create_langgraph_tools"]

_RESERVED_STATE_KEYS = frozenset({"messages"})


class MCPCodeLangGraph(BaseSDKIntegration):
    """First-class LangChain ``create_agent`` & LangGraph ``StateGraph`` integration.

    Usage::

        with MCPCodeLangGraph.from_config("mcp.json") as mcp_lg:
            agent = create_agent(
                model="openai:gpt-4o",
                tools=mcp_lg.tools(),
                system_prompt=mcp_lg.system_prompt("You are an engineering ops assistant."),
            )
    """

    def system_prompt(
        self,
        base_prompt: str = "",
        *,
        include_api: bool | None = None,
    ) -> str:
        """Append MCP coding instructions (and Python classes unless already in ``tools()``)."""
        if include_api is None and self._should_use_progressive_search():
            include_api = False
        return self.build_prompt(
            base_prompt,
            "You have access to connected MCP servers as Python classes via `run_mcp_code`.\n"
            "Write Python with these pre-bound classes (or `from mcp_code import connect`), "
            "save large outputs to `scratch_dir`, and call `ctx.return_result(...)` with only the "
            "final answer.",
            include_api=include_api,
        )

    def tools(
        self,
        *,
        inline_api: bool | None = None,
        return_command: bool = False,
        approval_node: str = "human_review",
        allowed_state_keys: Collection[str] | None = None,
        allowed_goto_nodes: Collection[str] | None = None,
    ) -> list[Any]:
        """Build LangChain/LangGraph tools backed by this integration's sandbox & broker.

        When ``inline_api`` is omitted (default), returns the single ``run_mcp_code`` tool
        (automatically avoiding duplicate API blocks if ``system_prompt()`` was already
        called, or switching to progressive search mode if ``inline_threshold`` is exceeded).
        Pass ``inline_api=False`` for 4-tool progressive discovery
        (``list_mcp_connectors``, ``search_mcp_tools``, ``inspect_mcp_connector``,
        ``run_mcp_code``).
        """
        if inline_api is None:
            if self._should_use_progressive_search():
                return create_langgraph_tools(
                    self.runner,
                    inline_api=False,
                    return_command=return_command,
                    approval_node=approval_node,
                    allowed_state_keys=allowed_state_keys,
                    allowed_goto_nodes=allowed_goto_nodes,
                )
            if self._api_in_system_prompt:
                return create_langgraph_tools(
                    self.runner,
                    inline_api=False,
                    single_tool=True,
                    return_command=return_command,
                    approval_node=approval_node,
                    allowed_state_keys=allowed_state_keys,
                    allowed_goto_nodes=allowed_goto_nodes,
                )
            self._api_inlined_in_tools = True
            return create_langgraph_tools(
                self.runner,
                inline_api=True,
                return_command=return_command,
                approval_node=approval_node,
                allowed_state_keys=allowed_state_keys,
                allowed_goto_nodes=allowed_goto_nodes,
            )
        if inline_api:
            self._api_inlined_in_tools = True
        return create_langgraph_tools(
            self.runner,
            inline_api=inline_api,
            return_command=return_command,
            approval_node=approval_node,
            allowed_state_keys=allowed_state_keys,
            allowed_goto_nodes=allowed_goto_nodes,
        )


def create_langgraph_tools(
    runner: ScriptRunner,
    *,
    return_command: bool = False,
    approval_node: str = "human_review",
    inline_api: bool = False,
    single_tool: bool = False,
    allowed_state_keys: Collection[str] | None = None,
    allowed_goto_nodes: Collection[str] | None = None,
) -> list[Any]:
    """Build LangChain/LangGraph tools backed by ``runner``."""
    try:
        from langchain_core.tools import StructuredTool
    except ImportError as exc:
        raise ImportError(
            "LangGraph adapter requires langchain-core / langgraph. "
            'Install with `pip install "mcp-code[langgraph]"`.'
        ) from exc

    allowed_state = set(allowed_state_keys) if allowed_state_keys is not None else None
    allowed_gotos = set(allowed_goto_nodes) if allowed_goto_nodes is not None else set()

    def list_mcp_connectors() -> str:
        """List all available MCP connectors and their method names."""
        return runner.list_connectors()

    def search_mcp_tools(
        query: str,
        server: str | None = None,
        top_k: int = 10,
        read_only_only: bool = False,
    ) -> str:
        """Search across all connected MCP tools by keyword/BM25 (or 'regex:<pattern>')."""
        return runner.search_tools(query, server=server, top_k=top_k, read_only_only=read_only_only)

    def inspect_mcp_connector(
        connector_name: str,
        pattern: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> str:
        """Inspect Python method signatures and parameters for one MCP connector."""
        return runner.inspect_connector(connector_name, pattern=pattern, offset=offset, limit=limit)

    list_tool = StructuredTool.from_function(
        func=list_mcp_connectors,
        name="list_mcp_connectors",
        description="List all connected MCP servers and a brief preview of their methods.",
    )
    search_tool = StructuredTool.from_function(
        func=search_mcp_tools,
        name="search_mcp_tools",
        description=(
            "Search connected MCP tools by keyword or 'regex:<pattern>' and return typed Python "
            "signatures for only the top matching methods (ideal for 100+ tool catalogs)."
        ),
    )
    inspect_tool = StructuredTool.from_function(
        func=inspect_mcp_connector,
        name="inspect_mcp_connector",
        description=(
            "Inspect Python method signatures for one MCP connector (supports pattern filter and "
            "offset/limit pagination)."
        ),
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
        return (
            [exec_tool]
            if (inline_api or single_tool)
            else [list_tool, search_tool, inspect_tool, exec_tool]
        )

    from langchain_core.messages import ToolMessage
    from langchain_core.tools import InjectedToolCallId, tool
    from langgraph.types import Command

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
        safe_state: dict[str, Any] = {}
        for k, v in env.state_updates.items():
            if k in _RESERVED_STATE_KEYS:
                continue
            if allowed_state is not None and k not in allowed_state:
                continue
            safe_state[k] = v

        update: dict[str, Any] = {**safe_state, "messages": [msg]}
        if env.control is not None and env.control.type == "approval_required":
            update["pending_action"] = env.control.payload
            return Command(goto=approval_node, update=update)
        if env.control is not None and env.control.type == "goto":
            target = str(env.control.payload.get("node", ""))
            # Reject arbitrary goto targets unless explicitly allowlisted by the host.
            if target and target in allowed_gotos:
                return Command(goto=target, update=update)
        return Command(update=update)

    cmd_tool = tool("run_mcp_code", description=exec_description)(run_mcp_code_cmd)
    return (
        [cmd_tool]
        if (inline_api or single_tool)
        else [list_tool, search_tool, inspect_tool, cmd_tool]
    )
