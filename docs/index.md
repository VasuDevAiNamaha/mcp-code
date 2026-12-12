# `mcp-code`

**A composable Python interface for calling Model Context Protocol (MCP) servers from code and AI agents.**

Built directly on the official `mcp>=2.3` Python SDK, `mcp-code` lets developers and code-writing AI agents interact with any stdio or Streamable HTTP MCP server using standard Python.

---

## Core Architecture

```mermaid
flowchart LR
    subgraph Host["Host Process (Your Application)"]
        Reg["MCPRegistry\n(Official MCP SDK + Credentials)"]
        Gate["PolicyGate & Trace"]
        Broker["MCPHostBroker\n(Loopback HTTP • Bearer Token)"]
        Reg --- Gate --- Broker
    end

    Broker <-->|"MCP_CODE_BRIDGE_URL\nMCP_CODE_BRIDGE_TOKEN"| Sandbox

    subgraph Sandbox["Isolated Sandbox Runtime"]
        Code["Standard Python\nfrom mcp_code import connect, ToolCaller"]
        Guard["AgentContext & ContextBudgetGuard"]
        Code --> Guard
    end

    Broker -->|"stdio / Streamable HTTP"| MCPs["DeepWiki · Atlassian · GitHub · Local Tools"]
```

## Key Features

- **Standard Python Execution** — Write normal Python (`open()`, `pandas`, loops, comprehensions, async) with connected MCP tools exposed as typed Python methods.
- **Live API Discovery** — Connected MCP servers are introspected at runtime and rendered as typed Python `class` definitions with `Literal[...]` enums, defaults, `[read-only]` / `[DESTRUCTIVE]` tags, and return field hints.
- **Zero-Secret Host Bridge** — `MCPHostBroker` keeps credentials, `PolicyGate` guardrails, and `Trace` audit logs in your host process; sandboxes receive only a scoped, ephemeral bearer token.
- **Native Agent Framework Integrations** — First-class integrations for **LangGraph / LangChain**, **LangChain DeepAgents** (`SandboxBackendProtocol` wrapper), **Google ADK** (`BaseCodeExecutor`), and **CrewAI**.
- **Extensible Architecture** — Cleanly subclass `BaseBackend`, `BaseMiddleware`, `PolicyGate`, `Connector`, `ToolCaller`, `BaseSandbox`, `ContextBudgetGuard`, `PythonClassRenderer`, and `BaseSDKIntegration`.

[Get Started →](getting-started.md){ .md-button .md-button--primary }
[SDK Integrations →](guides/sdk-integrations.md){ .md-button }
