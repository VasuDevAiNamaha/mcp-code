"""Example 05: CrewAI ``Agent`` using ``MCPCodeCrewAI`` + ``SubprocessSandbox``.

Runs agent-written Python in a real ``SubprocessSandbox`` bridged to
``MCPHostBroker`` (swap ``SubprocessSandbox()`` for ``DockerSandbox()`` for
container isolation).

Run:
    uv run python examples/05_crewai_agent.py
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from _demo_server import demo_registry

from mcp_code import PolicyGate, SubprocessSandbox
from mcp_code.adapters import MCPCodeCrewAI


def main() -> None:
    with (
        demo_registry() as registry,
        tempfile.TemporaryDirectory() as tmp,
        MCPCodeCrewAI(
            registry,
            sandbox=SubprocessSandbox(),
            scratch_dir=Path(tmp),
            policy=PolicyGate(max_calls=20, allow_destructive=False),
        ) as mcp_crew,
    ):
        code = """
tickets = atlassian.search_jira_tickets(jql="sprint = 14").unwrap()["issues"]
prs = github.list_pull_requests(repo="acme/core").unwrap()
ctx.return_result({"tickets": len(tickets), "open_prs": len(prs)})
"""
        try:
            from crewai import Agent  # type: ignore[import-not-found]

            tools = mcp_crew.tools(inline_api=True)
            agent = Agent(
                role="Engineering Ops Analyst",
                goal="Correlate Jira tickets and GitHub PRs using Python code.",
                backstory=mcp_crew.backstory("Senior Python automation engineer."),
                tools=tools,
            )
            print(f"Built real CrewAI Agent: {agent.role} with tool `{tools[0].name}`")
            print(tools[0]._run(code=code))
        except ImportError:
            print(
                "(crewai not installed — running MCPCodeCrewAI's SubprocessSandbox + "
                "MCPHostBroker directly; install with `uv sync --extra crewai`)"
            )
            env = mcp_crew.runner.run(code)
            assert env.ok, env.stderr
            print("\n=== Output from SubprocessSandbox via MCPHostBroker ===")
            print(env.to_llm_text())
            print(f"Host broker traced {len(mcp_crew.trace)} calls.")


if __name__ == "__main__":
    main()
