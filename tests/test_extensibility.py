"""Tests verifying SOLID extensibility (subclassing every core class) and sensible defaults."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from mcp_code import (
    BaseBackend,
    BaseMiddleware,
    CallRequest,
    Connector,
    ContextBudgetGuard,
    ExecutionEnvelope,
    MCPRegistry,
    PolicyGate,
    PolicyViolation,
    PythonClassRenderer,
    ToolCaller,
    ToolResult,
    ToolSpec,
)
from mcp_code.adapters import BaseSDKIntegration, MCPCodeLangGraph
from mcp_code.middleware import CallNext


def test_subclassing_connector_and_tool_caller_preserves_type(
    registry: MCPRegistry, tmp_path: Path
) -> None:
    class TagMiddleware(BaseMiddleware):
        def __init__(self, label: str) -> None:
            self.label = label

        async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult:
            return (await call_next(request)).with_meta(tag=self.label)

    class CustomConnector(Connector):
        def tagged(self, label: str) -> CustomConnector:
            return self.use(TagMiddleware(label))

    class CustomCaller(ToolCaller):
        def tagged(self, label: str) -> CustomCaller:
            return self.use(TagMiddleware(label))

    base = registry.connector("atlassian")
    custom_conn = CustomConnector(base._backend, loop=base._loop)

    # Fluent PipelineMixin methods preserve CustomConnector (Liskov Substitution!)
    chained_conn = custom_conn.retry(2).save_to_file(tmp_path / "t.json").tagged("ops")
    assert isinstance(chained_conn, CustomConnector)
    res = chained_conn.get_jira_ticket(issue_key="ENG-1")
    assert res.ok
    assert res.meta["tag"] == "ops"

    # Fluent methods preserve CustomCaller
    chained_caller = CustomCaller(custom_conn).parallel(2).retry(2).tagged("batch")
    assert isinstance(chained_caller, CustomCaller)
    res2 = chained_caller("getJiraTicket", {"issueKey": "ENG-1"})
    assert res2.meta["tag"] == "batch"


def test_subclassing_base_backend() -> None:
    class LocalMathBackend(BaseBackend):
        async def list_tools(self) -> list[ToolSpec]:
            return [
                ToolSpec(
                    server=self.name,
                    name="square",
                    description="Square an integer.",
                    input_schema={
                        "type": "object",
                        "properties": {"n": {"type": "integer"}},
                        "required": ["n"],
                    },
                    read_only=True,
                )
            ]

        async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult:
            n = int(arguments["n"])
            return ToolResult(server=self.name, tool=name, ok=True, data=n * n)

    with MCPRegistry() as reg:
        reg.add_backend(LocalMathBackend("math"))
        assert reg.connector("math").square(n=9).unwrap() == 81


def test_policy_gate_presets_and_subclassing(registry: MCPRegistry) -> None:
    atlassian = registry.connector("atlassian")

    # Built-in read_only preset blocks mutating/destructive tools
    ro = atlassian.with_policy(PolicyGate.read_only(max_calls=10))
    assert ro.get_jira_ticket(issue_key="ENG-1").ok
    with pytest.raises(PolicyViolation, match="destructive"):
        ro.delete_jira_ticket(issue_key="ENG-1")

    # Subclassing PolicyGate by overriding check()
    class BlockTicketPolicy(PolicyGate):
        def check(self, request: CallRequest) -> str | None:
            if request.arguments.get("issueKey") == "ENG-2":
                return "ENG-2 is frozen"
            return super().check(request)

    gated = atlassian.with_policy(BlockTicketPolicy.safe_default())
    assert gated.get_jira_ticket(issue_key="ENG-1").ok
    with pytest.raises(PolicyViolation, match="ENG-2 is frozen"):
        gated.get_jira_ticket(issue_key="ENG-2")


def test_subclassing_budget_guard_and_renderer(registry: MCPRegistry, tmp_path: Path) -> None:
    class LineCountGuard(ContextBudgetGuard):
        def should_evict(self, text: str) -> bool:
            return len(text.splitlines()) > 3

        def format_preview(self, text: str) -> str:
            return "\n".join(text.splitlines()[:2]) + "\n..."

    guard = LineCountGuard(scratch_dir=tmp_path)
    env = guard.apply(ExecutionEnvelope(stdout="a\nb\nc\nd\ne"), run_id="lines")
    assert len(env.artifacts) == 1
    assert "a\nb\n..." in env.stdout

    class CustomRenderer(PythonClassRenderer):
        helpers_footer = "# Custom helper footer"

    rendered = CustomRenderer().render_registry(registry)
    assert "class Atlassian:" in rendered
    assert "# Custom helper footer" in rendered


def test_base_sdk_integration_subclass_and_from_config(tmp_path: Path) -> None:
    stdio_server = Path(__file__).resolve().parent.parent / "examples" / "local_stdio_server.py"
    cfg = {
        "mcpServers": {
            "workspace": {
                "command": sys.executable,
                "args": [str(stdio_server)],
            }
        }
    }

    class MCPCodeCustomAgent(BaseSDKIntegration):
        def prompt(self) -> str:
            return self.build_prompt("Custom agent", "Available MCP classes:")

    # 1-line from_config() owns & closes BOTH registry and broker + applies safe_default policy!
    with MCPCodeCustomAgent.from_config(cfg, scratch_dir=tmp_path) as custom:
        assert "class Workspace:" in custom.prompt()
        env = custom.run(
            "ctx.return_result(workspace.word_stats(text='hello solid world').unwrap())"
        )
        assert env.ok, env.stderr
        assert env.llm_content == {"lines": 1, "words": 3, "chars": 17}
        assert len(custom.trace) == 1

    # Verify MCPCodeLangGraph also works WITHOUT `with` (lazy broker + trace + explicit close)
    import contextlib

    pytest.importorskip("langchain_core")
    with contextlib.closing(MCPCodeLangGraph.from_config(cfg, scratch_dir=tmp_path)) as mcp_lg:
        tools = mcp_lg.tools(inline_api=True)
        assert len(tools) == 1
        assert "class Workspace:" in tools[0].description
        content, _ = tools[0].func(
            "ctx.return_result(workspace.word_stats(text='no with block needed').unwrap())"
        )
        assert '"words": 4' in content
        assert len(mcp_lg.trace) == 1
