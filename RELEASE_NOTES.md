# `mcp-code` v0.1.0 Release Notes

We are excited to release **`mcp-code` v0.1.0** — a composable, library-first Python SDK built directly on the official base `mcp>=2.3` SDK that turns any MCP server into an idiomatic Python coding interface for AI agents and developers.

## What's New in `v0.1.0`

### 1. Native Python Coding Interface Over the Base MCP SDK
- **`MCPRegistry`** connects to any stdio, Streamable HTTP, or in-process MCP server (including standard `mcp.json` files with `${VAR}` and `${VAR:-default}` expansion) — with **zero FastMCP dependency**.
- **`Connector`** exposes every MCP tool as a Pythonic method (`atlassian.get_jira_ticket(issue_key="ENG-42")`) with automatic `snake_case` ↔ `camelCase` argument mapping, smart JSON unwrapping for `TextContent` responses, and close-match typo suggestions.
- **`ToolCaller`** brings native Python idioms to MCP workflows: single calls, lazy & bounded-parallel batch iteration (`for r in caller.parallel(4):`), cursor auto-pagination (`.paginate(...)`), and immutable fluent chains via `PipelineMixin`.
- **Built-in Middleware & Safety Presets:** `FileSink` (`.save_to_file()` for `json`/`jsonl`/`text`), `Retry`, `Transform`, `Trace`, `DryRun`, and `PolicyGate` (`safe_default()`, `read_only()`, `unrestricted()`).

### 2. Live Python Class Rendering (Zero Stub Files)
- `PythonClassRenderer` (`render_connector_class`, `render_registry_api`) renders connected MCP servers live as typed Python `class` definitions (`Literal[...]`, `$ref` resolution, `[read-only]` / `[DESTRUCTIVE]` annotations, return field hints) for LLM prompts and tool descriptions.

### 3. Zero-Secret Host Broker & Pluggable Sandboxes
- **`MCPHostBroker`** + stdlib-only **`BridgeBackend`** + 1-line **`from mcp_code import connect`** let normal Python scripts run inside isolated sandboxes (`SubprocessSandbox`, `DockerSandbox`, or external SDK sandboxes) while all MCP credentials, `PolicyGate` budgets, and `Trace` logs stay strictly on the host.

### 4. Multi-Channel Context Engineering
- **`AgentContext`** (`return_result`, `register_artifact`, `set_state`, `set_control`), **`ExecutionEnvelope`**, and **`ContextBudgetGuard`** keep LLM prompts lean and automatically evict oversized outputs to disk with bounded previews.

### 5. First-Class Per-SDK Integrations (`BaseSDKIntegration`)
- **`MCPCodeLangGraph`** — LangChain `create_agent` & LangGraph `StateGraph` (`ToolMessage(content, artifact)` + `Command` routing).
- **`MCPCodeDeepAgent`** — `wrap_backend()` wraps DeepAgents' native `SandboxBackendProtocol` + virtual `/mcp/API.py`.
- **`MCPCodeADK`** — `code_executor()` subclasses Google ADK's native `BaseCodeExecutor` + ADK function tools.
- **`MCPCodeCrewAI`** — CrewAI `BaseTool` + `Agent` backed by pluggable `Sandbox` + `MCPHostBroker`.
- All integrations support 1-line `from_config("mcp.json")` and work both with and without `with` (lazy persistent broker + `weakref.finalize` cleanup).

## Install

```bash
pip install mcp-code
# Optional SDK extras (Python 3.11+):
pip install "mcp-code[langgraph]"
pip install "mcp-code[deepagents]"
pip install "mcp-code[google-adk]"
pip install "mcp-code[crewai]"
```
