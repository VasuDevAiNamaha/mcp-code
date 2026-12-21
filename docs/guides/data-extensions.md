# Data & Compute Extensions (DuckDB & Spark Connect)

`mcp-code` keeps its core ultra-lean (2 runtime dependencies) while providing a full-lifecycle **`RuntimeExtension`** protocol, **`DataHandle`** (`ArtifactRef`) pass-by-reference contracts, and host-side **`SpillMiddleware`** for analytical and petabyte-scale workloads.

---

## Tiered Architecture

| Scale | Engine | Extra | How It Works |
| :--- | :--- | :--- | :--- |
| **1 MB – 50 GB** (MCP payloads, local Parquet/CSV) | **DuckDB** (`DuckDBExtension`) | `pip install "mcp-code[data]"` *(or `[duckdb]`)* | Host `ParquetSpillStore` spills large MCP results directly to ZSTD Parquet before crossing the HTTP bridge; sandbox gets hardened, memory-capped `db` + `load_handle()`. |
| **100 GB – PB** (Enterprise Lakehouses) | **Spark Connect** (`SparkExtension`) | `pip install "mcp-code[spark]"` | Sandbox runs Spark 4.x's thin zero-JVM `pyspark-client` (~1.5 MB) talking over `AF_UNIX`/TCP to host-side `SparkConnectProxy` + `SparkPolicyGate` — zero Databricks/EMR secrets inside the sandbox. |
| **Custom Enterprise Engine** | Your own `BaseRuntimeExtension` | Entry point `mcp_code.extensions` | Register a custom extension wheel (Snowpark, Trino, BigQuery, internal gateway) and enable it via Python or `mcp.json`. |

---

## 1. Local Columnar Analytics (`DuckDBExtension`)

```python
from mcp_code import SubprocessSandbox
from mcp_code.adapters.langgraph import MCPCodeLangGraph
from mcp_code.ext.duckdb import DuckDBExtension

with MCPCodeLangGraph.from_config(
    "mcp.json",
    sandbox=SubprocessSandbox(),
    extensions=[
        DuckDBExtension(
            memory_limit="1GB",
            threads=4,
            auto_spill_bytes=65_536,  # spill >64 KiB MCP responses to ZSTD Parquet on host
        ),
    ],
) as mcp_lg:
    tools = mcp_lg.tools()
    prompt = mcp_lg.system_prompt()
```

### What Agent Scripts Run Inside the Sandbox

```python
# Large MCP responses automatically arrive as compact Parquet DataHandles:
res = billing.export_transactions(month="2026-12")
load_handle(res, view="tx")

rows = db.sql(
    """
    SELECT region, COUNT(*) AS orders, ROUND(SUM(amount_usd), 2) AS revenue
    FROM tx
    WHERE status = 'completed'
    GROUP BY region
    ORDER BY revenue DESC
    """
).fetchall()

# Save a Parquet artifact (inspected via footer-only inspect_parquet in child sandboxes too)
pq_out = scratch_dir / "regional_revenue.parquet"
db.execute(f"COPY (SELECT * FROM tx LIMIT 100) TO '{pq_out.as_posix()}' (FORMAT PARQUET)")
ctx.register_artifact("sample_parquet", pq_out, summary="Top 100 sample rows")

ctx.return_result(
    {"regions": [{"region": r[0], "orders": r[1], "revenue": float(r[2])} for r in rows]}
)
```

### Security, Performance & Sandbox Compatibility

- **Hardened DuckDB connections:** `create_duckdb_connection()` enforces `memory_limit`, out-of-core `temp_directory`, `allowed_directories=[scratch_dir]`, `enable_external_access=false`, disabled auto-load/community extensions, and `lock_configuration=true`.
- **Host-side ZSTD Parquet spilling:** `ParquetSpillStore` writes ZSTD-compressed Parquet using zero-copy `pyarrow` when installed (with a pure DuckDB relational fallback otherwise) and includes `metadata["relative_path"]` so `load_handle()` resolves host spills seamlessly inside Linux `DockerSandbox` containers (`/scratch`).
- **Footer-only inspection & `FileSink`:** Registers `inspect_parquet()` (schema, dtypes, and exact row count without scanning data pages) and `format="parquet"` on `FileSink` on both host and child sandboxes (`SubprocessSandbox` / `DockerSandbox`).
- **`MontySandbox` support:** Exposes row-capped host callbacks `load_view(handle, view)` and `sql(query, params=None, max_rows=500)` directly to zero-FS pure-Python isolates.

