# `mcp-code` Examples

All examples run out-of-the-box with **no API keys** and **no static stub files**. Examples `01`–`05` use two real in-process base-SDK MCP servers (`atlassian` + `github` in [`_demo_server.py`](_demo_server.py)); Example `06` connects live to the **public DeepWiki HTTP MCP** (`https://mcp.deepwiki.com/mcp`) AND a **real local stdio MCP subprocess** ([`local_stdio_server.py`](local_stdio_server.py)).

| Example | What It Demonstrates | Command |
| :--- | :--- | :--- |
| [`01_standalone_python.py`](01_standalone_python.py) | Direct Python SDK (`MCPRegistry`, `Connector`, `ToolCaller`, live class rendering, pagination, `PolicyGate`) | `uv run python examples/01_standalone_python.py` |
| [`02_langgraph_agent.py`](02_langgraph_agent.py) | **`MCPCodeLangGraph`** (`SubprocessSandbox` + `MCPHostBroker` + `StateGraph` / `create_agent`) | `uv run --extra langgraph python examples/02_langgraph_agent.py` |
| [`03_google_adk_agent.py`](03_google_adk_agent.py) | **`MCPCodeADK`** (native `BaseCodeExecutor` on `LlmAgent` + `SubprocessSandbox` + state sync) | `uv run python examples/03_google_adk_agent.py` |
| [`04_deepagents_agent.py`](04_deepagents_agent.py) | **`MCPCodeDeepAgent.wrap_backend()`** (wraps DeepAgents' shell sandbox + virtual `/mcp/API.py` + `connect()`) | `uv run --extra langgraph python examples/04_deepagents_agent.py` |
| [`05_crewai_agent.py`](05_crewai_agent.py) | **`MCPCodeCrewAI`** (`BaseTool` + `SubprocessSandbox` / `DockerSandbox`) | `uv run python examples/05_crewai_agent.py` |
| [`06_live_deepwiki_and_stdio.py`](06_live_deepwiki_and_stdio.py) | **LIVE** public DeepWiki HTTP MCP + local stdio MCP across SubprocessSandbox, DeepAgents, ADK, and LangGraph | `uv run --extra langgraph python examples/06_live_deepwiki_and_stdio.py` |
