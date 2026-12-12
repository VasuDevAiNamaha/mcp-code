# mcp-code

Turn any [Model Context Protocol (MCP)](https://modelcontextprotocol.io) server into a **composable, idiomatic coding interface** for AI agents and developers — built directly on the official base `mcp` Python SDK.

Instead of forcing agents into slow turn-by-turn JSON tool loops or restricted mini-languages, `mcp-code` lets scripts run on the **normal Python interpreter** and compose MCP tool calls with real Python idioms: iterators, file sinks, batch parallelism, pagination, retries, policies, and explicit off-context artifact routing.

## Why `mcp-code`?

- **Built directly on the official `mcp` SDK** — zero FastMCP lock-in; wraps any stdio, Streamable HTTP, or in-process MCP server.
- **No coding constraints** — mix MCP calls freely with `open()`, `pandas`, `sqlite3`, `asyncio`, loops, and any Python package.
- **Composable `ToolCaller` & `Connector`** — iterate over batches (`for r in caller:`), stream results directly to disk (`caller.save_to_file("out.json")(...)`), paginate, retry, dry-run, or enforce read/write budgets with `PolicyGate`.
- **Smart JSON unwrapping** — works cleanly even when third-party MCP servers return JSON inside `TextContent` without an `outputSchema`.
- **Agent-loop context control** — `AgentContext` + `ExecutionEnvelope` + `ContextBudgetGuard` (auto-eviction) map natively onto LangGraph, LangChain DeepAgents, Google ADK, or any custom harness.

## Installation

```bash
pip install mcp-code
# or with uv
uv add mcp-code
```

## Quick Start

```python
import json
from mcp_code import MCPRegistry, PolicyGate, ToolCaller

with MCPRegistry.from_config("mcp.json") as registry:
    atlassian = registry.connector("atlassian")

    # 1. Direct typed-feeling method call (auto-maps snake_case -> camelCase)
    ticket = atlassian.get_jira_ticket(issue_key="ENG-42")
    print(ticket.unwrap())

    # 2. Save heavy tool output straight to disk — keep LLM context clean
    res = (
        ToolCaller(atlassian)
        .retry(attempts=3)
        .save_to_file("scratch/sprint14.json")("jira_search", {"jql": "sprint = 14"})
    )
    with open(res.meta["path"]) as f:
        issues = json.load(f)

    # 3. Iterable / parallel batches
    batch = ToolCaller(
        atlassian,
        [
            ("jira_get_issue", {"issueKey": "ENG-101"}),
            ("jira_get_issue", {"issueKey": "ENG-102"}),
        ],
    )
    for item in batch.parallel(max_concurrency=4):
        if item.ok:
            print(item.data)

    # 4. Built-in safety rails for agent loops
    safe_atlassian = atlassian.with_policy(
        PolicyGate(max_calls=30, max_writes=2, allow_destructive=False)
    )
    preview = safe_atlassian.dry_run().delete_jira_ticket(issue_key="ENG-42")
```

## Controlling What Returns to the LLM (`AgentContext` & `ExecutionEnvelope`)

```python
from mcp_code import AgentContext, ContextBudgetGuard

ctx = AgentContext.current()
ctx.register_artifact("sprint14", "scratch/sprint14.json", summary="100 Jira issues")
ctx.set_state("last_sprint", 14)
ctx.return_result({"blocker_count": 3, "saved_to": "scratch/sprint14.json"})

# Automatic safety net: oversized results/stdout are evicted to disk with a pointer + preview
guard = ContextBudgetGuard(scratch_dir="scratch", max_chars=16_000)
safe_envelope = guard.apply(ctx.envelope)
```

## Development

```bash
uv sync --all-groups
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

## License

MIT — see [LICENSE](LICENSE).
