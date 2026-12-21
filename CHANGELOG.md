# Changelog

All notable changes to **`mcp-code`** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.0.0] - 2026-12-21

First stable `v1.0.0` production release of **`mcp-code`** — adding the pluggable `RuntimeExtension` architecture, `DataHandle` / host-side `SpillMiddleware` data plane, Tier-1 `DuckDBExtension` (ZSTD Parquet), Tier-2 zero-JVM `SparkExtension` (`SparkConnectProxy` + `SparkPolicyGate`), cross-OS `DockerSandbox` hardening, and a comprehensive PyPI & MkDocs user guide.

### Added
- **Full-Lifecycle `RuntimeExtension` & Safe `entry_points` Loader (`extensions.py`, #37):** Added `RuntimeExtension` protocol, `BaseRuntimeExtension`, `discover_extension_factories()`, `load_extension()`, and `load_extensions_from_config()` resolving strictly installed `mcp_code.extensions` entry points with host-only `${ENV_VAR}` expansion. Wired into `ScriptRunner`, all 4 sandboxes (including multi-socket `--network=none` `DockerSandbox` and `MontySandbox` host callbacks), and `BaseSDKIntegration`.
- **Generalized `ArtifactRef` / `DataHandle`, `ArtifactInspector`, & Host `SpillStore` (`envelope.py`, `context.py`, `spill.py`, `middleware.py`, #37):** Added `uri`, `kind`, `row_count`, `metadata` (with cross-OS `relative_path`), `ctx.register_handle()`, strict `file://` containment + URI-scheme allowlisting, pluggable `ArtifactInspector` and `FileSink` format writers, `LocalJsonlSpillStore`, `SpillMiddleware`, and `build_data_manifest()`.
- **Tier-1 `mcp_code.ext.duckdb` (`mcp-code[duckdb]` / `mcp-code[data]`, #38, #40):** Added `DuckDBExtension`, `ParquetSpillStore` (ZSTD Parquet via zero-copy `pyarrow` with pure DuckDB 2.x relational fallback), footer-only `inspect_parquet()`, hardened `create_duckdb_connection()` (`memory_limit`, `temp_directory`, `allowed_directories`, `enable_external_access=false`, `lock_configuration=true`), `load_handle()` with cross-OS host-to-container path resolution, child-process `format="parquet"` `FileSink` & `.parquet` inspector registration, `atexit` cleanup, and row-capped `sql()` / `load_view()` callbacks for `MontySandbox`.
- **Tier-2 Zero-JVM `mcp_code.ext.spark` (`mcp-code[spark]`, #39, #40):** Added `SparkExtension` (with `from_databricks`, `from_emr`, `from_remote` presets, `enable_monty_sql` support, and `external_proxy_url` / direct gateway modes), zero-secret host `SparkConnectProxy` (TCP & `AF_UNIX`), unbypassable host `SparkPolicyGate` (Protobuf 5–7 plan inspection, read-only/UDF/cross-join/table/path/compressed-plan guards, Arrow `.collect()` ceilings + opt-in spill, and `InterruptRequest(INTERRUPT_TYPE_TAG)` on timeout), `atexit` session shutdown, `RemoteStageSpillStore`, and `load_spark_handle()`.
- **Production Documentation & Runnable PoC Examples (`README.md`, `docs/guides/data-extensions.md`, `examples/10–12`):** Rewrote `README.md` into a complete PyPI user guide covering all sandboxes, all 4 agent frameworks, BM25 search, DuckDB, Spark Connect, middleware, auth, and custom extensions, and added live runnable examples `10_duckdb_parquet_spill_agent.py`, `11_spark_connect_zero_secret_agent.py`, and `12_custom_extension_and_contracts.py`.

### Fixed
- **Cross-OS `DockerSandbox` Prelude & Extension Propagation (`sandbox.py`, `adapters/deepagents.py`, #40):** Emitted POSIX `/scratch` prelude paths on Windows hosts targeting Linux Docker containers, resolved host-spilled handles inside Docker via `relative_path`, registered `atexit` cleanup for Spark/DuckDB child sessions, and propagated extension `sandbox_env()` and `prompt_docs()` through `MCPCodeDeepAgent`.

## [0.2.2] - 2026-12-21

Performance, startup latency, search ranking, and cross-SDK ergonomics release.

### Added
- **Optional Fast JSON Extra (`mcp-code[fast]`):** Added `src/mcp_code/_json.py` using `orjson.dumps` (`>=3.12`) for serialization and `msgspec.json.decode` (`>=0.19`) for low-memory large-payload decoding when installed, falling back transparently to the Python standard library `json` module.

### Improved
- **Lazy Package Loading & Zero-SDK Sandbox Children (`__init__.py`, `backend/__init__.py`, `_exec.py`, `registry.py`, `types.py`):** Converted package-level exports to PEP 562 lazy `__getattr__` and decoupled `exec_script_source` into `_exec.py` so `SubprocessSandbox` and `DockerSandbox` child scripts run purely on the Python standard library without importing the host `mcp` SDK.
- **Auto-Progressive Discovery Default Across All SDK Adapters (`adapters/{base,langgraph,google_adk,crewai,deepagents}.py`):** Set `BaseSDKIntegration.DEFAULT_INLINE_THRESHOLD = 30` (configurable via `inline_threshold=` on `__init__` and `from_config()`, or `None` to always inline), consolidated tool-mode resolution into `BaseSDKIntegration._resolve_tool_mode()`, updated `MCPCodeDeepAgent.system_prompt()` to use `/mcp/search` on large catalogs, and added concise execution and `MontySandbox` runtime guidance to `build_prompt()`.
- **Cached `BM25ToolSearcher` & Lookup-Verb Tie-Breaking (`search.py`):** Added per-spec weighted token caching, `operator.itemgetter` sorting, and read-only/lookup-verb tie-breaking for higher recall and lower latency on large catalogs.
- **O(1) Spec Lookup & Bounded Artifact Inspection (`connector.py`, `caller.py`, `context.py`, `types.py`):** Replaced linear tool-spec scans with O(1) dictionary indexes, cached `to_snake()` normalization via `functools.lru_cache`, and bounded `_inspect_file()` to read only leading bytes instead of loading entire large files into memory.

## [0.2.1] - 2026-12-21

Documentation, PyPI metadata, and visual identity refresh (#34).

### Improved
- **Theme-Aware Light/Dark Wordmarks & Palette (`docs/assets/`, `mkdocs.yml`, `README.md`):** Replaced the previous icon with transparent Charcoal (`#18181B`) and Emerald (`#059669` / `#34D399`) `>_ mcp-code` SVG wordmarks (`mcp-code-logo-light.svg` / `mcp-code-logo-dark.svg`), matching icons, and live PyPI / GitHub Release badges.
- **Capabilities Overview (`README.md`, `docs/index.md`):** Replaced the inline benchmark table with a concise Sandboxes, Tool Search, and Architecture overview while keeping detailed benchmarks in `docs/guides/benchmarks.md`.

## [0.2.0] - 2026-12-21

Security hardening, `MontySandbox`, BM25/regex tool discovery, HTTP/1.1 keep-alive & Unix-domain socket bridge transport, and concurrency/reliability fixes.

### Added
- **Zero-Filesystem, Zero-Network `MontySandbox` (`mcp-code[monty]`, #23):** Pure-Python sandbox backed by `pydantic-monty` with strict memory, duration, and recursion limits while routing MCP calls through host `PolicyGate`, `CacheMiddleware`, and `Trace`.
- **BM25 & Regex Tool Search (`search.py`, #24):** Zero-dependency `BM25ToolSearcher` (`ToolSearcher` protocol, `SearchMatch`) with weighted identifier tokenization, `regex:` pattern mode, and server/read-only/destructive filters. Exposed via `ScriptRunner.search_tools()`, paginated `ScriptRunner.inspect_connector()`, `search_mcp_tools` tools across LangGraph, Google ADK, and CrewAI, and virtual `/mcp/search?q=...` in DeepAgents.
- **Persistent HTTP/1.1 Bridge & Unix-Domain Socket Transport (`broker.py`, `backend/bridge.py`, #25):** Thread-safe persistent `http.client.HTTPConnection` / `_UnixHTTPConnection` pooling, `text_same_as_data` wire deduplication (halving large JSON payloads), `max_body_bytes` request size enforcement (`413 Payload Too Large` with clean half-close), and optional `AF_UNIX` Unix-domain sockets (`0600` permissions).
- **Centralized Environment & Path Hygiene (`_env.py`, #20, #21, #26):** Exported `DEFAULT_ENV_ALLOWLIST` with unified cross-platform environment filtering, scratch-directory path & symlink containment (`resolve_contained_path`), and mode-`0600` `--env-file` generation.
- **DeepAgents Safe Shell Env & Native Injection (`adapters/deepagents.py`, #26):** Added `MCPCodeDeepAgent.safe_shell_env()` for `LocalShellBackend(inherit_env=False)` and native `inner.env` bridge injection so bearer tokens stay out of shell command strings.

### Security
- **`SubprocessSandbox` Environment Isolation (#20):** Strips the child environment down to `DEFAULT_ENV_ALLOWLIST` by default (`inherit_env=False`, customizable via `env_allowlist=`).
- **Hardened `DockerSandbox` Defaults (#23):** Enables `--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, `--read-only` root filesystem with bounded `--tmpfs /tmp`, `--pids-limit=64`, non-root `--user=65534:65534`, mode-`0600` `--env-file`, forced `docker rm -f` cleanup on timeout, read-only `/opt/mcp_code_pkg:ro` package mount, and `--network=none` over a mounted Unix socket on POSIX.
- **Artifact Containment & Adapter Guardrails (#21):** Enforces scratch-directory containment in `AgentContext.register_artifact()`, `ScriptRunner`, and `MCPCodeADK` (with a 10 MiB read cap), and blocks reserved `"messages"` keys and arbitrary `control.goto` targets in `MCPCodeLangGraph` unless allowlisted via `allowed_state_keys` / `allowed_goto_nodes`.
- **Clean Default Env for `stdio` MCP Servers (#27):** `mcp.json` `stdio` entries default to filtered environments (`inherit_env=False`, opt-in `"inherit_env": true`).
- **Static Security Linting in CI:** Permanently enabled `ruff` `S` (flake8-bandit) rules across `src/mcp_code/`.

### Fixed
- **`PolicyGate` Symmetric Pattern Matching (#22):** `allow` / `deny` patterns now match raw names, `snake_case`, `server.tool`, `server.snake_case`, and `fnmatchcase` globs (`sqlite.*`, `*.drop*`); added `PolicyGate.reset()`.
- **`CacheMiddleware` Single-Dispatch Fix:** Fixed duplicate downstream invocation for non-read-only tools when `read_only_only=False`.
- **Per-Attempt Directory & Trace Isolation (#27):** `ScriptRunner.run()` allocates unique physical attempt directories (preventing stale `envelope.json` reuse on retries with the same `run_id`), filters `Trace` records by `X-MCP-Code-Run-Id`, backs `AgentContext._active` with `ContextVar`, and enforces `timeout_seconds` in `InProcessSandbox`.
- **Bounded `stderr` Eviction (`ContextBudgetGuard`):** Evicts oversized `stderr` while preserving trailing exception summaries and avoiding duplicated inline previews in `ArtifactRef`.
- **Code Quality & Packaging:** Eliminated the `caller`/`connector` import cycle, resolved all CodeQL static analysis alerts, and updated locked dependencies (`langgraph` 1.3.5, `langchain-core` 1.9.5, `deepagents` 0.7.53, `mypy` 2.5.0).

## [0.1.4] - 2026-12-13

Documentation, brand icon, and verified middleware & caching showcase release.

### Added
- **Pure Icon-Only Brand Emblem (`docs/assets/mcp-code-icon.svg`):** Text-free geometric SVG icon wired into MkDocs (`logo` & `favicon`), GitHub `README.md`, and PyPI project description (with absolute raw GitHub URLs so icons render cleanly on PyPI).
- **Verified Middleware & Caching Guide (`docs/guides/middleware.md`) + Example 09 (`examples/09_middleware_and_caching.py`):** End-to-end runnable showcase and documentation for `CacheMiddleware` (LRU+TTL & write invalidation), `Retry`, `Transform`, `FileSink`, `DryRun`, custom `PolicyGate.check()`, `Trace`, custom `BaseMiddleware`, and onion composition order.

### Improved
- **Diátaxis & Public Documentation Polish (`mkdocs.yml`, `README.md`, `docs/`):** Reorganized navigation into Tutorials / How-To Guides / Explanation / Releases and replaced internal benchmark labels with universal workload descriptions across public docs.

## [0.1.3] - 2026-12-13

At-scale DX, MCP 2.3 typed schema rendering, host-side caching, zero-secret auth documentation, and the reproducible `S1`–`S5` scale benchmark suite ([Issue #16](https://github.com/byvasu/mcp-code/issues/16)).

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

[Unreleased]: https://github.com/byvasu/mcp-code/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/byvasu/mcp-code/compare/v0.2.2...v1.0.0
[0.2.2]: https://github.com/byvasu/mcp-code/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/byvasu/mcp-code/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/byvasu/mcp-code/compare/v0.1.4...v0.2.0
[0.1.4]: https://github.com/byvasu/mcp-code/compare/v0.1.3...v0.1.4
[0.1.3]: https://github.com/byvasu/mcp-code/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/byvasu/mcp-code/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/byvasu/mcp-code/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/byvasu/mcp-code/releases/tag/v0.1.0
