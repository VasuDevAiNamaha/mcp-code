"""CrewAI adapter for ``mcp-code``.

Wraps a :class:`~mcp_code.ScriptRunner` as CrewAI ``BaseTool`` subclasses so
CrewAI agents can discover connected MCP servers as live Python classes and
execute composable Python scripts against them.

Requires ``pip install "mcp-code[crewai]"``.
"""

from __future__ import annotations

from typing import Any

from mcp_code.runner import ScriptRunner

__all__ = ["create_crewai_tools"]


def create_crewai_tools(
    runner: ScriptRunner,
    *,
    inline_api: bool = False,
) -> list[Any]:
    """Return CrewAI ``BaseTool`` instances backed by ``runner``.

    When ``inline_api=True``, embeds the live Python class definitions for all
    connected MCP servers directly into ``RunMCPCodeTool.description`` and
    returns ``[RunMCPCodeTool()]``.
    """
    try:
        from crewai.tools import BaseTool  # type: ignore[import-not-found]
        from pydantic import BaseModel, Field
    except ImportError as exc:
        raise ImportError(
            'CrewAI adapter requires crewai. Install with `pip install "mcp-code[crewai]"`.'
        ) from exc

    class _EmptyArgs(BaseModel):
        pass

    class _InspectArgs(BaseModel):
        connector_name: str = Field(..., description="Registered MCP connector name to inspect.")

    class _RunCodeArgs(BaseModel):
        code: str = Field(
            ...,
            description=(
                "Python code using pre-bound MCP connectors, ToolCaller, and ctx "
                "(ctx.return_result / ctx.register_artifact)."
            ),
        )

    class ListMCPConnectorsTool(BaseTool):  # type: ignore[misc]
        name: str = "list_mcp_connectors"
        description: str = "List all connected MCP servers and a preview of their methods."
        args_schema: type[BaseModel] = _EmptyArgs

        def _run(self) -> str:
            return runner.list_connectors()

    class InspectMCPConnectorTool(BaseTool):  # type: ignore[misc]
        name: str = "inspect_mcp_connector"
        description: str = (
            "Return the live Python class definition for one connected MCP server "
            "so you can write code against its methods."
        )
        args_schema: type[BaseModel] = _InspectArgs

        def _run(self, connector_name: str) -> str:
            return runner.inspect_connector(connector_name)

    run_desc = (
        "Execute Python code with all connected MCP server classes, ToolCaller, "
        "and ctx pre-bound. Returns a compact, budget-guarded JSON envelope."
    )
    if inline_api:
        run_desc = f"{run_desc}\n\nConnected MCP Python API:\n```python\n{runner.render_api()}\n```"

    class RunMCPCodeTool(BaseTool):  # type: ignore[misc]
        name: str = "run_mcp_code"
        description: str = run_desc
        args_schema: type[BaseModel] = _RunCodeArgs

        def _run(self, code: str) -> str:
            return runner.run(code).to_llm_text()

    if inline_api:
        return [RunMCPCodeTool()]
    return [ListMCPConnectorsTool(), InspectMCPConnectorTool(), RunMCPCodeTool()]
