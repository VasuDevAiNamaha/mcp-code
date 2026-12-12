"""Example 02: LangGraph agent using ``mcp-code`` (live compiled StateGraph).

Demonstrates:
1. ``inline_api=True`` — the LLM loads ``run_mcp_code`` with the live Python
   ``class Atlassian`` and ``class Github`` definitions already embedded in the
   tool description (no stub files, zero discovery round-trips).
2. ``response_format="content_and_artifact"`` — compact final answer goes into
   ``ToolMessage.content``; saved files & call trace stay in ``ToolMessage.artifact``.
3. ``return_command=True`` — ``ctx.set_control("approval_required", ...)`` routes
   directly to a ``human_review`` node via LangGraph ``Command``.

Run:
    uv run --extra langgraph python examples/02_langgraph_agent.py

Swap ``scripted_llm`` for ``ChatOpenAI(...).bind_tools(tools)`` or
``ChatGoogleGenerativeAI(...).bind_tools(tools)`` to run with a real model.
"""

import json
import tempfile
from pathlib import Path
from typing import Annotated, Any, TypedDict

from _demo_server import demo_registry
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode

from mcp_code import MCPRegistry, PolicyGate, ScriptRunner
from mcp_code.adapters import create_langgraph_tools


class AgentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    step: int


def run_multi_mcp_graph(registry: MCPRegistry, scratch: Path) -> None:
    runner = ScriptRunner(
        registry,
        scratch_dir=scratch,
        policy=PolicyGate(max_calls=20, allow_destructive=False),
    )

    # inline_api=True embeds live Python classes directly in the tool description!
    tools = create_langgraph_tools(runner, inline_api=True)
    print("=== Tool Description Seen by the LangGraph LLM ===")
    print(tools[0].description)
    print()

    def scripted_llm(state: AgentState) -> dict[str, Any]:
        if state["step"] == 0:
            # On Turn 1, the LLM already knows `atlassian` & `github` classes and writes Python!
            code = """
issues = atlassian.search_jira_tickets(jql="sprint = 14", priority="High").unwrap()["issues"]
prs = github.list_pull_requests(repo="acme/core", state="open").unwrap()

report_path = scratch_dir / "high_priority_report.json"
rows = [
    {
        "key": t["key"],
        "summary": t["summary"],
        "open_pr": next((p["url"] for p in prs if t["key"] in p["title"]), None),
    }
    for t in issues
]
report_path.write_text(__import__("json").dumps(rows, indent=2), encoding="utf-8")

ctx.register_artifact(
    "high_priority_report", report_path, summary="High-priority Sprint 14 tickets"
)
ctx.return_result({"high_priority_without_pr": [r["key"] for r in rows if not r["open_pr"]]})
"""
            return {
                "step": 1,
                "messages": [
                    AIMessage(
                        content="",
                        tool_calls=[
                            {"id": "call_1", "name": "run_mcp_code", "args": {"code": code}}
                        ],
                    )
                ],
            }
        return {"step": 2, "messages": [AIMessage(content="ENG-102 is high-priority with no PR.")]}

    def route(state: AgentState) -> str:
        last = state["messages"][-1]
        return "tools" if isinstance(last, AIMessage) and last.tool_calls else END

    graph = StateGraph(AgentState)
    graph.add_node("agent", scripted_llm)
    graph.add_node("tools", ToolNode(tools))
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", route, {"tools": "tools", END: END})
    graph.add_edge("tools", "agent")
    app = graph.compile()

    out = app.invoke(
        {
            "messages": [HumanMessage(content="Which High-priority Sprint 14 tickets lack a PR?")],
            "step": 0,
        }
    )
    tool_msg = next(m for m in out["messages"] if isinstance(m, ToolMessage))
    print("=== ToolMessage.content (Small, LLM-Facing) ===")
    print(tool_msg.content)
    print("\n=== ToolMessage.artifact (Off-Context Files & Trace) ===")
    print(json.dumps(tool_msg.artifact, indent=2))


def main() -> None:
    with demo_registry() as registry, tempfile.TemporaryDirectory() as tmp:
        run_multi_mcp_graph(registry, Path(tmp))


if __name__ == "__main__":
    main()
