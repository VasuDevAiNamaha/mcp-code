# Getting Started

## Installation

=== "pip"

    ```bash
    pip install mcp-code
    ```

=== "uv"

    ```bash
    uv add mcp-code
    ```

=== "With SDK extras (Python 3.11+)"

    ```bash
    pip install "mcp-code[langgraph]"
    pip install "mcp-code[deepagents]"
    pip install "mcp-code[google-adk]"
    pip install "mcp-code[crewai]"
    ```

## 1. Configure Your MCP Servers (`mcp.json`)

`mcp-code` reads standard `mcp.json` files (the same format used by Claude Desktop, Cursor, VS Code, and Antigravity) with `${VAR}` and `${VAR:-default}` environment expansion:

```json
{
  "mcpServers": {
    "deepwiki": {
      "url": "https://mcp.deepwiki.com/mcp"
    },
    "workspace": {
      "command": "python",
      "args": ["examples/local_stdio_server.py"]
    },
    "github": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-github"],
      "env": {
        "GITHUB_PERSONAL_ACCESS_TOKEN": "${GITHUB_TOKEN}"
      }
    },
    "atlassian": {
      "url": "https://mcp.example.com/mcp",
      "headers": {
        "Authorization": "Bearer ${ATLASSIAN_API_TOKEN}"
      }
    }
  }
}
```

> **Security note:** `${VAR}` secrets are expanded **strictly on the host** and passed only to the official `mcp.Client` session — never to sandboxed agent code. For OAuth 2.1 (`OAuthClientProvider`), dynamic `httpx2.Auth`, and multi-tenant patterns, see [Authentication & Security](guides/authentication.md).

## 2. Call MCP Tools Like Normal Python

```python
from mcp_code import MCPRegistry, render_registry_api

with MCPRegistry.from_config("mcp.json") as registry:
    # Render live typed Python class definitions for LLM prompts
    print(render_registry_api(registry))

    deepwiki = registry.connector("deepwiki")
    toc = deepwiki.read_wiki_structure(repo_name="modelcontextprotocol/python-sdk").unwrap()
    print(toc[:400])
```

## 3. Connect Inside Any Sandbox (`connect()`)

When running inside a sandbox bridged to `MCPHostBroker` (via `SubprocessSandbox`, `DockerSandbox`, or DeepAgents' wrapped shell), scripts use a single line:

```python
from mcp_code import connect

deepwiki, workspace = connect("deepwiki", "workspace")
toc = str(deepwiki.read_wiki_structure(repo_name="modelcontextprotocol/python-sdk").unwrap())
print(workspace.word_stats(text=toc).unwrap())
```

## Lifecycle: `with` vs. Long-Lived Apps

`with` is **optional**:

- **Scripts / tests:** use `with MCPCodeLangGraph.from_config("mcp.json") as mcp_lg:` for deterministic teardown.
- **Long-lived apps (FastAPI, Streamlit, notebooks):** assign `mcp_lg = MCPCodeLangGraph.from_config("mcp.json")` anywhere — the host broker starts lazily on first use, and `weakref.finalize` cleans up on exit (or call `mcp_lg.close()` on shutdown).
