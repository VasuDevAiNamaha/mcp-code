# Changelog

All notable changes to **`mcp-code`** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.1] - 2026-12-12

Battle-tested release incorporating fixes discovered during live real-LLM evaluation
(`nvidia/nemotron-3.5-super-vl:free` across LangChain `create_agent`, DeepAgents `0.7`,
public DeepWiki HTTP MCP, and local stdio MCP).

### Fixed
- **DeepAgents `>=0.7` Compatibility (#3, #10):** `MCPCodeSandboxBackend` now dynamically subclasses `SandboxBackendProtocol` (with zero hard dependency when `deepagents` is not installed) and explicitly implements all sync + async protocol methods (`ls`, `read`, `write`, `edit`, `delete`, `grep`, `glob`, `execute`, `upload_files`, `download_files`, `id`) plus paginated `ReadResult` responses for virtual `/mcp/API.py`.
- **Security Audit Trail on Blocked Calls (#4, #9):** `Trace` now captures exceptions — including `PolicyViolation` raised by `PolicyGate` — into `trace.records` (`ok=False`, `error="PolicyViolation: ..."`) before re-raising, both locally and across `MCPHostBroker`.
- **Strict `mypy` Without Optional Extras (#2):** Added `[[tool.mypy.overrides]]` for optional SDK extras (`langchain_core`, `langgraph`, `deepagents`, `google`, `crewai`) so `mypy --strict` passes in both core-only and full environments.

### Improved
- **LLM Prompt Clarity & Path Resolution (#5, #8):** `PythonClassRenderer` and `BaseSDKIntegration.build_prompt()` now explicitly state that connectors, `scratch_dir: Path`, `ToolCaller`, and `ctx` are pre-bound (`DO NOT import`), show exact modifier-before-call syntax (`<connector>.dry_run().<method>(...)`), and `AgentContext.register_artifact()` resolves relative paths to unambiguous absolute paths.
- **Artifact MIME Type Auto-Detection (#6, #8):** `AgentContext.register_artifact()` now infers `mime_type` automatically from file extensions (`.txt`, `.json`, `.jsonl`/`.ndjson`, `.md`, `.csv`, and stdlib `mimetypes.guess_type`) when not explicitly specified.
- **Examples & Docs Refresh (#7):** Upgraded `examples/04_deepagents_agent.py` to wrap real `LocalShellBackend`, added live OpenRouter real-LLM example `examples/07_real_llm_openrouter.py`, and refreshed `README.md` + MkDocs GitHub Pages guides.

## [0.1.0] - 2026-12-12

Initial public alpha release of **`mcp-code`** — turn any Model Context Protocol (MCP)
server into a composable, idiomatic Python coding interface built directly on the
official base `mcp>=2.3` SDK.

### Highlights
- **Zero FastMCP Lock-In:** Built directly on the official `mcp` Python SDK (`Client`, `StdioServerParameters`, Streamable HTTP, and in-process `MCPServer`), with `MCPRegistry.from_config("mcp.json")` and `${VAR}` / `${VAR:-default}` env expansion.
- **Idiomatic Composable Python Primitives:** `Connector`, `ToolCaller` (batch, parallel, paginate), `PipelineMixin`, `FileSink`, `Retry`, `Transform`, `Trace`, `DryRun`, and `PolicyGate` presets.
- **Live Python Class Rendering (Zero Stub Files):** `PythonClassRenderer` (`render_connector_class`, `render_registry_api`).
- **Zero-Secret Host Broker & Pluggable Sandboxes:** `MCPHostBroker`, `BridgeBackend`, `connect()`, `SubprocessSandbox`, `DockerSandbox`, `InProcessSandbox`.
- **Agent Loop Context Engineering:** `AgentContext`, `ExecutionEnvelope`, and `ContextBudgetGuard`.
- **Per-SDK Integrations (`BaseSDKIntegration`):** `MCPCodeLangGraph`, `MCPCodeDeepAgent`, `MCPCodeADK`, and `MCPCodeCrewAI`.

[Unreleased]: https://github.com/VasuDevAiNamaha/mcp-code/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/VasuDevAiNamaha/mcp-code/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/VasuDevAiNamaha/mcp-code/releases/tag/v0.1.0
