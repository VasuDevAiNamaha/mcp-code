# Releases

## `v1.0.0` — 2026-12-21

First stable **`v1.0.0`** production release of `mcp-code` — pluggable `RuntimeExtension` system, `DataHandle` / host-side `SpillStore` data plane, Tier-1 `DuckDBExtension` (ZSTD Parquet), Tier-2 zero-JVM `SparkExtension` (`SparkConnectProxy` + `SparkPolicyGate`), cross-OS `DockerSandbox` hardening, and complete PyPI & MkDocs guides.

- **Core `RuntimeExtension` & Data-Plane Contracts ([#37](https://github.com/byvasu/mcp-code/pull/37)):** Zero-dependency `RuntimeExtension` / `BaseRuntimeExtension` lifecycle hooks across `ScriptRunner`, all 4 sandboxes (multi-socket `--network=none` Docker & `MontySandbox` host callbacks), and all 4 SDK adapters; safe `mcp_code.extensions` entry-point loading from `mcp.json`; generalized `ArtifactRef` (`DataHandle`) + `ctx.register_handle()`; pluggable `ArtifactInspector`, extensible `FileSink`, and host-side `SpillMiddleware`.
- **Tier-1 `mcp_code.ext.duckdb` (`mcp-code[duckdb]` / `mcp-code[data]`, [#38](https://github.com/byvasu/mcp-code/pull/38), [#40](https://github.com/byvasu/mcp-code/pull/40)):** Automatic host-side ZSTD Parquet spilling (`ParquetSpillStore`) with cross-OS host-to-container `relative_path` resolution, footer-only `inspect_parquet()`, hardened directory-locked & memory-capped DuckDB 2.x connections (`db` + `load_handle()`), child-process `FileSink` & inspector registration, and row-capped `sql()` host callbacks for `MontySandbox`.
- **Tier-2 Zero-JVM `mcp_code.ext.spark` (`mcp-code[spark]`, [#39](https://github.com/byvasu/mcp-code/pull/39), [#40](https://github.com/byvasu/mcp-code/pull/40)):** Thin `pyspark-client` (~1.5 MB, no JVM) routed through host-side `SparkConnectProxy` (TCP & `AF_UNIX`, zero secrets in sandbox) and `SparkPolicyGate` (read-only, UDF/cross-join/table/path guards, Arrow collect ceiling + optional spill, timeout `InterruptRequest`), `atexit` session shutdown, `RemoteStageSpillStore`, `enable_monty_sql`, and Databricks / EMR / Remote presets.
- **Complete PyPI & MkDocs Documentation + 12 Runnable Examples:** End-to-end user guide on PyPI and GitHub Pages covering all 4 sandboxes, all 4 agent framework adapters, BM25 search, DuckDB, Spark Connect, middleware, auth, and custom enterprise extensions (`examples/10–12`).

---

## `v0.2.2` — 2026-12-21

Performance, sandbox startup latency, search ranking, and cross-SDK ergonomics release.

- **Lazy Package Imports & Pure-Stdlib Sandbox Children:** PEP 562 lazy loading in `mcp_code` and `mcp_code.backend` plus lightweight `_exec.py` keep the host `mcp` SDK out of `SubprocessSandbox` and `DockerSandbox` child processes, dramatically reducing cold startup latency.
- **Auto-Progressive Discovery Across All SDKs:** `BaseSDKIntegration.DEFAULT_INLINE_THRESHOLD = 30` automatically activates `search_mcp_tools` / `/mcp/search` on large catalogs across LangGraph, Google ADK, CrewAI, and DeepAgents (override with `inline_threshold=None` or explicit `inline_api=`).
- **Cached BM25 Search, O(1) Lookups & Bounded I/O:** Per-spec BM25 token caching with read-only/lookup-verb tie-breaking, O(1) tool-spec indexes in `Connector`/`ToolCaller`, cached `to_snake()`, bounded binary reads in `_inspect_file()`, and optional `mcp-code[fast]` (`orjson` + `msgspec`).

---

## `v0.2.1` — 2026-12-21

Documentation, PyPI metadata, and visual identity refresh ([#34](https://github.com/byvasu/mcp-code/pull/34)).

- **Theme-Aware Light/Dark Wordmarks:** Transparent Charcoal (`#18181B`) and Emerald (`#059669` / `#34D399`) `>_ mcp-code` SVG wordmarks, matching icons, and live PyPI / GitHub Release badges.
- **Updated README & Docs Homepage:** Replaced the inline benchmark table with a concise Sandboxes, Tool Search, and Architecture overview.

---

## `v0.2.0` — 2026-12-21

Security hardening, `MontySandbox`, BM25/regex tool discovery, persistent HTTP/1.1 & Unix-domain socket bridge transport, and concurrency/reliability fixes ([#20](https://github.com/byvasu/mcp-code/issues/20)–[#27](https://github.com/byvasu/mcp-code/issues/27)).

- **Hardened Sandboxes & `MontySandbox`:** `SubprocessSandbox` filters host env via `DEFAULT_ENV_ALLOWLIST` by default; `DockerSandbox` enables `--cap-drop=ALL`, `--read-only`, `--pids-limit`, non-root `--user`, mode-`0600` `--env-file`, forced timeout cleanup, and `--network=none` over Unix-domain sockets; added `MontySandbox` (`mcp-code[monty]`) for zero-filesystem, zero-network pure-Python execution.
- **BM25 & Regex Tool Search:** Zero-dependency `BM25ToolSearcher` with `search_tools()`, paginated `inspect_connector()`, `search_mcp_tools` across LangGraph, Google ADK, and CrewAI, and `/mcp/search?q=...` in DeepAgents.
- **HTTP/1.1 Keep-Alive & Unix-Domain Socket Bridge:** Persistent connection pooling in `BridgeBackend`, large-payload wire deduplication, `max_body_bytes` request capping, and optional `AF_UNIX` transport.
- **Containment, Policy & Concurrency Hardening:** Scratch-directory & symlink containment across `AgentContext`, `ScriptRunner`, and `MCPCodeADK`; LangGraph `allowed_state_keys` / `allowed_goto_nodes`; symmetric `PolicyGate` `server.tool`/glob matching; DeepAgents `safe_shell_env()` + native `inner.env` injection; per-attempt directories & `X-MCP-Code-Run-Id` trace isolation; `CacheMiddleware` single-dispatch fix; bounded `stderr` eviction in `ContextBudgetGuard`.

---

## `v0.1.4` — 2026-12-13

Documentation, pure icon-only brand mark, and verified middleware & caching guide release (refreshing the PyPI project page with absolute SVG icon URLs).

- **Pure Icon-Only Brand Emblem:** Custom geometric SVG icon (`mcp-code-icon.svg`) configured as MkDocs `logo`/`favicon` and rendered cleanly on GitHub and PyPI.
- **Verified Middleware & Caching Guide:** Dedicated [Middleware & Caching Guide](guides/middleware.md) backed by runnable `examples/09_middleware_and_caching.py` covering `CacheMiddleware`, `Retry`, `Transform`, `FileSink`, `DryRun`, custom `PolicyGate`, `Trace`, custom `BaseMiddleware`, and onion composition order.
- **Diátaxis Documentation Structure:** Reorganized navigation into *Tutorials*, *How-To Guides*, *Explanation*, and *Releases*, with clean, jargon-free public copy across `README.md` and docs.

---

## `v0.1.3` — 2026-12-13

At-scale DX, MCP 2.3 typed schema rendering, host-side read caching, authentication architecture documentation, and the compiled `S1`–`S5` scale benchmark suite ([Issue #16](https://github.com/byvasu/mcp-code/issues/16)).

- **MCP 2.3 `ToolResult[T]` & `outputSchema` Rendering:** `ToolResult(Generic[T])` (PEP 696 `default=Any`, backwards-compatible under `mypy --strict`) preserves `ResourceLink` (`meta["resources"]`) and binary attachments (`ImageContent`, `AudioContent`, `BlobResourceContents` in `meta["attachments"]`). `PythonClassRenderer` unwraps MCP 2.3's `{"type": "object", "properties": {"result": <inner>}}` envelope into exact return annotations (`ToolResult[str]`, `ToolResult[list[dict[str, Any]]]`) and 1-level field/item shapes — cutting `S2`–`S4` benchmark runs by **1 full LLM turn** and up to **-33.3% tokens**.
- **Host-Side `CacheMiddleware`:** Session-scoped LRU + TTL cache (`cache=True` default on SDK adapters) for `read_only` tools with automatic per-server invalidation on writes, never caching errors (`res.meta["cached"] = True`).
- **Automatic API Prompt Deduplication:** Calling `tools()` and `system_prompt()` / `backstory()` / `instruction()` in **either order** across LangGraph, CrewAI, and Google ADK automatically prevents duplicating the rendered API block.
- **Windows Virtual-Path Normalization (`MCPCodeDeepAgent`):** Rewrites leading-slash workspace script paths (`/script.py` → `script.py`) on Windows local shells only when `<workspace>/script.py` exists, leaving CLI flags (`/c`, `/s`) and URLs intact.
- **Reproducible At-Scale Benchmarks & Expanded Docs:** Replaced legacy `agents_poc/` with `examples/scale_benchmark/` (`S1`–`S5`: 17 MB SQLite + 12-page OAuth API + 2.30 MB JSONL showing **-99.13% / 114.9× fewer tokens** and **2.02× faster** vs. raw MCP + separate Python), added dedicated **Authentication & Zero-Secret Security** and **Best Practices & Lessons Learned** guides, plus `examples/08_authenticated_mcp_oauth.py`.

---

## `v0.1.2` — 2026-12-13

Agent ergonomics release driven by live A/B benchmarking with `openai/gpt-4o-mini` across LangChain `create_agent` and LangChain DeepAgents.

- **REPL-Style Last-Expression Capture:** `exec_script_source()` automatically captures and unwraps trailing bare expressions (including `ToolResult`) when `ctx.return_result(...)` and `print(...)` are omitted.
- **Actionable Empty-Output Hint:** `ExecutionEnvelope` returns a clear hint if a script succeeds without emitting output, artifacts, or state updates.
- **DeepAgents Standalone API & `PATH` Support:** `/mcp/API.py` and `MCPCodeDeepAgent.system_prompt()` use `standalone=True` (`from mcp_code import connect`), clarify remote MCP usage vs. local files, and prepend the active Python environment to `PATH` for local shell runs.

---

## `v0.1.1` — 2026-12-12

Hardening release driven by live real-LLM evaluation across LangChain `create_agent`, DeepAgents `0.7`, public DeepWiki HTTP MCP, and local stdio MCP.

- **Full `deepagents>=0.7` `SandboxBackendProtocol` support (#3, #10):** explicit sync/async protocol methods on `MCPCodeSandboxBackend` (`delete`, `grep`, `execute`, `read`, `write`, `edit`, `ls`, `glob`, `upload_files`, `download_files`) + paginated `ReadResult` for virtual `/mcp/API.py`.
- **Audit logging for blocked policy calls (#4, #9):** `Trace` records `PolicyViolation` and raised exceptions (`ok=False`) before re-raising, both locally and across `MCPHostBroker`.
- **Sharper LLM prompt clarity & artifact auto-detection (#5, #6, #8):** explicit pre-bound `DO NOT import` notes, `scratch_dir: Path` & `<connector>.dry_run().<method>(...)` examples, absolute artifact path resolution, and automatic `mime_type` inference.
- **Upgraded examples & docs (#7):** real `LocalShellBackend` example (`04_deepagents_agent.py`) and live OpenRouter real-LLM example (`07_real_llm_openrouter.py`).

---

## `v0.1.0` — 2026-12-12

Initial public alpha release of **`mcp-code`** — built directly on the official base `mcp>=2.3` Python SDK.

- **Core SDK over Base `mcp`:** `MCPRegistry`, `Connector`, `ToolCaller` (iterable, parallel, paginated), and `PipelineMixin`.
- **Built-in Middleware & Policy Presets:** `FileSink`, `Retry`, `Transform`, `Trace`, `DryRun`, and `PolicyGate` (`safe_default()`, `read_only()`, `unrestricted()`).
- **Live Python Class Renderer:** `PythonClassRenderer` renders connected MCP tools live as typed Python classes for LLM prompts.
- **Zero-Secret Host Bridge & Pluggable Sandboxes:** `MCPHostBroker`, `BridgeBackend`, `connect()`, `SubprocessSandbox`, `DockerSandbox`, `InProcessSandbox`.
- **Per-SDK Integrations (`BaseSDKIntegration`):** `MCPCodeLangGraph`, `MCPCodeDeepAgent`, `MCPCodeADK`, and `MCPCodeCrewAI`.

See the full [CHANGELOG.md](https://github.com/byvasu/mcp-code/blob/main/CHANGELOG.md) on GitHub.
