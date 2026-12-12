# `mcp-code`

**Let AI agents and developers call any Model Context Protocol (MCP) server directly from standard Python — cutting token usage by up to 99.8% on real data workloads while keeping every OAuth token and API secret strictly off the sandbox.**

Built directly on the official [`mcp>=2.3`](https://github.com/modelcontextprotocol/python-sdk) Python SDK, `mcp-code` turns any stdio or Streamable HTTP MCP server into a typed, live-discovered Python coding interface with host-side authentication, caching, policy guardrails, and native integrations for **LangGraph / LangChain**, **DeepAgents**, **Google ADK**, and **CrewAI**.

---

## Why `mcp-code`? Measured Results at Scale

Giving an agent raw MCP tools alongside a standalone `run_python` sandbox **does not solve context explosion** — MCP responses still have to pass through the LLM context window before Python can see them.

When Python inside the sandbox can call MCP servers directly through `mcp-code`'s zero-secret host broker (`S1` Small → `S5` XXL: 17 MB / 115K-row SQLite + 12-page OAuth API + 2.30 MB JSONL event stream):

| Workload Scale | Raw MCP + Separate Python (`mcp_plus_code`) | **`mcp-code`** (Python Calls MCP via Broker) | Impact |
| :--- | ---: | ---: | :--- |
| **S2 — Medium** (758 rows → p95/p99, stddev, Pearson *r*) | `116,459` tok · 9 turns · 46.6s | **`18,448` tok** · **4 turns** · **31.6s** | **-84.2% tokens (6.3× fewer)** |
| **S3 — Large** (12-page OAuth API × 80K SQLite join) | `1,274,999` tok · 9 turns · 107.4s | **`25,365` tok** · **4 turns** · **31.3s** | **-98.0% tokens (50.3× fewer)** |
| **S4 — XL** (2.30 MB / 12K JSONL × 115K SQLite join) | `9,105,436` tok\* · 10 turns · 122.4s | **`14,210` tok** · **3 turns** · **41.9s** | **-99.84% tokens (640.8× fewer)** |
| **S5 — XXL** (3 MCPs + 6 guarded OAuth writes + safety) | `34,789` tok · 8 turns · 31.6s | **`22,686` tok** · **5 turns** · 34.8s | **-34.8% tokens (1.5× fewer)** |
| **All 5 Scale Tiers (`S1`–`S5`)** | `10,538,711` tok · 39 turns · `344.6s` | **`91,758` tok · 19 turns · `170.8s`** | **-99.13% tokens (114.9× fewer) · 2.02× faster** |

> *Honest break-even:* For tiny single-call lookups (`S1`, ~1 KB), raw MCP is slightly lighter (`7,028` vs. `11,049` tokens). As soon as an agent paginates, joins servers, computes statistics, or filters logs/JSON, `mcp-code` keeps context flat (~11K–25K tokens) regardless of payload size. See the full [Benchmarks & Scaling Guide](guides/benchmarks.md).

---

## Core Architecture (Zero-Secret Two-Hop Bridge)

```mermaid
flowchart LR
    subgraph Host["Host Process (Your Application — Trusted)"]
        Reg["MCPRegistry\n(Official mcp>=2.3 SDK\nOAuth 2.1 · Bearer Headers · stdio env)"]
        MW["PolicyGate · CacheMiddleware · Trace\n(Call/Write Caps · Read Cache · Audit Log)"]
        Broker["MCPHostBroker\n(Loopback HTTP · Ephemeral Session Token)"]
        Reg --- MW --- Broker
    end

    Broker <-->|"MCP_CODE_BRIDGE_URL\nMCP_CODE_BRIDGE_TOKEN\n(ZERO MCP secrets in sandbox)"| Sandbox

    subgraph Sandbox["Isolated Sandbox (Subprocess / Docker / DeepAgents / ADK)"]
        Code["Agent Python Script\nsqlite.execute_query(...).unwrap()\npayments_api.list_disputes(...).unwrap()"]
        Guard["AgentContext & ContextBudgetGuard\n(Compact result to LLM · Full data on disk)"]
        Code --> Guard
    end

    Broker -->|"Official mcp.Client\n(Attaches real OAuth/Bearer/stdio auth)"| MCPs["Any MCP Server\nSQLite · OAuth APIs · DeepWiki · GitHub · Jira"]
```

---

## What Makes `mcp-code` Different

- **Zero Context Explosion at Scale** — Filter 12,000-line logs, paginate 12 API pages, join 115K SQL rows, and run `statistics`/`numpy`/`collections.Counter` in Python before returning a tiny verified JSON summary to the LLM (**98.6% average raw-to-LLM compression**).
- **Zero-Secret Host-Side Auth** — Full support for static Bearer headers, `mcp.client.auth.OAuthClientProvider` (OAuth 2.1 + PKCE + auto-refresh), custom `httpx2.Auth`, and host-isolated `stdio` env vars. Sandboxed scripts **never** see tokens or `mcp.json`.
- **MCP 2.3 Typed `ToolResult[T]` Discovery** — Live introspection unwraps MCP 2.3 `outputSchema` into concrete `ToolResult[str]`, `ToolResult[list[dict[str, Any]]]`, and field shapes right inside rendered Python classes — eliminating wasted Turn-1 schema guessing.
- **Host-Side Caching & Policy Rails** — Built-in `CacheMiddleware` deduplicates repeated read-only calls across agent turns (and auto-invalidates on writes), while `PolicyGate` enforces call/write budgets and blocks `[DESTRUCTIVE]` tools on the host.
- **Drop-In Agent Framework Adapters** — First-class integrations for **LangGraph / LangChain**, **LangChain DeepAgents**, **Google ADK**, and **CrewAI**, with automatic prompt API deduplication.

---

## Common Use Cases

| Use Case | How `mcp-code` Helps |
| :--- | :--- |
| **Data & BI Agents (SQL + Python Stats)** | Pull hundreds or thousands of rows via SQL/warehouse MCPs and compute exact percentiles, standard deviations, regressions, or charts in Python without stuffing rows into LLM tokens. |
| **Multi-Server Ops & Incident Triage** | Join paginated Jira/Linear tickets, GitHub PRs, and multi-megabyte log streams inside a single Python script in 1–2 LLM turns. |
| **Authenticated Enterprise Actions** | Give agents access to OAuth-protected Stripe/Payments/CRM/GitHub MCPs with strict host-side `PolicyGate` write caps and zero credential exposure to generated code. |
| **Human-Authored Automation Scripts** | Use `MCPRegistry`, `Connector`, and fluent `ToolCaller` chains (`.retry()`, `.parallel()`, `.paginate()`, `.save_to_file()`, `.dry_run()`) to script any MCP server cleanly without an LLM. |

[Get Started →](getting-started.md){ .md-button .md-button--primary }
[View Benchmarks →](guides/benchmarks.md){ .md-button }
[Authentication Architecture →](guides/authentication.md){ .md-button }
[Best Practices →](guides/best-practices.md){ .md-button }
