# Best Practices & Lessons Learned

Everything in this guide comes directly from building, auditing, and benchmarking live LLMs (`create_agent`, DeepAgents, OpenRouter models) on `mcp-code` across 115K-row SQL databases, 12-page OAuth APIs, and 2.30 MB JSONL event streams.

---

## 1. Declare `outputSchema` (Typed Returns) on Your MCP Servers

**What we learned:** In `v0.1.2`, when every tool rendered `-> ToolResult`, live agents routinely burned an entire extra LLM turn and an extra Python script just running `print(type(res), res.keys())` before writing the real logic.

In `v0.1.3`, `PythonClassRenderer` automatically unwraps MCP 2.3's `outputSchema` (including the SDK's `{"type": "object", "properties": {"result": <inner>}}` envelope for scalar/list returns) and renders exact return types and field shapes right in the tool signature:

```python
class GatewayLogs:
    def fetch_gateway_events(self, day: str) -> ToolResult[str]:
        """Fetch raw JSONL gateway events for a single day. [read-only]"""


class PaymentsApi:
    def list_disputes(
        self, status: str | None = None, cursor: str | None = None
    ) -> ToolResult[dict[str, Any]]:
        """List paginated chargeback disputes. [read-only]
        Returns dict keys: total (int), nextCursor (str | None), disputes (list[{disputeId, orderId, customerId, merchantId, amountUsd, status}]).
        """
```

**Measured impact:** Adding typed return annotations on our MCP servers cut `S2`–`S4` by **1 full LLM turn each** and **-11% to -33% total tokens** — and on `S4` eliminated two redundant 2.30 MB fetches automatically.

**Best practice:** When authoring MCP servers with `mcp>=2.3` (`MCPServer`), always annotate return types with Python types or Pydantic `BaseModel`s (`-> str`, `-> list[Dispute]`, `-> QueryResult`) and set `ToolAnnotations(readOnlyHint=..., destructiveHint=...)` so both `PythonClassRenderer` and `PolicyGate` have full metadata.

---

## 2. Design Prompts & Examples Around How LLMs Actually Write Python

**What we learned from inspecting verbatim agent scripts across `S1`–`S5`:**

- **100% first-try adoption of typed connectors + `.unwrap()`:** Agents immediately write clean standard Python:
  - `res = sqlite.execute_query(sql=sql).unwrap()`
  - `while cursor:` pagination loops over `payments_api.list_disputes(...)`
  - `collections.Counter`, `defaultdict`, `math`, `json`, `statistics` for in-memory analytics
  - `(scratch_dir / "active_disputes.json").write_text(...)` to checkpoint intermediate datasets across scripts
  - `ctx.return_result({...})` to hand back compact, verified JSON
- **LLMs prefer standard Python loops over custom fluent helpers** unless explicitly asked. That's a feature, not a bug:
  - Use **typed `Connector` methods + standard Python** in agent-facing prompts.
  - Use **`ToolCaller` fluent pipelines** (`.retry()`, `.parallel()`, `.paginate()`, `.save_to_file()`, `.dry_run()`) in human-authored Python scripts and deterministic workflows.

---

## 3. Keep Host-Side `CacheMiddleware` Enabled (`cache=True`)

**What we learned:** In multi-turn exploration workflows, agents frequently re-call the same read-only discovery tools (`get_catalog()`, `describe_table(...)`, or a multi-MB `fetch_gateway_events(...)`) across consecutive scripts because each `SubprocessSandbox` execution starts fresh.

`v0.1.3` enables **`CacheMiddleware` by default (`cache=True`)** on `BaseSDKIntegration` (`MCPCodeLangGraph`, `MCPCodeDeepAgent`, `MCPCodeADK`, `MCPCodeCrewAI`):

- Caches only `read_only=True` tool calls (LRU + TTL, default `ttl_seconds=300.0`, `max_entries=128`).
- **Never** caches failed tool calls (`ok=False`).
- **Automatically invalidates** a server's cached entries whenever any non-read-only (mutating) tool is called on that server.
- Annotates cache hits with `result.meta["cached"] = True` and exposes `mcp_lg.cache.hits` / `mcp_lg.cache.misses` for telemetry.

Customize or disable it anytime:

```python
from mcp_code import CacheMiddleware
from mcp_code.adapters import MCPCodeLangGraph

# Custom TTL / size:
mcp_lg = MCPCodeLangGraph.from_config(
    "mcp.json",
    cache=CacheMiddleware(ttl_seconds=60.0, max_entries=256),
)

# Disable for strictly real-time feeds:
mcp_rt = MCPCodeLangGraph.from_config("mcp.json", cache=False)
```

