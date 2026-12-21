"""Tier-1 local columnar compute extension powered by DuckDB & ZSTD Parquet.

Requires ``pip install "mcp-code[duckdb]"`` (and optionally ``pyarrow`` for
zero-copy Python-to-Parquet encoding).

Features:
* Host-side :class:`ParquetSpillStore` automatically spills oversized MCP
  responses directly to ZSTD-compressed Parquet before crossing the HTTP bridge.
* Footer-only :func:`inspect_parquet` extracts schema, column types, and row
  counts in milliseconds without scanning data pages.
* Hardened sandbox DuckDB connections enforce ``memory_limit``, ``threads``,
  ``temp_directory`` (automatic out-of-core disk spill), ``allowed_directories``,
  disabled extension auto-loading, and ``lock_configuration = true``.
* Safe host ``sql()`` callback for :class:`~mcp_code.sandbox.MontySandbox`.
"""

from __future__ import annotations

import contextlib
import os
import re
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from urllib.request import url2pathname

from mcp_code._env import resolve_contained_path
from mcp_code._json import dumps_bytes
from mcp_code.context import ArtifactInspection, ArtifactInspector
from mcp_code.envelope import ArtifactRef
from mcp_code.extensions import BaseRuntimeExtension
from mcp_code.middleware import FileWriter, Middleware
from mcp_code.spill import SpillMiddleware, _extract_tabular_rows, _infer_schema, _safe_segment
from mcp_code.types import ToolCallRecord, ToolResult

__all__ = [
    "DuckDBExtension",
    "ParquetSpillStore",
    "create_duckdb_connection",
    "inspect_parquet",
    "load_handle",
    "write_parquet_file_sink",
]

ENV_DUCKDB_MEMORY_LIMIT = "MCP_CODE_DUCKDB_MEMORY_LIMIT"
ENV_DUCKDB_THREADS = "MCP_CODE_DUCKDB_THREADS"
ENV_DUCKDB_ALLOW_EXTERNAL = "MCP_CODE_DUCKDB_ALLOW_EXTERNAL"

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MEM_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)?\s*(?:B|KB|MB|GB|TB|KiB|MiB|GiB|TiB)$", re.IGNORECASE)


def _require_duckdb() -> Any:
    try:
        import duckdb
    except ImportError as exc:
        raise ImportError(
            'DuckDBExtension requires duckdb. Install with `pip install "mcp-code[duckdb]"`.'
        ) from exc
    return duckdb


def _try_pyarrow() -> tuple[Any, Any] | None:
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:
        return None
    return pa, pq


def _sql_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _validate_memory_limit(memory_limit: str) -> str:
    cleaned = memory_limit.strip()
    if not _MEM_RE.match(cleaned):
        raise ValueError(
            f"Invalid DuckDB memory_limit {memory_limit!r} (expected e.g. '512MB', '1GB', '4GiB')"
        )
    return cleaned


