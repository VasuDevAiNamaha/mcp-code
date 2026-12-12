# `mcp-code` Examples

Every example connects to two real in-process base-SDK MCP servers (`atlassian` and `github` in [`_demo_server.py`](_demo_server.py)), so you can run them immediately with **no API keys** and **no static stub files**.

| Example | SDK / Framework | Command |
| :--- | :--- | :--- |
| [`01_standalone_python.py`](01_standalone_python.py) | Pure Python (`MCPRegistry`, `Connector`, `ToolCaller`, live class renderer) | `uv run python examples/01_standalone_python.py` |
| [`02_langgraph_agent.py`](02_langgraph_agent.py) | **LangGraph** (`StateGraph`, `ToolNode`, `content_and_artifact`, `inline_api=True`) | `uv run --extra langgraph python examples/02_langgraph_agent.py` |
| [`03_google_adk_agent.py`](03_google_adk_agent.py) | **Google ADK** (`LlmAgent`, `save_artifact`, `session.state`, `skip_summarization`) | `uv run python examples/03_google_adk_agent.py` |
| [`04_deepagents_agent.py`](04_deepagents_agent.py) | **LangChain DeepAgents** (shared `/scratch` workspace + auto-eviction) | `uv run --extra langgraph python examples/04_deepagents_agent.py` |
| [`05_crewai_agent.py`](05_crewai_agent.py) | **CrewAI** (`BaseTool` + `Agent` with `inline_api=True`) | `uv run python examples/05_crewai_agent.py` |

## Switching to Real MCP Servers

Replace `demo_registry()` with your standard `mcp.json`:

```python
from mcp_code import MCPRegistry

with MCPRegistry.from_config("mcp.json") as registry:
    ...
```

## Progressive Discovery vs. Inline Python Classes

- **Small catalogs (1–3 MCP servers):** Pass `inline_api=True` to `create_*_tools(runner, inline_api=True)`. The LLM receives one `run_mcp_code` tool whose description contains the live rendered Python `class` definitions for every connected MCP server (zero discovery round-trips).
- **Large catalogs (5+ MCP servers):** Keep `inline_api=False` (default). The LLM gets `list_mcp_connectors`, `inspect_mcp_connector` (which renders the live Python `class` for only the requested server), and `run_mcp_code`.
