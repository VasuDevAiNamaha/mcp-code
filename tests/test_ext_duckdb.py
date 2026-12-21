"""Tests for mcp_code.ext.duckdb: ParquetSpillStore, footer inspection, hardening & sandboxes."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

duckdb = pytest.importorskip("duckdb")

from mcp_code import (  # noqa: E402
    InProcessSandbox,
    MCPRegistry,
    ScriptRunner,
    SubprocessSandbox,
    ToolResult,
    ToolSpec,
    load_extensions_from_config,
)
from mcp_code.backend.base import BaseBackend  # noqa: E402
from mcp_code.ext.duckdb import (  # noqa: E402
    DuckDBExtension,
    ParquetSpillStore,
    create_duckdb_connection,
    inspect_parquet,
)


class _LargeSalesBackend(BaseBackend):
    def __init__(self, count: int = 120) -> None:
        super().__init__("sales")
        self._rows = [
            {
                "id": i,
                "region": ("APAC", "EMEA", "AMER")[i % 3],
                "amount": float((i + 1) * 10),
                "notes": "padding-" + ("x" * 120),
            }
            for i in range(count)
        ]

    async def list_tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                server=self.name,
                name="list_orders",
                description="Return sales orders",
                input_schema={"type": "object", "properties": {}},
                read_only=True,
            )
        ]

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult[Any]:
        if name == "list_orders":
            return ToolResult(server=self.name, tool=name, ok=True, data=list(self._rows))
        return ToolResult.failure(self.name, name, f"unknown tool {name}")


def test_parquet_spill_store_pyarrow_and_duckdb_fallback(tmp_path: Path) -> None:
    rows = [{"id": i, "region": "APAC", "val": i * 2.5} for i in range(50)]

    store_arrow = ParquetSpillStore(tmp_path / "arrow", use_pyarrow=True)
    ref_arrow = store_arrow.write_rows(rows, name="orders", run_id="r1")
    assert ref_arrow.kind == "dataset"
    assert ref_arrow.mime_type == "application/vnd.apache.parquet"
    assert ref_arrow.row_count == 50
    assert Path(ref_arrow.path).exists()
    assert ref_arrow.metadata["compression"] == "zstd"

    insp = inspect_parquet(Path(ref_arrow.path))
    assert insp.row_count == 50
    assert set(insp.schema) == {"id", "region", "val"}

    # Verify DuckDB-only fallback path (use_pyarrow=False) produces identical Parquet.
    store_duck = ParquetSpillStore(tmp_path / "duck", use_pyarrow=False)
    ref_duck = store_duck.write_rows(rows, name="orders", run_id="r2")
    assert ref_duck.row_count == 50
    insp2 = inspect_parquet(Path(ref_duck.path))
    assert insp2.row_count == 50
    assert set(insp2.schema) == {"id", "region", "val"}


def test_hardened_duckdb_blocks_outside_files_and_config_changes(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("top-secret", encoding="utf-8")

    con = create_duckdb_connection(scratch_dir=scratch, memory_limit="256MB", threads=2)
    try:
        with pytest.raises(duckdb.Error):
            con.execute(f"SELECT * FROM read_text('{outside.as_posix()}')").fetchall()
        with pytest.raises(duckdb.Error):
            con.execute("SET memory_limit = '64GB'")
    finally:
        con.close()


def test_duckdb_extension_end_to_end_inprocess_and_subprocess(tmp_path: Path) -> None:
    reg = MCPRegistry()
    reg.add_backend(_LargeSalesBackend(count=120))
    expected_total = sum((i + 1) * 10 for i in range(120))

    # 1. InProcessSandbox
    ext1 = DuckDBExtension(memory_limit="256MB", threads=2, auto_spill_bytes=1024)
    with ScriptRunner(
        reg,
        sandbox=InProcessSandbox(),
        scratch_dir=tmp_path / "inproc",
        extensions=[ext1],
    ) as r:
        env = r.run(
            """
res = sales.list_orders()
assert res.meta.get("spilled") is True
load_handle(res, view="orders")
summary = db.execute("SELECT COUNT(*) AS n, SUM(amount) AS total FROM orders").fetchone()
ctx.return_result({"count": summary[0], "total": summary[1]})
"""
        )
        assert env.ok, env.stderr
        assert env.llm_content == {"count": 120, "total": float(expected_total)}

    # 2. SubprocessSandbox (real OS subprocess with zero host env secrets)
    ext2 = DuckDBExtension(memory_limit="256MB", threads=2, auto_spill_bytes=1024)
    with ScriptRunner(
        reg,
        sandbox=SubprocessSandbox(python_executable=sys.executable),
        scratch_dir=tmp_path / "subproc",
        extensions=[ext2],
    ) as r2:
        env2 = r2.run(
            """
