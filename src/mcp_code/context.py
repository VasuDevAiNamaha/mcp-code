"""Script-side ``AgentContext`` for controlling what returns to the LLM loop."""

from __future__ import annotations

import contextlib
import contextvars
import json
import mimetypes
import os
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from mcp_code._env import resolve_contained_path
from mcp_code._json import dumps_bytes
from mcp_code.envelope import ArtifactKind, ArtifactRef, ControlSignal, ExecutionEnvelope

__all__ = [
    "AgentContext",
    "ArtifactInspection",
    "ArtifactInspector",
    "ENV_RESULT_FILE",
    "register_artifact_inspector",
    "unregister_artifact_inspector",
]

ENV_RESULT_FILE = "MCP_CODE_RESULT_FILE"

_MIME_OVERRIDES: dict[str, str] = {
    ".jsonl": "application/x-ndjson",
    ".ndjson": "application/x-ndjson",
    ".md": "text/markdown",
    ".json": "application/json",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".parquet": "application/vnd.apache.parquet",
    ".arrow": "application/vnd.apache.arrow.file",
    ".ipc": "application/vnd.apache.arrow.stream",
    ".feather": "application/vnd.apache.arrow.file",
}

_BINARY_SKIP_PREVIEW_SUFFIXES: frozenset[str] = frozenset(
    {".parquet", ".arrow", ".ipc", ".feather", ".gz", ".zst", ".zip"}
)


@dataclass(frozen=True, slots=True)
class ArtifactInspection:
    """Structured metadata extracted by an :data:`ArtifactInspector`."""

    size_bytes: int = 0
    schema: tuple[str, ...] = ()
    preview: str = ""
    row_count: int | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


ArtifactInspector = Callable[[Path, int], ArtifactInspection]

_INSPECTOR_LOCK = threading.RLock()
_ARTIFACT_INSPECTORS: dict[str, ArtifactInspector] = {}


def register_artifact_inspector(key: str, inspector: ArtifactInspector) -> None:
    """Register a custom artifact inspector for a file suffix (e.g. ``'.parquet'``) or MIME type."""
    normalized = key.strip().lower()
    if not normalized:
        raise ValueError("Inspector key must be a non-empty file suffix or MIME type")
    with _INSPECTOR_LOCK:
        _ARTIFACT_INSPECTORS[normalized] = inspector


def unregister_artifact_inspector(key: str) -> None:
    """Remove a previously registered custom artifact inspector."""
    with _INSPECTOR_LOCK:
        _ARTIFACT_INSPECTORS.pop(key.strip().lower(), None)


def _guess_mime_type(path: Path) -> str:
    """Return a crisp MIME type for ``path``, falling back to ``application/octet-stream``."""
    suffix = path.suffix.lower()
    if suffix in _MIME_OVERRIDES:
        return _MIME_OVERRIDES[suffix]
    guessed, _ = mimetypes.guess_type(path.name)
    return guessed or "application/octet-stream"


def _resolve_inspector(
    path: Path,
    mime_type: str,
    local_inspectors: Mapping[str, ArtifactInspector] | None = None,
) -> ArtifactInspector | None:
    suffix = path.suffix.lower()
    mime_key = mime_type.lower()
    if local_inspectors:
        if suffix in local_inspectors:
            return local_inspectors[suffix]
        if mime_key in local_inspectors:
            return local_inspectors[mime_key]
    with _INSPECTOR_LOCK:
        if suffix in _ARTIFACT_INSPECTORS:
            return _ARTIFACT_INSPECTORS[suffix]
        if mime_key in _ARTIFACT_INSPECTORS:
            return _ARTIFACT_INSPECTORS[mime_key]
    return None


