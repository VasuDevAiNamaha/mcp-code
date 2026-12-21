# Data & Compute Extensions (DuckDB & Spark Connect)

`mcp-code` keeps its core ultra-lean (2 runtime dependencies) while providing a full-lifecycle **`RuntimeExtension`** protocol, **`DataHandle`** (`ArtifactRef`) pass-by-reference contracts, and host-side **`SpillMiddleware`** for large-data workloads.

---

## Tiered Architecture

| Scale | Engine | Extra | How It Works |
| :--- | :--- | :--- | :--- |
| **1 MB – 50 GB** (MCP payloads, local Parquet/CSV) | **DuckDB** (`DuckDBExtension`) | `pip install "mcp-code[duckdb]"` or `"mcp-code[data]"` | Host `ParquetSpillStore` spills large MCP results directly to ZSTD Parquet before crossing the HTTP bridge; sandbox gets hardened, memory-capped `db` + `load_handle()`. |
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

**Security & performance built in:**
- `create_duckdb_connection()` enforces `memory_limit`, out-of-core `temp_directory`, `allowed_directories=[scratch_dir]`, `enable_external_access=false`, disabled community/auto-loaded extensions, and `lock_configuration=true`.
- `ParquetSpillStore` writes ZSTD-compressed Parquet using zero-copy `pyarrow` when installed (with a pure DuckDB relational fallback otherwise).
- `inspect_parquet()` reads only Parquet footers for schema, dtypes, and exact row counts.
- On `MontySandbox`, `DuckDBExtension` exposes row-capped host callbacks `sql(query, max_rows=...)` and `load_view(handle, view)`.

---

## 2. Zero-Secret Enterprise Spark Connect (`SparkExtension`)

`SparkExtension` extends `mcp-code`'s zero-secret host-broker boundary to **Spark Connect gRPC**:

```python
import os
from mcp_code import DockerSandbox
from mcp_code.adapters.langgraph import MCPCodeLangGraph
from mcp_code.ext.spark import RemoteStageSpillStore, SparkExtension, SparkPolicyGate

with MCPCodeLangGraph.from_config(
    "mcp.json",
    sandbox=DockerSandbox(image="my-org/mcp-code-spark:latest"),  # keeps --network=none!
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
- **External Gateway / Sidecar:** `SparkExtension(external_proxy_url="unix:///run/mcp-code/spark.sock", external_proxy_token=...)`
- **Opt-in Direct Gateway:** `SparkExtension(direct_mode=True, direct_url="sc://...")` for orgs enforcing guardrails at Databricks Unity Gateway or AWS AgentCore Gateway.

### Unbypassable Host-Side `SparkPolicyGate`
Every `ExecutePlan` RPC is inspected on the host inside `SparkConnectProxy`:
- **Read-only by default (`read_only=True`):** Blocks write commands (`WriteOperation`, `WriteOperationV2`, `MergeIntoTable`, `WriteStream`) and mutating SQL verbs (`INSERT`, `UPDATE`, `DELETE`, `DROP`, `CREATE`, `ALTER`, `TRUNCATE`, `MERGE`).
- **UDF blocking (`allow_udfs=False`):** Blocks `RegisterFunction`, `AddArtifacts`, and inline Python UDFs to prevent serialization slowdowns and executor sandbox escape.
- **Cartesian join blocking (`allow_cross_joins=False`):** Blocks `CROSS JOIN` and joins without `ON` / `USING` predicates.
- **Collect ceiling (`max_collect_rows` / `max_collect_bytes`):** Monitors streaming `ArrowBatch` headers on the host to prevent driver OOMs; set `on_collect_overflow="spill"` to spill overflowing streams directly into `SpillStore`.
- **Timeout cancellation (`cancel_on_timeout=True`):** Tags every plan with `mcp_code_run:<run_id>` and fires `InterruptRequest(INTERRUPT_TYPE_TAG)` when a sandbox times out.

---

## 3. Custom Enterprise Extensions (`BaseRuntimeExtension` & `mcp.json`)

Subclass `BaseRuntimeExtension` to integrate Snowpark, Trino, BigQuery, or any custom runtime:

```python
from collections.abc import Mapping, Sequence
from pathlib import Path
from mcp_code import BaseRuntimeExtension


class WarehouseExtension(BaseRuntimeExtension):
    name = "warehouse"

    def allowed_handle_schemes(self) -> Sequence[str]:
        return ("snowflake", "s3")

    def prompt_docs(self) -> str:
        return "Warehouse handles (`snowflake://...`) can be registered via ctx.register_handle()."
```

> **Tip:** Host-side `file_writers()` and `artifact_inspectors()` are registered automatically for host and `InProcessSandbox` execution. When your extension is used inside isolated child processes (`SubprocessSandbox` or `DockerSandbox`), also register any script-side writers/inspectors in `prelude_lines()`. See [`examples/12_custom_extension_and_contracts.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/12_custom_extension_and_contracts.py) for a complete runnable reference.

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