def _write_rows_to_parquet(
    rows: Sequence[Mapping[str, Any]],
    path: Path,
    *,
    compression: str = "zstd",
    use_pyarrow: bool = True,
) -> tuple[list[str], dict[str, str]]:
    """Write ``rows`` to a ZSTD-compressed Parquet file and return ``(columns, dtypes)``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if use_pyarrow:
        pa_pair = _try_pyarrow()
        if pa_pair is not None:
            pa, pq = pa_pair
            table = pa.Table.from_pylist(list(rows))
            pq.write_table(table, path, compression=compression)
            dtypes = {field.name: str(field.type) for field in table.schema}
            return list(dtypes.keys()), dtypes

    duckdb = _require_duckdb()
    tmp_ndjson = path.with_suffix(f".{uuid.uuid4().hex[:8]}.ndjson.tmp")
    try:
        with tmp_ndjson.open("wb") as fh:
            for row in rows:
                fh.write(dumps_bytes(row))
                fh.write(b"\n")
        con = duckdb.connect(":memory:")
        try:
            comp = compression.lower()
            if comp not in {"zstd", "snappy", "gzip", "uncompressed", "lz4"}:
                comp = "zstd"
            rel = con.read_json(tmp_ndjson.as_posix())
            rel.to_parquet(path.as_posix(), compression=comp)
            pq_rel = con.read_parquet(path.as_posix())
            dtypes = {
                str(col): str(dt) for col, dt in zip(pq_rel.columns, pq_rel.dtypes, strict=False)
            }
            return list(dtypes.keys()), dtypes
        finally:
            con.close()
    finally:
        with contextlib.suppress(OSError):
            tmp_ndjson.unlink()


class ParquetSpillStore:
    """Host-side columnar :class:`~mcp_code.spill.SpillStore` writing ZSTD Parquet files.

    Uses zero-copy ``pyarrow`` when installed and falls back automatically to
    DuckDB's native C++ streaming JSON-to-Parquet converter otherwise.
    """

    def __init__(
        self,
        scratch_dir: str | Path,
        *,
        compression: str = "zstd",
        use_pyarrow: bool = True,
    ) -> None:
        self.scratch_dir = Path(scratch_dir).resolve()
        self.compression = compression
        self.use_pyarrow = use_pyarrow

    def _target_path(self, *, name: str, suffix: str, run_id: str | None) -> Path:
        run_seg = _safe_segment(run_id, "shared") if run_id else "shared"
        file_seg = _safe_segment(name, "dataset")
        target = (
            self.scratch_dir / "spills" / run_seg / f"{file_seg}_{uuid.uuid4().hex[:8]}{suffix}"
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def write_rows(
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        name: str,
        run_id: str | None = None,
    ) -> ArtifactRef:
        path = self._target_path(name=name, suffix=".parquet", run_id=run_id)
        columns, dtypes = _write_rows_to_parquet(
            rows,
            path,
            compression=self.compression,
            use_pyarrow=self.use_pyarrow,
        )
        size = path.stat().st_size
        return ArtifactRef(
            name=name,
            path=str(path),
            uri=path.as_uri(),
            kind="dataset",
            mime_type="application/vnd.apache.parquet",
            size_bytes=size,
            row_count=len(rows),
            schema=columns or _infer_schema(rows),
            summary=f"Spilled {len(rows)} rows ({size:,} bytes, Parquet/{self.compression}) "
            f"to {path.name}",
            metadata={
                "format": "parquet",
                "compression": self.compression,
                "dtypes": dtypes,
                "store": "local_parquet",
                "relative_path": path.relative_to(self.scratch_dir).as_posix(),
            },
        )

    def write_payload(
        self,
        data: Any,
        *,
        name: str,
        run_id: str | None = None,
    ) -> ArtifactRef:
        path = self._target_path(name=name, suffix=".json", run_id=run_id)
        encoded = dumps_bytes(data)
        path.write_bytes(encoded)
        schema = list(data.keys())[:32] if isinstance(data, Mapping) else []
        return ArtifactRef(
            name=name,
            path=str(path),
            uri=path.as_uri(),
            kind="dataset",
            mime_type="application/json",
            size_bytes=len(encoded),
            schema=[str(k) for k in schema],
            summary=f"Spilled payload ({len(encoded):,} bytes) to {path.name}",
            metadata={
                "format": "json",
                "store": "local_parquet",
                "relative_path": path.relative_to(self.scratch_dir).as_posix(),
            },
        )


def inspect_parquet(path: Path, max_preview: int = 400) -> ArtifactInspection:
    """Footer-only Parquet inspection returning schema, dtypes, and exact row count."""
    size = path.stat().st_size if path.exists() else 0
    pa_pair = _try_pyarrow()
    if pa_pair is not None:
        _, pq = pa_pair
        pf = pq.ParquetFile(path)
        meta = pf.metadata
        arrow_schema = pf.schema_arrow
        cols = tuple(arrow_schema.names)
        dtypes = {field.name: str(field.type) for field in arrow_schema}
        row_count = int(meta.num_rows) if meta is not None else None
        num_rgs = int(meta.num_row_groups) if meta is not None else 0
        summary = f"Parquet(rows={row_count}, row_groups={num_rgs}, cols={list(cols[:12])})"
        return ArtifactInspection(
            size_bytes=size,
            schema=cols,
            preview=summary[:max_preview],
            row_count=row_count,
            metadata={"format": "parquet", "dtypes": dtypes, "row_groups": num_rgs},
        )

    duckdb = _require_duckdb()
    con = duckdb.connect(":memory:")
    try:
        pq_rel = con.read_parquet(path.as_posix())
        cols = tuple(str(c) for c in pq_rel.columns)
        dtypes = {str(col): str(dt) for col, dt in zip(pq_rel.columns, pq_rel.dtypes, strict=False)}
        count_row = con.execute(
            "SELECT COALESCE(SUM(num_rows), 0) FROM parquet_file_metadata(?)",
            [path.as_posix()],
        ).fetchone()
        row_count = int(count_row[0]) if count_row is not None else None
        summary = f"Parquet(rows={row_count}, cols={list(cols[:12])})"
        return ArtifactInspection(
            size_bytes=size,
            schema=cols,
            preview=summary[:max_preview],
            row_count=row_count,
            metadata={"format": "parquet", "dtypes": dtypes},
        )
    finally:
        con.close()


def write_parquet_file_sink(path: Path, result: ToolResult[Any], append: bool) -> None:
    """Custom :class:`~mcp_code.middleware.FileSink` writer for ``format='parquet'``."""
    rows, _ = _extract_tabular_rows(result.data)
    if rows is None:
        if isinstance(result.data, Mapping):
            rows = [result.data]
        else:
            raise ValueError(
                "Parquet FileSink requires tabular list[dict] or dict data "
                f"(got {type(result.data).__name__})"
            )
    if append and path.exists():
        pa_pair = _try_pyarrow()
        if pa_pair is not None:
            pa, pq = pa_pair
            existing = pq.read_table(path)
            incoming = pa.Table.from_pylist(list(rows))
            combined = pa.concat_tables([existing, incoming], promote_options="default")
            pq.write_table(combined, path, compression="zstd")
            return
    _write_rows_to_parquet(rows, path, compression="zstd")


def create_duckdb_connection(
    *,
    scratch_dir: str | Path,
    memory_limit: str = "1GB",
    threads: int = 4,
    allow_external_access: bool = False,
) -> Any:
    """Create a memory-capped, directory-locked DuckDB connection for sandboxed scripts."""
    duckdb = _require_duckdb()
    resolved_scratch = Path(scratch_dir).resolve()
    resolved_scratch.mkdir(parents=True, exist_ok=True)
    tmp_dir = resolved_scratch / ".duckdb_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    valid_mem = _validate_memory_limit(memory_limit)
    valid_threads = max(1, int(threads))
    con = duckdb.connect(
        ":memory:",
        config={
            "memory_limit": valid_mem,
            "threads": valid_threads,
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
            "allow_community_extensions": False,
        },
    )
    con.execute(f"SET temp_directory = {_sql_quote(tmp_dir.as_posix())}")
    if not allow_external_access:
        con.execute(f"SET allowed_directories = [{_sql_quote(resolved_scratch.as_posix())}]")
        con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")
    return con


def _extract_handle_path(handle: Any) -> tuple[str, str, str]:
    """Extract ``(local_path_or_uri, format_hint, relative_path)`` from a data handle."""
    if isinstance(handle, ToolResult):
        return _extract_handle_path(handle.data)
    if isinstance(handle, ArtifactRef):
        fmt = str(handle.metadata.get("format", ""))
        rel = str(handle.metadata.get("relative_path", "") or "")
        return handle.path or handle.uri or "", fmt, rel
    if isinstance(handle, Path):
        return str(handle), handle.suffix.lstrip(".").lower(), ""
    if isinstance(handle, str):
        parsed = urlsplit(handle)
        if parsed.scheme.lower() == "file":
            p = url2pathname(parsed.path)
            return p, Path(p).suffix.lstrip(".").lower(), ""
        return handle, Path(handle).suffix.lstrip(".").lower(), ""
    if isinstance(handle, Mapping):
        if "handle" in handle and isinstance(handle["handle"], Mapping):
            return _extract_handle_path(handle["handle"])
        meta = handle.get("metadata")
        fmt = str(meta.get("format", "")) if isinstance(meta, Mapping) else ""
        rel = str(meta.get("relative_path", "") or "") if isinstance(meta, Mapping) else ""
        raw_path = str(handle.get("path", "") or "")
        if raw_path:
            return raw_path, fmt or Path(raw_path).suffix.lstrip(".").lower(), rel
        raw_uri = str(handle.get("uri", "") or "")
        if raw_uri:
            loc, uri_fmt, _ = _extract_handle_path(raw_uri)
            return loc, fmt or uri_fmt, rel
    raise ValueError(f"Unsupported data handle: {type(handle).__name__}")


def load_handle(
    handle: Any,
    *,
    con: Any = None,
    view: str | None = None,
    scratch_dir: str | Path | None = None,
) -> Any:
    """Load a spilled MCP manifest, ``ArtifactRef``, or file path lazily into DuckDB.

    When ``view`` is given (e.g. ``load_handle(res, con=db, view="disputes")``),
    registers a SQL view on ``con`` and returns the lazy DuckDB relation.
    """
    if con is None:
        raise ValueError("load_handle() requires an active DuckDB connection (`con=db`)")

    raw_loc, fmt, rel_path = _extract_handle_path(handle)
    if not raw_loc and not rel_path:
        raise ValueError("Data handle contains neither a local path nor a URI")

    resolved_scratch = scratch_dir or os.environ.get("MCP_CODE_SCRATCH_DIR")
    parsed = urlsplit(raw_loc)
    is_local = (
        not raw_loc
        or not parsed.scheme
        or parsed.scheme.lower() == "file"
        or len(parsed.scheme) == 1
    )
    if is_local:
        local_str = url2pathname(parsed.path) if parsed.scheme.lower() == "file" else raw_loc
        if resolved_scratch:
            scratch_root = Path(resolved_scratch)
            try:
                p = resolve_contained_path(local_str, scratch_root)
            except ValueError:
                if rel_path:
                    p = resolve_contained_path(rel_path, scratch_root)
                else:
                    raise
            if not p.exists() and rel_path:
                alt = resolve_contained_path(rel_path, scratch_root)
                if alt.exists():
                    p = alt
        else:
            p = Path(local_str).resolve()
        loc = p.as_posix()
        fmt = fmt or p.suffix.lstrip(".").lower()
    else:
        loc = raw_loc

    if fmt == "parquet":
        rel = con.read_parquet(loc)
    elif fmt in ("jsonl", "ndjson", "json"):
        rel = con.read_json(loc)
    elif fmt == "csv":
        rel = con.read_csv(loc)
    else:
        rel = con.read_parquet(loc)

    if view is not None:
        if not _IDENT_RE.match(view):
            raise ValueError(f"Invalid SQL view identifier: {view!r}")
        rel.create_view(view, replace=True)
        return con.table(view)
    return rel


class _LazyDuckDBConnection:
    """Defers ``import duckdb`` and connection setup until script code actually uses ``db``."""

    def __init__(self, factory: Callable[[], Any]) -> None:
        self._factory = factory
        self._con: Any = None

    def _get(self) -> Any:
        if self._con is None:
            self._con = self._factory()
        return self._con

    def __getattr__(self, name: str) -> Any:
        return getattr(self._get(), name)

    def close(self) -> None:
        if self._con is not None:
            with contextlib.suppress(Exception):
                self._con.close()
            self._con = None


class DuckDBExtension(BaseRuntimeExtension):
    """Tier-1 local analytical compute extension for ``mcp-code`` (1 MB - 50 GB).

    * Spills oversized MCP tool responses on the host directly to ZSTD Parquet.
    * Pre-binds a hardened, memory-capped ``db`` DuckDB connection and
      ``load_handle(handle, view=...)`` inside Python sandboxes.
    * Exposes a bounded host ``sql(query, max_rows=...)`` function to
      :class:`~mcp_code.sandbox.MontySandbox`.
    """

    name = "duckdb"

    def __init__(
        self,
        *,
        memory_limit: str = "1GB",
        threads: int = 4,
        auto_spill_bytes: int | None = 65_536,
        sample_rows: int = 5,
        compression: str = "zstd",
        allow_external_access: bool = False,
        monty_max_rows: int = 500,
    ) -> None:
        self.memory_limit = _validate_memory_limit(memory_limit)
        self.threads = max(1, int(threads))
        self.auto_spill_bytes = auto_spill_bytes
        self.sample_rows = max(0, int(sample_rows))
        self.compression = compression
        self.allow_external_access = allow_external_access
        self.monty_max_rows = max(1, int(monty_max_rows))

        self._scratch_dir: Path | None = None
        self._spill_store: ParquetSpillStore | None = None
        self._spill_mw: SpillMiddleware | None = None
        self._run_conns: dict[str, Any] = {}
        self._lock = threading.Lock()

    @property
    def spill_store(self) -> ParquetSpillStore | None:
        return self._spill_store

    def start(self, *, scratch_dir: Path) -> None:
        _require_duckdb()
        self._scratch_dir = scratch_dir.resolve()
        self._spill_store = ParquetSpillStore(self._scratch_dir, compression=self.compression)
        if self.auto_spill_bytes is not None:
            self._spill_mw = SpillMiddleware(
                self._spill_store,
                max_inline_bytes=self.auto_spill_bytes,
                sample_rows=self.sample_rows,
            )

    def stop(self) -> None:
        with self._lock:
            conns = list(self._run_conns.values())
            self._run_conns.clear()
        for con in conns:
            with contextlib.suppress(Exception):
                con.close()
        self._spill_mw = None
        self._spill_store = None

    def middlewares(self) -> Sequence[Middleware]:
        return (self._spill_mw,) if self._spill_mw is not None else ()

    def sandbox_env(
        self,
        *,
        run_id: str,
        host_override: str | None = None,
        unix_socket_overrides: Mapping[Path, str] | None = None,
    ) -> Mapping[str, str]:
        return {
            ENV_DUCKDB_MEMORY_LIMIT: self.memory_limit,
            ENV_DUCKDB_THREADS: str(self.threads),
            ENV_DUCKDB_ALLOW_EXTERNAL: "1" if self.allow_external_access else "0",
        }

    def prelude_lines(self, scratch_dir: Path) -> Sequence[str]:
        scratch_posix = scratch_dir.as_posix()
        return (
            "import atexit as _duck_atexit",
            "import os as _duck_os",
            "from mcp_code.context import register_artifact_inspector as _mcp_reg_inspector",
            "from mcp_code.middleware import register_file_writer as _mcp_reg_writer",
            "from mcp_code.ext.duckdb import ("
            "_LazyDuckDBConnection as _MCPLazyDuckDB, "
            "create_duckdb_connection as _mcp_create_duckdb, "
            "inspect_parquet as _mcp_inspect_parquet, "
            "load_handle as _mcp_load_handle, "
            "write_parquet_file_sink as _mcp_write_parquet)",
            "_mcp_reg_writer('parquet', _mcp_write_parquet)",
            "_mcp_reg_inspector('.parquet', _mcp_inspect_parquet)",
            "_mcp_reg_inspector('application/vnd.apache.parquet', _mcp_inspect_parquet)",
            "db = _MCPLazyDuckDB(lambda: _mcp_create_duckdb("
            f"scratch_dir={scratch_posix!r}, "
            f"memory_limit=_duck_os.environ.get({ENV_DUCKDB_MEMORY_LIMIT!r}, "
            f"{self.memory_limit!r}), "
            f"threads=int(_duck_os.environ.get({ENV_DUCKDB_THREADS!r}, {str(self.threads)!r})), "
            f"allow_external_access=_duck_os.environ.get({ENV_DUCKDB_ALLOW_EXTERNAL!r}) == '1'))",
            "_duck_atexit.register(db.close)",
            "def load_handle(handle, *, view=None):",
            f"    return _mcp_load_handle(handle, con=db._get(), view=view, "
            f"scratch_dir={scratch_posix!r})",
        )

    def _get_or_create_run_conn(self, *, run_id: str, scratch_dir: Path) -> Any:
        with self._lock:
            existing = self._run_conns.get(run_id)
            if existing is not None:
                return existing
            con = create_duckdb_connection(
                scratch_dir=scratch_dir,
                memory_limit=self.memory_limit,
                threads=self.threads,
                allow_external_access=self.allow_external_access,
            )
            self._run_conns[run_id] = con
            return con

    def in_process_globals(self, *, run_id: str, scratch_dir: Path) -> Mapping[str, Any]:
        con = self._get_or_create_run_conn(run_id=run_id, scratch_dir=scratch_dir)

        def _bound_load_handle(handle: Any, *, view: str | None = None) -> Any:
            return load_handle(handle, con=con, view=view, scratch_dir=scratch_dir)

        return {"db": con, "load_handle": _bound_load_handle}

    def monty_functions(
        self,
        *,
        run_id: str,
        scratch_dir: Path,
    ) -> Mapping[str, Callable[..., Any]]:
        con = self._get_or_create_run_conn(run_id=run_id, scratch_dir=scratch_dir)
        max_default = self.monty_max_rows

        def sql(
            query: str,
            params: list[Any] | None = None,
            max_rows: int = max_default,
        ) -> list[dict[str, Any]]:
            cap = min(max(1, int(max_rows)), max_default)
            cur = con.execute(query, params) if params is not None else con.execute(query)
            if cur.description is None:
                return []
            cols = [d[0] for d in cur.description]
            rows = cur.fetchmany(cap)
            return [dict(zip(cols, r, strict=False)) for r in rows]

        def load_view(handle: Any, view: str) -> dict[str, Any]:
            rel = load_handle(handle, con=con, view=view, scratch_dir=scratch_dir)
            return {"view": view, "columns": list(rel.columns)}

        return {"sql": sql, "load_view": load_view}

    def allowed_handle_schemes(self) -> Sequence[str]:
        return ("file",)

    def artifact_inspectors(self) -> Mapping[str, ArtifactInspector]:
        return {
            ".parquet": inspect_parquet,
            "application/vnd.apache.parquet": inspect_parquet,
        }

    def file_writers(self) -> Mapping[str, FileWriter]:
        return {"parquet": write_parquet_file_sink}

    def prompt_docs(self) -> str:
        spill_note = (
            f"MCP tool responses larger than {self.auto_spill_bytes:,} bytes are automatically "
            "spilled on the host to ZSTD Parquet and returned as a compact manifest "
            "`{'spilled': True, 'handle': {...}, 'sample_rows': [...]}`."
            if self.auto_spill_bytes is not None
            else ""
        )
        parts = [
            "DuckDB analytical engine (pre-bound): `db` (hardened DuckDB connection, "
            f"memory_limit={self.memory_limit}) and `load_handle(res_or_handle, view='name')` "
            "are pre-bound in scope - do NOT import duckdb.",
        ]
        if spill_note:
            parts.append(spill_note)
        parts.append(
            "Query spilled data with SQL (`load_handle(res, view='t'); "
            "db.sql('SELECT ... FROM t').fetchall()` or `db.execute(...).fetchone()` - "
            "note: never call `db.sql(...).fetchone()` in DuckDB 2.x) "
            "and return only compact summaries via `ctx.return_result(...)`."
        )
        return " ".join(parts)

    def on_run_end(self, *, run_id: str, timed_out: bool) -> Sequence[ToolCallRecord]:
        with self._lock:
            con = self._run_conns.pop(run_id, None)
        if con is not None:
            if timed_out:
                with contextlib.suppress(Exception):
                    con.interrupt()
            with contextlib.suppress(Exception):
                con.close()
        return ()
