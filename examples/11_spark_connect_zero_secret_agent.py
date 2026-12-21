"""Example 11: Tier-2 Zero-JVM Spark Connect + Host SparkPolicyGate (Live Spark 4.0 + OpenRouter).

Demonstrates ``mcp_code.ext.spark`` end-to-end against a **real Apache Spark 4.x
Connect server** (local Docker, Databricks Serverless, EMR, or K8s):

1. A Lakehouse Metadata MCP server (``lakehouse``) acts as the **control plane**,
   returning pass-by-reference Parquet dataset paths and business targets (never
   pushing 50,000 raw rows through MCP JSON-RPC).
2. ``SparkExtension`` launches a host-side ``SparkConnectProxy`` + ``SparkPolicyGate``
   (``read_only=True``, ``allow_udfs=False``, ``allow_cross_joins=False``,
   ``max_collect_rows=100``). Real cluster credentials stay strictly on the host.
3. Inside ``SubprocessSandbox``, thin zero-JVM ``pyspark-client`` (~1.5 MB) pushes
   aggregations down to the real Spark 4.x server and returns only compact totals.
4. Verifies live policy blocks (DROP TABLE, DataFrame write, CROSS JOIN, oversized
   ``.collect()``) AND runs a **live OpenRouter LangGraph agent** writing real
   PySpark code against Spark 4.x.

Start local Spark 4.0 Connect in Docker:
    docker run -d --name mcp-code-spark-test -e SPARK_NO_DAEMONIZE=1 \\
      -p 15002:15002 -v /path/to/lake:/lakehouse apache/spark:4.0.0 \\
      /opt/spark/sbin/start-connect-server.sh --master "local[2]" \\
      --conf spark.connect.grpc.binding.port=15002

Setup:
    pip install "mcp-code[spark,langgraph]" langchain-openai

Run:
    SPARK_CONNECT_ENDPOINT=127.0.0.1:15002 python examples/11_spark_connect_zero_secret_agent.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from mcp_code import (
    MCPRegistry,
    ScriptRunner,
    SubprocessSandbox,
    ToolResult,
    ToolSpec,
)
from mcp_code.adapters import MCPCodeLangGraph
from mcp_code.backend.base import BaseBackend
from mcp_code.ext.spark import SparkExtension, SparkPolicyGate


def seed_lakehouse_parquet(host_path: Path, n_rows: int = 50_000) -> dict[str, dict[str, Any]]:
    """Generate a realistic 50,000-row ZSTD Parquet lakehouse table and return ground truth."""
    regions = ("APAC", "EMEA", "AMER", "LATAM")
    statuses = ("completed", "completed", "completed", "completed", "chargeback")
    reg_col: list[str] = []
    status_col: list[str] = []
    amount_col: list[float] = []
    tx_id_col: list[int] = []

    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for i in range(n_rows):
        reg = regions[i % 4]
        st = statuses[i % 5]
        amt = round(25.0 + (i % 113) * 3.5, 2)
        tx_id_col.append(1_000_000 + i)
        reg_col.append(reg)
        status_col.append(st)
        amount_col.append(amt)
        if st == "completed":
            sums[reg] = sums.get(reg, 0.0) + amt
            counts[reg] = counts.get(reg, 0) + 1

    host_path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.table(
        {
            "tx_id": tx_id_col,
            "region": reg_col,
            "status": status_col,
            "amount_usd": amount_col,
        }
    )
    pq.write_table(table, host_path, compression="zstd")
    return {
        reg: {"completed_tx": counts[reg], "revenue_usd": round(sums[reg], 2)}
        for reg in sorted(counts)
    }


class LakehouseCatalogBackend(BaseBackend):
    """Control-plane MCP exposing dataset URIs and business targets (pass-by-reference)."""

    def __init__(self, spark_dataset_path: str, row_count: int) -> None:
        super().__init__("lakehouse")
        self._dataset_path = spark_dataset_path
        self._row_count = row_count
        self._targets = {
            "AMER": 2_000_000.0,
            "APAC": 2_000_000.0,
            "EMEA": 2_000_000.0,
            "LATAM": 2_000_000.0,
        }

    async def list_datasets(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "transactions",
                "path": self._dataset_path,
                "format": "parquet",
                "row_count": self._row_count,
                "columns": ["tx_id", "region", "status", "amount_usd"],
            }
        ]

    async def list_tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                server=self.name,
                name="list_datasets",
                description="List available Parquet lakehouse datasets and their Spark paths.",
                input_schema={"type": "object", "properties": {}},
                read_only=True,
            ),
            ToolSpec(
                server=self.name,
                name="get_region_targets",
                description="Return quarterly revenue target (USD) per region.",
                input_schema={"type": "object", "properties": {}},
                read_only=True,
            ),
        ]

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult[Any]:
        if name == "list_datasets":
            return ToolResult(server=self.name, tool=name, ok=True, data=await self.list_datasets())
        if name == "get_region_targets":
            return ToolResult(server=self.name, tool=name, ok=True, data=dict(self._targets))
        return ToolResult.failure(self.name, name, f"Unknown tool {name}")


def run_deterministic_spark_poc(
    endpoint: str,
    backend: LakehouseCatalogBackend,
    truth: dict[str, dict[str, Any]],
    scratch: Path,
) -> None:
    """Verify real Spark 4.x aggregation, zero secret leakage, and live SparkPolicyGate blocks."""
    demo_upstream_token = "demo-upstream-bearer-token-98765"
    reg = MCPRegistry().add_backend(backend)
    ext = SparkExtension.from_remote(
        endpoint,
        token=demo_upstream_token,
        use_ssl=False,
        policy=SparkPolicyGate(
            read_only=True,
            allow_udfs=False,
            allow_cross_joins=False,
            max_collect_rows=100,
            cancel_on_timeout=True,
        ),
    )

    with ScriptRunner(
        reg,
        sandbox=SubprocessSandbox(python_executable=sys.executable),
        scratch_dir=scratch,
        extensions=[ext],
        timeout_seconds=45.0,
    ) as runner:
        env = runner.run(
            """
