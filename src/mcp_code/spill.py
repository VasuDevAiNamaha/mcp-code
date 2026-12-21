"""Host-side spilling primitives and automatic :class:`SpillMiddleware`.

Intercepts oversized MCP tool responses on the **host** before they traverse
the HTTP JSON bridge or enter sandbox RAM, writing them to a pluggable
:class:`SpillStore` (JSONL by default, or Parquet / S3 / UC Volumes via
extensions) and returning a compact Data Manifest + :class:`ArtifactRef`.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from mcp_code._json import dumps_bytes
from mcp_code.envelope import ArtifactRef
from mcp_code.middleware import BaseMiddleware, CallNext
from mcp_code.types import CallRequest, ToolResult

__all__ = [
    "LocalJsonlSpillStore",
    "SpillMiddleware",
    "SpillStore",
    "build_data_manifest",
]

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _safe_segment(raw: str, fallback: str = "data") -> str:
    cleaned = _SAFE_NAME_RE.sub("_", raw).strip("._-")[:48]
    return cleaned or fallback


def _extract_tabular_rows(data: Any) -> tuple[list[Mapping[str, Any]] | None, str | None]:
    """Return ``(rows, container_key)`` when ``data`` represents tabular records.

    Recognizes both direct ``list[dict]`` payloads and single-collection wrapper
    dicts such as ``{"disputes": [...], "total": 250}``.
    """
    if isinstance(data, list) and data and all(isinstance(r, Mapping) for r in data[:10]):
        if all(isinstance(r, Mapping) for r in data):
            return data, None
        return None, None
    if isinstance(data, Mapping):
        best_key: str | None = None
        best_rows: list[Mapping[str, Any]] | None = None
        for k, v in data.items():
            if (
                isinstance(v, list)
                and v
                and isinstance(v[0], Mapping)
                and all(isinstance(r, Mapping) for r in v)
                and (best_rows is None or len(v) > len(best_rows))
            ):
                best_key = str(k)
                best_rows = v
        if best_rows is not None:
            return best_rows, best_key
    return None, None


def _infer_schema(rows: Sequence[Mapping[str, Any]], max_cols: int = 32) -> list[str]:
    seen: dict[str, None] = {}
    for row in rows[:50]:
        for key in row:
            if len(seen) >= max_cols:
                return list(seen)
            seen[str(key)] = None
    return list(seen)


def build_data_manifest(
    ref: ArtifactRef,
    *,
    sample_rows: Sequence[Any] = (),
    max_sample_rows: int = 5,
    extra_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a compact Data Manifest safe to pass into sandbox RAM or LLM context."""
    manifest: dict[str, Any] = {
        "spilled": True,
        "handle": ref.to_dict(),
    }
    if sample_rows:
        manifest["sample_rows"] = list(sample_rows[:max_sample_rows])
    if extra_meta:
        manifest["metadata"] = dict(extra_meta)
    return manifest


@runtime_checkable
class SpillStore(Protocol):
    """Pluggable storage backend for host-spilled MCP tool payloads."""

    def write_rows(
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        name: str,
        run_id: str | None = None,
    ) -> ArtifactRef:
        """Persist tabular ``rows`` and return an :class:`ArtifactRef` handle."""

    def write_payload(
        self,
        data: Any,
        *,
        name: str,
        run_id: str | None = None,
    ) -> ArtifactRef:
        """Persist an arbitrary JSON-serializable payload and return an :class:`ArtifactRef`."""


