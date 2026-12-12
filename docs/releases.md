# Releases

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

See the full [CHANGELOG.md](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/CHANGELOG.md) on GitHub.