---

## 4. Avoid Sending Duplicate API Schemas (Auto-Handled in `v0.1.3`)

**What we learned:** In `v0.1.2`, passing both `tools=mcp_lg.tools(inline_api=True)` and `system_prompt=mcp_lg.system_prompt(...)` accidentally embedded the rendered Python classes twice on every LLM turn.

In `v0.1.3`, all SDK adapters (`MCPCodeLangGraph`, `MCPCodeCrewAI`, `MCPCodeADK`) **automatically deduplicate** the rendered API block regardless of whether you call `tools()` or `system_prompt()` first:

```python
mcp_lg = MCPCodeLangGraph.from_config("mcp.json")
agent = create_agent(
    model="openai:gpt-4o",
    tools=mcp_lg.tools(),  # embeds API once
    system_prompt=mcp_lg.system_prompt("You are an ops analyst."),  # auto-omits duplicate API!
)
```

- **Small–medium tool catalogs (< ~30 tools):** Default `inline_api=True` gives the agent every method signature on Turn 1 for 1-shot scripts.
- **Large tool catalogs (30–200+ tools across many servers):** Use `tools=mcp_lg.tools(inline_api=False)` (progressive 3-tool discovery: `list_mcp_servers` → `inspect_mcp_server` → `run_mcp_code`) so unused servers consume zero prompt tokens.

---

## 5. Enforce `PolicyGate` + `Trace` on the Host, Never in Prompts

Never rely on prompt instructions alone ("please don't delete anything") to protect production systems.

```python
from mcp_code import DockerSandbox, PolicyGate
from mcp_code.adapters import MCPCodeLangGraph

mcp_lg = MCPCodeLangGraph.from_config(
    "mcp.json",
    sandbox=DockerSandbox(image="python:3.12-slim"),
    policy=PolicyGate.safe_default(
        max_calls=50,
        max_writes=10,
        allow_destructive=False,
        deny_tools={"sqlite.dropTable", "payments_api.purgeDisputeHistory"},
    ),
)
```

- Because `PolicyGate` runs inside `MCPHostBroker`, even prompt-injected agent code **cannot** bypass call caps, write caps, or destructive-tool blocks.
- Blocked attempts raise `PolicyViolation` AND are permanently recorded in `mcp_lg.trace.records` (`ok=False`) for security auditing.

---

## 6. Checkpoint Large Intermediate Data in `scratch_dir`

When a task spans 2+ Python scripts (e.g., Script 1 paginates 300 API records, Script 2 joins them with SQLite and flags accounts), encourage writing intermediate datasets to `scratch_dir` and registering large final outputs via `ctx.register_artifact(...)`:

```python
import json

# Script 1: fetch & persist to scratch_dir (stays off LLM context!)
(scratch_dir / "active_disputes.json").write_text(json.dumps(active), encoding="utf-8")
ctx.return_result({"active_count": len(active), "saved": "active_disputes.json"})

# Script 2: reload from scratch_dir in milliseconds with zero tokens spent
active = json.loads((scratch_dir / "active_disputes.json").read_text(encoding="utf-8"))
```

And if a script ever prints an unexpectedly huge payload, `ContextBudgetGuard` automatically evicts the excess to `scratch_dir` and hands the LLM a bounded head/tail preview + file path so your context window never blows up.

---

## 7. Pick the Right Integration & Lifecycle Pattern

| Scenario | Recommended Setup |
| :--- | :--- |
| **LangChain `create_agent` / LangGraph** | `MCPCodeLangGraph.from_config("mcp.json")` — use `return_command=True` when routing approvals to a `human_review` node. |
| **DeepAgents (`LocalShellBackend` / containers)** | `MCPCodeDeepAgent.from_config("mcp.json")` + `mcp_da.wrap_backend(LocalShellBackend(root_dir="./workspace", inherit_env=True))`. On Windows, `v0.1.3` automatically normalizes virtual `/script.py` paths so `python /script.py` runs reliably. |
| **Google ADK** | `MCPCodeADK.from_config("mcp.json")` with native `code_executor=mcp_adk.code_executor()` (syncs `ctx.set_state` to ADK `session.state`). |
| **CrewAI** | `MCPCodeCrewAI.from_config("mcp.json", sandbox=DockerSandbox())`. |
| **Long-lived API servers (FastAPI, Slack)** | Create once per tenant/session (no `with` block needed — lazy broker startup) and call `.close()` on shutdown. |
| **Scripts & tests** | Use `with MCPCodeLangGraph.from_config("mcp.json") as mcp_lg:` for deterministic teardown. |
