# Production Best Practices

These recommendations come from running live LLM agents across relational SQLite databases, paginated OAuth APIs, and multi-megabyte event streams.

---

## 1. Declare Typed Return Schemas (`outputSchema`) on Your MCP Servers

When an MCP server declares typed returns (for example, Python return annotations or Pydantic `BaseModel`s in `mcp>=2.3`), `PythonClassRenderer` unwraps the server's `outputSchema` and renders concrete `ToolResult[T]` signatures and nested field shapes directly for the model:

```python
class GatewayLogs:
    def fetch_gateway_events(self, day: str) -> ToolResult[str]:
        """Fetch raw JSONL gateway events for a single day. [read-only]"""


class PaymentsApi:
    def list_disputes(
        self, status: str | None = None, cursor: str | None = None
    ) -> ToolResult[dict[str, Any]]:
        """List paginated chargeback disputes. [read-only]
        Returns dict keys: total (int), nextCursor (str | None),
        disputes (list[{disputeId, orderId, customerId, merchantId, amountUsd, status}]).
        """
```

**Why it matters:** Without return types, agents frequently burn an extra turn just inspecting `type(res)` and dictionary keys. Typed `outputSchema` definitions eliminate those exploration turns (saving 11%–33% tokens on complex tasks). Also set `ToolAnnotations(readOnlyHint=..., destructiveHint=...)` so `PolicyGate` and `CacheMiddleware` know which tools are safe to cache or block.

---

## 2. Keep Agent Prompts Idiomatic; Use `ToolCaller` in Developer Code

Live LLMs reliably write standard Python against pre-bound typed connectors:

- Direct calls with `.unwrap()`: `res = sqlite.execute_query(sql=sql).unwrap()`
- Native `while cursor:` pagination loops and `collections.Counter` / `defaultdict` aggregations
- Writing intermediate datasets to `scratch_dir` and returning concise JSON with `ctx.return_result(...)`

Reserve fluent `ToolCaller` chains (`.retry()`, `.parallel()`, `.paginate()`, `.save_to_file()`, `.dry_run()`) for human-authored automation scripts and deterministic pipelines.

---

## 3. Keep Host-Side `CacheMiddleware` Enabled

Because isolated sandboxes start with a fresh Python process on every script turn, multi-turn agents often re-call read-only discovery tools (`get_catalog()`, `describe_table(...)`) or re-fetch large payloads.

All SDK adapters enable `CacheMiddleware` on the host broker by default (`cache=True`):

- Caches only successful (`ok=True`) responses from `readOnlyHint=True` tools.
- Automatically invalidates a server's cached entries whenever any non-read-only tool runs on that server.
- Exposes `cache.hits`, `cache.misses`, and `result.meta["cached"]` for observability.

See the [Middleware & Caching Guide](middleware.md) for custom TTL, LRU sizing, and middleware composition order.

---

## 4. Choose Inline vs. Progressive API Discovery

All SDK adapters automatically deduplicate the rendered API block when you call both `tools()` and `system_prompt()` / `backstory()` / `instruction()` in either order:

```python
from langchain.agents import create_agent
from mcp_code.adapters import MCPCodeLangGraph

mcp_lg = MCPCodeLangGraph.from_config("mcp.json")
agent = create_agent(
    model="openai:gpt-4o",
    tools=mcp_lg.tools(),  # Embeds the live API once
    system_prompt=mcp_lg.system_prompt("You are an ops analyst."),  # Auto-omits duplicate API
)
```

- **Small–medium catalogs (< ~30 tools):** Keep default `inline_api=True` so the agent sees every method on Turn 1.
- **Large catalogs (30–200+ tools):** Pass `inline_api=False` to enable progressive 3-tool discovery (`list_mcp_servers` → `inspect_mcp_server` → `run_mcp_code`) so unused servers consume zero prompt tokens.

---

## 5. Enforce Safety on the Host, Not Only in Prompts

Prompt instructions alone cannot stop prompt injection or accidental deletions. Configure `PolicyGate` and an isolated sandbox on the host:

```python
from mcp_code import DockerSandbox, PolicyGate
from mcp_code.adapters import MCPCodeLangGraph

mcp_lg = MCPCodeLangGraph.from_config(
    "mcp.json",
    sandbox=DockerSandbox(image="python:3.12-slim"),
    policy=PolicyGate(
        max_calls=50,
        max_writes=10,
        allow_destructive=False,
        deny={"sqlite.dropTable", "payments_api.purgeDisputeHistory"},
    ),
)
```

Every call — including blocked `PolicyViolation` attempts — is recorded in `mcp_lg.trace.records`.

---

## 6. Checkpoint Large Intermediate Data in `scratch_dir`

When a workflow spans multiple scripts, persist intermediate rows to `scratch_dir` instead of printing them to `stdout`:

```python
import json

# Script 1: persist full data off-context
(scratch_dir / "active_disputes.json").write_text(json.dumps(active), encoding="utf-8")
ctx.return_result({"active_count": len(active), "saved": "active_disputes.json"})

# Script 2: reload instantaneously with zero LLM tokens
active = json.loads((scratch_dir / "active_disputes.json").read_text(encoding="utf-8"))
```

If a script unexpectedly prints an oversized payload, `ContextBudgetGuard` automatically saves the full output to `scratch_dir` and returns a bounded head/tail preview + file path.

---

## 7. Match Lifecycle & Sandbox to Your Environment

| Environment | Recommended Setup |
| :--- | :--- |
| **Local dev & CI scripts** | `with MCPCodeLangGraph.from_config("mcp.json") as mcp_lg:` (`SubprocessSandbox`, deterministic teardown) |
| **Web APIs & multi-tenant backends** | Create one `MCPRegistry` + adapter per user session (lazy broker startup, no `with` needed); call `.close()` on session end |
| **Untrusted prompts in production** | `sandbox=DockerSandbox(image="python:3.12-slim")` + `PolicyGate.safe_default(...)` |
| **LangChain DeepAgents** | `mcp_da.wrap_backend(LocalShellBackend(root_dir="./workspace", inherit_env=False, env=mcp_da.safe_shell_env()))` (zero host secrets; Windows virtual `/script.py` paths normalized automatically) |