class LocalJsonlSpillStore:
    """Zero-dependency streaming JSONL/JSON spill store rooted at ``scratch_dir``.

    Uses :func:`mcp_code._json.dumps_bytes` (``orjson`` when installed, stdlib
    fallback otherwise) and writes rows line-by-line to keep host memory flat.
    """

    def __init__(self, scratch_dir: str | Path) -> None:
        self.scratch_dir = Path(scratch_dir).resolve()

    def _target_path(self, *, name: str, suffix: str, run_id: str | None) -> Path:
        run_seg = _safe_segment(run_id, "shared") if run_id else "shared"
        file_seg = _safe_segment(name, "payload")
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
        path = self._target_path(name=name, suffix=".jsonl", run_id=run_id)
        schema = _infer_schema(rows)
        with path.open("wb") as fh:
            for row in rows:
                fh.write(dumps_bytes(row))
                fh.write(b"\n")
        size = path.stat().st_size
        return ArtifactRef(
            name=name,
            path=str(path),
            uri=path.as_uri(),
            kind="dataset",
            mime_type="application/x-ndjson",
            size_bytes=size,
            row_count=len(rows),
            schema=schema,
            summary=f"Spilled {len(rows)} rows ({size:,} bytes) to {path.name}",
            metadata={
                "format": "jsonl",
                "store": "local_jsonl",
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
                "store": "local_jsonl",
                "relative_path": path.relative_to(self.scratch_dir).as_posix(),
            },
        )


class SpillMiddleware(BaseMiddleware):
    """Host-side middleware that spills oversized MCP payloads into a :class:`SpillStore`.

    Replaces large ``ToolResult.data`` values with a compact Data Manifest
    (``{"spilled": True, "handle": ..., "sample_rows": [...]}``) before the
    payload crosses the HTTP JSON bridge into sandbox memory.
    """

    def __init__(
        self,
        store: SpillStore,
        *,
        max_inline_bytes: int = 65_536,
        sample_rows: int = 5,
        include_servers: Sequence[str] | None = None,
        exclude_servers: Sequence[str] = (),
    ) -> None:
        self.store = store
        self.max_inline_bytes = max(1024, max_inline_bytes)
        self.sample_rows = max(0, sample_rows)
        self._include_servers = frozenset(include_servers) if include_servers is not None else None
        self._exclude_servers = frozenset(exclude_servers)

    def _should_consider(self, request: CallRequest) -> bool:
        if self._include_servers is not None and request.server not in self._include_servers:
            return False
        return request.server not in self._exclude_servers

    @staticmethod
    def _estimate_bytes(result: ToolResult[Any]) -> int:
        if result.text:
            return len(result.text.encode("utf-8"))
        return len(dumps_bytes(result.data))

    async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult[Any]:
        result = await call_next(request)
        if (
            not result.ok
            or result.data is None
            or result.meta.get("spilled")
            or not self._should_consider(request)
        ):
            return result

        payload_bytes = self._estimate_bytes(result)
        if payload_bytes <= self.max_inline_bytes:
            return result

        spill_name = f"{request.server}_{request.tool}"
        rows, container_key = _extract_tabular_rows(result.data)
        extra_meta: dict[str, Any] = {}
        if rows is not None:
            ref = await asyncio.to_thread(
                self.store.write_rows,
                rows,
                name=spill_name,
                run_id=request.run_id,
            )
            if container_key is not None and isinstance(result.data, Mapping):
                # Preserve scalar envelope metadata (e.g. total, next_cursor) cleanly.
                extra_meta = {
                    str(k): v
                    for k, v in result.data.items()
                    if k != container_key and not isinstance(v, (list, dict))
                }
                extra_meta["source_key"] = container_key
            samples = rows[: self.sample_rows] if self.sample_rows > 0 else ()
        else:
            ref = await asyncio.to_thread(
                self.store.write_payload,
                result.data,
                name=spill_name,
                run_id=request.run_id,
            )
            samples = ()

        manifest = build_data_manifest(
            ref,
            sample_rows=samples,
            max_sample_rows=self.sample_rows,
            extra_meta=extra_meta or None,
        )
        return ToolResult(
            server=result.server,
            tool=result.tool,
            ok=True,
            data=manifest,
            text="",
            error=None,
            duration_ms=result.duration_ms,
            meta={
                **dict(result.meta),
                "spilled": True,
                "handle": ref.to_dict(),
                "original_bytes": payload_bytes,
            },
        )
