# Middleware & Caching

Middleware wraps every MCP tool call in an async pipeline: `(request, call_next) -> ToolResult`. You can attach middleware to a single `Connector` or `ToolCaller` call, to an entire `MCPRegistry`, or to an `MCPHostBroker` / agent SDK adapter so every sandboxed agent call inherits the same caching, retries, policies, and audit logging.

Every example on this page is verified end-to-end in [`examples/09_middleware_and_caching.py`](https://github.com/byvasu/mcp-code/blob/main/examples/09_middleware_and_caching.py).

---

## How Middleware Composes (Onion Order)

Middlewares wrap the underlying MCP call like an onion: the **first** middleware in the chain is the **outermost** layer.

```mermaid
flowchart LR
    Call["Tool Call"] --> Trace["1. Trace<br/>Audit log &amp; latency"]
    Trace --> Policy["2. PolicyGate<br/>Call/write caps &amp; safety"]
    Policy --> Sink["3. FileSink / Transform<br/>Disk output &amp; shaping"]
    Sink --> Retry["4. Retry<br/>Exponential backoff"]
    Retry --> Cache["5. CacheMiddleware<br/>Read-only LRU + TTL"]
    Cache --> Backend["MCP Server<br/>Official mcp.Client"]
```

!!! tip "Ordering rule for `CacheMiddleware` and `FileSink`"
    Place `FileSink` or `Transform` **outside** `CacheMiddleware` (or attach `CacheMiddleware` on `MCPHostBroker`) when you want cached responses to still write to disk or run transformations. If `CacheMiddleware` is outermost, a cache hit returns immediately before inner middlewares run.

---

## Built-In Middleware Reference

| Class | Fluent Helper | Default on SDK Adapters | Purpose |
| :--- | :--- | :---: | :--- |
| `CacheMiddleware` | `.use(CacheMiddleware(...))` | **Enabled** (`cache=True`) | Session-scoped LRU + TTL cache for read-only calls; invalidates on writes |
| `PolicyGate` | `.with_policy(gate)` | **Enabled** (`safe_default()`) | Enforces call/write caps, allow/deny lists, and blocks destructive tools |
| `Trace` | `.with_trace(trace)` | **Enabled** (`adapter.trace`) | Records every call's arguments, duration, outcome, and blocked policy attempts |
| `Retry` | `.retry(attempts=3, backoff=0.5)` | Opt-in | Retries failed tool calls with exponential backoff |
| `FileSink` | `.save_to_file(path, format=..., append=...)` | Opt-in | Streams successful results to disk as JSON, JSONL, text, or custom formats (`"parquet"` via `DuckDBExtension` or `register_file_writer`) |
| `SpillMiddleware` | `extra_middlewares=[SpillMiddleware(...)]` | Enabled with `DuckDBExtension` | Spills oversized MCP responses on the host to `LocalJsonlSpillStore`, `ParquetSpillStore`, or `RemoteStageSpillStore` before crossing the bridge |
| `Transform` | `.transform(fn)` | Opt-in | Post-processes `result.data` with a sync or async function |
| `DryRun` | `.dry_run(mutating_only=True)` | Opt-in | Executes read-only tools normally while returning a preview for mutations |

---

## Cache Read-Only Calls (`CacheMiddleware`)

`CacheMiddleware` caches successful responses from tools annotated with `readOnlyHint=True` in an async-safe LRU + TTL store.

- **Never caches failures:** If a tool returns `ok=False`, the next call always hits the server.
- **Invalidates automatically on writes:** Calling any non-read-only tool on a server clears cached entries for that server.
- **Signals cache hits:** Cached responses include `result.meta["cached"] == True`, and the middleware tracks `cache.hits` and `cache.misses`.

### Use on a `Connector` or `MCPRegistry`

```python
from mcp_code import CacheMiddleware, MCPRegistry

cache = CacheMiddleware(
    ttl_seconds=60.0,  # Expire entries after 60s (None = no TTL)
    max_entries=128,  # LRU capacity
    read_only_only=True,  # Only cache readOnlyHint=True tools
    invalidate_on_write=True,  # Clear server cache when any write runs
)

with MCPRegistry.from_config("mcp.json", middlewares=[cache]) as registry:
    inv = registry.connector("inventory")

    first = inv.get_stock(sku="SKU-100")  # Cache miss -> calls MCP server
    second = inv.get_stock(sku="SKU-100")  # Cache hit  -> returns immediately
    assert second.meta.get("cached") is True
    assert (cache.hits, cache.misses) == (1, 1)

    # A write automatically invalidates cached reads for "inventory"
    inv.update_stock(sku="SKU-100", qty=50).unwrap()
    fresh = inv.get_stock(sku="SKU-100")  # Fetches updated qty=50
    assert fresh.meta.get("cached") is None
```

### Configure or Disable on Agent SDK Adapters

All agent framework adapters (`MCPCodeLangGraph`, `MCPCodeDeepAgent`, `MCPCodeADK`, `MCPCodeCrewAI`) enable `CacheMiddleware` on the host broker by default (`cache=True`) so multi-turn agent scripts do not repeatedly re-fetch large schemas or datasets across sandbox invocations:

```python
from mcp_code import CacheMiddleware
from mcp_code.adapters import MCPCodeLangGraph

# Custom TTL and capacity
mcp_lg = MCPCodeLangGraph.from_config(
    "mcp.json",
    cache=CacheMiddleware(ttl_seconds=120.0, max_entries=256),
)

# Disable caching for strictly real-time feeds
mcp_realtime = MCPCodeLangGraph.from_config("mcp.json", cache=False)
```

---

## Retry Transient Errors (`Retry`) & Transform Data (`Transform`)

Chain `.retry()` and `.transform()` directly on any `Connector` or `ToolCaller`. `Retry` retries failed calls (`result.ok is False`) with exponential backoff and records `result.meta["attempt"]`. `Transform` accepts either a sync or async callable.

```python
quote = (
    inv.retry(attempts=3, backoff=0.5, max_backoff=10.0)
    .transform(lambda d: {**d, "price_cents": round(d["unit_price_usd"] * 100)})
    .flaky_quote(sku="SKU-100")
)

if quote.ok:
    print(quote.data)  # {'sku': 'SKU-100', 'unit_price_usd': 19.95, 'price_cents': 1995}
    print(quote.meta.get("attempt"))  # 2 if the first attempt failed
```

---

## Stream Tool Output to Disk (`FileSink`)

Use `.save_to_file()` to write large payloads directly to disk and record the written path in `result.meta["path"]`. Built-in formats: `"json"`, `"jsonl"` (great for batch loops with `append=True`), and `"text"`. Extensions and users can add custom formats (such as `"parquet"` via `DuckDBExtension`) with `register_file_writer(fmt, fn)`.

```python
from mcp_code import ToolCaller

batch = ToolCaller(
    registry.connector("inventory"),
    [
        ("getStock", {"sku": "SKU-100"}),
        ("getStock", {"sku": "SKU-200"}),
    ],
).save_to_file("scratch/stock.jsonl", format="jsonl", append=True)

for result in batch.parallel(max_concurrency=4):
    if result.ok:
        print(result.data, "saved to", result.meta["path"])
```

---

## Preview Mutations Safely (`DryRun`)

With `mutating_only=True` (the default), `DryRun` lets `readOnlyHint=True` calls run normally so scripts can fetch live data, while intercepting every mutating tool call and returning a structured preview without touching the server.

```python
dry = inv.dry_run()

# Read-only call runs normally
current = dry.get_stock(sku="SKU-200").unwrap()

# Destructive call is NOT executed; returns a preview instead
preview = dry.delete_sku(sku="SKU-200")
assert preview.meta.get("dry_run") is True
print(preview.data)  # {'dry_run': True, 'tool': 'deleteSku', 'arguments': {'sku': 'SKU-200'}}
```

---

## Enforce Safety Policies (`PolicyGate`) & Audit Logs (`Trace`)

`PolicyGate` enforces call budgets, write caps, allow/deny lists, and blocks tools annotated with `destructiveHint=True`. `Trace` records every call — including blocked `PolicyViolation` attempts (`ok=False`) — so you maintain a complete audit trail.

### Built-In Presets

```python
from mcp_code import PolicyGate

PolicyGate.safe_default(max_calls=50, max_writes=5)  # Default on SDK adapters
PolicyGate.read_only(max_calls=50)  # Only readOnlyHint=True tools allowed
PolicyGate.unrestricted()  # No caps

# Allow/deny lists match raw names, snake_case names, server.tool, and globs:
PolicyGate(
    allow={"sqlite.*", "payments.list_*"},
    deny={"sqlite.dropTable", "payments.purge_disputes", "*.delete_*"},
)
```

### Custom Policy Rules (`PolicyGate.check`)

Subclass `PolicyGate` and override `check(request)` to add domain-specific rules without rewriting counters or locking:

```python
from mcp_code import CallRequest, PolicyGate, PolicyViolation, Trace


class FreezeSkuPolicy(PolicyGate):
    def check(self, request: CallRequest) -> str | None:
        if request.arguments.get("sku") == "SKU-FROZEN" and not (
            request.spec is not None and request.spec.read_only
        ):
            return "SKU-FROZEN is locked for audit"
        return super().check(request)


trace = Trace()
guarded = inv.with_trace(trace).with_policy(
    FreezeSkuPolicy(max_calls=20, max_writes=3, allow_destructive=False)
)

try:
    guarded.update_stock(sku="SKU-FROZEN", qty=0)
except PolicyViolation as exc:
    print("Blocked:", exc)

# Blocked calls are recorded in Trace with ok=False
failed_records = [r for r in trace.records if not r.ok]
print(f"Audited {len(failed_records)} blocked call(s)")
```

---

## Write Custom Middleware (`BaseMiddleware`)

Subclass `BaseMiddleware` (or implement any async callable matching `(request, call_next) -> ToolResult`) to add custom telemetry, tenant tagging, argument redaction, or rate limiting. Attach it to a `Connector`, an `MCPRegistry`, or directly to `MCPHostBroker`:

```python
from typing import Any
from mcp_code import (
    BaseMiddleware,
    CacheMiddleware,
    CallRequest,
    MCPHostBroker,
    PolicyGate,
    ScriptRunner,
    ToolResult,
)
from mcp_code.middleware import CallNext


class TenantTagMiddleware(BaseMiddleware):
    def __init__(self, tenant_id: str) -> None:
        self.tenant_id = tenant_id

    async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult[Any]:
        result = await call_next(request)
        return result.with_meta(tenant=self.tenant_id)


with (
    MCPHostBroker(
        registry,
        policy=PolicyGate.safe_default(max_calls=20, max_writes=5),
        cache=CacheMiddleware(ttl_seconds=60.0),
        middlewares=[TenantTagMiddleware("acme-prod")],
    ) as broker,
    ScriptRunner(registry, broker=broker) as runner,
):
    env = runner.run(
        "res = inventory.get_stock(sku='SKU-200')\n"
        "ctx.return_result({'qty': res.unwrap()['qty'], 'tenant': res.meta.get('tenant')})\n"
    )
    print(env.llm_content)  # {'qty': 7, 'tenant': 'acme-prod'}
```
