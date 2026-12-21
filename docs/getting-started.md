# Getting Started

This tutorial walks you from installation to connecting live MCP servers, executing sandboxed Python, and enabling optional DuckDB / Spark Compute extensions.

## Installation

=== "Core (Python 3.10+)"

    ```bash
    pip install mcp-code
    # or with uv
    uv add mcp-code
    ```

=== "Data & Sandboxes"

    ```bash
    # Optional fast JSON (orjson + msgspec)
    pip install "mcp-code[fast]"

    # Zero-FS, zero-network pure-Python isolate (Python 3.11+)
    pip install "mcp-code[monty]"

    # Tier-1 local columnar analytics (DuckDB + PyArrow ZSTD Parquet)
    pip install "mcp-code[data]"

    # Tier-2 zero-JVM Spark Connect (Databricks / EMR / Spark 4.x)
    pip install "mcp-code[spark]"
    ```

=== "Agent Framework Adapters (Python 3.11+)"

    ```bash
    pip install "mcp-code[langgraph]"
    pip install "mcp-code[deepagents]"
    pip install "mcp-code[google-adk]"
    pip install "mcp-code[crewai]"
    ```

## 1. Configure Your MCP Servers (`mcp.json`)

`mcp-code` reads standard `mcp.json` files (compatible with Claude Desktop, Cursor, VS Code, and Antigravity) with host-only `${VAR}` and `${VAR:-default}` environment expansion, plus an optional `"extensions"` block:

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
  },
  "extensions": {
    "duckdb": {
      "memory_limit": "1GB",
      "auto_spill_bytes": 65536
    }
  }
}
```

> **Security note:** `${VAR}` secrets are expanded **strictly on the host** and passed only to the official `mcp.Client` session or host-side extension proxy — never to sandboxed agent code. For OAuth 2.1 (`OAuthClientProvider`), dynamic `httpx2.Auth`, and multi-tenant patterns, see [Authentication & Security](guides/authentication.md).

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

## 3. Run Sandboxed Scripts via `ScriptRunner`

```python
from mcp_code import MCPRegistry, PolicyGate, ScriptRunner, SubprocessSandbox

with MCPRegistry.from_config("mcp.json") as registry:
    with ScriptRunner(
        registry,
        sandbox=SubprocessSandbox(),
        policy=PolicyGate.safe_default(),
        cache=True,
    ) as runner:
        env = runner.run(
            """
toc = str(deepwiki.read_wiki_structure(repo_name="modelcontextprotocol/python-sdk").unwrap())
stats = workspace.word_stats(text=toc).unwrap()
ctx.return_result({"chars": len(toc), "stats": stats})
"""
        )
        print(env.ok, env.llm_content)
```

## 4. Connect Inside Standalone Sandbox Scripts (`connect()`)

When running scripts outside `ScriptRunner` (for example in DeepAgents' shell or a custom Docker container bridged to `MCPHostBroker`), use `connect()`:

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

## Next Steps

- Connect your agent framework: [Agent Framework Integrations](guides/sdk-integrations.md)
- Add local SQL or distributed Spark compute: [Data & Compute Extensions (DuckDB & Spark)](guides/data-extensions.md)
- Tune caching, retries, and host guardrails: [Middleware & Caching](guides/middleware.md)
- Configure OAuth 2.1 or multi-tenant credentials: [Authentication & Security](guides/authentication.md)
