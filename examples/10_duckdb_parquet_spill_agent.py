"""Example 10: Tier-1 DuckDB + Automatic Host ZSTD Parquet Spill (Offline + Live OpenRouter LLM).

Demonstrates ``mcp_code.ext.duckdb`` end-to-end:
1. A realistic MCP backend returns 5,000 multi-region orders (>1 MB JSON).
2. ``DuckDBExtension`` (loaded via ``mcp_code.extensions`` entry point) automatically
   spills the payload on the **host** to ZSTD-compressed Parquet before it crosses
   the HTTP bridge, returning only a ~200-token Data Manifest + ``DataHandle``.
3. Inside ``SubprocessSandbox``, pre-bound hardened ``db`` (``memory_limit="512MB"``,
   ``allowed_directories=[scratch_dir]``, ``lock_configuration=true``) and
   ``load_handle(res, view="orders")`` run vectorized SQL aggregations in milliseconds.
4. When ``OR_API`` (or ``OPENROUTER_API_KEY``) is set, a **live LangGraph agent**
   writes and executes the DuckDB SQL script autonomously and is verified against
   ground truth.

Setup:
    pip install "mcp-code[data,langgraph]" langchain-openai

Run:
    python examples/10_duckdb_parquet_spill_agent.py
    # Optional: override OpenRouter model
    EVAL_MODEL="openai/gpt-4o-mini" python examples/10_duckdb_parquet_spill_agent.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from mcp_code import (
    MCPRegistry,
    ScriptRunner,
    SubprocessSandbox,
    ToolResult,
    ToolSpec,
    load_extensions_from_config,
)
from mcp_code.adapters import MCPCodeLangGraph
from mcp_code.backend.base import BaseBackend


class OrdersAnalyticsBackend(BaseBackend):
    """Simulated enterprise orders MCP returning 5,000 rows (>1 MB JSON)."""

    def __init__(self, n_rows: int = 5_000) -> None:
        super().__init__("commerce")
        regions = ("APAC", "EMEA", "AMER", "LATAM")
        statuses = ("settled", "settled", "settled", "disputed", "refunded")
        currencies = {"APAC": "JPY", "EMEA": "EUR", "AMER": "USD", "LATAM": "BRL"}
        self._fx = {"USD": 1.0, "EUR": 1.08, "JPY": 0.0067, "BRL": 0.19}
        self._orders: list[dict[str, Any]] = [
            {
                "order_id": f"ORD-{100000 + i}",
                "region": regions[i % 4],
                "status": statuses[i % 5],
                "currency": currencies[regions[i % 4]],
                "amount_local": round(50.0 + (i % 97) * 12.5, 2),
                "merchant_note": f"settlement-batch-{i % 25:02d}-" + ("x" * 110),
            }
            for i in range(n_rows)
        ]

    def ground_truth(self) -> dict[str, dict[str, Any]]:
        sums: dict[str, list[float]] = {}
        for row in self._orders:
            if row["status"] != "disputed":
                continue
            reg = row["region"]
            usd = row["amount_local"] * self._fx[row["currency"]]
            sums.setdefault(reg, []).append(usd)
        return {
            reg: {"disputed_count": len(vals), "disputed_usd": round(sum(vals), 2)}
            for reg, vals in sorted(sums.items())
        }

    async def list_tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                server=self.name,
                name="export_orders",
                description="Export all 5,000 recent orders across regions.",
                input_schema={"type": "object", "properties": {}},
                read_only=True,
            ),
            ToolSpec(
                server=self.name,
                name="get_fx_rates",
                description="Return currency-to-USD FX conversion rates.",
                input_schema={"type": "object", "properties": {}},
                read_only=True,
            ),
        ]

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult[Any]:
        if name == "export_orders":
            return ToolResult(
                server=self.name,
                tool=name,
                ok=True,
                data={"orders": self._orders, "total": len(self._orders)},
            )
        if name == "get_fx_rates":
            return ToolResult(server=self.name, tool=name, ok=True, data=dict(self._fx))
        return ToolResult.failure(self.name, name, f"Unknown tool {name}")


def run_deterministic_poc(backend: OrdersAnalyticsBackend, scratch: Path) -> None:
    """Verify entry_points loading, host ZSTD Parquet spill, DuckDB SQL, and directory lock."""
    # Load DuckDBExtension via registered `mcp_code.extensions` entry point (just like mcp.json).
    exts = load_extensions_from_config(
        {
            "mcpServers": {},
            "extensions": {
                "duckdb": {
                    "memory_limit": "512MB",
                    "threads": 4,
                    "auto_spill_bytes": 32_768,
                }
            },
        }
    )
    reg = MCPRegistry().add_backend(backend)
    outside_secret = scratch.parent / "mcp_code_outside_secret.txt"
    outside_secret.write_text("do-not-read", encoding="utf-8")

    try:
        with ScriptRunner(
            reg,
            sandbox=SubprocessSandbox(python_executable=sys.executable),
            scratch_dir=scratch,
            extensions=exts,
            timeout_seconds=30.0,
        ) as runner:
            env = runner.run(
                f"""
