<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/byvasu/mcp-code/main/docs/assets/mcp-code-logo-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/byvasu/mcp-code/main/docs/assets/mcp-code-logo-light.svg" />
  <img src="https://raw.githubusercontent.com/byvasu/mcp-code/main/docs/assets/mcp-code-logo-light.svg" alt="mcp-code" width="160" height="40" />
</picture>

**Turn any MCP server into a typed, sandboxed Python coding interface — with host-side authentication, policy guardrails, native agent SDK adapters, and tiered DuckDB & Spark Connect data engines.**

[![PyPI](https://img.shields.io/pypi/v/mcp-code.svg?label=PyPI&color=10B981&labelColor=18181B&style=flat-square)](https://pypi.org/project/mcp-code/)
[![GitHub Release](https://img.shields.io/github/v/release/byvasu/mcp-code.svg?label=Release&color=059669&labelColor=18181B&style=flat-square)](https://github.com/byvasu/mcp-code/releases)
[![Python](https://img.shields.io/pypi/pyversions/mcp-code.svg?label=Python&color=059669&labelColor=18181B&style=flat-square)](https://pypi.org/project/mcp-code/)
[![CI](https://img.shields.io/github/actions/workflow/status/byvasu/mcp-code/ci.yml?label=CI&labelColor=18181B&style=flat-square)](https://github.com/byvasu/mcp-code/actions/workflows/ci.yml)
[![Docs](https://img.shields.io/github/actions/workflow/status/byvasu/mcp-code/docs.yml?label=Docs&labelColor=18181B&style=flat-square)](https://byvasu.github.io/mcp-code/)
[![CodeQL](https://img.shields.io/github/actions/workflow/status/byvasu/mcp-code/codeql.yml?label=CodeQL&labelColor=18181B&style=flat-square)](https://github.com/byvasu/mcp-code/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-059669.svg?labelColor=18181B&style=flat-square)](https://github.com/byvasu/mcp-code/blob/main/LICENSE)

[**Documentation**](https://byvasu.github.io/mcp-code/) · [**Quickstart**](#quickstart) · [**Agent Frameworks**](#agent-framework-integrations) · [**Sandboxes & Search**](#sandboxes--tool-search) · [**DuckDB & Spark**](#data--big-data-extensions-duckdb--spark-connect) · [**Middleware**](#middleware-caching--policies) · [**Auth & Security**](#authentication--host-isolation) · [**Examples**](https://github.com/byvasu/mcp-code/tree/main/examples)

</div>

---

## Why `mcp-code`?

Standard MCP tool calling pushes every database row, paginated API page, and log stream back into the LLM context window — burning tokens, latency, and accuracy even when an agent also has a separate code-execution tool.

**`mcp-code`** sits directly on top of the official [`mcp>=2.3`](https://github.com/modelcontextprotocol/python-sdk) Python SDK (only 2 core runtime dependencies) and gives sandboxed Python scripts direct, typed access to any MCP server through an authenticated host broker. Scripts paginate, filter, join, spill to Parquet, or push SQL down to DuckDB and Spark — returning only compact, budget-guarded results and artifacts to the model.

| | Built for Production Agentic Workflows |
| :---: | :--- |
| <img src="https://raw.githubusercontent.com/byvasu/mcp-code/main/docs/assets/icons/shield.svg" width="20" height="20" alt="" /> | **Zero-secret host isolation** — OAuth 2.1, Bearer tokens, `httpx2.Auth`, `stdio` secrets, and Databricks/EMR tokens stay strictly on the host and never enter the sandbox. |
| <img src="https://raw.githubusercontent.com/byvasu/mcp-code/main/docs/assets/icons/code.svg" width="20" height="20" alt="" /> | **Live typed discovery & BM25 search** — renders live MCP 2.3 schemas into `ToolResult[T]` Python methods with auto-progressive BM25/regex search for 100–1,000+ tool catalogs. |
| <img src="https://raw.githubusercontent.com/byvasu/mcp-code/main/docs/assets/icons/bolt.svg" width="20" height="20" alt="" /> | **4 pluggable sandboxes** — choose `MontySandbox` (Rust pure-Python VM), hardened `DockerSandbox`, `SubprocessSandbox`, or `InProcessSandbox` over persistent HTTP/1.1 or `AF_UNIX`. |
| <img src="https://raw.githubusercontent.com/byvasu/mcp-code/main/docs/assets/icons/chart.svg" width="20" height="20" alt="" /> | **Tiered data & big-data compute** — automatic host ZSTD Parquet spilling into hardened **DuckDB** (`1 MB–50 GB`) and zero-JVM **Spark Connect** (`100 GB–PB`) with host `SparkPolicyGate`. |
| <img src="https://raw.githubusercontent.com/byvasu/mcp-code/main/docs/assets/icons/layers.svg" width="20" height="20" alt="" /> | **Composable middleware & context channels** — built-in `CacheMiddleware`, `PolicyGate`, `SpillMiddleware`, `Trace`, `Retry`, `FileSink`, `Transform`, `DryRun`, and `ContextBudgetGuard`. |
| <img src="https://raw.githubusercontent.com/byvasu/mcp-code/main/docs/assets/icons/plug.svg" width="20" height="20" alt="" /> | **Native agent SDK adapters** — drop-in integrations for **LangGraph / LangChain**, **DeepAgents**, **Google ADK**, **CrewAI**, or any custom loop via `BaseSDKIntegration`. |

```text
+------------------------------------------+        +---------------------------------------------------+
|   Isolated Sandbox                       |        |   Trusted Host Process                            |
|   (Monty / Docker / Subprocess)          |        |                                                   |
|                                          |  HTTP  |   MCPHostBroker (Keep-Alive / AF_UNIX)            |
|   Agent Python Script                    | <====> |     -> PolicyGate, CacheMiddleware, SpillStore    |
|     - Zero MCP or cluster credentials    |  only  |     -> MCPRegistry & official mcp.Client          |
|     - Pre-bound typed connectors         |  ephem |          (OAuth 2.1, Bearer, stdio env)  --> MCPs |
|     - Optional db (DuckDB) / spark       |  token |                                                   |
|     - AgentContext (result, artifacts,   |        |   SparkConnectProxy (gRPC / AF_UNIX)              |
|       handles, state, control signals)   | <====> |     -> SparkPolicyGate (read-only, no UDF, caps)  |
+------------------------------------------+        |     -> Databricks / EMR / Apache Spark 4.x        |
                                                    +---------------------------------------------------+
```

---

## Installation

Install the lean core (`mcp>=2.3,<3` + `typing-extensions`) on **Python 3.10+**:

```bash
pip install mcp-code
# or with uv
uv add mcp-code
```

Add optional extras for sandboxes, analytical engines, fast JSON, or agent frameworks:

| Capability | Install Command | What You Get |
| :--- | :--- | :--- |
| **Fast JSON** | `pip install "mcp-code[fast]"` | `orjson` + `msgspec` accelerated bridge & spill serialization |
| **Monty Sandbox** *(Py 3.11+)* | `pip install "mcp-code[monty]"` | `MontySandbox` zero-FS, zero-network pure-Python Rust isolate |
| **DuckDB & Parquet** | `pip install "mcp-code[data]"` *(or `[duckdb]`)* | `DuckDBExtension`, host ZSTD `ParquetSpillStore`, footer-only `inspect_parquet` |
| **Spark Connect** | `pip install "mcp-code[spark]"` | Zero-JVM `SparkExtension`, host `SparkConnectProxy`, `SparkPolicyGate`, `RemoteStageSpillStore` |
| **LangGraph / LangChain** *(Py 3.11+)* | `pip install "mcp-code[langgraph]"` | `MCPCodeLangGraph` (`ToolMessage` artifacts or `Command` state/routing) |
| **LangChain DeepAgents** *(Py 3.11+)* | `pip install "mcp-code[deepagents]"` | `MCPCodeDeepAgent` (`SandboxBackendProtocol` wrapper + `/mcp/API.py` & `/mcp/search`) |
| **Google ADK** *(Py 3.11+)* | `pip install "mcp-code[google-adk]"` | `MCPCodeADK` (native `BaseCodeExecutor` + function tools + session sync) |
| **CrewAI** *(Py 3.11+)* | `pip install "mcp-code[crewai]"` | `MCPCodeCrewAI` (`BaseTool` + pluggable sandbox) |

---

## Quickstart

### 1. Configure Your MCP Servers (`mcp.json`)

Supports remote Streamable HTTP servers, local `stdio` servers, and optional `extensions` with host-only `${VAR}` / `${VAR:-default}` expansion and clean child environments (`inherit_env=False`):

```json
{
  "mcpServers": {
    "deepwiki": {
      "url": "https://mcp.deepwiki.com/mcp"
    },
    "atlassian": {
      "url": "https://mcp.example.com/mcp",
      "headers": {
        "Authorization": "Bearer ${ATLASSIAN_API_TOKEN}"
      }
    },
    "github": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-github"],
      "env": {
        "GITHUB_PERSONAL_ACCESS_TOKEN": "${GITHUB_TOKEN}"
      }
    }
  },
  "extensions": {
    "duckdb": {
      "memory_limit": "1GB",
      "auto_spill_bytes": 65536
    }
  }
}
```

### 2. Use MCP Servers as Typed Python (Direct SDK)

```python
from mcp_code import MCPRegistry, render_registry_api

with MCPRegistry.from_config("mcp.json") as registry:
    # Inspect the exact typed Python API rendered for LLMs
    print(render_registry_api(registry))

    # Call any MCP tool as a typed Python method
    deepwiki = registry.connector("deepwiki")
    toc = deepwiki.read_wiki_structure(repo_name="modelcontextprotocol/python-sdk").unwrap()
    print(toc[:400])
```

### 3. What Agent-Written Python Looks Like Inside a Sandbox

Inside `ScriptRunner` (or any SDK adapter), connectors, `scratch_dir`, `ToolCaller`, and `ctx` are pre-bound. Agents write standard Python loops, aggregations, and joins — returning only compact summaries to the model:

```python
import json
from collections import defaultdict

# Paginate a host-authenticated OAuth MCP (credentials never enter the sandbox)
active = []
for status in ("open", "under_review"):
    cursor = None
    while True:
        page = payments_api.list_disputes(status=status, cursor=cursor, page_size=25).unwrap()
        active.extend(page["disputes"])
        cursor = page.get("nextCursor")
        if not cursor:
            break

# Persist full records off-context in scratch_dir
out_file = scratch_dir / "active_disputes.json"
out_file.write_text(json.dumps(active), encoding="utf-8")
ctx.register_artifact("active_disputes", out_file, summary="All open and under-review disputes")

# Join against SQLite and return only the compact regional summary to the LLM
ids = ",".join(f"'{d['orderId']}'" for d in active)
rows = sqlite.execute_query(
    sql=f"SELECT o.order_id, c.region FROM orders o JOIN customers c "
    f"ON c.customer_id = o.customer_id WHERE o.order_id IN ({ids})"
).unwrap()["rows"]

region_map = {r["order_id"]: r["region"] for r in rows}
totals = defaultdict(float)
for d in active:
    totals[region_map[d["orderId"]]] += float(d["amountUsd"])

ctx.return_result(
    {"active_disputes": len(active), "by_region": {k: round(v, 2) for k, v in totals.items()}}
)
```

---

## Agent Framework Integrations

Every adapter subclasses `BaseSDKIntegration` and ships with safe defaults: `SubprocessSandbox()`, `PolicyGate.safe_default()`, host `CacheMiddleware` (`cache=True`), automatic API prompt deduplication, auto-progressive BM25 search when total tools exceed 30 (`inline_threshold=30`), and optional `with` lifecycle management.

### LangGraph / LangChain (`create_agent`)

```python
from langchain.agents import create_agent
from mcp_code.adapters import MCPCodeLangGraph

mcp_lg = MCPCodeLangGraph.from_config("mcp.json")
agent = create_agent(
    model="openai:gpt-4o",
    tools=mcp_lg.tools(),
    system_prompt=mcp_lg.system_prompt("You are an engineering ops assistant."),
)
```

*(Pass `return_command=True` on `mcp_lg.tools()` to return LangGraph `Command(update=..., goto=...)` with allowlisted `allowed_state_keys` and `allowed_goto_nodes`.)*

### LangChain DeepAgents

Wraps DeepAgents' native `SandboxBackendProtocol` (`LocalShellBackend`, Docker, Modal, E2B, Daytona) so its own `write_file` + `execute` tools call host MCPs via `from mcp_code import connect`, with virtual `/mcp/API.py` and `/mcp/search?q=...` inspection:

```python
from deepagents import create_deep_agent
from deepagents.backends import LocalShellBackend
from mcp_code.adapters import MCPCodeDeepAgent

mcp_da = MCPCodeDeepAgent.from_config("mcp.json")
agent = create_deep_agent(
    model="anthropic:claude-sonnet-4-5",
    backend=mcp_da.wrap_backend(
        LocalShellBackend(root_dir="./workspace", inherit_env=False, env=mcp_da.safe_shell_env())
    ),
    system_prompt=mcp_da.system_prompt("Triage Sprint 14 blockers."),
)
```

### Google ADK

Plugs directly into `LlmAgent`'s native `BaseCodeExecutor` (or async function `tools()`), syncing `ctx.set_state(...)` into ADK `session.state`:

```python
from google.adk.agents import LlmAgent
from mcp_code.adapters import MCPCodeADK

mcp_adk = MCPCodeADK.from_config("mcp.json")
agent = LlmAgent(
    name="ops_agent",
    model="gemini-2.5-flash",
    instruction=mcp_adk.instruction("Triage Sprint 14 blockers."),
    code_executor=mcp_adk.code_executor(),
)
```

### CrewAI

```python
from crewai import Agent
from mcp_code import DockerSandbox
from mcp_code.adapters import MCPCodeCrewAI

mcp_crew = MCPCodeCrewAI.from_config("mcp.json", sandbox=DockerSandbox())
analyst = Agent(
    role="Engineering Ops Analyst",
    goal="Correlate Jira tickets and GitHub PRs using Python.",
    backstory=mcp_crew.backstory("Senior Python automation engineer."),
    tools=mcp_crew.tools(),
)
```

### Custom Agent Loop (~10 Lines)

Subclass `BaseSDKIntegration` to wire `mcp-code` into PydanticAI, OpenAI Agents SDK, AutoGen, or any in-house loop:

```python
from mcp_code.adapters import BaseSDKIntegration


class MCPCodeCustom(BaseSDKIntegration):
    def system_prompt(self, base: str = "") -> str:
        return self.build_prompt(base, "Write Python scripts using these connected MCP classes:")

    def execute(self, code: str) -> str:
        return self.run(code).to_llm_text()
```

---

## Sandboxes & Tool Search

### Pluggable Execution Sandboxes

Swap the isolation boundary with a single `sandbox=` parameter — every sandbox shares the same host `PolicyGate`, `CacheMiddleware`, `SpillMiddleware`, `RuntimeExtension`s, and `Trace`:

| Sandbox | Isolation Model | Filesystem & Network | Best For |
| :--- | :--- | :--- | :--- |
| **`MontySandbox`** *(`[monty]`)* | Rust pure-Python VM (`pydantic-monty`) | Zero FS, zero network, memory & recursion limits | Untrusted prompts, pure-Python transforms, sub-ms startup |
| **`DockerSandbox`** | Hardened container (`--cap-drop=ALL`, `--read-only`, non-root, `--pids-limit`, mode-`0600` env file) | Read-only root + `/tmp` tmpfs; `--network=none` over `AF_UNIX` on POSIX | Production workloads needing pandas, DuckDB, PySpark, or scratch files |
| **`SubprocessSandbox`** *(default)* | Isolated child OS process | Stripped env (`DEFAULT_ENV_ALLOWLIST`), attempt-scoped scratch dir | Local dev & CI with zero host secret leakage |
| **`InProcessSandbox`** | Daemon thread + `ContextVar` scope | Host process (bounded by `timeout_seconds`) | Fast unit tests & trusted internal pipelines |

```python
from mcp_code import DockerSandbox, MontySandbox
from mcp_code.adapters import MCPCodeLangGraph

# Zero-FS, zero-network pure-Python isolate (sub-millisecond startup)
fast_agent = MCPCodeLangGraph.from_config(
    "mcp.json", sandbox=MontySandbox(max_memory=64 * 1024 * 1024)
)

# Hardened Docker container (--cap-drop=ALL, --read-only, non-root, --network=none on POSIX)
container_agent = MCPCodeLangGraph.from_config(
    "mcp.json",
    sandbox=DockerSandbox(image="python:3.12-slim", memory_limit="512m", pids_limit=128),
)
```

### BM25 & Regex Tool Search for Large Catalogs

When connected servers expose 100–1,000+ tools, `BaseSDKIntegration` automatically switches to progressive search (`DEFAULT_INLINE_THRESHOLD = 30`), exposing `search_mcp_tools(query, server=None, top_k=10)` alongside `list_mcp_connectors` and paginated `inspect_mcp_connector`:

```python
from mcp_code import MCPRegistry, ScriptRunner

with MCPRegistry.from_config("mcp.json") as registry:
    runner = ScriptRunner(registry)
    # Zero-dependency weighted BM25 (or pass query="regex:^list_.*invoice")
    print(runner.search_tools("jira sprint blocker", read_only_only=True, top_k=5))
    # Paginate a single large connector
    print(runner.inspect_connector("github", offset=0, limit=20))
```

---

## Data & Big-Data Extensions (DuckDB & Spark Connect)

Keep core installs ultra-lean while scaling seamlessly from megabytes to petabytes through `RuntimeExtension`s:

| Scale | Engine | Extra | How It Works |
| :--- | :--- | :--- | :--- |
| **1 MB – 50 GB** | **`DuckDBExtension`** | `pip install "mcp-code[data]"` | Host `ParquetSpillStore` spills oversized MCP payloads directly to ZSTD Parquet before crossing the bridge; sandbox gets hardened, directory-locked `db` + `load_handle()`. |
| **100 GB – PB** | **`SparkExtension`** | `pip install "mcp-code[spark]"` | Sandbox runs zero-JVM `pyspark-client` (~1.5 MB) talking to host `SparkConnectProxy` + `SparkPolicyGate` — zero Databricks/EMR tokens in the sandbox. |
| **Custom Engine** | **`BaseRuntimeExtension`** | Entry point `mcp_code.extensions` | Plug in Snowpark, Trino, BigQuery, or internal gateways with custom `FileSink` writers, `ArtifactInspector`s, and URI handle schemes. |

### Tier-1: DuckDB + Automatic Host ZSTD Parquet Spilling

```python
from mcp_code import SubprocessSandbox
from mcp_code.adapters import MCPCodeLangGraph
from mcp_code.ext.duckdb import DuckDBExtension

with MCPCodeLangGraph.from_config(
    "mcp.json",
    sandbox=SubprocessSandbox(),
    extensions=[
        DuckDBExtension(
            memory_limit="1GB",
            threads=4,
            auto_spill_bytes=65_536,  # >64 KiB MCP results spill to ZSTD Parquet on host
        ),
    ],
) as mcp_lg:
    # Agent scripts automatically receive pre-bound `db` and `load_handle()`:
    #   res = billing.export_transactions(month="2026-12")
    #   load_handle(res, view="tx")
    #   summary = db.sql("SELECT region, SUM(usd) FROM tx GROUP BY region").fetchall()
    #   ctx.return_result(summary)
    tools = mcp_lg.tools()
    prompt = mcp_lg.system_prompt()
```

Works across `SubprocessSandbox`, `DockerSandbox` (with automatic cross-OS host-to-container `/scratch` spill path resolution), `InProcessSandbox`, and `MontySandbox` (via row-capped host `sql()` / `load_view()` callbacks).

### Tier-2: Zero-JVM Spark Connect + Unbypassable Host `SparkPolicyGate`

```python
import os
from mcp_code import DockerSandbox
from mcp_code.adapters import MCPCodeLangGraph
from mcp_code.ext.spark import RemoteStageSpillStore, SparkExtension, SparkPolicyGate

with MCPCodeLangGraph.from_config(
    "mcp.json",
    sandbox=DockerSandbox(image="my-org/mcp-code-spark:latest"),
    extensions=[
        SparkExtension.from_databricks(
            host=os.environ["DATABRICKS_HOST"],
            token=os.environ["DATABRICKS_TOKEN"],  # stays strictly on the host!
            cluster_id="serverless",
            policy=SparkPolicyGate(
                read_only=True,  # blocks writes, DDL/DML SQL, MergeInto
                allow_udfs=False,  # blocks Python/Scala UDFs & AddArtifacts
                allow_cross_joins=False,  # blocks cartesian joins
                allow_tables=["prod.finance.*"],
                deny_tables=["prod.finance.pii_*"],
                max_collect_rows=10_000,
                max_collect_bytes=10 * 1024 * 1024,
                cancel_on_timeout=True,  # sends InterruptRequest on sandbox timeout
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

Also ships with `SparkExtension.from_emr(...)`, `SparkExtension.from_remote("127.0.0.1:15002")`, `external_proxy_url=...`, and opt-in `direct_mode=True`. See [`examples/11_spark_connect_zero_secret_agent.py`](https://github.com/byvasu/mcp-code/blob/main/examples/11_spark_connect_zero_secret_agent.py).

### Tier-3: Custom `BaseRuntimeExtension` & Contracts

Plug in any custom backend, middleware, `FileSink` format writer, `ArtifactInspector`, or `DataHandle` URI scheme — see [`examples/12_custom_extension_and_contracts.py`](https://github.com/byvasu/mcp-code/blob/main/examples/12_custom_extension_and_contracts.py) for a full runnable reference:

```python
from collections.abc import Sequence
from mcp_code import BaseRuntimeExtension


class WarehouseExtension(BaseRuntimeExtension):
    name = "warehouse"

    def allowed_handle_schemes(self) -> Sequence[str]:
        return ("snowflake", "s3")

    def prompt_docs(self) -> str:
        return "Register remote table handles via `ctx.register_handle(name, 'snowflake://...')`."
```

---

## Middleware, Caching & Policies

Compose caching, retries, file sinks, transformations, dry-run previews, safety policies, and audit trails on any `Connector`, `ToolCaller`, `MCPRegistry`, or `MCPHostBroker`:

```python
from mcp_code import CacheMiddleware, MCPRegistry, PolicyGate, ToolCaller, Trace

cache = CacheMiddleware(ttl_seconds=60.0, max_entries=128)  # LRU + TTL, invalidates on writes
trace = Trace()

with MCPRegistry.from_config("mcp.json", middlewares=[trace, cache]) as registry:
    inv = registry.connector("inventory")

    # 1. Read-only caching (2nd call returns immediately with meta["cached"] == True)
    first = inv.get_stock(sku="SKU-100").unwrap()
    cached = inv.get_stock(sku="SKU-100")
    assert cached.meta.get("cached") is True

    # 2. Retry transient failures + transform output inline
    quote = (
        inv.retry(attempts=3, backoff=0.5)
        .transform(lambda d: {**d, "price_cents": round(d["unit_price_usd"] * 100)})
        .flaky_quote(sku="SKU-100")
        .unwrap()
    )

    # 3. Execute parallel batches and stream results directly to JSONL (or format="parquet")
    batch = ToolCaller(
        registry.connector("inventory"),
        [("getStock", {"sku": "SKU-100"}), ("getStock", {"sku": "SKU-200"})],
    ).save_to_file("scratch/stock.jsonl", format="jsonl", append=True)
    rows = [r.unwrap() for r in batch.parallel(max_concurrency=4)]

    # 4. Preview mutations or enforce host-side PolicyGate rules (supports server.tool & globs)
    preview = inv.dry_run().delete_sku(sku="SKU-200").unwrap()
    safe = inv.with_policy(PolicyGate(max_calls=25, max_writes=5, deny=["*.delete_*"]))
```

### Multi-Channel `AgentContext` & Budget Guard

Scripts control exactly what enters the LLM prompt vs. off-context files, remote table handles, or framework state:

```python
# 1. Compact final answer returned to the model (auto-guarded by ContextBudgetGuard)
ctx.return_result({"total_revenue": 1_315_000, "regions": 3})

# 2. Local off-context file artifact (auto-inspected for size, MIME type, schema & row_count)
ctx.register_artifact("summary_pq", scratch_dir / "summary.parquet", summary="Regional totals")

# 3. Pass-by-reference remote DataHandle (validated against extension URI scheme allowlists)
ctx.register_handle("sales_table", "uc://prod.finance.sales", kind="table", row_count=50_000_000)

# 4. Cross-turn framework state & human-in-the-loop control signal (LangGraph / Google ADK)
ctx.set_state("last_quarter", "2026-Q4")
ctx.set_control("approval_required", reason="Refund exceeds $5,000 threshold")
```

---

## Authentication & Host Isolation

`mcp-code` delegates all transport and per-request authentication to your host's official `mcp>=2.3` SDK client over a persistent HTTP/1.1 or Unix-domain socket bridge — **credentials never enter the sandbox**:

- **Static Bearer / API keys (`mcp.json`):** `"headers": {"Authorization": "Bearer ${TOKEN}"}` expands strictly on the host and attaches to every outgoing request.
- **OAuth 2.1 + PKCE + auto-refresh:** Pass `mcp.client.auth.OAuthClientProvider` into `create_mcp_http_client(auth=oauth)` → `streamable_http_client(url, http_client=...)` → `MCPRegistry().add("payments", transport)`.
- **Dynamic per-request tokens:** Subclass `httpx2.Auth` and pass `create_mcp_http_client(auth=DynamicBearerAuth(...))`.
- **Local `stdio` servers:** Pass credentials via `mcp.json` `"env"` or `StdioServerParameters(env=...)` — isolated to the host-spawned MCP child process.
- **Lakehouse / Spark tokens:** Passed only to host `SparkConnectProxy` (injected into upstream gRPC metadata); sandboxes receive only an ephemeral per-proxy bearer token.

Read the [**Authentication & Security Guide**](https://byvasu.github.io/mcp-code/guides/authentication/) or run [`examples/08_authenticated_mcp_oauth.py`](https://github.com/byvasu/mcp-code/blob/main/examples/08_authenticated_mcp_oauth.py).

---

## Documentation & Runnable Examples

Full documentation at **[https://byvasu.github.io/mcp-code/](https://byvasu.github.io/mcp-code/)**:

| Category | Guides |
| :--- | :--- |
| **Tutorial** | [**Getting Started**](https://byvasu.github.io/mcp-code/getting-started/) |
| **How-To Guides** | [**Data & Compute Extensions (DuckDB & Spark)**](https://byvasu.github.io/mcp-code/guides/data-extensions/) · [**Agent Frameworks**](https://byvasu.github.io/mcp-code/guides/sdk-integrations/) · [**Middleware & Caching**](https://byvasu.github.io/mcp-code/guides/middleware/) · [**Connectors & ToolCaller**](https://byvasu.github.io/mcp-code/guides/tool-caller/) · [**Authentication & Security**](https://byvasu.github.io/mcp-code/guides/authentication/) · [**Extending `mcp-code`**](https://byvasu.github.io/mcp-code/guides/extensibility/) |
| **Explanation** | [**Host Broker, Sandboxes & Context**](https://byvasu.github.io/mcp-code/guides/context-and-sandboxes/) · [**Production Best Practices**](https://byvasu.github.io/mcp-code/guides/best-practices/) · [**Scaling Benchmarks**](https://byvasu.github.io/mcp-code/guides/benchmarks/) |
| **Releases** | [**Release Notes**](https://byvasu.github.io/mcp-code/releases/) · [**CHANGELOG**](https://github.com/byvasu/mcp-code/blob/main/CHANGELOG.md) |

### Highlighted Runnable Examples

- [`01_standalone_python.py`](https://github.com/byvasu/mcp-code/blob/main/examples/01_standalone_python.py) — Direct Python SDK, `ToolCaller`, `CacheMiddleware`, pagination & `PolicyGate`
- [`02_langgraph_agent.py`](https://github.com/byvasu/mcp-code/blob/main/examples/02_langgraph_agent.py) · [`03_google_adk_agent.py`](https://github.com/byvasu/mcp-code/blob/main/examples/03_google_adk_agent.py) · [`04_deepagents_agent.py`](https://github.com/byvasu/mcp-code/blob/main/examples/04_deepagents_agent.py) · [`05_crewai_agent.py`](https://github.com/byvasu/mcp-code/blob/main/examples/05_crewai_agent.py) — Ready-to-run adapters for all 4 agent frameworks
- [`08_authenticated_mcp_oauth.py`](https://github.com/byvasu/mcp-code/blob/main/examples/08_authenticated_mcp_oauth.py) — Zero-secret host OAuth proof
- [`09_middleware_and_caching.py`](https://github.com/byvasu/mcp-code/blob/main/examples/09_middleware_and_caching.py) — Full middleware & caching suite
- [`10_duckdb_parquet_spill_agent.py`](https://github.com/byvasu/mcp-code/blob/main/examples/10_duckdb_parquet_spill_agent.py) — Tier-1 DuckDB + host ZSTD Parquet spilling + live LLM agent
- [`11_spark_connect_zero_secret_agent.py`](https://github.com/byvasu/mcp-code/blob/main/examples/11_spark_connect_zero_secret_agent.py) — Tier-2 zero-JVM Spark 4.x Connect + `SparkPolicyGate` + live LLM agent
- [`12_custom_extension_and_contracts.py`](https://github.com/byvasu/mcp-code/blob/main/examples/12_custom_extension_and_contracts.py) — Custom `BaseRuntimeExtension`, `BaseBackend`, `FileSink` writer, `ArtifactInspector` & custom SDK adapter

---

## Supply Chain, Security & Contributing

- **Verified Releases:** Published via PyPI Trusted Publishing (OIDC) with **PEP 740 digital attestations**, **GitHub SLSA Build Provenance**, `SHA256SUMS.txt`, PEP 561 `py.typed` typing, continuous CodeQL SAST, and Dependabot monitoring.
- **Security Policy:** Report vulnerabilities privately via [SECURITY.md](https://github.com/byvasu/mcp-code/blob/main/SECURITY.md) or [GitHub Security Advisories](https://github.com/byvasu/mcp-code/security/advisories/new).
- **Contribute:** See [CONTRIBUTING.md](https://github.com/byvasu/mcp-code/blob/main/CONTRIBUTING.md) (`uv sync --all-groups && uv run ruff check . && uv run mypy && uv run pytest`).
- **License:** [MIT](https://github.com/byvasu/mcp-code/blob/main/LICENSE).
