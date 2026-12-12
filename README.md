<div align="center">

<img src="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/mcp-code-icon.svg" alt="mcp-code" width="84" height="84" />

# `mcp-code`

**Call any MCP server directly from Python — cut agent tokens up to 99.8% at scale with zero secrets in the sandbox.**

[![PyPI](https://img.shields.io/pypi/v/mcp-code.svg?color=4F46E5&style=flat-square)](https://pypi.org/project/mcp-code/)
[![Python](https://img.shields.io/pypi/pyversions/mcp-code.svg?color=0D9488&style=flat-square)](https://pypi.org/project/mcp-code/)
[![CI](https://img.shields.io/github/actions/workflow/status/VasuDevAiNamaha/mcp-code/ci.yml?label=CI&style=flat-square)](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/ci.yml)
[![Docs](https://img.shields.io/github/actions/workflow/status/VasuDevAiNamaha/mcp-code/docs.yml?label=Docs&style=flat-square)](https://vasudevainamaha.github.io/mcp-code/)
[![CodeQL](https://img.shields.io/github/actions/workflow/status/VasuDevAiNamaha/mcp-code/codeql.yml?label=CodeQL&style=flat-square)](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-0D9488.svg?style=flat-square)](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/LICENSE)

[**Documentation**](https://vasudevainamaha.github.io/mcp-code/) · [**Benchmarks**](#performance-at-scale) · [**Middleware & Caching**](#middleware-caching--policies) · [**Auth & Security**](#authentication--zero-secret-security) · [**Quickstart**](#quickstart) · [**Examples**](https://github.com/VasuDevAiNamaha/mcp-code/tree/main/examples)

</div>

---

## Why `mcp-code`?

Standard MCP tool calling — even alongside a separate `run_python` tool — pushes every database row, API page, and log stream through the LLM context window.

**`mcp-code`** gives sandboxed Python scripts direct, typed access to any MCP server through a zero-secret host broker. Agents paginate, filter, join, and compute in Python, returning only compact, verified results to the model.

| | Built on the official `mcp>=2.3` Python SDK |
| :---: | :--- |
| <img src="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/icons/bolt.svg" width="20" height="20" alt="" /> | **Up to 99.8% fewer tokens & 2× faster** — keeps LLM context flat on large tables, paginated APIs, and multi-MB logs. |
| <img src="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/icons/shield.svg" width="20" height="20" alt="" /> | **Zero-secret host authentication** — OAuth 2.1, Bearer headers, `httpx2.Auth`, and `stdio` credentials never enter the sandbox. |
| <img src="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/icons/code.svg" width="20" height="20" alt="" /> | **Live typed discovery** — introspects MCP 2.3 schemas into `ToolResult[T]` Python methods with safety annotations. |
| <img src="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/icons/layers.svg" width="20" height="20" alt="" /> | **Composable middleware** — built-in `CacheMiddleware`, `PolicyGate`, `Trace`, `Retry`, `FileSink`, `Transform`, and `DryRun`. |
| <img src="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/icons/plug.svg" width="20" height="20" alt="" /> | **Native framework adapters** — drop-in support for **LangGraph**, **DeepAgents**, **Google ADK**, and **CrewAI**. |

---

## <img src="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/icons/chart.svg" width="20" height="20" align="absmiddle" alt="" /> Performance at Scale

Evaluated with `langchain.agents.create_agent` using identical prompts and safety policies across five realistic data workloads spanning a 17 MB SQLite database (115K rows), an OAuth-protected paginated API, and a 2.3 MB JSONL event stream ([methodology & reproducible suite](https://vasudevainamaha.github.io/mcp-code/guides/benchmarks/)):

| Workload | Raw MCP + Separate Python | **`mcp-code`** (Python → Broker → MCP) | Token Reduction |
| :--- | ---: | ---: | ---: |
| **Simple SQL lookup** *(~1 KB control)* | `7,028` tok · 36.7s | `11,049` tok · **31.2s** | *control (small payload)* |
| **Statistical analytics** *(758 rows → percentiles & correlation)* | `116,459` tok · 46.6s | **`18,448` tok** · **31.6s** | **-84.2% (6.3× fewer)** |
| **Paginated OAuth API + SQL join** *(12 pages × 80K rows)* | `1,274,999` tok · 107.4s | **`25,365` tok** · **31.3s** | **-98.0% (50.3× fewer)** |
| **Large log stream + SQL join** *(2.3 MB / 12K JSONL lines)* | `9,105,436` tok · 122.4s | **`14,210` tok** · **41.9s** | **-99.84% (640.8× fewer)** |
| **Multi-server risk workflow** *(3 MCPs + 6 guarded OAuth writes)* | `34,789` tok · 31.6s | **`22,686` tok** · 34.8s | **-34.8% (1.5× fewer)** |
| **Total across all 5 workloads** | **`10,538,711` tok** · `344.6s` | **`91,758` tok** · **`170.8s`** | **-99.13% (114.9× fewer) · 2.02× faster** |

> **When to use direct MCP vs. `mcp-code`:** For tiny single-call lookups (< 2 KB), direct MCP is slightly lighter. As soon as your agent paginates, joins servers, computes statistics, filters logs, or runs batch mutations, `mcp-code` keeps context small (~11K–25K tokens) regardless of underlying data size.

---

## Installation

- **Core (`Python 3.10+`):** `pip install mcp-code` or `uv add mcp-code`
- **Agent framework extras (`Python 3.11+`):**

| Framework | Install Command | Integration |
| :--- | :--- | :--- |
| **LangGraph / LangChain** | `pip install "mcp-code[langgraph]"` | `MCPCodeLangGraph` (`ToolMessage` artifacts or `Command` routing) |
| **LangChain DeepAgents** | `pip install "mcp-code[deepagents]"` | `MCPCodeDeepAgent` (`SandboxBackendProtocol` wrapper + `/mcp/API.py`) |
| **Google ADK** | `pip install "mcp-code[google-adk]"` | `MCPCodeADK` (`BaseCodeExecutor` + session state/artifact sync) |
| **CrewAI** | `pip install "mcp-code[crewai]"` | `MCPCodeCrewAI` (`BaseTool` + pluggable sandbox) |

---

## Quickstart

### 1. Configure MCP Servers (`mcp.json`)

Supports remote Streamable HTTP and local `stdio` servers with host-only `${VAR}` expansion:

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

Every adapter enables `PolicyGate.safe_default()`, `SubprocessSandbox()`, `CacheMiddleware` (`cache=True`), and automatic API prompt deduplication by default.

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

# Checkpoint full records on disk so raw rows stay out of LLM context
(scratch_dir / "active_disputes.json").write_text(json.dumps(active), encoding="utf-8")

# Join only the active order IDs against SQLite and return a compact summary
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

cache = CacheMiddleware(ttl_seconds=60.0, max_entries=128)  # LRU + TTL, auto-invalidates on writes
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

    # 4. Preview mutations safely or enforce host-side PolicyGate limits
    preview = inv.dry_run().delete_sku(sku="SKU-200").unwrap()
    safe = inv.with_policy(PolicyGate.read_only(max_calls=25))
```

Read the full [**Middleware & Caching Guide**](https://vasudevainamaha.github.io/mcp-code/guides/middleware/) or run [`examples/09_middleware_and_caching.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/09_middleware_and_caching.py).

---

## <img src="https://raw.githubusercontent.com/VasuDevAiNamaha/mcp-code/main/docs/assets/icons/shield.svg" width="20" height="20" align="absmiddle" alt="" /> Authentication & Zero-Secret Security

`mcp-code` delegates all transport and per-request authentication to your host's official `mcp>=2.3` SDK client — **credentials never enter the sandbox**:

```mermaid
flowchart LR
    subgraph Sandbox["Isolated Sandbox"]
        direction TB
        Code["Agent Python Script<br/>Stripped env, zero MCP secrets"]
        Ctx["AgentContext &amp; Budget Guard<br/>Compact result to LLM"]
        Code --> Ctx
    end

    subgraph Host["Trusted Host Process"]
        direction TB
        Broker["MCPHostBroker<br/>Loopback HTTP Bridge"]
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
