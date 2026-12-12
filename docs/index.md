# `mcp-code`

<img src="assets/mcp-code-icon.svg" alt="mcp-code" width="76" height="76" />

**Call any Model Context Protocol (MCP) server directly from Python — cut agent tokens up to 99.8% at scale with zero secrets in the sandbox.**

Built on the official [`mcp>=2.3`](https://github.com/modelcontextprotocol/python-sdk) Python SDK, `mcp-code` turns any `stdio` or Streamable HTTP MCP server into a typed Python interface with host-side authentication, read caching, policy guardrails, and native adapters for **LangGraph**, **DeepAgents**, **Google ADK**, and **CrewAI**.

---

## Performance at Scale

Standard MCP tool calling — even alongside a separate `run_python` sandbox — pushes every database row, API page, and log file through the LLM context window. When sandboxed Python calls MCP servers directly through `mcp-code`'s host broker:

| Workload | Raw MCP + Separate Python | **`mcp-code`** (Python → Broker → MCP) | Token Reduction |
| :--- | ---: | ---: | :--- |
| **Statistical analytics** *(758 rows → percentiles & correlation)* | `116,459` tok · 46.6s | **`18,448` tok** · **31.6s** | **-84.2% (6.3× fewer)** |
| **Paginated OAuth API + SQL join** *(12 pages × 80K rows)* | `1,274,999` tok · 107.4s | **`25,365` tok** · **31.3s** | **-98.0% (50.3× fewer)** |
| **Large log stream + SQL join** *(2.3 MB / 12K JSONL lines)* | `9,105,436` tok · 122.4s | **`14,210` tok** · **41.9s** | **-99.84% (640.8× fewer)** |
| **Multi-server risk workflow** *(3 MCPs + 6 guarded OAuth writes)* | `34,789` tok · 31.6s | **`22,686` tok** · 34.8s | **-34.8% (1.5× fewer)** |
| **Total (all 5 workloads incl. 1 KB SQL control)** | `10,538,711` tok · `344.6s` | **`91,758` tok · `170.8s`** | **-99.13% (114.9× fewer) · 2.02× faster** |

> *Break-even:* For tiny single-call lookups (< 2 KB), direct MCP is slightly lighter (`7,028` vs. `11,049` tokens). For pagination, cross-server joins, statistics, or multi-MB streams, `mcp-code` keeps context flat (~14K–25K tokens). See [Scaling Benchmarks](guides/benchmarks.md).

---

## Core Architecture

```mermaid
flowchart LR
    subgraph Sandbox["Isolated Sandbox"]
        direction TB
        Code["Agent Python Script<br/>Stripped env, zero MCP secrets"]
        Guard["AgentContext &amp; Budget Guard<br/>Compact result to LLM"]
        Code --> Guard
    end

    subgraph Host["Trusted Host Process"]
        direction TB
        Broker["MCPHostBroker<br/>Loopback HTTP Bridge"]
        MW["PolicyGate, Cache &amp; Trace<br/>Budgets, Read Cache, Audit"]
        Reg["MCPRegistry &amp; mcp.Client<br/>OAuth 2.1, Bearer, stdio env"]
        Broker --> MW
        MW --> Reg
    end

    MCPs["Any MCP Server<br/>SQLite, OAuth APIs, DeepWiki, GitHub"]

    Code <-->|"Ephemeral session token only"| Broker
    Reg -->|"Real OAuth, Bearer, or stdio auth"| MCPs
```

---

## Core Capabilities

- **Zero Context Explosion** — Filter 12,000-line logs, paginate APIs, join SQL warehouses, and run Python statistics before returning a compact JSON summary (**98.6% average raw-to-LLM payload compression**).
- **Zero-Secret Host Authentication** — Supports static Bearer headers, `OAuthClientProvider` (OAuth 2.1 + PKCE + auto-refresh), custom `httpx2.Auth`, and host-isolated `stdio` env vars. Sandboxed scripts never see credentials.
- **Typed MCP 2.3 Discovery (`ToolResult[T]`)** — Introspects live server schemas into typed Python methods (`ToolResult[str]`, `ToolResult[list[dict[str, Any]]]`, nested field keys) so agents write working code on the first turn.
- **Composable Middleware & Caching** — Built-in `CacheMiddleware` (LRU + TTL with write invalidation), `PolicyGate` budgets & destructive blocks, `Trace` audit logs, `Retry`, `FileSink`, `Transform`, and `DryRun`.
- **Native Agent Framework Adapters** — First-class integrations for **LangGraph / LangChain**, **DeepAgents**, **Google ADK**, and **CrewAI**.

[Get Started →](getting-started.md){ .md-button .md-button--primary }
[Middleware & Caching →](guides/middleware.md){ .md-button }
[Authentication →](guides/authentication.md){ .md-button }
[Scaling Benchmarks →](guides/benchmarks.md){ .md-button }
