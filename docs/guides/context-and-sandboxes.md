# Host Broker, Sandboxes & Context Management

## Zero-Secret Host Broker (`MCPHostBroker`)

When an AI agent executes Python in a subprocess, container, or isolate, **never place MCP API keys or `mcp.json` inside the sandbox**.

Instead, `MCPHostBroker` runs in your trusted host process and exposes an authenticated HTTP/1.1 keep-alive JSON API bound to `127.0.0.1`, a Docker gateway interface, or a Unix-domain socket (`AF_UNIX`) with a per-session random bearer token:

- `GET /v1/servers` — list connected server names
- `GET /v1/servers/{name}/tools` — live `ToolSpec` catalog
- `POST /v1/servers/{name}/call` — executes through the host's `Trace` + `PolicyGate` + `CacheMiddleware` + `SpillMiddleware` + official `mcp.Client` session (which attaches real OAuth/Bearer/stdio auth on the host)

Inside the sandbox, `BridgeBackend` (stdlib `http.client` persistent connection pool, zero extra dependencies) reads `MCP_CODE_BRIDGE_URL` and `MCP_CODE_BRIDGE_TOKEN` automatically via `from mcp_code import connect`.

See the [Authentication & Zero-Secret Security Guide](authentication.md) for OAuth 2.1, static Bearer headers, dynamic `httpx2.Auth`, stdio credential isolation, and multi-tenant sessions.

---

## Pluggable Sandboxes (`BaseSandbox`)

| Sandbox | Isolation | Best For |
| :--- | :--- | :--- |
| `SubprocessSandbox` *(default for SDK integrations)* | Separate OS process + `DEFAULT_ENV_ALLOWLIST` + attempt-scoped scratch dir + wall-clock timeout | Local dev, CI, single-tenant servers |
| `DockerSandbox` | Hardened container (`--cap-drop=ALL`, `--read-only`, `--pids-limit`, `--user 65534:65534`, mode-`0600` `--env-file`, `--network=none` over `AF_UNIX`, forced timeout cleanup) | Production multi-step scripts needing DuckDB, PySpark, pandas, or scratch files |
| `MontySandbox` *(`mcp-code[monty]`)* | Zero-FS, zero-network Rust Python isolate (`pydantic-monty`) + sub-millisecond startup + memory/recursion caps | High-security untrusted pure-Python orchestration without Docker |
| `InProcessSandbox` | Same process (`ContextVar` isolation + worker thread timeout) | Ultra-fast unit tests & trusted internal scripts |

```python
from mcp_code import DockerSandbox, MontySandbox
from mcp_code.adapters import MCPCodeLangGraph

# Hardened Docker container:
mcp_docker = MCPCodeLangGraph.from_config(
    "mcp.json",
    sandbox=DockerSandbox(image="python:3.12-slim", memory_limit="512m", pids_limit=128),
)

# Zero-FS, zero-network pure-Python Rust isolate:
mcp_monty = MCPCodeLangGraph.from_config(
    "mcp.json",
    sandbox=MontySandbox(max_memory=64 * 1024 * 1024, max_recursion_depth=500),
)
```

---

## Multi-Channel Context Control (`AgentContext` & `ExecutionEnvelope`)

Modern agent SDKs (LangGraph, DeepAgents, Google ADK) separate **small LLM-facing working memory** from **heavy off-context files**, **remote data handles**, and **cross-turn state**. `AgentContext` exposes all four channels directly inside the agent's script:

```python
from mcp_code import AgentContext, connect

ctx = AgentContext.current()
atlassian = connect("atlassian")

out = scratch_dir / "sprint14.json"
res = atlassian.save_to_file(out).search_jira_tickets(jql="sprint = 14")

# 1. Off-context local file artifact (auto-detected MIME type, size, schema & row_count)
ctx.register_artifact("sprint14", out, summary="Full Sprint 14 Jira payload")

# 2. Pass-by-reference remote DataHandle (URI scheme validated by active extensions)
ctx.register_handle(
    "jira_lake", "s3://analytics/jira/sprint14.parquet", kind="dataset", row_count=12500
)

# 3. Cross-turn state update & HITL control signal (LangGraph state / Google ADK session.state)
ctx.set_state("sprint14_count", len(res.unwrap()["issues"]))
ctx.set_control("approval_required", reason="Bulk transition affects >100 tickets")

# 4. Compact final result for the LLM prompt
ctx.return_result({"count": len(res.unwrap()["issues"]), "saved_to": str(out)})
```

---

## Host-Side Spilling & Automatic Context-Budget Guard

- **`SpillMiddleware` & `SpillStore`:** Intercepts oversized MCP tool responses on the **host** before they cross the HTTP bridge into sandbox RAM, writing them to `LocalJsonlSpillStore` (built-in), `ParquetSpillStore` (`DuckDBExtension`), or `RemoteStageSpillStore` (`SparkExtension`) and returning a compact Data Manifest (`{"spilled": True, "handle": ..., "sample_rows": [...]}`).
- **`ContextBudgetGuard`:** Runs after every script execution. If `llm_content`, `stdout`, or `stderr` exceeds `max_chars` (default `16_000`), it automatically writes the full payload to `scratch_dir` and hands the LLM a bounded head/tail preview + file path pointer.
