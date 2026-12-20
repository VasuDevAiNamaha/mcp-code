![mcp-code](assets/mcp-code-logo-light.svg#only-light){ width="160" }
![mcp-code](assets/mcp-code-logo-dark.svg#only-dark){ width="160" }

**Execute typed MCP tool calls directly from sandboxed Python — with host-side authentication, policy guardrails, and native agent framework adapters.**

Built on the official [`mcp>=2.3`](https://github.com/modelcontextprotocol/python-sdk) Python SDK, `mcp-code` turns any `stdio` or Streamable HTTP MCP server into a typed Python interface with pluggable sandboxes (`MontySandbox`, hardened `DockerSandbox`, `SubprocessSandbox`, `InProcessSandbox`), BM25/regex tool search, host-side caching, policy guardrails, and native integrations for **LangGraph**, **DeepAgents**, **Google ADK**, and **CrewAI**.

---

## Pluggable Sandboxes

| Sandbox | Isolation Model | Filesystem & Network | Best For |
| :--- | :--- | :--- | :--- |
| **`MontySandbox`** *(extra)* | Rust pure-Python VM (`pydantic-monty`) | Zero FS, zero network, memory & recursion limits | Untrusted prompts, pure-Python transforms, sub-ms startup |
| **`DockerSandbox`** | Hardened container (`--cap-drop=ALL`, `--read-only`, non-root, `--pids-limit`) | Read-only root + bounded `/tmp`; `--network=none` over Unix socket on POSIX | Full Python ecosystem under container isolation |
| **`SubprocessSandbox`** | Isolated child process | Stripped env (`DEFAULT_ENV_ALLOWLIST`), attempt-scoped scratch dir | Default local/CI workflows with zero host secret leakage |
| **`InProcessSandbox`** | Daemon thread + `ContextVar` scope | Host process (bounded by `timeout_seconds`) | Trusted scripts and fast unit tests |

---

## Core Architecture

```mermaid
flowchart LR
    subgraph Sandbox["Isolated Sandbox (Monty / Docker / Subprocess)"]
        direction TB
        Code["Agent Python Script<br/>Stripped env, zero MCP secrets"]
        Guard["AgentContext &amp; Budget Guard<br/>Bounded stdout/stderr &amp; artifacts"]
        Code --> Guard
    end

    subgraph Host["Trusted Host Process"]
        direction TB
        Broker["MCPHostBroker<br/>HTTP/1.1 Keep-Alive or AF_UNIX"]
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

- **Host-Side Authentication & Isolation** — Supports static Bearer headers, `OAuthClientProvider` (OAuth 2.1 + PKCE + auto-refresh), custom `httpx2.Auth`, and host-isolated `stdio` env vars. Sandboxed scripts never see credentials.
- **Typed MCP 2.3 Discovery & BM25 Tool Search** — Introspects live server schemas into `ToolResult[T]` Python methods, with zero-dependency `BM25ToolSearcher` (`search_mcp_tools` / `regex:` mode) for large 100–1,000+ tool catalogs.
- **High-Throughput Bridge** — Persistent HTTP/1.1 keep-alive connection pooling, large-payload wire deduplication, request size caps (`413`), and optional `AF_UNIX` Unix-domain sockets.
- **Composable Middleware & Caching** — Built-in `CacheMiddleware` (LRU + TTL with write invalidation), `PolicyGate` budgets & glob rules, `Trace` audit logs, `Retry`, `FileSink`, `Transform`, and `DryRun`.
- **Native Agent Framework Adapters** — Drop-in integrations for **LangGraph / LangChain**, **DeepAgents**, **Google ADK**, and **CrewAI**.

[Get Started →](getting-started.md){ .md-button .md-button--primary }
[Middleware & Caching →](guides/middleware.md){ .md-button }
[Authentication →](guides/authentication.md){ .md-button }
[Scaling Benchmarks →](guides/benchmarks.md){ .md-button }
