"""Integration tests for ScriptRunner and real LangGraph, Google ADK, and DeepAgents adapters."""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, TypedDict

import pytest

from mcp_code import MCPRegistry, PolicyGate, ScriptRunner, SubprocessSandbox, render_registry_api
from mcp_code.adapters import MCPCodeDeepAgent, create_adk_tools, create_langgraph_tools


def test_script_runner_inproc_and_eviction(registry: MCPRegistry, tmp_path: Path) -> None:
    runner = ScriptRunner(
        registry,
        scratch_dir=tmp_path / "scratch",
        max_context_chars=400,
        preview_chars=120,
        policy=PolicyGate(max_calls=10, allow_destructive=False),
    )

    assert "atlassian" in runner.list_connectors()
    sig = runner.inspect_connector("atlassian")
    assert "class Atlassian:" in sig
    assert "def get_jira_ticket(self, *, issue_key: str) -> ToolResult[dict[str, Any]]:" in sig
    assert "DESTRUCTIVE" in sig
    assert "atlassian: Atlassian" in render_registry_api(registry)

    # Script fetches tickets, saves full JSON to scratch, returns concise answer
    code = """
import json
out = scratch_dir / "tickets.json"
res = ToolCaller(atlassian).save_to_file(out)("search_tickets_text_json", {"jql": "project = ENG"})
ctx.register_artifact("tickets", out, summary="Sprint tickets")
ctx.set_state("ticket_count", len(res.unwrap()["issues"]))
ctx.return_result({"count": len(res.unwrap()["issues"]), "saved_to": str(out)})
"""
    env = runner.run(code)
    assert env.ok
    assert env.llm_content["count"] == 2
    assert env.state_updates == {"ticket_count": 2}
    assert len(env.artifacts) == 1
    assert len(env.trace) == 1
    assert Path(env.artifacts[0].path).exists()

    # Oversized stdout auto-evicts instead of polluting context
    noisy_env = runner.run('print("Z" * 2000)')
    assert noisy_env.ok
    assert "[evicted" in noisy_env.stdout
    assert len(noisy_env.artifacts) == 1


def test_script_runner_subprocess_side_channel(registry: MCPRegistry, tmp_path: Path) -> None:
    with ScriptRunner(
        registry,
        sandbox=SubprocessSandbox(),
        scratch_dir=tmp_path / "scratch",
    ) as runner:
        code = """
ctx.set_state("from_subproc", True)
ctx.return_result({"hello": "subprocess"})
print("subproc log")
"""
        env = runner.run(code, timeout_seconds=30)
        assert env.ok, env.stderr
        assert env.llm_content == {"hello": "subprocess"}
        assert env.state_updates == {"from_subproc": True}
        assert "subproc log" in env.stdout


