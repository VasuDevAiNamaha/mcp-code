"""Example 04: LangChain DeepAgents using ``mcp-code``.

Demonstrates:
* Sharing one ``scratch_dir`` between ``ScriptRunner`` and DeepAgents so files
  created via ``caller.save_to_file(...)`` or evicted by ``ContextBudgetGuard``
  are natively readable by DeepAgents' ``read_file`` / ``grep`` tools.
* Works locally with ``langchain-core`` installed; if ``deepagents`` is also
  installed, shows wiring into ``create_deep_agent(...)``.

Run:
    uv run --extra langgraph python examples/04_deepagents_agent.py
    # or with full deepagents:
    uv run --extra deepagents python examples/04_deepagents_agent.py
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from _demo_server import demo_registry

from mcp_code import ScriptRunner
from mcp_code.adapters import create_deepagents_tools


def main() -> None:
    with demo_registry() as registry, tempfile.TemporaryDirectory() as tmp:
        workspace_scratch = Path(tmp) / "scratch"
        runner = ScriptRunner(
            registry,
            scratch_dir=workspace_scratch,
            max_context_chars=350,  # tight cap to demonstrate DeepAgents-style eviction
            preview_chars=120,
        )
        tools = create_deepagents_tools(runner, inline_api=True)
        run_tool = tools[0]

        try:
            from deepagents import create_deep_agent  # type: ignore[import-not-found]

            print(
                f"deepagents detected ({create_deep_agent.__name__}); "
                "ready for create_deep_agent(tools=tools)"
            )
        except ImportError:
            print(
                "(deepagents not installed — demonstrating the DeepAgents tool "
                "+ shared /scratch flow)"
            )

        # Invoke the LangChain StructuredTool directly (exact call DeepAgents makes)
        code = """
out = scratch_dir / "all_tickets.jsonl"
batch = ToolCaller(
    atlassian,
    [("getJiraTicket", {"issueKey": "ENG-101"}), ("getJiraTicket", {"issueKey": "ENG-102"})],
).save_to_file(out, format="jsonl", append=True)
rows = [r.unwrap() for r in batch]
ctx.register_artifact("all_tickets", out, summary="Batch Jira tickets")
# Deliberately return a large payload to trigger automatic eviction to scratch_dir:
ctx.return_result({"rows": rows, "padding": "X" * 600})
"""
        content, artifact = run_tool.func(code)
        print("=== Compact ToolMessage.content (Auto-Evicted to /scratch) ===")
        print(content)
        print("\n=== Files now readable by DeepAgents read_file / grep ===")
        for f in sorted(workspace_scratch.glob("*")):
            print(f"  - {f.name} ({f.stat().st_size} bytes)")
        print("\n=== ToolMessage.artifact ===")
        print(json.dumps(artifact, indent=2))


if __name__ == "__main__":
    main()
