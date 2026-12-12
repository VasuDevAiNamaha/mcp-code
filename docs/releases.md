# Releases

## `v0.1.0` — 2026-12-12

Initial public alpha release of **`mcp-code`** — built directly on the official base `mcp>=2.3` Python SDK.

### Highlights

- **Core SDK over Base `mcp`:** `MCPRegistry` (stdio, Streamable HTTP, in-process, `mcp.json` with `${VAR}` / `${VAR:-default}`), `Connector`, `ToolCaller` (iterable, parallel, paginated), and `PipelineMixin`.
- **Built-in Middleware & Policy Presets:** `FileSink` (`.save_to_file()`), `Retry`, `Transform`, `Trace`, `DryRun`, and `PolicyGate` (`safe_default()`, `read_only()`, `unrestricted()`).
- **Live Python Class Renderer:** `PythonClassRenderer` renders connected MCP tools live as typed Python classes — zero static stub files.
- **Zero-Secret Host Bridge & Pluggable Sandboxes:** `MCPHostBroker`, `BridgeBackend`, `connect()`, `SubprocessSandbox`, `DockerSandbox`, `InProcessSandbox`.
- **Context Engineering:** `AgentContext`, `ExecutionEnvelope`, and `ContextBudgetGuard` auto-eviction.
- **Per-SDK Integrations (`BaseSDKIntegration`):** `MCPCodeLangGraph`, `MCPCodeDeepAgent` (`wrap_backend`), `MCPCodeADK` (`code_executor`), and `MCPCodeCrewAI` — all with 1-line `from_config("mcp.json")` and optional `with` lifecycle.

See the full [CHANGELOG.md](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/CHANGELOG.md) on GitHub.
