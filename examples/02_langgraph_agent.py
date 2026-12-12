"""Example 02: LangGraph & LangChain ``create_agent`` using ``MCPCodeLangGraph``.

Uses ``MCPCodeLangGraph`` with a real ``SubprocessSandbox`` + ``MCPHostBroker``
so agent-written Python runs in a separate OS process with zero MCP secrets.

Run:
    uv run --extra langgraph python examples/02_langgraph_agent.py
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

from mcp_code import PolicyGate, SubprocessSandbox
from mcp_code.adapters import MCPCodeLangGraph


class AgentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    step: int


def main() -> None:
    with (
        demo_registry() as registry,
        tempfile.TemporaryDirectory() as tmp,
        MCPCodeLangGraph(
            registry,
            sandbox=SubprocessSandbox(),
            scratch_dir=Path(tmp),
            policy=PolicyGate(max_calls=20, allow_destructive=False),
        ) as mcp_lg,
    ):
        tools = mcp_lg.tools(inline_api=True)
        print("=== System Prompt with Live Python Classes ===")
        print(mcp_lg.system_prompt("You are an engineering ops assistant."))
        print()

        # With a real LLM (LangChain 1.x):
        #   from langchain.agents import create_agent
        #   agent = create_agent(
        #       model="openai:gpt-4o",
        #       tools=mcp_lg.tools(inline_api=True),
        #       system_prompt=mcp_lg.system_prompt("You are an engineering ops assistant."),
        #   )

        def scripted_llm(state: AgentState) -> dict[str, Any]:
            if state["step"] == 0:
                code = """
import json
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
report_path.write_text(json.dumps(rows, indent=2), encoding="utf-8")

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
            return {"step": 2, "messages": [AIMessage(content="ENG-102 lacks an open PR.")]}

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
            {"messages": [HumanMessage(content="Find High-priority Sprint 14 blockers")], "step": 0}
        )
        tool_msg = next(m for m in out["messages"] if isinstance(m, ToolMessage))
        print("=== ToolMessage.content (Compact, LLM-Facing) ===")
        print(tool_msg.content)
        print("\n=== ToolMessage.artifact (Off-Context Files & Subprocess Trace) ===")
        print(json.dumps(tool_msg.artifact, indent=2))
        print(f"\nAuthoritative host broker trace count: {len(mcp_lg.trace)}")


if __name__ == "__main__":
    main()