import os
from pyspark.sql import functions as F

token_present = any("demo-upstream-bearer-token" in v for v in os.environ.values())
ds = lakehouse.list_datasets().unwrap()[0]
targets = lakehouse.get_region_targets().unwrap()

df = spark.read.parquet(ds["path"])
agg_rows = (
    df.filter(F.col("status") == "completed")
    .groupBy("region")
    .agg(
        F.count("*").alias("completed_tx"),
        F.round(F.sum("amount_usd"), 2).alias("revenue_usd"),
    )
    .orderBy("region")
    .collect()
)
summary = {
    r["region"]: {
        "completed_tx": int(r["completed_tx"]),
        "revenue_usd": round(float(r["revenue_usd"]), 2),
    }
    for r in agg_rows
}

# Verify host-side SparkPolicyGate blocks dangerous operations on REAL Spark Connect:
blocked = {}
for label, fn in [
    ("drop_sql", lambda: spark.sql("DROP TABLE IF EXISTS prod_sales").collect()),
    ("df_write", lambda: df.limit(5).write.mode("overwrite").parquet("/tmp/mcp_blocked_out")),
    ("cross_join", lambda: df.limit(3).crossJoin(df.limit(3)).collect()),
    ("collect_overflow", lambda: df.limit(250).collect()),
]:
    try:
        fn()
        blocked[label] = "NOT_BLOCKED"
    except Exception as exc:
        blocked[label] = str(exc)[:140]

