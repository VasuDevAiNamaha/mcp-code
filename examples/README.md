# `mcp-code` Examples

Examples `01`–`06`, `08`, and `09` run out of the box with **no external API keys**. Example `07` and [`scale_benchmark/`](scale_benchmark/README.md) connect a **live OpenRouter LLM** (free tier supported).

| Example | What It Demonstrates | Command |
| :--- | :--- | :--- |
| [`01_standalone_python.py`](01_standalone_python.py) | Direct Python SDK (`MCPRegistry`, `Connector`, `ToolCaller`, `CacheMiddleware`, live MCP 2.3 class rendering, pagination, `PolicyGate`) | `uv run python examples/01_standalone_python.py` |
| [`02_langgraph_agent.py`](02_langgraph_agent.py) | **`MCPCodeLangGraph`** (`SubprocessSandbox` + `MCPHostBroker` + `StateGraph` / `create_agent`) | `uv run --extra langgraph python examples/02_langgraph_agent.py` |
| [`03_google_adk_agent.py`](03_google_adk_agent.py) | **`MCPCodeADK`** (native `BaseCodeExecutor` on `LlmAgent` + `SubprocessSandbox` + state sync) | `uv run python examples/03_google_adk_agent.py` |
| [`04_deepagents_agent.py`](04_deepagents_agent.py) | **`MCPCodeDeepAgent.wrap_backend()`** (real `deepagents.backends.LocalShellBackend` + virtual `/mcp/API.py` + `connect()`) | `uv run --extra deepagents python examples/04_deepagents_agent.py` |
| [`05_crewai_agent.py`](05_crewai_agent.py) | **`MCPCodeCrewAI`** (`BaseTool` + `SubprocessSandbox` / `DockerSandbox`) | `uv run python examples/05_crewai_agent.py` |
| [`06_live_deepwiki_and_stdio.py`](06_live_deepwiki_and_stdio.py) | **LIVE** public DeepWiki HTTP MCP + local stdio MCP across SubprocessSandbox, DeepAgents, ADK, and LangGraph | `uv run --extra langgraph python examples/06_live_deepwiki_and_stdio.py` |
| [`07_real_llm_openrouter.py`](07_real_llm_openrouter.py) | **LIVE Real-LLM** LangGraph agent via OpenRouter (`OR_API`) orchestrating DeepWiki HTTP + local stdio MCP | `uv run --extra langgraph python examples/07_real_llm_openrouter.py` |
| [`08_authenticated_mcp_oauth.py`](08_authenticated_mcp_oauth.py) | **Zero-Secret Host Auth Proof:** calls an OAuth-protected MCP from `SubprocessSandbox` while verifying credentials never enter the sandbox | `uv run python examples/08_authenticated_mcp_oauth.py` |
| [`09_middleware_and_caching.py`](09_middleware_and_caching.py) | **Middleware & Caching Suite:** live verification of `CacheMiddleware` (LRU+TTL & write invalidation), `Retry`, `Transform`, `FileSink`, `DryRun`, custom `PolicyGate`, `Trace`, and custom `BaseMiddleware` on `MCPHostBroker` | `uv run python examples/09_middleware_and_caching.py` |
| [`10_duckdb_parquet_spill_agent.py`](10_duckdb_parquet_spill_agent.py) | **Tier-1 DuckDB + Host ZSTD Parquet Spill:** spills 5,000 rows (>1.3 MB JSON → ~15 KB Parquet) on host, verifies hardened directory lock, and runs a live OpenRouter LangGraph agent (`OR_API`) | `uv run --extra data --extra langgraph python examples/10_duckdb_parquet_spill_agent.py` |
| [`11_spark_connect_zero_secret_agent.py`](11_spark_connect_zero_secret_agent.py) | **Tier-2 Zero-JVM Spark Connect + `SparkPolicyGate`:** queries 50,000 Parquet rows on Apache Spark 4.0 Connect (Docker/Databricks/EMR) with zero sandbox secrets, live policy blocks, and OpenRouter LangGraph agent (`OR_API`) | `uv run --extra spark --extra langgraph python examples/11_spark_connect_zero_secret_agent.py` |
| [`scale_benchmark/`](scale_benchmark/README.md) | **Reproducible Scaling Benchmark Suite:** 17 MB SQLite (115K rows) + 12-page OAuth API + 2.3 MB JSONL + compiled JSON results | `cd examples/scale_benchmark && uv sync && uv run python run_scale_benchmark.py` |
