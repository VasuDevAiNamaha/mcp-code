"""LangGraph / LangChain adapter for ``mcp-code``.

Maps :class:`~mcp_code.ExecutionEnvelope` onto LangGraph's native 3-channel model:

* ``ToolMessage.content``  <- compact, budget-guarded ``envelope.to_llm_text()``
* ``ToolMessage.artifact`` <- off-context ``artifacts`` + ``trace`` + ``state_updates``
* ``Command`` (optional)   <- ``state_updates`` + dynamic ``goto`` on control signals

Requires ``pip install "mcp-code[langgraph]"``.
"""

from typing import Annotated, Any

from mcp_code.runner import ScriptRunner

__all__ = ["create_langgraph_tools"]


def create_langgraph_tools(
    runner: ScriptRunner,
    *,
    return_command: bool = False,
    approval_node: str = "human_review",
    inline_api: bool = False,
) -> list[Any]:
    """Build LangChain/LangGraph tools backed by ``runner``.

    * ``inline_api=False`` (default): returns ``[list_mcp_connectors,
      inspect_mcp_connector, run_mcp_code]`` for progressive discovery.
    * ``inline_api=True``: embeds the live rendered Python ``class`` definitions
      for all connected MCP servers straight into ``run_mcp_code``'s description
      and returns ``[run_mcp_code]`` (zero discovery round-trips).
    """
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

    # Command mode: updates LangGraph state + routes dynamically on ControlSignal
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