ctx.register_handle(
    "lakehouse_transactions",
    "s3://demo-lake/transactions.parquet",
    kind="dataset",
    row_count=ds["row_count"],
    schema=ds["columns"],
)
ctx.return_result({
    "sandbox_env_isolated": not token_present,
    "summary": summary,
    "targets_loaded": len(targets),
    "blocked": blocked,
})
"""
        )
        assert env.ok, env.stderr
        out = env.llm_content
        print("=== Part 1: Live Apache Spark 4.0 Connect + Host SparkPolicyGate Proof ===")
        print(f"  Sandbox env isolated from upstream credentials: {out['sandbox_env_isolated']}")
        print(f"  50,000-row Spark aggregation: {out['summary']}")
        for k, v in out["blocked"].items():
            print(f"  Policy block [{k}]: {v}")
        assert out["sandbox_env_isolated"] is True
        assert out["summary"] == truth, f"Mismatch:\n got={out['summary']}\n exp={truth}"
        for k, v in out["blocked"].items():
            assert v != "NOT_BLOCKED", f"Expected SparkPolicyGate to block {k}!"
        assert any(a.name == "lakehouse_transactions" for a in env.artifacts)
        print("  ALL LIVE SPARK 4.0 CHECKS & POLICY BLOCKS PASSED!\n")


def run_live_llm_spark_poc(
    endpoint: str,
    backend: LakehouseCatalogBackend,
    truth: dict[str, dict[str, Any]],
    scratch: Path,
) -> None:
    """Run a live OpenRouter LangGraph agent writing real PySpark against Spark 4.0 Connect."""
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

    reg = MCPRegistry().add_backend(backend)
    ext = SparkExtension.from_remote(
        endpoint,
        token="demo-upstream-bearer-token-98765",
        use_ssl=False,
        policy=SparkPolicyGate(
            read_only=True,
            allow_udfs=False,
            allow_cross_joins=False,
            max_collect_rows=100,
        ),
    )

    with MCPCodeLangGraph(
        reg,
        sandbox=SubprocessSandbox(python_executable=sys.executable),
        scratch_dir=scratch,
        extensions=[ext],
        timeout_seconds=60.0,
    ) as mcp_lg:
        agent = create_agent(
            model=llm,
            tools=mcp_lg.tools(inline_api=True),
            system_prompt=mcp_lg.system_prompt(
                "You are a principal data engineer. Always execute code via run_mcp_code."
            ),
        )
        prompt = (
            "1) Call `lakehouse.list_datasets()` to find the Parquet dataset path and "
            "`lakehouse.get_region_targets()` to get each region's quarterly target. "
            "2) Using the pre-bound `spark` session (`spark.read.parquet(path)`), compute "
            "the exact completed transaction count and total completed revenue_usd (rounded "
            "to 2 decimals) per region where status == 'completed', plus whether each region "
            "beat its target. Return the exact per-region summary."
        )
        print(f"=== Part 2: Live OpenRouter LangGraph Agent on REAL Spark 4.0 ({model_id}) ===")
        result = agent.invoke({"messages": [{"role": "user", "content": prompt}]})
        for msg in result["messages"]:
            tool_calls = getattr(msg, "tool_calls", None) or []
            for tc in tool_calls:
                if tc.get("name") == "run_mcp_code":
                    print("\n--- LLM-Written PySpark Code ---")
                    print(tc.get("args", {}).get("code", ""))
        print("\n--- Final LLM Answer ---")
        print(result["messages"][-1].content)
        print(f"\n  Ground truth for verification: {truth}")


def main() -> None:
    endpoint = os.environ.get("SPARK_CONNECT_ENDPOINT", "127.0.0.1:15002")
    host_lake_dir = Path(
        os.environ.get(
            "SPARK_LAKE_HOST_DIR",
            str(Path(tempfile.gettempdir()) / "mcp_code_spark_lake"),
        )
    )
    spark_dataset_path = os.environ.get("SPARK_DATASET_PATH", "/lakehouse/transactions.parquet")
    truth = seed_lakehouse_parquet(host_lake_dir / "transactions.parquet", n_rows=50_000)
    backend = LakehouseCatalogBackend(spark_dataset_path, row_count=50_000)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        run_deterministic_spark_poc(endpoint, backend, truth, root / "det")
        run_live_llm_spark_poc(endpoint, backend, truth, root / "llm")


if __name__ == "__main__":
    main()