def test_live_langgraph_state_graph_content_and_artifact(
    registry: MCPRegistry, tmp_path: Path
) -> None:
    """Runs a real compiled LangGraph StateGraph + ToolNode with our MCP code tools."""
    pytest.importorskip("langgraph")
    from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
    from langgraph.graph import END, START, StateGraph
    from langgraph.graph.message import add_messages
    from langgraph.prebuilt import ToolNode

    runner = ScriptRunner(registry, scratch_dir=tmp_path / "scratch")
    tools = create_langgraph_tools(runner, return_command=False)
    tool_node = ToolNode(tools)

    class GraphState(TypedDict):
        messages: Annotated[list[BaseMessage], add_messages]
        step: int

    def fake_llm(state: GraphState) -> dict[str, Any]:
        step = state.get("step", 0)
        if step == 0:
            # Turn 1: discover connector signatures
            return {
                "step": 1,
                "messages": [
                    AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "id": "call_1",
                                "name": "inspect_mcp_connector",
                                "args": {"connector_name": "atlassian"},
                            }
                        ],
                    )
                ],
            }
        if step == 1:
            # Turn 2: write & run Python code chaining MCP calls + saving off-context artifact
            script = (
                'out = scratch_dir / "eng_tickets.json"\n'
                "batch = ToolCaller(atlassian, [\n"
                '    ("getJiraTicket", {"issueKey": "ENG-1"}),\n'
                '    ("getJiraTicket", {"issueKey": "ENG-2"}),\n'
                ']).save_to_file(out, format="jsonl", append=True)\n'
                "items = [r.unwrap()['key'] for r in batch]\n"
                'ctx.register_artifact("eng_tickets", out, summary="Fetched ENG tickets")\n'
                'ctx.return_result({"keys": items, "count": len(items)})\n'
            )
            return {
                "step": 2,
                "messages": [
                    AIMessage(
                        content="",
                        tool_calls=[
                            {"id": "call_2", "name": "run_mcp_code", "args": {"code": script}}
                        ],
                    )
                ],
            }
        return {"step": 3, "messages": [AIMessage(content="Done! Found ENG-1 and ENG-2.")]}

    def route(state: GraphState) -> str:
        last = state["messages"][-1]
        if isinstance(last, AIMessage) and last.tool_calls:
            return "tools"
        return END

    graph = StateGraph(GraphState)
    graph.add_node("agent", fake_llm)
    graph.add_node("tools", tool_node)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", route, {"tools": "tools", END: END})
    graph.add_edge("tools", "agent")
    app = graph.compile()

    final = app.invoke({"messages": [HumanMessage(content="Fetch ENG-1 and ENG-2")], "step": 0})
    tool_msgs = [m for m in final["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_msgs) == 2

    # First tool message: live Python class definition
    assert "class Atlassian:" in str(tool_msgs[0].content)
    assert "def get_jira_ticket" in str(tool_msgs[0].content)

    # Second tool message: compact LLM content + off-context artifact + trace
    payload = json.loads(str(tool_msgs[1].content))
    assert payload["ok"] is True
    assert payload["result"] == {"keys": ["ENG-1", "ENG-2"], "count": 2}
    assert payload["tool_calls"] == 2
    assert isinstance(tool_msgs[1].artifact, dict)
    assert len(tool_msgs[1].artifact["artifacts"]) == 1
    assert len(tool_msgs[1].artifact["trace"]) == 2
    assert Path(tool_msgs[1].artifact["artifacts"][0]["path"]).exists()


def test_live_langgraph_command_routing_and_state_updates(
    registry: MCPRegistry, tmp_path: Path
) -> None:
    """Tests Command(update=..., goto='human_review') in a compiled LangGraph StateGraph."""
    pytest.importorskip("langgraph")
    from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
    from langgraph.graph import END, START, StateGraph
    from langgraph.graph.message import add_messages
    from langgraph.prebuilt import ToolNode

    runner = ScriptRunner(registry, scratch_dir=tmp_path / "scratch")
    tools = create_langgraph_tools(runner, return_command=True, approval_node="human_review")
    tool_node = ToolNode(tools)

    class ApprovalState(TypedDict):
        messages: Annotated[list[BaseMessage], add_messages]
        pending_action: dict[str, Any]
        reviewed: bool

    def agent(state: ApprovalState) -> dict[str, Any]:
        script = (
            'preview = atlassian.dry_run().delete_jira_ticket(issue_key="ENG-1").unwrap()\n'
            'ctx.set_control("approval_required", tool="delete_jira_ticket", preview=preview)\n'
            'ctx.return_result({"status": "needs_approval"})\n'
        )
        return {
            "messages": [
                AIMessage(
                    content="",
                    tool_calls=[
                        {"id": "call_del", "name": "run_mcp_code", "args": {"code": script}}
                    ],
                )
            ]
        }

    def human_review(state: ApprovalState) -> dict[str, Any]:
        return {"reviewed": True}

    graph = StateGraph(ApprovalState)
    graph.add_node("agent", agent)
    graph.add_node("tools", tool_node)
    graph.add_node("human_review", human_review)
    graph.add_edge(START, "agent")
    graph.add_edge("agent", "tools")
    graph.add_edge("human_review", END)
    app = graph.compile()

    result = app.invoke(
        {
            "messages": [HumanMessage(content="Delete ENG-1")],
            "pending_action": {},
            "reviewed": False,
        }
    )
    assert result["reviewed"] is True
    assert result["pending_action"]["tool"] == "delete_jira_ticket"


async def test_google_adk_adapter(registry: MCPRegistry, tmp_path: Path) -> None:
    runner = ScriptRunner(registry, scratch_dir=tmp_path / "scratch")
    list_fn, search_fn, inspect_fn, run_fn = create_adk_tools(runner)
    assert "atlassian" in list_fn()
    assert "get_jira_ticket" in search_fn("jira ticket")
    assert "get_jira_ticket" in inspect_fn("atlassian")

    @dataclass
    class _FakeActions:
        skip_summarization: bool = False

    @dataclass
    class _FakeToolContext:
        state: dict[str, Any] = field(default_factory=dict)
        actions: _FakeActions = field(default_factory=_FakeActions)
        saved: list[tuple[str, Any]] = field(default_factory=list)

        async def save_artifact(self, *, filename: str, artifact: Any) -> int:
            self.saved.append((filename, artifact))
            return len(self.saved)

    tc = _FakeToolContext()
    code = """
out = scratch_dir / "adk_ticket.json"
atlassian.save_to_file(out).get_jira_ticket(issue_key="ENG-1")
ctx.register_artifact("adk_ticket.json", out, summary="ENG-1 details")
ctx.set_state("last_ticket", "ENG-1")
ctx.set_control("skip_summarization")
ctx.return_result({"ticket": "ENG-1"})
"""
    res = await run_fn(code, tool_context=tc)
    assert res["ok"] is True
    assert res["result"] == {"ticket": "ENG-1"}
    assert tc.state == {"last_ticket": "ENG-1"}
    assert tc.actions.skip_summarization is True
    assert len(tc.saved) == 1
    assert tc.saved[0][0] == "adk_ticket.json"
    assert res["adk_artifacts"][0]["version"] == 1


def test_deepagents_adapter(registry: MCPRegistry, tmp_path: Path) -> None:
    pytest.importorskip("langchain_core")
    with MCPCodeDeepAgent(registry, scratch_dir=tmp_path / "scratch") as mcp_da:
        tools = mcp_da.tools(inline_api=False)
        assert [t.name for t in tools] == [
            "list_mcp_connectors",
            "search_mcp_tools",
            "inspect_mcp_connector",
            "run_mcp_code",
        ]

        # inline_api=True embeds live Python classes directly into one run_mcp_code tool
        inline_tools = mcp_da.tools(inline_api=True)
        assert len(inline_tools) == 1
        assert "class Atlassian:" in inline_tools[0].description
        assert "def get_jira_ticket" in inline_tools[0].description

        # ADK inline_api=True embeds live Python classes into __doc__
        adk_inline = create_adk_tools(mcp_da.runner, inline_api=True)
        assert len(adk_inline) == 1
        assert "class Atlassian:" in (adk_inline[0].__doc__ or "")
