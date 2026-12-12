# `mcp-code` Examples

Examples `01`–`06` and `08` run out-of-the-box with **no API keys** and **no static stub files**. Example `07` and [`scale_benchmark/`](scale_benchmark/README.md) connect a **live OpenRouter LLM** (free tier supported).

| Example | What It Demonstrates | Command |
| :--- | :--- | :--- |
| [`01_standalone_python.py`](01_standalone_python.py) | Direct Python SDK (`MCPRegistry`, `Connector`, `ToolCaller`, `CacheMiddleware`, live MCP 2.3 class rendering, pagination, `PolicyGate`) | `uv run python examples/01_standalone_python.py` |
| [`02_langgraph_agent.py`](02_langgraph_agent.py) | **`MCPCodeLangGraph`** (`SubprocessSandbox` + `MCPHostBroker` + `StateGraph` / `create_agent`) | `uv run --extra langgraph python examples/02_langgraph_agent.py` |
| [`03_google_adk_agent.py`](03_google_adk_agent.py) | **`MCPCodeADK`** (native `BaseCodeExecutor` on `LlmAgent` + `SubprocessSandbox` + state sync) | `uv run python examples/03_google_adk_agent.py` |
| [`04_deepagents_agent.py`](04_deepagents_agent.py) | **`MCPCodeDeepAgent.wrap_backend()`** (real `deepagents.backends.LocalShellBackend` + virtual `/mcp/API.py` + `connect()`) | `uv run --extra deepagents python examples/04_deepagents_agent.py` |
| [`05_crewai_agent.py`](05_crewai_agent.py) | **`MCPCodeCrewAI`** (`BaseTool` + `SubprocessSandbox` / `DockerSandbox`) | `uv run python examples/05_crewai_agent.py` |
| [`06_live_deepwiki_and_stdio.py`](06_live_deepwiki_and_stdio.py) | **LIVE** public DeepWiki HTTP MCP + local stdio MCP across SubprocessSandbox, DeepAgents, ADK, and LangGraph | `uv run --extra langgraph python examples/06_live_deepwiki_and_stdio.py` |
| [`07_real_llm_openrouter.py`](07_real_llm_openrouter.py) | **LIVE Real-LLM** LangGraph agent via OpenRouter (`OR_API`) orchestrating DeepWiki HTTP + local stdio MCP | `uv run --extra langgraph python examples/07_real_llm_openrouter.py` |
| [`08_authenticated_mcp_oauth.py`](08_authenticated_mcp_oauth.py) | **Zero-Secret Host Auth Proof:** calls an OAuth-protected MCP from `SubprocessSandbox` while verifying `OAUTH_ACCESS_TOKEN` never enters the sandbox + `CacheMiddleware` hit stats | `uv run python examples/08_authenticated_mcp_oauth.py` |
| [`scale_benchmark/`](scale_benchmark/README.md) | **At-Scale Benchmark Suite (`S1`–`S5`):** 17 MB SQLite (115K rows) + 12-page OAuth API + 2.30 MB JSONL comparing `direct_mcp`, `mcp_plus_code`, and `mcp_code` + compiled JSON results | `cd examples/scale_benchmark && uv sync && uv run python run_scale_benchmark.py` |
