<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/mcp-code-logo-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/mcp-code-logo-light.svg" />
  <img src="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/mcp-code-logo-light.svg" alt="mcp-code" width="160" height="40" />
</picture>

**Execute typed MCP tool calls directly from sandboxed Python — with host-side authentication, policy guardrails, and native agent framework adapters.**

[![PyPI](https://img.shields.io/pypi/v/mcp-code.svg?label=PyPI&color=10B981&labelColor=18181B&style=flat-square)](https://pypi.org/project/mcp-code/)
[![GitHub Release](https://img.shields.io/github/v/release/VasuDevAiNamaha/mcp-code.svg?label=Release&color=059669&labelColor=18181B&style=flat-square)](https://github.com/VasuDevAiNamaha/mcp-code/releases)
[![Python](https://img.shields.io/pypi/pyversions/mcp-code.svg?label=Python&color=059669&labelColor=18181B&style=flat-square)](https://pypi.org/project/mcp-code/)
[![CI](https://img.shields.io/github/actions/workflow/status/VasuDevAiNamaha/mcp-code/ci.yml?label=CI&labelColor=18181B&style=flat-square)](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/ci.yml)
[![Docs](https://img.shields.io/github/actions/workflow/status/VasuDevAiNamaha/mcp-code/docs.yml?label=Docs&labelColor=18181B&style=flat-square)](https://vasudevainamaha.github.io/mcp-code/)
[![CodeQL](https://img.shields.io/github/actions/workflow/status/VasuDevAiNamaha/mcp-code/codeql.yml?label=CodeQL&labelColor=18181B&style=flat-square)](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-059669.svg?labelColor=18181B&style=flat-square)](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/LICENSE)

[**Documentation**](https://vasudevainamaha.github.io/mcp-code/) · [**Sandboxes & Search**](#sandboxes-tool-search--architecture) · [**Quickstart**](#quickstart) · [**Middleware & Policies**](#middleware-caching--policies) · [**Auth & Security**](#authentication--host-isolation) · [**Examples**](https://github.com/VasuDevAiNamaha/mcp-code/tree/main/examples)

</div>

---

## Why `mcp-code`?

Conventional MCP tool calling pushes every database row, paginated API response, and log stream back through the model context window — even when paired with a separate code execution tool.

**`mcp-code`** gives sandboxed Python direct, typed access to any MCP server through an authenticated host broker. Scripts paginate, filter, join, and compute locally in Python, returning only compact, budget-guarded results and file artifacts to the model.

| | Built directly on the official `mcp>=2.3` Python SDK |
| :---: | :--- |
| <img src="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/icons/shield.svg" width="20" height="20" alt="" /> | **Host-side authentication & isolation** — OAuth 2.1, Bearer tokens, `httpx2.Auth`, and `stdio` credentials stay on the host and never enter the sandbox. |
| <img src="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/icons/code.svg" width="20" height="20" alt="" /> | **Live typed discovery & BM25 search** — introspects MCP 2.3 schemas into `ToolResult[T]` Python methods, with zero-dependency BM25/regex search for large tool catalogs. |
| <img src="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/icons/bolt.svg" width="20" height="20" alt="" /> | **Pluggable sandboxes & fast bridge** — choose `MontySandbox`, hardened `DockerSandbox`, `SubprocessSandbox`, or `InProcessSandbox` over persistent HTTP/1.1 or Unix-domain sockets. |
| <img src="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/icons/layers.svg" width="20" height="20" alt="" /> | **Composable middleware** — built-in `CacheMiddleware`, `PolicyGate`, `Trace`, `Retry`, `FileSink`, `Transform`, and `DryRun`. |
| <img src="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/icons/plug.svg" width="20" height="20" alt="" /> | **Native framework adapters** — drop-in integrations for **LangGraph**, **DeepAgents**, **Google ADK**, and **CrewAI**. |

---

## <img src="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/icons/bolt.svg" width="20" height="20" align="absmiddle" alt="" /> Sandboxes, Tool Search & Architecture

### Pluggable Execution Sandboxes

Pick the isolation boundary that matches your threat model — every sandbox shares the same host broker, `PolicyGate`, `CacheMiddleware`, and `Trace`:

| Sandbox | Isolation Model | Filesystem & Network | Best For |
| :--- | :--- | :--- | :--- |
| **`MontySandbox`** *(extra)* | Rust pure-Python VM (`pydantic-monty`) | Zero FS, zero network, memory & recursion limits | Untrusted prompts, pure-Python transforms, sub-ms startup |
| **`DockerSandbox`** | Hardened container (`--cap-drop=ALL`, `--read-only`, non-root, `--pids-limit`) | Read-only root + bounded `/tmp`; `--network=none` over Unix socket on POSIX | Full Python ecosystem (pandas, numpy) under container isolation |
| **`SubprocessSandbox`** | Isolated child process | Stripped env (`DEFAULT_ENV_ALLOWLIST`), attempt-scoped scratch dir | Default local/CI workflows with zero host secret leakage |
| **`InProcessSandbox`** | Daemon thread + `ContextVar` scope | Host process (bounded by `timeout_seconds`) | Trusted scripts and fast unit tests |

### Search-Based Discovery for Large Catalogs

When connected servers expose hundreds of tools, dumping every signature into the system prompt wastes context. `mcp-code` includes a zero-dependency **`BM25ToolSearcher`** (supporting weighted identifier ranking, `regex:` patterns, and `server` / `read_only_only` / `exclude_destructive` filters) exposed automatically as `search_mcp_tools` in progressive mode across LangGraph, Google ADK, CrewAI, and DeepAgents (`/mcp/search?q=...`):

```python
from mcp_code import MCPRegistry, ScriptRunner

with MCPRegistry.from_config("mcp.json") as registry:
    runner = ScriptRunner(registry)
    # Search across all connected servers without loading every schema into context
    print(runner.search_tools("jira sprint blocker", read_only_only=True, top_k=5))
    # Or paginate a single large connector
    print(runner.inspect_connector("github", offset=0, limit=20))
```

---

## Installation

- **Core (`Python 3.10+`):** `pip install mcp-code` or `uv add mcp-code`
- **Optional extras (`Python 3.11+`):**

| Extra | Install Command | Provides |
| :--- | :--- | :--- |
| **Monty Sandbox** | `pip install "mcp-code[monty]"` | `MontySandbox` zero-FS, zero-network pure-Python isolate |
| **Fast JSON** | `pip install "mcp-code[fast]"` | `orjson` + `msgspec` accelerated bridge & spill serialization |
| **DuckDB / Data** | `pip install "mcp-code[duckdb]"` or `"mcp-code[data]"` | `DuckDBExtension`, `ParquetSpillStore` (ZSTD Parquet), footer-only `inspect_parquet` |
| **Spark Connect** | `pip install "mcp-code[spark]"` | Zero-JVM `SparkExtension`, host `SparkConnectProxy`, `SparkPolicyGate`, `RemoteStageSpillStore` |
| **LangGraph / LangChain** | `pip install "mcp-code[langgraph]"` | `MCPCodeLangGraph` (`ToolMessage` artifacts or `Command` routing) |
| **LangChain DeepAgents** | `pip install "mcp-code[deepagents]"` | `MCPCodeDeepAgent` (`SandboxBackendProtocol` wrapper + `/mcp/API.py` & `/mcp/search`) |
| **Google ADK** | `pip install "mcp-code[google-adk]"` | `MCPCodeADK` (`BaseCodeExecutor` + session state/artifact sync) |
| **CrewAI** | `pip install "mcp-code[crewai]"` | `MCPCodeCrewAI` (`BaseTool` + pluggable sandbox) |

---

## Quickstart

### 1. Configure MCP Servers (`mcp.json`)

Supports remote Streamable HTTP and local `stdio` servers with host-only `${VAR}` expansion and clean default environments (`inherit_env=False`):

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
  }
}
```

### 2. Connect an Agent Framework

Every adapter enables `PolicyGate.safe_default()`, `SubprocessSandbox()`, `CacheMiddleware` (`cache=True`), and automatic API prompt deduplication by default:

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

Also available out of the box for **DeepAgents** (`MCPCodeDeepAgent.wrap_backend(...)`), **Google ADK** (`MCPCodeADK.code_executor()`), and **CrewAI** (`MCPCodeCrewAI.tools()`). See the [Agent Framework Integrations Guide](https://vasudevainamaha.github.io/mcp-code/guides/sdk-integrations/).

### 3. What Agent-Written Python Looks Like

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

# Checkpoint full records in scratch_dir so raw rows stay out of LLM context
(scratch_dir / "active_disputes.json").write_text(json.dumps(active), encoding="utf-8")

# Join active order IDs against SQLite and return a compact summary
ids = ",".join(f"'{d['orderId']}'" for d in active)
rows = sqlite.execute_query(
    sql=f"SELECT o.order_id, c.region FROM orders o JOIN customers c ON c.customer_id = o.customer_id WHERE o.order_id IN ({ids})"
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

## <img src="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/icons/layers.svg" width="20" height="20" align="absmiddle" alt="" /> Middleware, Caching & Policies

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

    # 3. Stream parallel batches directly to JSONL on disk
    batch = ToolCaller(
        registry.connector("inventory"),
        [("getStock", {"sku": "SKU-100"}), ("getStock", {"sku": "SKU-200"})],
    ).save_to_file("scratch/stock.jsonl", format="jsonl", append=True)
    rows = [r.unwrap() for r in batch.parallel(max_concurrency=4)]

    # 4. Preview mutations or enforce host-side PolicyGate rules (supports server.tool & globs)
    preview = inv.dry_run().delete_sku(sku="SKU-200").unwrap()
    safe = inv.with_policy(PolicyGate(max_calls=25, deny=["*.delete_*"]))
```

Read the full [**Middleware & Caching Guide**](https://vasudevainamaha.github.io/mcp-code/guides/middleware/) or run [`examples/09_middleware_and_caching.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/09_middleware_and_caching.py).

---

## <img src="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/icons/shield.svg" width="20" height="20" align="absmiddle" alt="" /> Authentication & Host Isolation

`mcp-code` delegates all transport and per-request authentication to your host's official `mcp>=2.3` SDK client over a persistent HTTP/1.1 or Unix-domain socket bridge — **credentials never enter the sandbox**:

```mermaid
flowchart LR
    subgraph Sandbox["Isolated Sandbox (Monty / Docker / Subprocess)"]
        direction TB
        Code["Agent Python Script<br/>Stripped env, zero MCP secrets"]
        Ctx["AgentContext &amp; Budget Guard<br/>Bounded stdout/stderr &amp; artifacts"]
        Code --> Ctx
    end

    subgraph Host["Trusted Host Process"]
        direction TB
        Broker["MCPHostBroker<br/>HTTP/1.1 Keep-Alive or AF_UNIX"]
        MW["PolicyGate, Cache &amp; Trace<br/>Budgets, Read Cache, Audit"]
        Reg["MCPRegistry &amp; mcp.Client<br/>OAuth 2.1, Bearer, stdio env"]
        Broker --> MW
        MW --> Reg
    end

    MCPs["Any MCP Server<br/>OAuth APIs, SQLite, DeepWiki, GitHub"]

    Code <-->|"Ephemeral session token only"| Broker
    Reg -->|"Real OAuth, Bearer, or stdio auth"| MCPs
```

- **Static Bearer / API keys (`mcp.json`):** `"headers": {"Authorization": "Bearer ${TOKEN}"}` expands strictly on the host and attaches to every outgoing request.
- **OAuth 2.1 + PKCE + auto-refresh:** Pass `mcp.client.auth.OAuthClientProvider` into `create_mcp_http_client(auth=oauth)` → `streamable_http_client(url, http_client=...)` → `MCPRegistry().add("payments", transport)`.
- **Dynamic per-request tokens:** Subclass `httpx2.Auth` and pass `create_mcp_http_client(auth=DynamicBearerAuth(...))`.
- **Local `stdio` servers:** Pass credentials via `mcp.json` `"env"` or `StdioServerParameters(env=...)` — isolated to the host-spawned MCP child process.

Read the [**Authentication & Security Guide**](https://vasudevainamaha.github.io/mcp-code/guides/authentication/) or run [`examples/08_authenticated_mcp_oauth.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/08_authenticated_mcp_oauth.py).

---

## Documentation

Full documentation organized by task and topic at **[https://vasudevainamaha.github.io/mcp-code/](https://vasudevainamaha.github.io/mcp-code/)**:

| Category | Guides |
| :--- | :--- |
| **Tutorial** | [**Getting Started**](https://vasudevainamaha.github.io/mcp-code/getting-started/) |
| **How-To Guides** | [**Middleware & Caching**](https://vasudevainamaha.github.io/mcp-code/guides/middleware/) · [**Connectors & ToolCaller**](https://vasudevainamaha.github.io/mcp-code/guides/tool-caller/) · [**Agent Frameworks**](https://vasudevainamaha.github.io/mcp-code/guides/sdk-integrations/) · [**Authentication & Security**](https://vasudevainamaha.github.io/mcp-code/guides/authentication/) · [**Extending `mcp-code`**](https://vasudevainamaha.github.io/mcp-code/guides/extensibility/) |
| **Explanation** | [**Host Broker, Sandboxes & Context**](https://vasudevainamaha.github.io/mcp-code/guides/context-and-sandboxes/) · [**Production Best Practices**](https://vasudevainamaha.github.io/mcp-code/guides/best-practices/) · [**Scaling Benchmarks**](https://vasudevainamaha.github.io/mcp-code/guides/benchmarks/) |
| **Releases** | [**Release Notes**](https://vasudevainamaha.github.io/mcp-code/releases/) · [**CHANGELOG**](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/CHANGELOG.md) |

---

## Contributing, Security & License

- **Contribute:** see [CONTRIBUTING.md](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/CONTRIBUTING.md) (`uv sync --all-groups && uv run ruff check . && uv run mypy && uv run pytest`).
- **Security:** report vulnerabilities via [SECURITY.md](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/SECURITY.md).
- **License:** [MIT](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/LICENSE).
