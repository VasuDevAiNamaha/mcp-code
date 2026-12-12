# Changelog

All notable changes to **`mcp-code`** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.4] - 2026-12-13

Documentation, brand icon, and verified middleware & caching showcase release.

### Added
- **Pure Icon-Only Brand Emblem (`docs/assets/mcp-code-icon.svg`):** Text-free geometric SVG icon wired into MkDocs (`logo` & `favicon`), GitHub `README.md`, and PyPI project description (with absolute raw GitHub URLs so icons render cleanly on PyPI).
- **Verified Middleware & Caching Guide (`docs/guides/middleware.md`) + Example 09 (`examples/09_middleware_and_caching.py`):** End-to-end runnable showcase and documentation for `CacheMiddleware` (LRU+TTL & write invalidation), `Retry`, `Transform`, `FileSink`, `DryRun`, custom `PolicyGate.check()`, `Trace`, custom `BaseMiddleware`, and onion composition order.

### Improved
- **Diátaxis & Public Documentation Polish (`mkdocs.yml`, `README.md`, `docs/`):** Reorganized navigation into Tutorials / How-To Guides / Explanation / Releases and replaced internal benchmark labels with universal workload descriptions across public docs.

## [0.1.3] - 2026-12-13

At-scale DX, MCP 2.3 typed schema rendering, host-side caching, zero-secret auth documentation, and the reproducible `S1`–`S5` scale benchmark suite ([Issue #16](https://github.com/VasuDevAiNamaha/mcp-code/issues/16)).

### Added
- **MCP 2.3 Typed `ToolResult[T]` & `outputSchema` Rendering (`types.py`, `render.py`):** Made `ToolResult(Generic[T])` using PEP 696 `TypeVar("T", default=Any)` (backwards-compatible with bare `ToolResult` under `mypy --strict`). `ToolResult.from_mcp()` now preserves MCP 2.3 `ResourceLink` (`meta["resources"]` + fallback `.data`) and binary attachments (`ImageContent`, `AudioContent`, `BlobResourceContents` in `meta["attachments"]`). `PythonClassRenderer` unwraps MCP 2.3's `{"type": "object", "properties": {"result": <inner>}}` envelope into exact return types (`ToolResult[str]`, `ToolResult[list[dict[str, Any]]]`) and 1-level field/item shapes.
- **Host-Side `CacheMiddleware` (`middleware.py`, `broker.py`, `runner.py`, `sandbox.py`, `adapters/base.py`):** Session-scoped LRU + TTL cache (`cache=True` by default on SDK integrations) for `read_only=True` tools; never caches failures, automatically invalidates a server's entries on writes, and marks cached responses with `res.meta["cached"] = True`.
- **Reproducible At-Scale Benchmark Suite (`examples/scale_benchmark/`):** Replaces legacy `examples/agents_poc/` with a 3-server, 5-tier (`S1` Small → `S5` XXL: 17 MB / 115K-row SQLite + 12-page OAuth API + 2.30 MB JSONL) benchmark suite and compiled JSON results (`-99.13%` / `114.9×` fewer tokens and `2.02×` faster than raw MCP + separate Python).
- **Zero-Secret Auth Guide, Best Practices & Example 08:** Added `docs/guides/authentication.md` (two-hop host-broker auth, static Bearer headers, OAuth 2.1 `OAuthClientProvider`, dynamic `httpx2.Auth`, `stdio` isolation, multi-tenant sessions), `docs/guides/best-practices.md`, and runnable `examples/08_authenticated_mcp_oauth.py`.

### Fixed
- **Automatic API Prompt Deduplication (`adapters/{base,langgraph,crewai,google_adk}.py`):** Calling `tools()` and `system_prompt()` / `backstory()` / `instruction()` in either order automatically embeds the rendered Python API once while preserving explicit `inline_api` / `include_api` overrides.
- **Windows Virtual-Path Normalization (`adapters/deepagents.py`):** `MCPCodeSandboxBackend` rewrites leading-slash workspace script paths (`/script.py` → `script.py`) on Windows local shells only when `<root_dir>/script.py` exists, leaving CLI flags (`/c`, `/s`) and URLs untouched.

## [0.1.2] - 2026-12-13

Agent ergonomics release informed by live A/B benchmarking with `openai/gpt-4o-mini` across LangChain `create_agent` and LangChain DeepAgents.

### Added
- **REPL-Style Last-Expression Capture (`sandbox.py`):** `exec_script_source()` automatically captures the final top-level bare expression in agent scripts (auto-unwrapping `ToolResult` values) whenever `ctx.return_result(...)` was not called and `stdout` is empty — preventing silent retry loops when models emit one-line expressions like `deepwiki.ask_wiki_question(...)`.
- **Actionable Empty-Output Hint (`envelope.py`):** `ExecutionEnvelope.to_llm_dict()` now emits a clear `hint` when a script succeeds with no output, artifacts, or state updates.
- **Standalone Renderer Mode (`render.py`):** `PythonClassRenderer` (`render_connector`, `render_registry`, `render_connector_class`, `render_registry_api`) now accepts `standalone=True` to render accurate `from mcp_code import connect` signatures for standalone `.py` scripts.

### Fixed
- **DeepAgents `/mcp/API.py`, Prompt & Python `PATH` (`adapters/deepagents.py`):** `MCPCodeSandboxBackend` now renders `/mcp/API.py` and `MCPCodeDeepAgent.system_prompt()` with `standalone=True` (eliminating misleading pre-bound wording), clarifies that remote MCP servers are not local files, and prepends the active Python environment's `bin`/`Scripts` directory to `PATH` for local shell execution.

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

[Unreleased]: https://github.com/VasuDevAiNamaha/mcp-code/compare/v0.1.4...HEAD
[0.1.4]: https://github.com/VasuDevAiNamaha/mcp-code/compare/v0.1.3...v0.1.4
[0.1.3]: https://github.com/VasuDevAiNamaha/mcp-code/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/VasuDevAiNamaha/mcp-code/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/VasuDevAiNamaha/mcp-code/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/VasuDevAiNamaha/mcp-code/releases/tag/v0.1.0
