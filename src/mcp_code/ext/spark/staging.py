"""Remote lakehouse staging store and Spark Connect ``DataHandle`` loader."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from urllib.request import url2pathname

from mcp_code._env import resolve_contained_path
from mcp_code._json import dumps_bytes
from mcp_code.envelope import ArtifactRef
from mcp_code.spill import _infer_schema, _safe_segment
from mcp_code.types import ToolResult

__all__ = [
    "DEFAULT_LOCAL_FALLBACK_MAX_BYTES",
    "RemoteStageSpillStore",
    "load_spark_handle",
]

DEFAULT_LOCAL_FALLBACK_MAX_BYTES = 16 * 1024 * 1024  # 16 MiB

_REMOTE_FS_SCHEMES = frozenset({"s3", "s3a", "s3n", "gs", "abfss", "abfs", "dbfs", "hdfs"})


def _write_local_parquet(rows: Sequence[Mapping[str, Any]], path: Path) -> tuple[list[str], int]:
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise ImportError(
            'RemoteStageSpillStore requires pyarrow. Install with `pip install "mcp-code[spark]"`.'
        ) from exc
    table = pa.Table.from_pylist(list(rows))
    pq.write_table(table, path, compression="zstd")
    return list(table.schema.names), path.stat().st_size


class RemoteStageSpillStore:
    """Host-side :class:`~mcp_code.spill.SpillStore` uploading ZSTD Parquet to remote storage.

    Designed for remote Spark Connect clusters (Databricks UC Volumes, Amazon S3,
    GCS, ADLS) that cannot read host-local ``/tmp`` paths. Credentials stay strictly
    inside the host-side ``uploader(local_file, relative_key) -> remote_uri`` callable.
    """

    def __init__(
        self,
        *,
        uri_prefix: str,
        uploader: Callable[[Path, str], str],
        staging_dir: str | Path | None = None,
    ) -> None:
        self.uri_prefix = uri_prefix.rstrip("/")
        self._uploader = uploader
        self._staging_dir = (
            Path(staging_dir).resolve()
            if staging_dir is not None
            else Path(tempfile.gettempdir()) / "mcp-code-spark-stage"
        )

    def _stage_and_upload(self, local_path: Path, rel_key: str) -> str:
        try:
            remote_uri = self._uploader(local_path, rel_key)
        finally:
            with contextlib.suppress(OSError):
                local_path.unlink()
        return remote_uri or f"{self.uri_prefix}/{rel_key.lstrip('/')}"

    def write_rows(
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        name: str,
        run_id: str | None = None,
    ) -> ArtifactRef:
        self._staging_dir.mkdir(parents=True, exist_ok=True)
        run_seg = _safe_segment(run_id, "shared") if run_id else "shared"
        file_seg = _safe_segment(name, "dataset")
        rel_key = f"{run_seg}/{file_seg}_{uuid.uuid4().hex[:8]}.parquet"
        local_tmp = self._staging_dir / f"{uuid.uuid4().hex[:12]}.parquet"
        cols, size = _write_local_parquet(rows, local_tmp)
        remote_uri = self._stage_and_upload(local_tmp, rel_key)
        return ArtifactRef(
            name=name,
            path="",
            uri=remote_uri,
            kind="dataset",
            mime_type="application/vnd.apache.parquet",
            size_bytes=size,
            row_count=len(rows),
            schema=cols or _infer_schema(rows),
            summary=f"Staged {len(rows)} rows ({size:,} bytes, Parquet/zstd) at {remote_uri}",
            metadata={"format": "parquet", "compression": "zstd", "store": "remote_stage"},
        )

    def write_payload(
        self,
        data: Any,
        *,
        name: str,
        run_id: str | None = None,
    ) -> ArtifactRef:
        self._staging_dir.mkdir(parents=True, exist_ok=True)
        run_seg = _safe_segment(run_id, "shared") if run_id else "shared"
        file_seg = _safe_segment(name, "payload")
        rel_key = f"{run_seg}/{file_seg}_{uuid.uuid4().hex[:8]}.json"
        local_tmp = self._staging_dir / f"{uuid.uuid4().hex[:12]}.json"
        encoded = dumps_bytes(data)
        local_tmp.write_bytes(encoded)
        remote_uri = self._stage_and_upload(local_tmp, rel_key)
        schema = list(data.keys())[:32] if isinstance(data, Mapping) else []
        return ArtifactRef(
            name=name,
            path="",
            uri=remote_uri,
            kind="dataset",
            mime_type="application/json",
            size_bytes=len(encoded),
            schema=[str(k) for k in schema],
            summary=f"Staged payload ({len(encoded):,} bytes) at {remote_uri}",
            metadata={"format": "json", "store": "remote_stage"},
        )


def _unpack_handle(handle: Any) -> tuple[str, str, str, str]:
    """Return ``(uri_or_path, kind, format_hint, relative_path)`` from a data handle."""
    if isinstance(handle, ToolResult):
        return _unpack_handle(handle.data)
    if isinstance(handle, ArtifactRef):
        fmt = str(handle.metadata.get("format", ""))
        rel = str(handle.metadata.get("relative_path", "") or "")
        return handle.uri or handle.path, handle.kind, fmt, rel
    if isinstance(handle, Path):
        return handle.as_uri(), "file", handle.suffix.lstrip(".").lower(), ""
    if isinstance(handle, str):
        return handle, "handle", Path(urlsplit(handle).path).suffix.lstrip(".").lower(), ""
    if isinstance(handle, Mapping):
        if "handle" in handle and isinstance(handle["handle"], Mapping):
            return _unpack_handle(handle["handle"])
        meta = handle.get("metadata")
        fmt = str(meta.get("format", "")) if isinstance(meta, Mapping) else ""
        rel = str(meta.get("relative_path", "") or "") if isinstance(meta, Mapping) else ""
        loc = str(handle.get("uri") or handle.get("path") or "")
        kind = str(handle.get("kind", "handle"))
        if loc and not fmt:
            fmt = Path(urlsplit(loc).path).suffix.lstrip(".").lower()
        return loc, kind, fmt, rel
    raise ValueError(f"Unsupported Spark data handle: {type(handle).__name__}")


def _read_local_rows(path: Path, fmt: str) -> list[dict[str, Any]]:
    if fmt == "parquet" or path.suffix.lower() == ".parquet":
        import pyarrow.parquet as pq

        return list(pq.read_table(path).to_pylist())
    if fmt in ("jsonl", "ndjson") or path.suffix.lower() in (".jsonl", ".ndjson"):
        rows: list[dict[str, Any]] = []
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        rows.append(obj)
        return rows
    parsed = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(parsed, list):
        return [r for r in parsed if isinstance(r, dict)]
    if isinstance(parsed, dict):
        return [parsed]
    raise ValueError(f"Cannot convert local payload in {path.name} to Spark DataFrame")


def load_spark_handle(
    spark: Any,
    handle: Any,
    *,
    view: str | None = None,
    is_remote_cluster: bool = True,
    max_local_bytes: int = DEFAULT_LOCAL_FALLBACK_MAX_BYTES,
    scratch_dir: str | Path | None = None,
) -> Any:
    """Load a ``DataHandle``, spilled MCP manifest, or lakehouse URI into a Spark DataFrame.

    * Catalog URIs (``uc://catalog.db.table``, ``spark-view://name``) resolve via ``spark.table()``.
    * Remote storage URIs (``s3://``, ``s3a://``, ``gs://``, ``abfss://``, ``dbfs://``,
      ``/Volumes/...``) load directly on the cluster via ``spark.read``.
    * Local files when targeting a remote cluster automatically fall back to
      ``spark.createDataFrame(rows)`` when ``<= max_local_bytes`` (default 16 MiB),
      and raise an actionable error above that ceiling recommending
      :class:`RemoteStageSpillStore` or :class:`~mcp_code.ext.duckdb.DuckDBExtension`.
    """
    loc, kind, fmt, rel_path = _unpack_handle(handle)
    if not loc and not rel_path:
        raise ValueError("Data handle has no URI or path")

    parsed = urlsplit(loc)
    scheme = parsed.scheme.lower()

    if scheme in ("uc", "table", "spark-view"):
        table_name = (parsed.netloc + parsed.path).lstrip("/")
        df = spark.table(table_name)
    elif scheme in _REMOTE_FS_SCHEMES or loc.startswith("/Volumes/"):
        reader = spark.read
        if fmt == "parquet" or loc.endswith(".parquet"):
            df = reader.parquet(loc)
        elif fmt in ("json", "jsonl", "ndjson"):
            df = reader.json(loc)
        elif fmt == "csv" or loc.endswith(".csv"):
            df = reader.option("header", "true").csv(loc)
        else:
            df = reader.load(loc)
    elif kind == "table" and not scheme:
        df = spark.table(loc)
    else:
        # Local file path / file:// URI (with cross-OS host->container relative_path fallback)
        raw_local = url2pathname(parsed.path) if scheme == "file" else loc
        resolved_scratch = scratch_dir or os.environ.get("MCP_CODE_SCRATCH_DIR")
        if resolved_scratch:
            scratch_root = Path(resolved_scratch)
            try:
                local_path = resolve_contained_path(raw_local, scratch_root)
            except ValueError:
                if rel_path:
                    local_path = resolve_contained_path(rel_path, scratch_root)
                else:
                    raise
            if not local_path.exists() and rel_path:
                alt = resolve_contained_path(rel_path, scratch_root)
                if alt.exists():
                    local_path = alt
        else:
            local_path = Path(raw_local).resolve()
        if not is_remote_cluster:
            if fmt == "parquet" or local_path.suffix.lower() == ".parquet":
                df = spark.read.parquet(local_path.as_posix())
            elif fmt in ("json", "jsonl", "ndjson"):
                df = spark.read.json(local_path.as_posix())
            else:
                df = spark.read.load(local_path.as_posix())
        else:
            size = local_path.stat().st_size if local_path.exists() else 0
            if size > max_local_bytes:
                raise ValueError(
                    f"Local spilled file {local_path.name!r} ({size:,} bytes) exceeds the "
                    f"{max_local_bytes:,}-byte remote createDataFrame fallback limit. "
                    "Configure RemoteStageSpillStore (S3 / Unity Catalog Volumes) on "
                    "SparkExtension, or process local spills with DuckDBExtension."
                )
            rows = _read_local_rows(local_path, fmt)
            df = spark.createDataFrame(rows)

    if view is not None:
        df.createOrReplaceTempView(view)
    return df