def _inspect_artifact(
    path: Path,
    max_preview: int = 400,
    *,
    mime_type: str | None = None,
    inspectors: Mapping[str, ArtifactInspector] | None = None,
) -> ArtifactInspection:
    """Return :class:`ArtifactInspection` for ``path`` using custom inspectors or bounded UTF-8."""
    if not path.exists():
        return ArtifactInspection()
    size = path.stat().st_size
    resolved_mime = mime_type if mime_type is not None else _guess_mime_type(path)
    inspector = _resolve_inspector(path, resolved_mime, inspectors)
    if inspector is not None:
        try:
            inspected = inspector(path, max_preview)
            if inspected.size_bytes == 0 and size > 0:
                return ArtifactInspection(
                    size_bytes=size,
                    schema=inspected.schema,
                    preview=inspected.preview,
                    row_count=inspected.row_count,
                    metadata=inspected.metadata,
                )
            return inspected
        except Exception:
            # Fall back safely without breaking artifact registration.
            return ArtifactInspection(size_bytes=size)

    if path.suffix.lower() in _BINARY_SKIP_PREVIEW_SUFFIXES:
        return ArtifactInspection(size_bytes=size)

    read_limit = max_preview * 8
    try:
        with path.open("rb") as fh:
            raw_bytes = fh.read(read_limit)
    except OSError:
        return ArtifactInspection(size_bytes=size)
    raw = raw_bytes.decode("utf-8", errors="replace")[: max_preview * 4]

    schema: list[str] = []
    stripped = raw.strip()
    if stripped:
        first_line = stripped.splitlines()[0]
        for candidate in (stripped, first_line):
            try:
                parsed = json.loads(candidate)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                schema = list(parsed.keys())[:16]
                break
            if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
                schema = list(parsed[0].keys())[:16]
                break

    preview = raw[:max_preview] + ("..." if len(raw) > max_preview else "")
    return ArtifactInspection(size_bytes=size, schema=tuple(schema), preview=preview)


def _inspect_file(path: Path, max_preview: int = 400) -> tuple[int, list[str], str]:
    """Return ``(size_bytes, top_level_keys, short_preview)`` for an artifact file."""
    inspected = _inspect_artifact(path, max_preview=max_preview)
    return inspected.size_bytes, list(inspected.schema), inspected.preview


_ACTIVE_CONTEXT: contextvars.ContextVar[AgentContext | None] = contextvars.ContextVar(
    "mcp_code_active_context", default=None
)


