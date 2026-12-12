# ⚡ `mcp-code`

**Turn any Model Context Protocol (MCP) server into a composable, idiomatic Python coding interface for AI agents and developers.**

Built directly on the official base `mcp>=2.3` Python SDK — zero FastMCP lock-in, zero static stub files on disk, and zero restricted mini-languages.

---

## Core Architecture

```mermaid
flowchart LR
    subgraph Host["Trusted Host Process"]
        Reg["MCPRegistry\n(Base `mcp` SDK + Secrets)"]
        Gate["PolicyGate + Trace"]
        Broker["MCPHostBroker\n(Loopback HTTP • Bearer Token)"]
        Reg --- Gate --- Broker
    end

    Broker <-->|"MCP_CODE_BRIDGE_URL\nMCP_CODE_BRIDGE_TOKEN"| Sandbox

    subgraph Sandbox["Any Sandbox or Agent SDK Runtime"]
        Code["Normal Python\nfrom mcp_code import connect, ToolCaller"]
        Guard["AgentContext + ContextBudgetGuard"]
        Code --> Guard
    end

    Broker -->|"stdio / Streamable HTTP"| MCPs["DeepWiki · Atlassian · GitHub · Local stdio"]
```

## Key Features

- **Real Python Execution** — agents write normal Python (`open()`, `pandas`, loops, async) instead of turn-by-turn JSON tool calls or crippled `call_tool()` subsets.
- **Live Python Class Rendering** — connected MCP servers are rendered on demand as typed Python `class` definitions (`Literal[...]`, defaults, `[read-only]` / `[DESTRUCTIVE]` tags, return field hints) with zero stale stub files.
- **Zero-Secret Host Bridge** — `MCPHostBroker` keeps OAuth tokens, API keys, `PolicyGate`, and `Trace` on the host; sandboxes only receive an ephemeral bearer token.
- **Native Per-SDK Integrations** — first-class classes for **LangGraph / LangChain `create_agent`**, **LangChain DeepAgents** (`SandboxBackendProtocol` wrapper), **Google ADK** (`BaseCodeExecutor`), and **CrewAI**.
- **SOLID Extensibility** — cleanly subclass `BaseBackend`, `BaseMiddleware`, `PolicyGate`, `Connector`, `ToolCaller`, `BaseSandbox`, `ContextBudgetGuard`, `PythonClassRenderer`, and `BaseSDKIntegration`.

[Get Started →](getting-started.md){ .md-button .md-button--primary }
[SDK Integrations →](guides/sdk-integrations.md){ .md-button }
