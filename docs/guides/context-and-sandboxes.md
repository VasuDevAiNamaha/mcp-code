# Host Broker, Sandboxes & Context Management

## Zero-Secret Host Broker (`MCPHostBroker`)

When an AI agent executes Python in a subprocess or container, **never place MCP API keys or `mcp.json` inside the sandbox**.

Instead, `MCPHostBroker` runs in your trusted host process and exposes an authenticated HTTP JSON API bound to `127.0.0.1` (or a Docker gateway address) with a per-session random bearer token:

- `GET /v1/servers` — list connected server names
- `GET /v1/servers/{name}/tools` — live `ToolSpec` catalog
- `POST /v1/servers/{name}/call` — executes through the host's `Trace` + `PolicyGate` + `CacheMiddleware` + official `mcp.Client` session (which attaches real OAuth/Bearer/stdio auth on the host)

Inside the sandbox, `BridgeBackend` (stdlib `urllib.request`, zero extra dependencies) reads `MCP_CODE_BRIDGE_URL` and `MCP_CODE_BRIDGE_TOKEN` automatically via `from mcp_code import connect`.

See the [Authentication & Zero-Secret Security Guide](authentication.md) for a full breakdown of OAuth 2.1, static Bearer headers, dynamic `httpx2.Auth`, stdio credential isolation, and multi-tenant sessions.

## Pluggable Sandboxes (`BaseSandbox`)

| Sandbox | Isolation | Best For |
| :--- | :--- | :--- |
| `SubprocessSandbox` *(default for SDK integrations)* | Separate OS process + `DEFAULT_ENV_ALLOWLIST` + wall-clock timeout | Local dev, CI, single-tenant servers |
| `DockerSandbox` | Hardened container (`--cap-drop=ALL`, `--read-only`, `--pids-limit`, `--env-file`, `--network=none` over Unix socket, orphan cleanup) | Production multi-step scripts needing C-extensions / scratch files |
| `MontySandbox` *(`mcp-code[monty]`)* | Zero-FS, zero-network Rust Python isolate (`pydantic-monty`) + millisecond startup + memory/recursion caps | High-security untrusted pure-Python orchestration without Docker |
| `InProcessSandbox` | Same process (`ContextVar` isolation + worker thread timeout) | Ultra-fast unit tests & trusted internal scripts |

```python
from mcp_code import DockerSandbox, SubprocessSandbox
from mcp_code.adapters import MCPCodeLangGraph

# Switch sandboxes with a single argument:
mcp_lg = MCPCodeLangGraph.from_config("mcp.json", sandbox=DockerSandbox(image="python:3.12-slim"))
```

## Multi-Channel Context Control (`AgentContext` & `ExecutionEnvelope`)

Modern agent SDKs (LangGraph, DeepAgents, Google ADK) separate **small LLM-facing working memory** from **heavy off-context payloads** and **cross-turn state**. `AgentContext` exposes all three channels directly inside the agent's script:

```python
from mcp_code import AgentContext, connect

ctx = AgentContext.current()
atlassian = connect("atlassian")

out = scratch_dir / "sprint14.json"
res = atlassian.save_to_file(out).search_jira_tickets(jql="sprint = 14")

# 1. Off-context file pointer + resolved absolute path + auto-detected MIME type + schema preview
ctx.register_artifact("sprint14", out, summary="Full Sprint 14 Jira payload")

# 2. Cross-turn state update (LangGraph state / Google ADK session.state)
ctx.set_state("sprint14_count", len(res.unwrap()["issues"]))

# 3. Compact final result for the LLM prompt
ctx.return_result({"count": len(res.unwrap()["issues"]), "saved_to": str(out)})
```

### Automatic Context-Budget Guard

`ContextBudgetGuard` runs after every script execution. If `llm_content` or `stdout` exceeds `max_chars` (default `16_000`), it automatically writes the full payload to `scratch_dir` and hands the LLM a bounded head/tail preview + file path pointer.