class AgentContext:
    """Explicit result, artifact, and data-handle channel used inside agent-written scripts.

    Usage::

        ctx = AgentContext.current()
        path = caller.save_to_file("/scratch/issues.json")("jira_search", {"jql": "..."})
        ctx.register_artifact("issues", path, summary="Sprint 14 Jira issues")
        ctx.return_result({"status": "saved", "path": path})

    When ``MCP_CODE_RESULT_FILE`` is set by a host runner, every update is
    persisted to that side-channel file so the harness receives a clean
    :class:`~mcp_code.envelope.ExecutionEnvelope` separate from ``stdout``.
    """

    def __init__(
        self,
        result_file: str | Path | None = None,
        *,
        scratch_dir: str | Path | None = None,
        artifact_inspectors: Mapping[str, ArtifactInspector] | None = None,
    ) -> None:
        env_path = os.environ.get(ENV_RESULT_FILE)
        resolved = result_file if result_file is not None else env_path
        self._result_file: Path | None = Path(resolved) if resolved else None
        env_scratch = os.environ.get("MCP_CODE_SCRATCH_DIR")
        scratch = scratch_dir if scratch_dir is not None else env_scratch
        self._scratch_dir: Path | None = Path(scratch).resolve() if scratch else None
        self._artifact_inspectors: dict[str, ArtifactInspector] = (
            {k.strip().lower(): v for k, v in artifact_inspectors.items()}
            if artifact_inspectors
            else {}
        )
        self._envelope = ExecutionEnvelope()

    @classmethod
    def current(cls) -> AgentContext:
        active = _ACTIVE_CONTEXT.get()
        if active is None:
            active = cls()
            _ACTIVE_CONTEXT.set(active)
        return active

    @classmethod
    def reset(cls) -> None:
        _ACTIVE_CONTEXT.set(None)

    @classmethod
    @contextlib.contextmanager
    def activate(cls, ctx: AgentContext) -> Iterator[AgentContext]:
        """Bind ``ctx`` as the active :class:`AgentContext` for the current task/thread."""
        token = _ACTIVE_CONTEXT.set(ctx)
        try:
            yield ctx
        finally:
            _ACTIVE_CONTEXT.reset(token)

    def return_result(self, value: Any) -> Any:
        """Set the concise final result that goes back into the LLM context."""
        self._envelope.llm_content = value
        self.flush()
        return value

    def register_artifact(
        self,
        name: str,
        path: str | Path,
        *,
        summary: str = "",
        mime_type: str | None = None,
    ) -> ArtifactRef:
        """Register an off-context file and attach its metadata and preview.

        When ``scratch_dir`` or ``MCP_CODE_SCRATCH_DIR`` is configured, raises
        ``ValueError`` if ``path`` resolves outside the scratch directory.
        """
        p = (
            resolve_contained_path(path, self._scratch_dir)
            if self._scratch_dir is not None
            else Path(path).resolve()
        )
        resolved_mime = mime_type if mime_type is not None else _guess_mime_type(p)
        inspected = _inspect_artifact(
            p,
            mime_type=resolved_mime,
            inspectors=self._artifact_inspectors,
        )
        ref = ArtifactRef(
            name=name,
            path=str(p),
            mime_type=resolved_mime,
            size_bytes=inspected.size_bytes,
            summary=summary,
            schema=list(inspected.schema),
            preview=inspected.preview,
            uri=p.as_uri(),
            kind="file",
            row_count=inspected.row_count,
            metadata=dict(inspected.metadata),
        )
        self._envelope.artifacts.append(ref)
        self.flush()
        return ref

    def register_handle(
        self,
        name: str,
        uri: str,
        *,
        kind: ArtifactKind = "handle",
        mime_type: str = "application/octet-stream",
        size_bytes: int = 0,
        row_count: int | None = None,
        summary: str = "",
        schema: Sequence[str] = (),
        preview: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> ArtifactRef:
        """Register a non-local dataset, table, or compute handle by URI.

        Examples: ``uc://prod.finance.disputes``, ``s3://bucket/run_1/out.parquet``,
        ``spark-view://agg_disputes``, or ``flight://gateway:8815/dataset_1``.
        """
        parsed = urlsplit(uri)
        if not parsed.scheme:
            raise ValueError(f"Data handle URI must include a scheme (got {uri!r})")
        if kind == "file":
            raise ValueError("Use register_artifact() for local file paths (kind='file')")
        ref = ArtifactRef(
            name=name,
            path="",
            mime_type=mime_type,
            size_bytes=size_bytes,
            summary=summary,
            schema=[str(c) for c in schema],
            preview=preview,
            uri=uri,
            kind=kind,
            row_count=row_count,
            metadata=dict(metadata) if metadata else {},
        )
        self._envelope.artifacts.append(ref)
        self.flush()
        return ref

    def set_state(self, key: str, value: Any) -> None:
        """Emit a cross-turn state update (LangGraph state / Google ADK session.state)."""
        self._envelope.state_updates[key] = value
        self.flush()

    def update_state(self, updates: Mapping[str, Any]) -> None:
        self._envelope.state_updates.update(updates)
        self.flush()

    def set_control(
        self,
        kind: Literal["skip_summarization", "approval_required", "goto"],
        **payload: Any,
    ) -> None:
        """Emit a control-flow signal for the host agent loop."""
        self._envelope.control = ControlSignal(type=kind, payload=dict(payload))
        self.flush()

    @property
    def envelope(self) -> ExecutionEnvelope:
        return self._envelope

    def flush(self) -> None:
        """Persist the current envelope to the side-channel file (if configured)."""
        if self._result_file is None:
            return
        self._result_file.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "ok": self._envelope.ok,
            "llm_content": self._envelope.llm_content,
            "artifacts": [a.to_dict() for a in self._envelope.artifacts],
            "state_updates": self._envelope.state_updates,
            "control": self._envelope.control.to_dict() if self._envelope.control else None,
        }
        self._result_file.write_bytes(dumps_bytes(data))
