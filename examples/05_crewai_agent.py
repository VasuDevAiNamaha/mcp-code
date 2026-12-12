"""Example 05: CrewAI agent using ``mcp-code``.

Demonstrates:
* Wiring ``create_crewai_tools(runner, inline_api=True)`` into a CrewAI ``Agent``.
* Falls back cleanly to showing the exact CrewAI configuration + running the
  rendered Python API locally if ``crewai`` is not installed in the current venv.

Run:
    uv run python examples/05_crewai_agent.py
    # or with crewai installed:
    uv run --extra crewai python examples/05_crewai_agent.py
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from _demo_server import demo_registry

from mcp_code import PolicyGate, ScriptRunner
from mcp_code.adapters import create_crewai_tools


def main() -> None:
    with demo_registry() as registry, tempfile.TemporaryDirectory() as tmp:
        runner = ScriptRunner(
            registry,
            scratch_dir=Path(tmp),
            policy=PolicyGate(max_calls=20, allow_destructive=False),
        )

        code = """
tickets = atlassian.search_jira_tickets(jql="sprint = 14").unwrap()["issues"]
prs = github.list_pull_requests(repo="acme/core").unwrap()
ctx.return_result({"tickets": len(tickets), "open_prs": len(prs)})
"""

        try:
            from crewai import Agent  # type: ignore[import-not-found]

            tools = create_crewai_tools(runner, inline_api=True)
            agent = Agent(
                role="Engineering Ops Analyst",
                goal="Correlate Jira tickets and GitHub PRs using Python code.",
                backstory="Expert Python engineer who automates cross-tool workflows.",
                tools=tools,
            )
            print(f"Built real CrewAI Agent: {agent.role} with tool `{tools[0].name}`")
            print("=== Tool Output ===")
            print(tools[0]._run(code=code))
        except ImportError:
            print(
                "(crewai not installed — install with `uv sync --extra crewai` "
                "to construct a live CrewAI Agent)"
            )
            print("\n=== Live Python Classes Rendered for CrewAI Tool Description ===")
            print(runner.render_api())
            print("\n=== Simulated RunMCPCodeTool._run(code) Output ===")
            print(runner.run(code).to_llm_text())


if __name__ == "__main__":
    main()
