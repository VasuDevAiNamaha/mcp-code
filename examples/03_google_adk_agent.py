"""Example 03: Google ADK agent using ``mcp-code``.

Demonstrates:
* Wiring ``create_adk_tools(runner, inline_api=True)`` into a Google ADK ``LlmAgent``
  so Gemini immediately sees the live Python classes for all connected MCP servers.
* Automatic mapping of ``ExecutionEnvelope`` onto ADK's ``tool_context.save_artifact()``,
  ``tool_context.state``, and ``tool_context.actions.skip_summarization``.

Run (works out-of-the-box even without ``google-adk`` installed; if ``google-adk``
is installed, it also constructs a real ``google.adk.agents.LlmAgent``):
    uv run python examples/03_google_adk_agent.py
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from _demo_server import demo_registry

from mcp_code import PolicyGate, ScriptRunner
from mcp_code.adapters import create_adk_tools


@dataclass
class _LocalADKActions:
    skip_summarization: bool = False


@dataclass
class _LocalADKToolContext:
    """Minimal stand-in matching Google ADK's ToolContext when running locally."""

    state: dict[str, Any] = field(default_factory=dict)
    actions: _LocalADKActions = field(default_factory=_LocalADKActions)
    artifacts: dict[str, Any] = field(default_factory=dict)

    async def save_artifact(self, *, filename: str, artifact: Any) -> int:
        self.artifacts[filename] = artifact
        return len(self.artifacts)


async def main() -> None:
    with demo_registry() as registry, tempfile.TemporaryDirectory() as tmp:
        runner = ScriptRunner(
            registry,
            scratch_dir=Path(tmp),
            policy=PolicyGate(max_calls=20, allow_destructive=False),
        )
        tools = create_adk_tools(runner, inline_api=True)
        run_mcp_code = tools[0]

        print("=== ADK Tool Docstring Seen by Gemini ===")
        print(run_mcp_code.__doc__)
        print()

        # If google-adk is installed, construct a real LlmAgent:
        try:
            from google.adk.agents import LlmAgent  # type: ignore[import-not-found]

            agent = LlmAgent(
                name="mcp_coding_agent",
                model="gemini-2.5-flash",
                instruction="Use `run_mcp_code` to orchestrate connected MCP classes in Python.",
                tools=tools,
            )
            print(f"Built real Google ADK LlmAgent: {agent.name} ({len(agent.tools)} tool)")
        except ImportError:
            print(
                "(google-adk not installed — running ADK tool contract directly; "
                "install with `uv sync --extra google-adk` for a live LlmAgent)"
            )

        # Execute an agent-written Python script through the ADK tool adapter
        tc = _LocalADKToolContext()
        code = """
out = scratch_dir / "sprint_tickets.json"
res = atlassian.save_to_file(out).search_jira_tickets(jql="sprint = 14")
ctx.register_artifact("sprint_tickets.json", out, summary="Sprint 14 tickets")
ctx.set_state("sprint_ticket_count", len(res.unwrap()["issues"]))
ctx.set_control("skip_summarization")
ctx.return_result({"saved": True, "count": len(res.unwrap()["issues"])})
"""
        result = await run_mcp_code(code, tool_context=tc)
        print("\n=== ADK Tool Return Dict (LLM-Facing) ===")
        print(json.dumps(result, indent=2))
        print("ADK session.state:", tc.state)
        print("ADK actions.skip_summarization:", tc.actions.skip_summarization)
        print("ADK saved artifacts:", list(tc.artifacts.keys()))


if __name__ == "__main__":
    asyncio.run(main())
