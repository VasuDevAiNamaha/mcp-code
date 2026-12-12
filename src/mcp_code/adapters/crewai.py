"""CrewAI integration for ``mcp-code``.

Provides :class:`MCPCodeCrewAI` (owning an :class:`~mcp_code.broker.MCPHostBroker`
+ pluggable :class:`~mcp_code.sandbox.Sandbox`) and :func:`create_crewai_tools`
returning CrewAI ``BaseTool`` subclasses.

Requires ``pip install "mcp-code[crewai]"``.
"""

from __future__ import annotations

from pathlib import Path
from types import TracebackType
from typing import Any

from mcp_code.middleware import PolicyGate
from mcp_code.registry import MCPRegistry
from mcp_code.runner import ScriptRunner
from mcp_code.sandbox import Sandbox, SubprocessSandbox
from mcp_code.types import ToolCallRecord

__all__ = ["MCPCodeCrewAI", "create_crewai_tools"]


class MCPCodeCrewAI:
    """First-class CrewAI ``Agent`` & ``Crew`` integration."""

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

    def start(self) -> MCPCodeCrewAI:
        self.runner.start()
        return self

    def close(self) -> None:
        self.runner.close()

    def __enter__(self) -> MCPCodeCrewAI:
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

    def backstory(self, base_backstory: str = "") -> str:
        """Append the live rendered Python MCP classes to a CrewAI Agent's backstory."""
        api = self.runner.render_api()
        block = (
            "You automate workflows by writing Python code with `run_mcp_code` using these "
            f"connected MCP classes:\n\n```python\n{api}\n```"
        )
        return f"{base_backstory.rstrip()}\n\n{block}" if base_backstory.strip() else block

    def tools(self, *, inline_api: bool = True) -> list[Any]:
        """Return CrewAI ``BaseTool`` instances backed by this integration's sandbox & broker."""
        return create_crewai_tools(self.runner, inline_api=inline_api)


def create_crewai_tools(
    runner: ScriptRunner,
    *,
    inline_api: bool = False,
) -> list[Any]:
    """Return CrewAI ``BaseTool`` instances backed by ``runner``."""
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
        api_block = runner.render_api()
        run_desc = f"{run_desc}\n\nConnected MCP Python API:\n```python\n{api_block}\n```"

    class RunMCPCodeTool(BaseTool):  # type: ignore[misc]
        name: str = "run_mcp_code"
        description: str = run_desc
        args_schema: type[BaseModel] = _RunCodeArgs

        def _run(self, code: str) -> str:
            return runner.run(code).to_llm_text()

    if inline_api:
        return [RunMCPCodeTool()]
    return [ListMCPConnectorsTool(), InspectMCPConnectorTool(), RunMCPCodeTool()]
