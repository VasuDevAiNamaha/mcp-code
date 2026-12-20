## `mcp-code` v0.2.0

Security hardening, `MontySandbox`, BM25/regex tool search for large MCP catalogs, persistent HTTP/1.1 & Unix-domain socket bridge transport, and concurrency/reliability fixes.

### Highlights

- **Sandbox Isolation & Hardening (#20, #23):**
  - `SubprocessSandbox` now strips the host environment to `DEFAULT_ENV_ALLOWLIST` by default (`inherit_env=False`).
  - `DockerSandbox` runs hardened by default (`--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, `--read-only`, bounded `--tmpfs /tmp`, `--pids-limit=64`, non-root `--user`, mode-`0600` `--env-file`, forced `docker rm -f` timeout cleanup, read-only package mount, and `--network=none` over Unix-domain sockets on POSIX).
  - Added **`MontySandbox`** (`pip install "mcp-code[monty]"`), a zero-filesystem, zero-network pure-Python isolate powered by `pydantic-monty`.
- **BM25 & Regex Tool Search (#24):** Added zero-dependency `BM25ToolSearcher` (with `regex:` mode and server/read-only/destructive filters), exposed via `ScriptRunner.search_tools()`, paginated `inspect_connector()`, `search_mcp_tools` tools across LangGraph, Google ADK, and CrewAI, and `/mcp/search?q=...` in DeepAgents.
- **High-Throughput Bridge Transport (#25):** Upgraded `MCPHostBroker` and `BridgeBackend` to persistent HTTP/1.1 keep-alive connection pooling, 2× large-payload wire deduplication, `max_body_bytes` protection (`413`), and optional `AF_UNIX` Unix-domain sockets.
- **Defense-in-Depth & Correctness (#21, #22, #26, #27):**
  - Host-side scratch-directory & symlink containment across `AgentContext`, `ScriptRunner`, and `MCPCodeADK` (10 MiB read cap), plus `allowed_state_keys` / `allowed_goto_nodes` guardrails in `MCPCodeLangGraph`.
  - `PolicyGate` now matches raw names, `snake_case`, `server.tool`, and globs symmetrically; added `PolicyGate.reset()`.
  - Native `inner.env` bridge injection and `MCPCodeDeepAgent.safe_shell_env()` for DeepAgents `LocalShellBackend`.
  - Per-attempt run directories & `X-MCP-Code-Run-Id` trace correlation, `ContextVar`-scoped `AgentContext`, `InProcessSandbox` timeout enforcement, `CacheMiddleware` single-dispatch fix, and bounded `stderr` eviction in `ContextBudgetGuard`.

### Upgrade

```bash
pip install -U mcp-code
# or with uv
uv add "mcp-code>=0.2.0"
# optional MontySandbox extra (Python 3.11+)
pip install "mcp-code[monty]>=0.2.0"
```

### Links

- **PyPI:** https://pypi.org/project/mcp-code/0.2.0/
- **Documentation:** https://vasudevainamaha.github.io/mcp-code/
- **Full Changelog:** https://github.com/VasuDevAiNamaha/mcp-code/compare/v0.1.4...v0.2.0
