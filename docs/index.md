![mcp-code](assets/mcp-code-logo-light.svg#only-light){ width="160" }
![mcp-code](assets/mcp-code-logo-dark.svg#only-dark){ width="160" }

**Turn any MCP server into a typed, sandboxed Python coding interface — with host-side authentication, policy guardrails, native agent SDK adapters, and tiered DuckDB & Spark Connect data engines.**

Built on the official [`mcp>=2.3`](https://github.com/modelcontextprotocol/python-sdk) Python SDK (just 2 core runtime dependencies), `mcp-code` turns any `stdio` or Streamable HTTP MCP server into a typed Python interface with 4 pluggable sandboxes (`MontySandbox`, hardened `DockerSandbox`, `SubprocessSandbox`, `InProcessSandbox`), zero-dependency BM25/regex tool search, host-side caching, policy guardrails, tiered DuckDB & Spark Connect compute extensions, and native integrations for **LangGraph**, **DeepAgents**, **Google ADK**, and **CrewAI**.

---

## Core Architecture

```mermaid
flowchart LR
    subgraph Sandbox["Isolated Sandbox (Monty / Docker / Subprocess)"]
        direction TB
        Code["Agent Python Script<br/>Stripped env, zero MCP/cluster secrets"]
        Engine["Optional Compute Bindings<br/>db (DuckDB) / spark (zero-JVM)"]
        Guard["AgentContext &amp; Budget Guard<br/>Result, Artifacts, DataHandles, State"]
        Code --> Engine --> Guard
    end

    subgraph Host["Trusted Host Process"]
        direction TB
        Broker["MCPHostBroker<br/>HTTP/1.1 Keep-Alive or AF_UNIX"]
        MW["PolicyGate, Cache, SpillStore &amp; Trace<br/>Budgets, Read Cache, ZSTD Parquet Spill"]
        Reg["MCPRegistry &amp; mcp.Client<br/>OAuth 2.1, Bearer, stdio env"]
        SProxy["SparkConnectProxy &amp; SparkPolicyGate<br/>Read-only, No UDF, Collect Caps"]
        Broker --> MW --> Reg
    end

    MCPs["Any MCP Server<br/>OAuth APIs, SQLite, DeepWiki, GitHub"]
    Lake["Enterprise Lakehouse<br/>Databricks, EMR, Apache Spark 4.x"]

    Code <-->|"Ephemeral session token only"| Broker
    Engine <-->|"Ephemeral proxy token only"| SProxy
    Reg -->|"Real OAuth, Bearer, or stdio auth"| MCPs
    SProxy -->|"Host-only cluster credentials"| Lake
```

---

## Pluggable Sandboxes

| Sandbox | Isolation Model | Filesystem & Network | Best For |
| :--- | :--- | :--- | :--- |
| **`MontySandbox`** *(`[monty]`)* | Rust pure-Python VM (`pydantic-monty`) | Zero FS, zero network, memory & recursion limits | Untrusted prompts, pure-Python transforms, sub-ms startup |
| **`DockerSandbox`** | Hardened container (`--cap-drop=ALL`, `--read-only`, non-root, `--pids-limit`) | Read-only root + bounded `/tmp`; `--network=none` over `AF_UNIX` on POSIX | Full Python ecosystem (DuckDB, PySpark, pandas) under container isolation |
| **`SubprocessSandbox`** | Isolated child process | Stripped env (`DEFAULT_ENV_ALLOWLIST`), attempt-scoped scratch dir | Default local/CI workflows with zero host secret leakage |
| **`InProcessSandbox`** | Daemon thread + `ContextVar` scope | Host process (bounded by `timeout_seconds`) | Trusted scripts and fast unit tests |

---

## Tiered Data & Compute Extensions

| Scale | Engine | Extra | Summary |
| :--- | :--- | :--- | :--- |
| **1 MB – 50 GB** | **`DuckDBExtension`** | `pip install "mcp-code[data]"` | Spills oversized MCP payloads on the host to ZSTD Parquet (`ParquetSpillStore`); binds hardened `db` & `load_handle()` (plus row-capped `sql()` on `MontySandbox`). |
| **100 GB – PB** | **`SparkExtension`** | `pip install "mcp-code[spark]"` | Zero-JVM `pyspark-client` (~1.5 MB) routed through host `SparkConnectProxy` & `SparkPolicyGate` with Databricks, EMR, and Remote presets. |
| **Custom Engine** | **`BaseRuntimeExtension`** | Entry point `mcp_code.extensions` | Bring Snowpark, Trino, BigQuery, or custom enterprise contracts (`FileSink` writers, `ArtifactInspector`s, URI handle schemes). |

---

## Core Capabilities

- **Host-Side Authentication & Isolation** — Supports static Bearer headers, `OAuthClientProvider` (OAuth 2.1 + PKCE + auto-refresh), custom `httpx2.Auth`, host-isolated `stdio` env vars, and host-side Spark Connect cluster tokens. Sandboxed scripts never see credentials.
- **Typed MCP 2.3 Discovery & Auto-Progressive BM25 Search** — Introspects live server schemas into `ToolResult[T]` Python methods, automatically switching to `BM25ToolSearcher` (`search_mcp_tools` / `regex:` mode) when catalogs exceed 30 tools.
- **High-Throughput Bridge & Spill Plane** — Persistent HTTP/1.1 keep-alive connection pooling, large-payload wire deduplication, request size caps (`413`), optional `AF_UNIX` sockets, and automatic host-side spilling.
- **Composable Middleware & Caching** — Built-in `CacheMiddleware` (LRU + TTL with write invalidation), `PolicyGate` budgets & glob rules, `SpillMiddleware`, `Trace` audit logs, `Retry`, `FileSink`, `Transform`, and `DryRun`.
- **Native Agent Framework Adapters** — Drop-in integrations for **LangGraph / LangChain**, **DeepAgents**, **Google ADK**, and **CrewAI**.

[Get Started →](getting-started.md){ .md-button .md-button--primary }
[DuckDB & Spark Extensions →](guides/data-extensions.md){ .md-button }
[Agent Frameworks →](guides/sdk-integrations.md){ .md-button }
[Middleware & Caching →](guides/middleware.md){ .md-button }
[Authentication →](guides/authentication.md){ .md-button }
