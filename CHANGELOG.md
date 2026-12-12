# Changelog

All notable changes to **`mcp-code`** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-12-12

Initial public alpha release of **`mcp-code`** — turn any Model Context Protocol (MCP)
server into a composable, idiomatic Python coding interface built directly on the
official base `mcp>=2.3` SDK.

### Highlights
- **Zero FastMCP Lock-In:** Built directly on the official `mcp` Python SDK (`Client`, `StdioServerParameters`, Streamable HTTP, and in-process `MCPServer`), with `MCPRegistry.from_config("mcp.json")` and `${VAR}` / `${VAR:-default}` env expansion.
- **Idiomatic Composable Python Primitives:**
  - `Connector` — dynamic method proxy (`atlassian.get_jira_ticket(issue_key="ENG-42")`) with automatic `snake_case` ↔ `camelCase` mapping, smart JSON unwrapping for `TextContent` responses, and typo suggestions.
  - `ToolCaller` — single calls, lazy & parallel batches (`for r in caller.parallel(4):`), cursor auto-pagination (`.paginate(...)`), and fluent immutable `PipelineMixin` chains.
  - Built-in `Middleware` — `FileSink` (`.save_to_file()` for `json`/`jsonl`/`text`), `Retry`, `Transform`, `Trace`, `DryRun`, and `PolicyGate` (`safe_default()`, `read_only()`, `unrestricted()`).
- **Live Python Class Rendering (Zero Stub Files):** `PythonClassRenderer` (`render_connector_class`, `render_registry_api`) dynamically renders connected MCP servers as typed Python `class` definitions (`Literal[...]`, `$ref` resolution, safety tags, return field hints) for LLM prompts and tool descriptions.
- **Zero-Secret Host Broker & Pluggable Sandboxes:**
  - `MCPHostBroker` + stdlib-only `BridgeBackend` + 1-line `from mcp_code import connect` inside any sandboxed script—credentials, `PolicyGate`, and `Trace` never leave the host.
  - Pluggable `BaseSandbox` layer with `SubprocessSandbox`, `DockerSandbox`, and `InProcessSandbox`.
- **Agent Loop Context Engineering:** `AgentContext` (`return_result`, `register_artifact`, `set_state`, `set_control`), `ExecutionEnvelope`, and `ContextBudgetGuard` (automatic offloading of oversized outputs to disk with bounded previews).
- **Dedicated Per-SDK Integrations (`BaseSDKIntegration`):**
  - `MCPCodeLangGraph` — LangChain `create_agent` & LangGraph `StateGraph` (`content_and_artifact` + `Command` routing).
  - `MCPCodeDeepAgent` — `wrap_backend()` wraps DeepAgents' native `SandboxBackendProtocol` + virtual `/mcp/API.py`.
  - `MCPCodeADK` — `code_executor()` subclasses Google ADK's native `BaseCodeExecutor` + ADK function tools.
  - `MCPCodeCrewAI` — CrewAI `BaseTool` + `Agent` backed by pluggable `Sandbox` + `MCPHostBroker`.
  - All SDK classes support 1-line `from_config("mcp.json")`, work with or without `with`, and clean up automatically via `weakref.finalize`.
- **Examples & Verification:** 6 runnable examples including a live cross-MCP demo against public DeepWiki HTTP MCP (`https://mcp.deepwiki.com/mcp`) and a local stdio MCP subprocess; 33 tests passing under `mypy --strict` and `ruff`.

[Unreleased]: https://github.com/VasuDevAiNamaha/mcp-code/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/VasuDevAiNamaha/mcp-code/releases/tag/v0.1.0