res = sales.list_orders()
load_handle(res, view="orders")
by_reg = db.sql(
    "SELECT region, COUNT(*) AS n, SUM(amount) AS s FROM orders GROUP BY region ORDER BY region"
).fetchall()
ctx.return_result({"regions": [(r[0], r[1], float(r[2])) for r in by_reg]})
"""
        )
        assert env2.ok, env2.stderr
        regions = env2.llm_content["regions"]
        assert len(regions) == 3
        assert sum(r[1] for r in regions) == 120
        assert sum(r[2] for r in regions) == float(expected_total)


def test_duckdb_parquet_file_sink_and_monty_sql_bridge(tmp_path: Path) -> None:
    reg = MCPRegistry()
    reg.add_backend(_LargeSalesBackend(count=30))
    ext = DuckDBExtension(memory_limit="256MB", auto_spill_bytes=None, monty_max_rows=5)

    with ScriptRunner(
        reg,
        sandbox=InProcessSandbox(),
        scratch_dir=tmp_path,
        extensions=[ext],
    ):
        pq_out = tmp_path / "saved.parquet"
        res = reg.connector("sales").save_to_file(pq_out, format="parquet").list_orders()
        assert res.ok
        assert pq_out.exists()

        # Verify Monty host-callback sql() caps rows at monty_max_rows=5
        fns = ext.monty_functions(run_id="monty_1", scratch_dir=tmp_path)
        view_info = fns["load_view"](pq_out, "saved_orders")
        assert "amount" in view_info["columns"]
        rows = fns["sql"]("SELECT id, region FROM saved_orders ORDER BY id", max_rows=50)
        assert len(rows) == 5
        assert rows[0]["id"] == 0
        ext.on_run_end(run_id="monty_1", timed_out=False)


def test_duckdb_extension_config_loading() -> None:
    loaded = load_extensions_from_config(
        {
            "mcpServers": {},
            "extensions": {
                "duckdb": {"memory_limit": "512MB", "threads": 2, "auto_spill_bytes": 32768},
            },
        },
        factories={"duckdb": DuckDBExtension},
    )
    assert len(loaded) == 1
    assert isinstance(loaded[0], DuckDBExtension)
    assert loaded[0].memory_limit == "512MB"
    assert loaded[0].threads == 2


def test_duckdb_subprocess_file_sink_inspector_and_cross_os_relative_path(tmp_path: Path) -> None:
    from mcp_code.ext.duckdb import load_handle

    # 1. SubprocessSandbox registers parquet FileSink writer & .parquet footer inspector in prelude
    reg = MCPRegistry()
    reg.add_backend(_LargeSalesBackend(count=15))
    ext = DuckDBExtension(memory_limit="256MB", threads=2, auto_spill_bytes=None)
    with ScriptRunner(
        reg,
        sandbox=SubprocessSandbox(python_executable=sys.executable),
        scratch_dir=tmp_path / "sub_pq",
        extensions=[ext],
    ) as runner:
        env = runner.run(
            """
pq_path = scratch_dir / "child_orders.parquet"
res = sales.save_to_file(pq_path, format="parquet").list_orders()
assert res.ok
ref = ctx.register_artifact("orders_pq", pq_path, summary="Parquet saved in subprocess")
ctx.return_result({"rows": ref.row_count, "schema": list(ref.schema)})
"""
        )
        assert env.ok, env.stderr
        assert env.llm_content["rows"] == 15
        assert set(env.llm_content["schema"]) == {"id", "region", "amount", "notes"}
        assert len(env.artifacts) == 1
        assert env.artifacts[0].row_count == 15

    # 2. Cross-OS host->container relative_path fallback (e.g. Windows host -> Linux /scratch)
    scratch = tmp_path / "container_scratch"
    store = ParquetSpillStore(scratch)
    ref = store.write_rows([{"id": 1, "v": 10}, {"id": 2, "v": 20}], name="orders", run_id="r1")
    rel = ref.metadata["relative_path"]
    assert not rel.startswith("/")
    assert "\\" not in rel

    # Simulate foreign host path that does not exist inside the container
    foreign_manifest = {
        "spilled": True,
        "handle": {
            **ref.to_dict(),
            "path": r"C:\ForeignHost\Temp\spills\r1\orders.parquet",
            "uri": "file:///C:/ForeignHost/Temp/spills/r1/orders.parquet",
        },
    }
    con = create_duckdb_connection(scratch_dir=scratch, memory_limit="256MB", threads=1)
    try:
        load_handle(foreign_manifest, con=con, view="v_foreign", scratch_dir=scratch)
        total = con.execute("SELECT SUM(v) FROM v_foreign").fetchone()[0]
        assert total == 30

        # Path traversal in relative_path must still be rejected
        bad_manifest = {
            "spilled": True,
            "handle": {
                **foreign_manifest["handle"],
                "metadata": {"format": "parquet", "relative_path": "../escape.parquet"},
            },
        }
        with pytest.raises(ValueError, match="outside allowed root"):
            load_handle(bad_manifest, con=con, scratch_dir=scratch)
    finally:
        con.close()

    # 3. Prelude always emits POSIX /scratch paths & atexit cleanup
    prelude = "\n".join(ext.prelude_lines(Path("/scratch")))
    assert "'/scratch'" in prelude
    assert "atexit" in prelude
    assert "db.close" in prelude
