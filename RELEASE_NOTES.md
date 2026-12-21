## `mcp-code` v0.3.0

Pluggable `RuntimeExtension` architecture, `DataHandle` / host-side `SpillMiddleware` data plane, Tier-1 `DuckDBExtension` (ZSTD Parquet), and Tier-2 zero-JVM `SparkExtension` (`SparkConnectProxy` + `SparkPolicyGate`).

### Highlights

- **Full-Lifecycle `RuntimeExtension` & Safe Entry-Point Loader:** Added `RuntimeExtension`, `BaseRuntimeExtension`, and `load_extensions_from_config()` resolving strictly installed `mcp_code.extensions` entry points with host-only `${ENV_VAR}` expansion, wired into `ScriptRunner`, all 4 sandboxes (including multi-socket `--network=none` `DockerSandbox` and `MontySandbox` host callbacks), and all 4 SDK adapters.
- **Generalized `DataHandle` Artifacts & Host-Side `SpillMiddleware`:** Extended `ArtifactRef` with `uri`, `kind`, `row_count`, and `metadata` alongside `ctx.register_handle()`, strict `file://` containment + URI-scheme allowlisting, pluggable `ArtifactInspector` / `FileSink` format writers, `LocalJsonlSpillStore`, and cross-OS host-to-container `relative_path` resolution.
- **Tier-1 Columnar Analytics (`mcp_code.ext.duckdb`, `mcp-code[duckdb]` / `mcp-code[data]`):** Automatic host-side ZSTD Parquet spilling (`ParquetSpillStore`), footer-only `inspect_parquet()`, hardened memory-capped and directory-locked DuckDB connections (`db` + `load_handle()`), child-process `format="parquet"` support, and row-capped `sql()` / `load_view()` callbacks for `MontySandbox`.
- **Tier-2 Zero-JVM Spark Connect (`mcp_code.ext.spark`, `mcp-code[spark]`):** Thin `pyspark-client` (~1.5 MB, zero JVM) routed through host-side `SparkConnectProxy` (TCP & `AF_UNIX`, zero secrets in sandbox) and unbypassable `SparkPolicyGate` (read-only, UDF/cross-join/table/path/compressed-plan guards, Arrow `.collect()` ceilings + opt-in spill, and timeout `InterruptRequest`), plus `RemoteStageSpillStore` and Databricks / EMR / Remote presets.
- **Ready-to-Run Examples & Documentation:** Added [`docs/guides/data-extensions.md`](https://byvasu.github.io/mcp-code/guides/data-extensions/), [`examples/10_duckdb_parquet_spill_agent.py`](https://github.com/byvasu/mcp-code/blob/main/examples/10_duckdb_parquet_spill_agent.py), [`examples/11_spark_connect_zero_secret_agent.py`](https://github.com/byvasu/mcp-code/blob/main/examples/11_spark_connect_zero_secret_agent.py), and [`examples/12_custom_extension_and_contracts.py`](https://github.com/byvasu/mcp-code/blob/main/examples/12_custom_extension_and_contracts.py).

### Upgrade

```bash
pip install -U mcp-code
# Tier-1 local analytical compute (DuckDB + PyArrow)
pip install "mcp-code[data]>=0.3.0"
# Tier-2 zero-JVM Spark Connect (Databricks / EMR / Apache Spark 4.x)
pip install "mcp-code[spark]>=0.3.0"
```

### Links

- **PyPI:** https://pypi.org/project/mcp-code/0.3.0/
- **Documentation:** https://byvasu.github.io/mcp-code/
- **Full Changelog:** https://github.com/byvasu/mcp-code/compare/v0.2.2...v0.3.0
