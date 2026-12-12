<div align="center">

<img src="docs/assets/mcp-code-logo.svg" alt="mcp-code" width="380" />

**Call any MCP server directly from Python — cut agent tokens up to 99.8% at scale with zero secrets in the sandbox.**

[![PyPI](https://img.shields.io/pypi/v/mcp-code.svg?color=4F46E5&style=flat-square)](https://pypi.org/project/mcp-code/)
[![Python](https://img.shields.io/pypi/pyversions/mcp-code.svg?color=0D9488&style=flat-square)](https://pypi.org/project/mcp-code/)
[![CI](https://img.shields.io/github/actions/workflow/status/VasuDevAiNamaha/mcp-code/ci.yml?label=CI&style=flat-square)](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/ci.yml)
[![Docs](https://img.shields.io/github/actions/workflow/status/VasuDevAiNamaha/mcp-code/docs.yml?label=Docs&style=flat-square)](https://vasudevainamaha.github.io/mcp-code/)
[![CodeQL](https://img.shields.io/github/actions/workflow/status/VasuDevAiNamaha/mcp-code/codeql.yml?label=CodeQL&style=flat-square)](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-0D9488.svg?style=flat-square)](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/LICENSE)

[**Documentation**](https://vasudevainamaha.github.io/mcp-code/) · [**Benchmarks**](#benchmarks-at-scale) · [**Auth & Security**](#authentication--zero-secret-security) · [**Quickstart**](#quickstart) · [**Frameworks**](#agent-framework-integrations) · [**Examples**](https://github.com/VasuDevAiNamaha/mcp-code/tree/main/examples)

</div>

---

## Why `mcp-code`?

Raw MCP tools — even paired with a separate `run_python` tool — push every SQL row, API page, and log file through the LLM context window. **`mcp-code`** lets sandboxed Python call MCP servers directly through a zero-secret host broker, so agents filter, join, and aggregate in code before returning a compact result.

| | Built for real-world agent scale (official `mcp>=2.3` SDK) |
| :---: | :--- |
| <img src="docs/assets/icons/bolt.svg" width="20" height="20" alt="" /> | **Up to 99.8% fewer tokens & 2× faster** — `91.8K` vs. `10.5M` tokens across `S1`–`S5` (`114.9×` reduction, `98.6%` payload compression). |
| <img src="docs/assets/icons/shield.svg" width="20" height="20" alt="" /> | **Zero-secret host auth** — OAuth 2.1, Bearer headers, `httpx2.Auth`, and `stdio` credentials stay on the host; sandboxes never see secrets. |
| <img src="docs/assets/icons/code.svg" width="20" height="20" alt="" /> | **Typed MCP 2.3 discovery** — Live `ToolResult[T]` return shapes, `CacheMiddleware`, `PolicyGate` budgets, and `Trace` audit logs. |
| <img src="docs/assets/icons/plug.svg" width="20" height="20" alt="" /> | **Drop-in framework adapters** — Native integrations for **LangGraph**, **DeepAgents**, **Google ADK**, and **CrewAI**. |

---

## <img src="docs/assets/icons/chart.svg" width="20" height="20" align="absmiddle" alt="" /> Benchmarks at Scale

Measured on `langchain.agents.create_agent` across **5 scaling tiers** (`S1` 1 KB → `S5` 17 MB / 115K-row SQLite + 12-page OAuth API + 2.30 MB JSONL) using identical prompts and `PolicyGate.safe_default()` ([full report](https://vasudevainamaha.github.io/mcp-code/guides/benchmarks/) · [`examples/scale_benchmark/`](https://github.com/VasuDevAiNamaha/mcp-code/tree/main/examples/scale_benchmark)):

| Tier | Workload | Raw MCP + Separate Python | **`mcp-code`** (Python → Broker → MCP) | Token Savings |
| :--- | :--- | ---: | ---: | ---: |
| **S1** | ~1 KB pure SQL *(control)* | `7,028` tok · 3t · 36.7s | `11,049` tok · 3t · **31.2s** | +57% *(control)* |
| **S2** | 758 rows → p95/p99, stddev, Pearson *r* | `116,459` tok · 9t · 46.6s | **`18,448` tok** · **4t** · **31.6s** | **-84.2% (6.3×)** |
| **S3** | 12-page OAuth API × 80K SQLite join | `1,274,999` tok · 9t · 107.4s | **`25,365` tok** · **4t** · **31.3s** | **-98.0% (50.3×)** |
| **S4** | 2.30 MB (12K JSONL) × 115K SQLite join | `9,105,436` tok\* · 10t · 122.4s | **`14,210` tok** · **3t** · **41.9s** | **-99.84% (640.8×)** |
| **S5** | 3 MCPs + 6 guarded OAuth writes + safety | `34,789` tok · 8t · 31.6s | **`22,686` tok** · **5t** · 34.8s | **-34.8% (1.5×)** |
| **Total** | **`S1`–`S5` (`5/5` PASS)** | **`10,538,711` tok** · 39t · `344.6s` | **`91,758` tok** · **19t** · **`170.8s`** | **-99.13% (114.9×) · 2.02× faster** |

> **Break-even:** Direct MCP is slightly lighter for tiny single-call lookups (`S1`, < 2 KB). For pagination, stats, joins, logs, or batch mutations, `mcp-code` keeps context flat (~14K–25K tokens). *(On `S4`, Arm 2 only marked `PASS*` by escaping its local temp dir to read host files while burning 9.11M tokens; `mcp-code` solved it in 2 scripts / 14.2K tokens with stripped env.)*

---

## Installation

- **Core (`Python 3.10+`):** `pip install mcp-code` or `uv add mcp-code`
- **Framework extras (`Python 3.11+`):**

| Framework | Install Command | Integration |
| :--- | :--- | :--- |
| **LangGraph / LangChain** | `pip install "mcp-code[langgraph]"` | `MCPCodeLangGraph` (`ToolMessage` artifacts or `Command` routing) |
| **LangChain DeepAgents** | `pip install "mcp-code[deepagents]"` | `MCPCodeDeepAgent` (`SandboxBackendProtocol` wrapper + `/mcp/API.py`) |
| **Google ADK** | `pip install "mcp-code[google-adk]"` | `MCPCodeADK` (`BaseCodeExecutor` + session state/artifact sync) |
| **CrewAI** | `pip install "mcp-code[crewai]"` | `MCPCodeCrewAI` (`BaseTool` + pluggable sandbox) |

---

## <img src="docs/assets/icons/layers.svg" width="20" height="20" align="absmiddle" alt="" /> Quickstart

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

### 2. What Agent-Written Python Looks Like

Real pattern generated by live agents on the scale benchmark — paginating an OAuth MCP API, joining with an 80K-row SQLite MCP, and returning only the summary to the LLM:

```python
import json
from collections import defaultdict

# 1. Paginate host-authenticated OAuth MCP (OAuth token never enters sandbox)
active = []
for status in ("open", "under_review"):
    cursor = None
    while True:
        page = payments_api.list_disputes(status=status, cursor=cursor, page_size=25).unwrap()
        active.extend(page["disputes"])
        cursor = page.get("nextCursor")
        if not cursor:
            break

# Checkpoint full records to scratch_dir (stays off LLM context)
(scratch_dir / "active_disputes.json").write_text(json.dumps(active), encoding="utf-8")

# 2. Join only those order IDs against the SQLite warehouse MCP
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

### 3. Direct Developer Usage (Without an LLM)

```python
from mcp_code import CacheMiddleware, MCPRegistry, PolicyGate, ToolCaller

with MCPRegistry.from_config("mcp.json", middlewares=[CacheMiddleware()]) as registry:
    deepwiki = registry.connector("deepwiki")

    # snake_case methods & kwargs map automatically to the server's tool schema
    toc = deepwiki.read_wiki_structure(repo_name="modelcontextprotocol/python-sdk").unwrap()

    # Composable fluent pipelines: retry, stream to disk, parallel batching, dry-run
    res = (
        ToolCaller(deepwiki)
        .retry(attempts=3)
        .save_to_file("scratch/sdk_overview.json")(
            "ask_wiki_question",
            {
                "repoName": "modelcontextprotocol/python-sdk",
                "question": "How does Streamable HTTP transport work?",
            },
        )
    )

    # Bounded parallel batching as a standard Python iterable
    batch = ToolCaller(
        atlassian,
        [("getJiraTicket", {"issueKey": k}) for k in ("ENG-101", "ENG-102", "ENG-103")],
    ).save_to_file("scratch/tickets.jsonl", format="jsonl", append=True)
    for item in batch.parallel(max_concurrency=4):
        if item.ok:
            print(item.data["summary"])

    # Enforce read-only / budget policies or preview mutations safely
    safe = atlassian.with_policy(PolicyGate.read_only(max_calls=25))
    preview = atlassian.dry_run().delete_jira_ticket(issue_key="ENG-42").unwrap()
```

---

## <img src="docs/assets/icons/plug.svg" width="20" height="20" align="absmiddle" alt="" /> Agent Framework Integrations

Every adapter enables `PolicyGate.safe_default()`, `SubprocessSandbox()`, `CacheMiddleware` (`cache=True`), and **automatic API prompt deduplication** out of the box.

### LangGraph & LangChain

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

### LangChain DeepAgents

```python
from deepagents import create_deep_agent
from deepagents.backends import LocalShellBackend
from mcp_code.adapters import MCPCodeDeepAgent

mcp_da = MCPCodeDeepAgent.from_config("mcp.json")
agent = create_deep_agent(
    model="anthropic:claude-sonnet-4-5",
    backend=mcp_da.wrap_backend(LocalShellBackend(root_dir="./workspace", inherit_env=True)),
    system_prompt=mcp_da.system_prompt("Triage Sprint 14 blockers."),
)
```

### Google ADK

```python
from google.adk.agents import LlmAgent
from mcp_code.adapters import MCPCodeADK

mcp_adk = MCPCodeADK.from_config("mcp.json")
agent = LlmAgent(
    name="ops_agent",
    model="gemini-2.5-flash",
    instruction=mcp_adk.instruction("Triage Sprint 14 blockers and correlate GitHub PRs."),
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

---

## <img src="docs/assets/icons/shield.svg" width="20" height="20" align="absmiddle" alt="" /> Authentication & Zero-Secret Security

`mcp-code` delegates all real MCP transport and per-request auth to your host's official `mcp>=2.3` SDK client — **tokens never enter the sandbox**:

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

- **Static Bearer / API Key (`mcp.json`):** `"headers": {"Authorization": "Bearer ${TOKEN}"}` expands on the host into `create_mcp_http_client(headers=...)` and attaches to every outgoing request.
- **Full OAuth 2.1 + PKCE + Auto-Refresh:** Pass `mcp.client.auth.OAuthClientProvider` into `create_mcp_http_client(auth=oauth)` → `streamable_http_client(url, http_client=...)` → `MCPRegistry().add("payments", transport)`.
- **Custom Dynamic Per-Request Auth:** Subclass `httpx2.Auth` and pass `create_mcp_http_client(auth=DynamicBearerAuth(...))` to inject short-lived JWT/STS/Vault tokens per request.
- **Local `stdio` Servers:** Pass secrets via `mcp.json` `"env"` or `StdioServerParameters(env=...)` — isolated strictly to the host-spawned MCP child process.

Read the full [**Authentication & Zero-Secret Security Guide**](https://vasudevainamaha.github.io/mcp-code/guides/authentication/) and runnable [`08_authenticated_mcp_oauth.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/08_authenticated_mcp_oauth.py).

---

## Documentation

Full guides, benchmarks, auth patterns, and best practices at **[https://vasudevainamaha.github.io/mcp-code/](https://vasudevainamaha.github.io/mcp-code/)**:

| Guide | What You'll Learn |
| :--- | :--- |
| [**Getting Started**](https://vasudevainamaha.github.io/mcp-code/getting-started/) | Installation, `mcp.json` setup, `connect()`, and lifecycle management |
| [**Benchmarks & Scaling**](https://vasudevainamaha.github.io/mcp-code/guides/benchmarks/) | Full `S1`–`S5` scale curve, Arm 2 vs. Arm 3 metrics, verbatim agent scripts, and break-even |
| [**Authentication & Security**](https://vasudevainamaha.github.io/mcp-code/guides/authentication/) | Two-hop zero-secret bridge, OAuth 2.1 `OAuthClientProvider`, `httpx2.Auth`, `stdio` isolation, multi-tenancy |
| [**Best Practices & Lessons Learned**](https://vasudevainamaha.github.io/mcp-code/guides/best-practices/) | Practical engineering lessons from live LLM runs (`outputSchema`, caching, `scratch_dir`, policies) |
| [**ToolCaller, Connector & Middleware**](https://vasudevainamaha.github.io/mcp-code/guides/tool-caller/) | Fluent pipelines, `ToolResult[T]`, `CacheMiddleware`, retries, file sinks, batching, pagination |
| [**Host Broker, Sandboxes & Context**](https://vasudevainamaha.github.io/mcp-code/guides/context-and-sandboxes/) | `MCPHostBroker`, `SubprocessSandbox`, `DockerSandbox`, `AgentContext`, `ContextBudgetGuard` |
| [**Agent SDK Integrations**](https://vasudevainamaha.github.io/mcp-code/guides/sdk-integrations/) | Deep-dive setup for LangGraph, DeepAgents, Google ADK, CrewAI, and custom loops |
| [**Extensibility**](https://vasudevainamaha.github.io/mcp-code/guides/extensibility/) | Custom backends, middleware, `PolicyGate.check`, sandboxes, guards, and renderers |
| [**Releases**](https://vasudevainamaha.github.io/mcp-code/releases/) | Release highlights and upgrade notes |

---

## Examples

Runnable scripts live in [`examples/`](https://github.com/VasuDevAiNamaha/mcp-code/tree/main/examples):

| Example | Description |
| :--- | :--- |
| [`01_standalone_python.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/01_standalone_python.py) | Direct Python SDK (`Connector`, `ToolCaller`, `CacheMiddleware`, file sinks, parallelism, pagination, `PolicyGate`) |
| [`02_langgraph_agent.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/02_langgraph_agent.py) | LangChain `create_agent` & LangGraph `StateGraph` integration |
| [`03_google_adk_agent.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/03_google_adk_agent.py) | Google ADK `LlmAgent` with native `BaseCodeExecutor` |
| [`04_deepagents_agent.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/04_deepagents_agent.py) | DeepAgents `LocalShellBackend` wrapped with `MCPCodeDeepAgent` |
| [`05_crewai_agent.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/05_crewai_agent.py) | CrewAI `Agent` integration |
| [`06_live_deepwiki_and_stdio.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/06_live_deepwiki_and_stdio.py) | Live cross-server orchestration with public DeepWiki HTTP MCP and a local stdio MCP server |
| [`07_real_llm_openrouter.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/07_real_llm_openrouter.py) | End-to-end live LLM agent using OpenRouter + DeepWiki + local stdio MCP |
| [`08_authenticated_mcp_oauth.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/08_authenticated_mcp_oauth.py) | Zero-secret host-side auth proof (OAuth stdio + `CacheMiddleware` hit telemetry) |
| [`scale_benchmark/`](https://github.com/VasuDevAiNamaha/mcp-code/tree/main/examples/scale_benchmark) | Reproducible `S1`–`S5` at-scale benchmark suite (17 MB SQLite + OAuth API + 2.30 MB JSONL) + compiled JSON |

---

## Contributing, Security & License

- **Contribute:** see [CONTRIBUTING.md](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/CONTRIBUTING.md) (`uv sync --all-groups && uv run ruff check . && uv run mypy && uv run pytest`).
- **Security:** report vulnerabilities via [SECURITY.md](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/SECURITY.md).
- **License:** [MIT](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/LICENSE).
