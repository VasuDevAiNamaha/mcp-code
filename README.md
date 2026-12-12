<div align="center">

# `mcp-code`

### Let AI agents and Python code call any MCP server directly — cutting token usage up to 99.8% at scale with zero-secret host-side authentication.

[![PyPI](https://img.shields.io/pypi/v/mcp-code.svg?color=blue)](https://pypi.org/project/mcp-code/)
[![Python](https://img.shields.io/pypi/pyversions/mcp-code.svg)](https://pypi.org/project/mcp-code/)
[![CI](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/ci.yml/badge.svg)](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/ci.yml)
[![Docs](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/docs.yml/badge.svg)](https://vasudevainamaha.github.io/mcp-code/)
[![CodeQL](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/codeql.yml/badge.svg)](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/LICENSE)

[**Documentation**](https://vasudevainamaha.github.io/mcp-code/) · [**Benchmarks**](#why-mcp-code-proven-at-scale) · [**Authentication & Security**](#authentication--zero-secret-security) · [**Quickstart**](#quickstart) · [**Agent Frameworks**](#agent-framework-integrations) · [**Examples**](https://github.com/VasuDevAiNamaha/mcp-code/tree/main/examples)

</div>

---

## Why `mcp-code`? Proven at Scale

Giving an AI agent **raw MCP tools + a separate `run_python` sandbox** still pushes every database result, API page, and log file through the LLM context window first.

With **`mcp-code`**, your agent writes normal Python inside an isolated sandbox that **calls any connected MCP server directly through a zero-secret host broker** — paginating APIs, joining SQL tables, and parsing multi-megabyte streams in Python before returning a tiny verified summary to the model.

### At-Scale Benchmark (`S1` Small → `S5` XXL: 17 MB / 115K-Row SQLite + 12-Page OAuth API + 2.30 MB JSONL)

Evaluated with `langchain.agents.create_agent`, identical neutral system prompt, `PolicyGate.safe_default()`, and `meta/muse-ember-1.1:free` ([full methodology & compiled JSON](https://vasudevainamaha.github.io/mcp-code/guides/benchmarks/) · [`examples/scale_benchmark/`](https://github.com/VasuDevAiNamaha/mcp-code/tree/main/examples/scale_benchmark)):

| Scale Tier | Workload | Raw MCP + Separate Python (`mcp_plus_code`) | **`mcp-code`** (Python Calls MCP via Broker) | Savings |
| :--- | :--- | :--- | :--- | ---: |
| **S1 — Small** | ~1 KB, pure SQL control | PASS · 3t · **7,028 tok** · 36.7s | PASS · 3t · 11,049 tok · **31.2s** | +57.2% *(1 KB control)* |
| **S2 — Medium** | 758 rows → p50/p95/p99, stddev, Pearson *r* | PASS · 9t · 116,459 tok · 46.6s | **PASS · 4t · 18,448 tok · 31.6s** | **-84.2% (6.3× fewer)** |
| **S3 — Large** | 12-page OAuth API × 80K SQLite join | PASS · 9t · 1,274,999 tok · 107.4s | **PASS · 4t · 25,365 tok · 31.3s** | **-98.0% (50.3× fewer)** |
| **S4 — XL** | 2.30 MB / 12K JSONL × 115K SQLite join | PASS\* · 10t · 9,105,436 tok · 122.4s | **PASS · 3t · 14,210 tok · 41.9s** | **-99.84% (640.8× fewer)** |
| **S5 — XXL** | 3 MCPs + 6 guarded OAuth writes + safety | PASS · 8t · 34,789 tok · 31.6s | **PASS · 5t · 22,686 tok · 34.8s** | **-34.8% (1.5× fewer)** |
| **TOTAL (`S1`–`S5`)** | **All 5 scale tiers** | `5/5*` · 39 turns · **`10,538,711` tok** · `344.6s` | **`5/5` · 19 turns · `91,758` tok · `170.8s`** | **-99.13% (114.9× fewer) · 2.02× faster** |

- **98.6% context compression:** Across `S1`–`S5`, `mcp-code` processed **`2.62M` raw MCP characters** inside Python while sending only **`36.5K` characters** to the LLM (**100% first-try script success**).
- **No sandbox bypasses:** On `S4`, Arm 2 only marked `PASS*` by escaping its local temp dir to read host files behind the MCP server's back while burning **9.11M tokens** (and failed outright in the 3-arm baseline). `mcp-code` solved `S4` cleanly in **2 scripts / 14,210 tokens** with zero credential or host-file exposure.
- **Honest break-even:** Keep direct MCP for tiny single-call lookups (< 2 KB). Use `mcp-code` whenever agents paginate, filter logs/JSON, join multiple servers, compute statistics, or run guarded batch writes.

---

## Overview & Key Features

Built directly on the official [Model Context Protocol (MCP) Python SDK](https://github.com/modelcontextprotocol/python-sdk) (`mcp>=2.3`), `mcp-code` gives both **AI agents** and **Python developers** a clean, typed, composable interface over any local `stdio` or remote Streamable HTTP MCP server:

- **Typed MCP 2.3 Live API Discovery (`ToolResult[T]`)** — Connected MCP servers are introspected at runtime and rendered as typed Python classes with parameter types, `Literal[...]` enums, `[read-only]` / `[DESTRUCTIVE]` tags, and unwrapped MCP 2.3 `outputSchema` return types (`ToolResult[str]`, `ToolResult[list[dict[str, Any]]]`, nested field keys) — eliminating wasted exploration turns.
- **Zero-Secret Host-Side Authentication** — Delegates real MCP auth (static Bearer headers, OAuth 2.1 `OAuthClientProvider` with PKCE & auto-refresh, dynamic `httpx2.Auth`, or host-isolated `stdio` env vars) to your trusted host's `mcp.Client`. Sandboxed scripts **never** see tokens or `mcp.json`.
- **Host-Side Caching, Policies & Audit Logs** — Built-in `CacheMiddleware` deduplicates read-only calls across turns (auto-invalidating on writes), `PolicyGate` caps calls/writes and blocks destructive tools authoritatively, and `Trace` records every call including blocked `PolicyViolation` attempts.
- **Standard Python Execution + Composable `ToolCaller`** — Agents write idiomatic Python (`collections.Counter`, `while cursor:`, `scratch_dir`, `ctx.return_result(...)`); developers can also chain `.retry()`, `.save_to_file()`, `.parallel()`, `.paginate()`, `.transform()`, and `.dry_run()`.
- **Multi-Channel Context Control** — `AgentContext` and `ContextBudgetGuard` keep large payloads on disk as artifacts while returning compact summaries to the model.
- **Native Agent Framework Integrations** — First-class adapters for **LangGraph / LangChain**, **LangChain DeepAgents**, **Google ADK**, and **CrewAI** with automatic API prompt deduplication.

---

## Installation

### Requirements

- **Core package:** Python `3.10+` (`mcp>=2.3`, `typing-extensions>=4.12`)
- **Optional agent framework extras:** Python `3.11+`

```bash
pip install mcp-code
# or with uv
uv add mcp-code
```

### Optional Framework Extras

| Framework | Install Command | What It Provides |
| :--- | :--- | :--- |
| **LangGraph & LangChain** | `pip install "mcp-code[langgraph]"` | `MCPCodeLangGraph` tools (`ToolMessage` artifacts or `Command` routing) & deduplicated prompts |
| **LangChain DeepAgents** | `pip install "mcp-code[deepagents]"` | `MCPCodeDeepAgent` native `SandboxBackendProtocol` wrapper (`LocalShellBackend`, containers) + Windows path normalization |
| **Google ADK** | `pip install "mcp-code[google-adk]"` | `MCPCodeADK` native `BaseCodeExecutor` & function tools with session state/artifact sync |
| **CrewAI** | `pip install "mcp-code[crewai]"` | `MCPCodeCrewAI` `BaseTool` integration & pluggable sandbox support |

---

## Quickstart

### 1. Configure Your MCP Servers (`mcp.json`)

Supports standard `mcp.json` (remote Streamable HTTP + local `stdio`) with host-only `${VAR}` and `${VAR:-default}` expansion:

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

### 2. What Agent-Written Python Looks Like in `mcp-code`

Real pattern generated by live agents on our scale benchmark — paginating an OAuth-protected MCP API, joining with an 80K-row SQLite MCP, and returning only the compact summary to the LLM:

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

## Agent Framework Integrations

Every adapter enables `PolicyGate.safe_default()`, `SubprocessSandbox()`, `CacheMiddleware` (`cache=True`), and **automatic API prompt deduplication** out of the box. Use `with` for short-lived scripts, or keep an adapter alive in a web server and call `.close()` on shutdown.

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

Wraps DeepAgents' native `SandboxBackendProtocol` (`LocalShellBackend`, Docker, Modal, E2B) so built-in `write_file` and `execute` gain live MCP access plus a virtual `/mcp/API.py` reference:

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

## Authentication & Zero-Secret Security

How are auth tokens added to each MCP tool call under the hood? **`mcp-code` delegates all real MCP transport & token attachment to your trusted host's official `mcp>=2.3` SDK client — never inside the sandbox:**

```mermaid
flowchart LR
    subgraph Host["Trusted Host Process (Your Application)"]
        Reg["MCPRegistry\n(Official mcp.Client:\nOAuth 2.1 · Bearer Headers · httpx2.Auth · stdio env)"]
        MW["PolicyGate · CacheMiddleware · Trace\n(Call/Write Caps · Read Cache · Audit Log)"]
        Broker["MCPHostBroker\n(Loopback HTTP · Ephemeral Session Token)"]
        Reg --- MW --- Broker
    end

    Broker <-->|"MCP_CODE_BRIDGE_URL\nMCP_CODE_BRIDGE_TOKEN\n(ZERO MCP secrets in sandbox)"| Sandbox

    subgraph Sandbox["Isolated Sandbox (SubprocessSandbox / DockerSandbox)"]
        Code["Agent Python Script\n(Stripped env — no API keys, no OAuth tokens)"]
        Ctx["AgentContext & ContextBudgetGuard"]
        Code --> Ctx
    end

    Broker -->|"Official mcp.Client attaches\nAuthorization: Bearer / OAuth / stdio env"| MCPs["Any MCP Server\nOAuth APIs · SQLite · DeepWiki · GitHub"]
```

- **Static Bearer / API Key (`mcp.json`):** `"headers": {"Authorization": "Bearer ${TOKEN}"}` expands on the host into `create_mcp_http_client(headers=...)` and attaches to every outgoing HTTP request.
- **Full OAuth 2.1 + PKCE + Auto-Refresh:** Pass `mcp.client.auth.OAuthClientProvider` into `create_mcp_http_client(auth=oauth)` → `streamable_http_client(url, http_client=...)` → `MCPRegistry().add("payments", transport)`. The official `mcp` SDK injects fresh Bearer tokens on every request and handles `401` refreshes transparently.
- **Custom Dynamic Per-Request Auth:** Subclass `httpx2.Auth` and pass `create_mcp_http_client(auth=DynamicBearerAuth(...))` to inject short-lived JWT/STS/Vault tokens per request.
- **Local `stdio` Servers:** Pass credentials via `mcp.json` `"env"` or `StdioServerParameters(env=...)` — isolated strictly to the host-spawned MCP server process, never exposed to `SubprocessSandbox` (`DEFAULT_ENV_ALLOWLIST`) or `DockerSandbox`.

Read the full [**Authentication & Zero-Secret Security Guide**](https://vasudevainamaha.github.io/mcp-code/guides/authentication/) and runnable example [`08_authenticated_mcp_oauth.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/08_authenticated_mcp_oauth.py).

---

## Documentation

Full guides, benchmarks, auth patterns, best practices, and extension tutorials are published at **[https://vasudevainamaha.github.io/mcp-code/](https://vasudevainamaha.github.io/mcp-code/)**:

| Guide | What You'll Learn |
| :--- | :--- |
| [**Getting Started**](https://vasudevainamaha.github.io/mcp-code/getting-started/) | Installation, `mcp.json` setup, `connect()`, and lifecycle management |
| [**Benchmarks & Scaling**](https://vasudevainamaha.github.io/mcp-code/guides/benchmarks/) | Full `S1`–`S5` scale curve, Arm 2 vs. Arm 3 metrics, verbatim agent scripts, and break-even analysis |
| [**Authentication & Security**](https://vasudevainamaha.github.io/mcp-code/guides/authentication/) | Two-hop zero-secret bridge, OAuth 2.1 `OAuthClientProvider`, `httpx2.Auth`, `stdio` isolation, multi-tenancy |
| [**Best Practices & Lessons Learned**](https://vasudevainamaha.github.io/mcp-code/guides/best-practices/) | Practical engineering guidance from live LLM benchmarks (`outputSchema`, caching, `scratch_dir`, policies) |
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
| [`08_authenticated_mcp_oauth.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/08_authenticated_mcp_oauth.py) | Zero-secret host-side auth proof (OAuth stdio + Bearer HTTP + `OAuthClientProvider` / `httpx2.Auth` wiring) |
| [`scale_benchmark/`](https://github.com/VasuDevAiNamaha/mcp-code/tree/main/examples/scale_benchmark) | Reproducible `S1`–`S5` at-scale benchmark suite (17 MB SQLite + OAuth Payments API + 2.30 MB JSONL) + compiled results |

---

## Contributing & Development

Contributions are welcome! See [CONTRIBUTING.md](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/CONTRIBUTING.md).

```bash
git clone https://github.com/VasuDevAiNamaha/mcp-code.git
cd mcp-code
uv sync --all-groups
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest
uv run --group docs mkdocs serve   # Preview documentation site locally
```

## Security & License

- Security vulnerabilities: see [SECURITY.md](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/SECURITY.md).
- Released under the [MIT License](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/LICENSE).
