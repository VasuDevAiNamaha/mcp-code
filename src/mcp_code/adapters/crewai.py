"""CrewAI integration for ``mcp-code``.

Requires ``pip install "mcp-code[crewai]"``.
"""

from __future__ import annotations

from typing import Any

from mcp_code.adapters.base import BaseSDKIntegration
from mcp_code.runner import ScriptRunner

__all__ = ["MCPCodeCrewAI", "create_crewai_tools"]


class MCPCodeCrewAI(BaseSDKIntegration):
    """First-class CrewAI ``Agent`` & ``Crew`` integration.

    Usage::

        with MCPCodeCrewAI.from_config("mcp.json") as mcp_crew:
            agent = Agent(
                role="Ops Analyst",
                goal="Correlate Jira and GitHub.",
                backstory=mcp_crew.backstory("Senior Python automation engineer."),
                tools=mcp_crew.tools(),
            )
    """

    def backstory(
        self,
        base_backstory: str = "",
        *,
        include_api: bool | None = None,
    ) -> str:
        """Append MCP coding instructions (and Python classes unless already in ``tools()``)."""
        if include_api is None and self._should_use_progressive_search():
            include_api = False
        return self.build_prompt(
            base_backstory,
            "You automate workflows by writing Python code with `run_mcp_code` using these "
            "connected MCP classes:",
            include_api=include_api,
        )

    def tools(self, *, inline_api: bool | None = None) -> list[Any]:
        """Return CrewAI ``BaseTool`` instances backed by this integration's sandbox & broker."""
        if inline_api is None:
            if self._should_use_progressive_search():
                return create_crewai_tools(self.runner, inline_api=False)
            if self._api_in_system_prompt:
                return create_crewai_tools(self.runner, inline_api=False, single_tool=True)
            self._api_inlined_in_tools = True
            return create_crewai_tools(self.runner, inline_api=True)
        if inline_api:
            self._api_inlined_in_tools = True
        return create_crewai_tools(self.runner, inline_api=inline_api)


def create_crewai_tools(
    runner: ScriptRunner,
    *,
    inline_api: bool = False,
    single_tool: bool = False,
) -> list[Any]:
    """Return CrewAI ``BaseTool`` instances backed by ``runner``."""
    try:
        from crewai.tools import BaseTool
        from pydantic import BaseModel, Field
    except ImportError as exc:
        raise ImportError(
            'CrewAI adapter requires crewai. Install with `pip install "mcp-code[crewai]"`.'
        ) from exc

    class _EmptyArgs(BaseModel):
        pass

    class _SearchArgs(BaseModel):
        query: str = Field(..., description="Keyword query or 'regex:<pattern>' to match tools.")
        server: str | None = Field(default=None, description="Optional MCP server name filter.")
        top_k: int = Field(default=10, description="Maximum number of matching methods to return.")

    class _InspectArgs(BaseModel):
        connector_name: str = Field(..., description="Registered MCP connector name to inspect.")
        pattern: str | None = Field(default=None, description="Optional filter pattern.")
        offset: int = Field(default=0, description="Pagination offset.")
        limit: int = Field(default=50, description="Maximum methods per page.")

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

    class SearchMCPToolsTool(BaseTool):  # type: ignore[misc]
        name: str = "search_mcp_tools"
        description: str = (
            "Search connected MCP tools by keyword or 'regex:<pattern>' and return typed Python "
            "signatures for only the top matching methods."
        )
        args_schema: type[BaseModel] = _SearchArgs

        def _run(self, query: str, server: str | None = None, top_k: int = 10) -> str:
            return runner.search_tools(query, server=server, top_k=top_k)

    class InspectMCPConnectorTool(BaseTool):  # type: ignore[misc]
        name: str = "inspect_mcp_connector"
        description: str = (
            "Return the live Python class definition for one connected MCP server "
            "so you can write code against its methods."
        )
        args_schema: type[BaseModel] = _InspectArgs

        def _run(
            self,
            connector_name: str,
            pattern: str | None = None,
            offset: int = 0,
            limit: int = 50,
        ) -> str:
            return runner.inspect_connector(
                connector_name, pattern=pattern, offset=offset, limit=limit
            )

    run_desc = (
        "Execute Python code with all connected MCP server classes, ToolCaller, "
        "and ctx pre-bound. Returns a compact, budget-guarded JSON envelope."
    )
    if inline_api:
        api_block = runner.render_api()
        run_desc = f"{run_desc}\n\nConnected MCP Python API:\n```python\n{api_block}\n```"

    class RunMCPCodeTool(BaseTool):  # type: ignore[misc]
        name: str = "run_mcp_code"
        description: str = run_desc
        args_schema: type[BaseModel] = _RunCodeArgs

        def _run(self, code: str) -> str:
            return runner.run(code).to_llm_text()

    if inline_api or single_tool:
        return [RunMCPCodeTool()]
    return [
        ListMCPConnectorsTool(),
        SearchMCPToolsTool(),
        InspectMCPConnectorTool(),
        RunMCPCodeTool(),
    ]
