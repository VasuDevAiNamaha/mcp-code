"""Example 03: Google ADK ``LlmAgent`` using ``MCPCodeADK`` & native ``BaseCodeExecutor``.

Shows BOTH:
1. Native ADK ``LlmAgent(code_executor=mcp_adk.code_executor())`` executing Python
   in a real ``SubprocessSandbox`` bridged to ``MCPHostBroker``.
2. ADK function tools (``mcp_adk.tools(inline_api=True)``) syncing artifacts &
   ``session.state``.

Run:
    uv run python examples/03_google_adk_agent.py
"""

from __future__ import annotations

import asyncio
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from _demo_server import demo_registry

from mcp_code import PolicyGate, SubprocessSandbox
from mcp_code.adapters import MCPCodeADK


@dataclass
class _CodeIn:
    code: str


@dataclass
class _Session:
    state: dict[str, Any] = field(default_factory=dict)


@dataclass
class _InvocationCtx:
    session: _Session = field(default_factory=_Session)


async def main() -> None:
    with (
        demo_registry() as registry,
        tempfile.TemporaryDirectory() as tmp,
        MCPCodeADK(
            registry,
            sandbox=SubprocessSandbox(),
            scratch_dir=Path(tmp),
            policy=PolicyGate(max_calls=20, allow_destructive=False),
        ) as mcp_adk,
    ):
        executor = mcp_adk.code_executor()

        # When google-adk is installed, plug straight into LlmAgent:
        try:
            from google.adk.agents import LlmAgent  # type: ignore[import-not-found]

            agent = LlmAgent(
                name="ops_agent",
                model="gemini-2.5-flash",
                instruction=mcp_adk.instruction("Triage Sprint 14 blockers and check GitHub PRs."),
                code_executor=executor,
            )
            print(f"Constructed real Google ADK LlmAgent `{agent.name}` with MCPADKCodeExecutor!")
        except ImportError:
            print(
                "(google-adk not installed — executing MCPCodeADK.code_executor() directly; "
                "install with `uv sync --extra google-adk` for a live LlmAgent)"
            )

        print("\n=== ADK Instruction (Live Python Classes) ===")
        print(mcp_adk.instruction("Triage Sprint 14 blockers."))

        # Run a real Python code block inside SubprocessSandbox via ADK's BaseCodeExecutor!
        inv = _InvocationCtx()
        code = """
out = scratch_dir / "sprint_tickets.json"
res = atlassian.save_to_file(out).search_jira_tickets(jql="sprint = 14")
ctx.register_artifact("sprint_tickets.json", out, summary="Sprint 14 tickets")
ctx.set_state("sprint_ticket_count", len(res.unwrap()["issues"]))
ctx.return_result({"saved": True, "count": len(res.unwrap()["issues"])})
"""
        result = executor.execute_code(inv, _CodeIn(code=code))
        assert not result.stderr, result.stderr
        print("\n=== ADK CodeExecutionResult.stdout ===")
        print(result.stdout)
        print("ADK session.state synced:", inv.session.state)
        print("ADK output_files:", result.output_files)
        print(f"Host broker trace calls: {len(mcp_adk.trace)}")


if __name__ == "__main__":
    asyncio.run(main())
