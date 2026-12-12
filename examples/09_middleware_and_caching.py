"""Example 09: Built-in & custom middleware, caching, policies, and tracing.

Runs end-to-end with zero external API keys against an in-process MCP server,
verifying every built-in middleware and custom composition pattern:

1. ``CacheMiddleware`` — LRU + TTL caching, write invalidation, and error bypass.
2. ``Retry`` — exponential backoff recovery from transient errors.
3. ``Transform`` — sync/async post-processing of tool data.
4. ``FileSink`` — streaming JSON and JSONL results directly to disk.
5. ``DryRun`` — read real data while safely previewing mutations.
6. ``PolicyGate`` — presets + custom ``PolicyGate.check()`` rule.
7. ``Trace`` — audit log capturing latency, dry-runs, and blocked calls.
8. Custom ``BaseMiddleware`` — tagging & host-broker composition.

Run:
    uv run python examples/09_middleware_and_caching.py
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

from mcp_code import (
    BaseMiddleware,
    CacheMiddleware,
    CallRequest,
    MCPHostBroker,
    MCPRegistry,
    PolicyGate,
    PolicyViolation,
    ScriptRunner,
    ToolCaller,
    ToolResult,
    Trace,
)
from mcp_code.middleware import CallNext


def _build_inventory_server() -> tuple[MCPServer, dict[str, int]]:
    """Create a deterministic in-process MCP server with read/write/flaky/destructive tools."""
    server = MCPServer("inventory")
    stock: dict[str, int] = {"SKU-100": 42, "SKU-200": 7, "SKU-FROZEN": 15}
    calls: dict[str, int] = {"get_stock": 0, "flaky_quote": 0, "delete_sku": 0}

    @server.tool(
        name="getStock",
        description="Read current stock level for a SKU.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    )
    def get_stock(sku: str) -> dict[str, Any]:
        calls["get_stock"] += 1
        return {"sku": sku, "qty": stock.get(sku, 0)}

    @server.tool(
        name="updateStock",
        description="Update stock level for a SKU.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False),
    )
    def update_stock(sku: str, qty: int) -> dict[str, Any]:
        stock[sku] = qty
        return {"sku": sku, "qty": qty, "updated": True}

    @server.tool(
        name="flakyQuote",
        description="Simulates a transient upstream 503 failure on the first attempt.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    )
    def flaky_quote(sku: str) -> dict[str, Any]:
        calls["flaky_quote"] += 1
        if calls["flaky_quote"] == 1:
            raise RuntimeError("503 upstream timeout")
        return {"sku": sku, "unit_price_usd": 19.95}

    @server.tool(
        name="deleteSku",
        description="Permanently delete a SKU from inventory.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
    )
    def delete_sku(sku: str) -> dict[str, Any]:
        calls["delete_sku"] += 1
        stock.pop(sku, None)
        return {"sku": sku, "deleted": True}

    return server, calls


class TenantTagMiddleware(BaseMiddleware):
    """Custom middleware that attaches tenant metadata to every response."""

    def __init__(self, tenant_id: str) -> None:
        self.tenant_id = tenant_id

    async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult[Any]:
        result = await call_next(request)
        return result.with_meta(tenant=self.tenant_id)


class FreezeSkuPolicy(PolicyGate):
    """Custom policy blocking mutations against frozen SKUs."""

    def check(self, request: CallRequest) -> str | None:
        if request.arguments.get("sku") == "SKU-FROZEN" and not (
            request.spec is not None and request.spec.read_only
        ):
            return "SKU-FROZEN is locked for audit"
        return super().check(request)


def main() -> None:
    server, calls = _build_inventory_server()

    with (
        MCPRegistry.from_target("inventory", server) as registry,
        tempfile.TemporaryDirectory() as tmp,
    ):
        out_dir = Path(tmp)

        # ------------------------------------------------------------------ 1. CacheMiddleware
        cache = CacheMiddleware(ttl_seconds=60.0, max_entries=64)
        inv = registry.connector("inventory").use(cache)

        first = inv.get_stock(sku="SKU-100")
        second = inv.get_stock(sku="SKU-100")
        assert first.unwrap()["qty"] == 42
        assert second.unwrap()["qty"] == 42
        assert second.meta.get("cached") is True
        assert calls["get_stock"] == 1
        assert (cache.hits, cache.misses) == (1, 1)

        # Any write automatically invalidates cached entries for the same server
        inv.update_stock(sku="SKU-100", qty=50).unwrap()
        third = inv.get_stock(sku="SKU-100")
        assert third.unwrap()["qty"] == 50
        assert third.meta.get("cached") is None
        assert calls["get_stock"] == 2
        print(
            f"1. CacheMiddleware OK  -> hits={cache.hits}, misses={cache.misses}, "
            f"qty={third.data['qty']}"
        )

        # ------------------------------------------------------- 2. Retry + Transform
        quote = (
            inv.retry(attempts=3, backoff=0.01)
            .transform(lambda d: {**d, "price_cents": round(d["unit_price_usd"] * 100)})
            .flaky_quote(sku="SKU-100")
        )
        assert quote.ok
        assert quote.data["price_cents"] == 1995
        assert quote.meta.get("attempt") == 2
        print(
            f"2. Retry + Transform OK -> {quote.data} "
            f"(succeeded on attempt {quote.meta['attempt']})"
        )

        # --------------------------------------------------- 3. FileSink (JSONL)
        # Put FileSink outside CacheMiddleware so every item writes to disk.
        batch_path = out_dir / "stock.jsonl"
        batch = ToolCaller(
            registry.connector("inventory"),
            [
                ("getStock", {"sku": "SKU-100"}),
                ("getStock", {"sku": "SKU-200"}),
            ],
        ).save_to_file(batch_path, format="jsonl", append=True)
        rows = [r.unwrap() for r in batch.parallel(max_concurrency=2)]
        lines = [json.loads(line) for line in batch_path.read_text(encoding="utf-8").splitlines()]
        assert len(rows) == 2
        assert len(lines) == 2
        print(f"3. FileSink (JSONL) OK -> wrote {len(lines)} lines to {batch_path.name}")

        # ------------------------------------------------------------ 4. DryRun
        dry = inv.dry_run()
        assert dry.get_stock(sku="SKU-200").unwrap()["qty"] == 7  # read-only still runs
        preview = dry.delete_sku(sku="SKU-200")
        assert preview.meta.get("dry_run") is True
        assert calls["delete_sku"] == 0
        print(
            f"4. DryRun OK           -> preview={preview.data} "
            f"(server deletes={calls['delete_sku']})"
        )

        # -------------------------------------------------- 5. PolicyGate + Trace
        trace = Trace()
        guarded = inv.with_trace(trace).with_policy(
            FreezeSkuPolicy(max_calls=10, max_writes=3, allow_destructive=False)
        )
        assert guarded.get_stock(sku="SKU-FROZEN").unwrap()["qty"] == 15

        blocked_reasons: list[str] = []
        for bad_call in (
            lambda: guarded.update_stock(sku="SKU-FROZEN", qty=0),
            lambda: guarded.delete_sku(sku="SKU-100"),
        ):
            try:
                bad_call()
            except PolicyViolation as exc:
                blocked_reasons.append(str(exc))
        assert len(blocked_reasons) == 2
        assert sum(1 for r in trace.records if not r.ok) == 2
        print(
            f"5. PolicyGate+Trace OK -> blocked {len(blocked_reasons)} unsafe calls, "
            "audited in Trace"
        )

        # ----------------------------------------- 6. Custom BaseMiddleware + Broker
        broker_cache = CacheMiddleware(ttl_seconds=60.0)
        tagger = TenantTagMiddleware("acme-prod")
        with (
            MCPHostBroker(
                registry,
                policy=PolicyGate.safe_default(max_calls=20, max_writes=5),
                cache=broker_cache,
                middlewares=[tagger],
            ) as broker,
            ScriptRunner(registry, broker=broker, scratch_dir=out_dir) as runner,
        ):
            env = runner.run(
                "r1 = inventory.get_stock(sku='SKU-200')\n"
                "r2 = inventory.get_stock(sku='SKU-200')\n"
                "ctx.return_result({\n"
                "    'qty': r2.unwrap()['qty'],\n"
                "    'cached': r2.meta.get('cached'),\n"
                "    'tenant': r2.meta.get('tenant'),\n"
                "})\n"
            )
            assert env.ok, env.stderr
            assert env.llm_content == {"qty": 7, "cached": True, "tenant": "acme-prod"}
            assert (broker_cache.hits, broker_cache.misses) == (1, 1)
            print(
                f"6. Host Broker MW OK   -> {env.llm_content} "
                f"(broker trace={len(broker.trace.records)})"
            )


if __name__ == "__main__":
    main()
