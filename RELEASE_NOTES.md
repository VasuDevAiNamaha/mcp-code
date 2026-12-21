## `mcp-code` v1.0.0

First stable production release of **`mcp-code`** — turn any MCP server into a typed, sandboxed Python coding interface with zero-secret host authentication, 4 pluggable sandboxes, BM25 tool search, native agent framework adapters, and tiered DuckDB & zero-JVM Spark Connect data engines.

### Highlights

- **Full-Lifecycle `RuntimeExtension` & Safe Entry-Point Loader:** Added `RuntimeExtension`, `BaseRuntimeExtension`, and `load_extensions_from_config()` resolving strictly installed `mcp_code.extensions` entry points with host-only `${ENV_VAR}` expansion, wired across `ScriptRunner`, all 4 sandboxes (including multi-socket `--network=none` `DockerSandbox` and `MontySandbox` host callbacks), and all 4 SDK adapters.
- **Generalized `DataHandle` Artifacts & Host-Side `SpillMiddleware`:** Extended `ArtifactRef` with `uri`, `kind`, `row_count`, and `metadata` alongside `ctx.register_handle()`, strict `file://` containment + URI-scheme allowlisting, pluggable `ArtifactInspector` / `FileSink` format writers, `LocalJsonlSpillStore`, and cross-OS host-to-container `relative_path` resolution.
- **Tier-1 Columnar Analytics (`mcp_code.ext.duckdb`, `mcp-code[data]` / `mcp-code[duckdb]`):** Automatic host-side ZSTD Parquet spilling (`ParquetSpillStore`), footer-only `inspect_parquet()`, hardened memory-capped and directory-locked DuckDB connections (`db` + `load_handle()`), child-process `format="parquet"` support, and row-capped `sql()` / `load_view()` callbacks for `MontySandbox`.
- **Tier-2 Zero-JVM Spark Connect (`mcp_code.ext.spark`, `mcp-code[spark]`):** Thin `pyspark-client` (~1.5 MB, zero JVM) routed through host-side `SparkConnectProxy` (TCP & `AF_UNIX`, zero secrets in sandbox) and unbypassable `SparkPolicyGate` (read-only, UDF/cross-join/table/path/compressed-plan guards, Arrow `.collect()` ceilings + opt-in spill, and timeout `InterruptRequest`), `atexit` session cleanup, `RemoteStageSpillStore`, `enable_monty_sql`, and Databricks / EMR / Remote presets.
- **Production PyPI & MkDocs Guides + 12 Runnable Examples:** Comprehensive PyPI `README.md` guide covering every capability with working snippets, refreshed MkDocs guides, and ready-to-run PoCs (`examples/10_duckdb_parquet_spill_agent.py`, `examples/11_spark_connect_zero_secret_agent.py`, `examples/12_custom_extension_and_contracts.py`).

### Install & Upgrade

```bash
pip install -U mcp-code

# Optional extras:
pip install "mcp-code[fast]"        # orjson + msgspec accelerated JSON
pip install "mcp-code[monty]"       # zero-FS, zero-network pure-Python MontySandbox
pip install "mcp-code[data]"        # Tier-1 DuckDB + PyArrow ZSTD Parquet spilling
pip install "mcp-code[spark]"       # Tier-2 zero-JVM Spark Connect + SparkPolicyGate
pip install "mcp-code[langgraph]"   # LangGraph / LangChain adapter
pip install "mcp-code[deepagents]"  # LangChain DeepAgents SandboxBackendProtocol wrapper
pip install "mcp-code[google-adk]"  # Google ADK BaseCodeExecutor & tools
pip install "mcp-code[crewai]"      # CrewAI BaseTool adapter
```

### Links

- **PyPI:** https://pypi.org/project/mcp-code/1.0.0/
- **Documentation:** https://byvasu.github.io/mcp-code/
- **Full Changelog:** https://github.com/byvasu/mcp-code/compare/v0.2.2...v1.0.0