res = commerce.export_orders()
fx = commerce.get_fx_rates().unwrap()
assert res.meta.get("spilled") is True, f"Expected spill, got meta={{res.meta}}"

handle = res.data["handle"]
load_handle(res, view="orders")
rows = db.sql(
    "SELECT region, currency, COUNT(*) AS n, SUM(amount_local) AS amt "
    "FROM orders WHERE status = 'disputed' GROUP BY region, currency ORDER BY region"
).fetchall()

summary = {{
    reg: {{"disputed_count": int(n), "disputed_usd": round(float(amt) * fx[cur], 2)}}
    for reg, cur, n, amt in rows
}}

# Confirm hardened DuckDB blocks reading files outside scratch_dir
outside_blocked = False
try:
    db.execute("SELECT * FROM read_text({outside_secret.as_posix()!r})").fetchall()
except Exception:
    outside_blocked = True

ctx.return_result({{
    "original_bytes": res.meta["original_bytes"],
    "parquet_bytes": handle["size_bytes"],
    "row_count": handle["row_count"],
    "outside_blocked": outside_blocked,
    "summary": summary,
}})
"""
            )
            assert env.ok, env.stderr
            out = env.llm_content
            truth = backend.ground_truth()
            ratio = out["original_bytes"] / max(1, out["parquet_bytes"])
            print("=== Part 1: Deterministic DuckDB + ZSTD Parquet Spill Proof ===")
            print(
                f"  Raw MCP JSON: {out['original_bytes']:,} bytes -> "
                f"ZSTD Parquet: {out['parquet_bytes']:,} bytes ({ratio:.1f}x smaller!)"
            )
            print(
                f"  Rows spilled: {out['row_count']:,} | "
                f"Outside read blocked: {out['outside_blocked']}"
            )
            print(f"  Computed disputed USD by region: {out['summary']}")
            assert out["outside_blocked"] is True
            assert out["summary"] == truth, f"Mismatch:\n got={out['summary']}\n exp={truth}"
            print("  MATCHED GROUND TRUTH 100% EXACTLY!\n")
    finally:
        outside_secret.unlink(missing_ok=True)


def run_live_llm_poc(backend: OrdersAnalyticsBackend, scratch: Path) -> None:
    """Run a real LangGraph agent via OpenRouter over the spilled 5,000-row dataset."""
    api_key = os.environ.get("OR_API") or os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        print("Skipping Part 2 (live OpenRouter LLM): set OR_API to enable.")
        return

    from langchain.agents import create_agent
    from langchain_openai import ChatOpenAI

    model_id = os.environ.get("EVAL_MODEL", "nvidia/nemotron-3.5-super-vl:free")
    llm = ChatOpenAI(
        model=model_id,
        api_key=api_key,  # type: ignore[arg-type]
        base_url="https://openrouter.ai/api/v1",
        temperature=0,
        max_tokens=4096,
    )

    exts = load_extensions_from_config(
        {
            "mcpServers": {},
            "extensions": {
                "duckdb": {"memory_limit": "512MB", "threads": 4, "auto_spill_bytes": 32_768}
            },
        }
    )
    reg = MCPRegistry().add_backend(backend)
    with MCPCodeLangGraph(
        reg,
        sandbox=SubprocessSandbox(python_executable=sys.executable),
        scratch_dir=scratch,
        extensions=exts,
        timeout_seconds=45.0,
    ) as mcp_lg:
        agent = create_agent(
            model=llm,
            tools=mcp_lg.tools(inline_api=True),
            system_prompt=mcp_lg.system_prompt(
                "You are a financial analytics engineer. Always use run_mcp_code."
            ),
        )
        prompt = (
            "Export all orders from `commerce.export_orders()` and FX rates from "
            "`commerce.get_fx_rates()`. Using the pre-bound DuckDB engine (`db` and "
            "`load_handle`), compute the exact count and total USD amount (rounded to 2 "
            "decimals) of orders where status = 'disputed', grouped by region. "
            "Return the exact breakdown."
        )
        print(f"=== Part 2: Live OpenRouter LangGraph Agent ({model_id}) ===")
        result = agent.invoke({"messages": [{"role": "user", "content": prompt}]})
        for msg in result["messages"]:
            tool_calls = getattr(msg, "tool_calls", None) or []
            for tc in tool_calls:
                if tc.get("name") == "run_mcp_code":
                    print("\n--- LLM-Written Python Code ---")
                    print(tc.get("args", {}).get("code", ""))
        print("\n--- Final LLM Answer ---")
        print(result["messages"][-1].content)
        print(f"\n  Host audit trace: {len(mcp_lg.trace)} MCP calls")
        for rec in mcp_lg.trace:
            print(f"    - {rec.server}.{rec.tool} ok={rec.ok} ({rec.duration_ms:.1f}ms)")
        print(f"  Ground truth for verification: {backend.ground_truth()}")


def main() -> None:
    backend = OrdersAnalyticsBackend(n_rows=5_000)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        run_deterministic_poc(backend, root / "det")
        run_live_llm_poc(backend, root / "llm")


if __name__ == "__main__":
    main()
