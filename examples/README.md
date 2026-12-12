# `mcp-code` Examples

Examples `01`–`06` run out-of-the-box with **no API keys** and **no static stub files**. Example `07` connects a **live OpenRouter LLM** (free tier supported) to both the public DeepWiki HTTP MCP and our local stdio MCP subprocess.

| Example | What It Demonstrates | Command |
| :--- | :--- | :--- |
| [`01_standalone_python.py`](01_standalone_python.py) | Direct Python SDK (`MCPRegistry`, `Connector`, `ToolCaller`, live class rendering, pagination, `PolicyGate`) | `uv run python examples/01_standalone_python.py` |
| [`02_langgraph_agent.py`](02_langgraph_agent.py) | **`MCPCodeLangGraph`** (`SubprocessSandbox` + `MCPHostBroker` + `StateGraph` / `create_agent`) | `uv run --extra langgraph python examples/02_langgraph_agent.py` |
| [`03_google_adk_agent.py`](03_google_adk_agent.py) | **`MCPCodeADK`** (native `BaseCodeExecutor` on `LlmAgent` + `SubprocessSandbox` + state sync) | `uv run python examples/03_google_adk_agent.py` |
| [`04_deepagents_agent.py`](04_deepagents_agent.py) | **`MCPCodeDeepAgent.wrap_backend()`** (real `deepagents.backends.LocalShellBackend` + virtual `/mcp/API.py` + `connect()`) | `uv run --extra deepagents python examples/04_deepagents_agent.py` |
| [`05_crewai_agent.py`](05_crewai_agent.py) | **`MCPCodeCrewAI`** (`BaseTool` + `SubprocessSandbox` / `DockerSandbox`) | `uv run python examples/05_crewai_agent.py` |
| [`06_live_deepwiki_and_stdio.py`](06_live_deepwiki_and_stdio.py) | **LIVE** public DeepWiki HTTP MCP + local stdio MCP across SubprocessSandbox, DeepAgents, ADK, and LangGraph | `uv run --extra langgraph python examples/06_live_deepwiki_and_stdio.py` |
| [`07_real_llm_openrouter.py`](07_real_llm_openrouter.py) | **LIVE Real-LLM** LangGraph agent via OpenRouter (`OR_API`) orchestrating DeepWiki HTTP + local stdio MCP | `uv run --extra langgraph python examples/07_real_llm_openrouter.py` |
| [`agents_poc/`](agents_poc/README.md) | **LIVE A/B Benchmark POC** comparing Direct MCP vs. `mcp-code` (`create_agent` & `create_deep_agent`) using published PyPI `mcp-code` | `cd examples/agents_poc && uv sync && uv run python benchmark.py` |