See [`examples/10_duckdb_parquet_spill_agent.py`](https://github.com/byvasu/mcp-code/blob/main/examples/10_duckdb_parquet_spill_agent.py) for a full runnable PoC with a live LLM agent.

---

## 2. Zero-Secret Enterprise Spark Connect (`SparkExtension`)

`SparkExtension` extends `mcp-code`'s zero-secret host-broker boundary to **Spark Connect gRPC** with zero local JVM inside the sandbox:

```python
import os
from mcp_code import DockerSandbox
from mcp_code.adapters.langgraph import MCPCodeLangGraph
from mcp_code.ext.spark import RemoteStageSpillStore, SparkExtension, SparkPolicyGate

with MCPCodeLangGraph.from_config(
    "mcp.json",
    sandbox=DockerSandbox(image="my-org/mcp-code-spark:latest", pids_limit=128),
    extensions=[
        SparkExtension.from_databricks(
            host=os.environ["DATABRICKS_HOST"],
            token=os.environ["DATABRICKS_TOKEN"],  # stays strictly on the host!
            cluster_id="serverless",
            policy=SparkPolicyGate(
                read_only=True,
                allow_udfs=False,
                allow_cross_joins=False,
                allow_tables=["prod.finance.*"],
                deny_tables=["prod.finance.pii_*"],
                max_collect_rows=10_000,
                max_collect_bytes=10 * 1024 * 1024,
                cancel_on_timeout=True,
            ),
            spill_store=RemoteStageSpillStore(
                uri_prefix="/Volumes/prod/agent_stage",
                uploader=my_host_uc_volume_uploader,
            ),
        ),
    ],
) as mcp_lg:
    tools = mcp_lg.tools()
    prompt = mcp_lg.system_prompt()
```

### Presets & Connection Modes

- **Databricks:** `SparkExtension.from_databricks(host=..., token=..., cluster_id="serverless")`
- **Amazon EMR / EMR Serverless:** `SparkExtension.from_emr(endpoint=..., token=..., use_ssl=True)`
- **Local / Dataproc / K8s Spark Connect:** `SparkExtension.from_remote(endpoint="127.0.0.1:15002", is_remote_cluster=False)`
- **`MontySandbox` SQL bridge:** Pass `enable_monty_sql=True, monty_max_rows=500` on any preset to expose a bounded `spark_sql(query, max_rows=...)` host callback inside `MontySandbox`.
- **External Gateway / Sidecar:** `SparkExtension(external_proxy_url="unix:///run/mcp-code/spark.sock", external_proxy_token=...)`
- **Opt-in Direct Gateway:** `SparkExtension(direct_mode=True, direct_url="sc://...")` for orgs enforcing guardrails at Databricks Unity Gateway or AWS AgentCore Gateway.

### Unbypassable Host-Side `SparkPolicyGate`

Every `ExecutePlan` and `AnalyzePlan` RPC is inspected on the host inside `SparkConnectProxy`:

| Guardrail | Default | Protection |
| :--- | :--- | :--- |
| `read_only` | `True` | Blocks write commands (`WriteOperation`, `WriteOperationV2`, `MergeIntoTable`, `WriteStream`) and mutating SQL verbs (`INSERT`, `UPDATE`, `DELETE`, `DROP`, `CREATE`, `ALTER`, `TRUNCATE`, `MERGE`). |
| `allow_udfs` | `False` | Blocks `RegisterFunction`, `AddArtifacts`, and inline Python UDFs to prevent serialization slowdowns and executor escape. |
| `allow_cross_joins` | `False` | Blocks explicit `CROSS JOIN` and joins without `ON` / `USING` predicates. |
| `allow_compressed_plans` | `False` | Blocks compressed plans that could obscure Protobuf inspection. |
| `allow_tables` / `deny_tables` | `None` / `()` | Glob patterns restricting catalog table reads (e.g. `prod.finance.*`, deny `*.pii_*`). |
| `allow_paths` / `deny_paths` | `None` / `()` | Glob patterns restricting DataSource file/object-store path reads. |
| `max_collect_rows` / `max_collect_bytes` | `10_000` / `10 MiB` | Monitors streaming `ArrowBatch` headers on the host; set `on_collect_overflow="spill"` to spill overflowing streams directly into `SpillStore`. |
| `cancel_on_timeout` | `True` | Tags every plan with `mcp_code_run:<run_id>` and fires `InterruptRequest(INTERRUPT_TYPE_TAG)` when a sandbox times out. |

See [`examples/11_spark_connect_zero_secret_agent.py`](https://github.com/byvasu/mcp-code/blob/main/examples/11_spark_connect_zero_secret_agent.py) for a full runnable PoC against Apache Spark 4.0 Connect in Docker.

---

## 3. Custom Enterprise Extensions (`BaseRuntimeExtension` & `mcp.json`)

Subclass `BaseRuntimeExtension` to integrate Snowpark, Trino, BigQuery, or any internal runtime:

```python
from collections.abc import Sequence
from mcp_code import BaseRuntimeExtension


class WarehouseExtension(BaseRuntimeExtension):
    name = "warehouse"

    def allowed_handle_schemes(self) -> Sequence[str]:
        return ("snowflake", "s3")

    def prompt_docs(self) -> str:
        return "Warehouse handles (`snowflake://...`) can be registered via ctx.register_handle()."
```

> **Tip:** Host-side `file_writers()` and `artifact_inspectors()` are registered automatically for host and `InProcessSandbox` execution. When your extension is used inside isolated child processes (`SubprocessSandbox` or `DockerSandbox`), also register any script-side writers/inspectors in `prelude_lines()`. See [`examples/12_custom_extension_and_contracts.py`](https://github.com/byvasu/mcp-code/blob/main/examples/12_custom_extension_and_contracts.py) for a complete runnable reference.

Register your wheel under `[project.entry-points."mcp_code.extensions"]` to enable config-driven loading in `mcp.json` (only installed entry points are resolved — arbitrary import strings from JSON are never evaluated, and `${ENV_VAR}` placeholders are expanded strictly on the host):

```json
{
  "mcpServers": { "...": {} },
  "extensions": {
    "duckdb": { "memory_limit": "1GB", "auto_spill_bytes": 65536 },
    "spark": {
      "upstream_target": "${SPARK_CONNECT_HOST}:443",
      "upstream_token": "${SPARK_CONNECT_TOKEN}",
      "upstream_use_ssl": true
    }
  }
}
```
