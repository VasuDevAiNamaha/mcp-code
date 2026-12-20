"""Script-side ``AgentContext`` for controlling what returns to the LLM loop."""

from __future__ import annotations

import contextlib
import contextvars
import json
import mimetypes
import os
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, Literal

from mcp_code._env import resolve_contained_path
from mcp_code.envelope import ArtifactRef, ControlSignal, ExecutionEnvelope

__all__ = ["AgentContext", "ENV_RESULT_FILE"]

ENV_RESULT_FILE = "MCP_CODE_RESULT_FILE"

_MIME_OVERRIDES: dict[str, str] = {
    ".jsonl": "application/x-ndjson",
    ".ndjson": "application/x-ndjson",
    ".md": "text/markdown",
    ".json": "application/json",
    ".txt": "text/plain",
    ".csv": "text/csv",
}


def _guess_mime_type(path: Path) -> str:
    """Return a crisp MIME type for ``path``, falling back to ``application/octet-stream``."""
    suffix = path.suffix.lower()
    if suffix in _MIME_OVERRIDES:
        return _MIME_OVERRIDES[suffix]
    guessed, _ = mimetypes.guess_type(path.name)
    return guessed or "application/octet-stream"


def _inspect_file(path: Path, max_preview: int = 400) -> tuple[int, list[str], str]:
    """Return ``(size_bytes, top_level_keys, short_preview)`` for an artifact file."""
    if not path.exists():
        return 0, [], ""
    size = path.stat().st_size
    read_limit = max_preview * 8
    try:
        with path.open("rb") as fh:
            raw_bytes = fh.read(read_limit)
    except OSError:
        return size, [], ""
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
    return size, schema, preview


_ACTIVE_CONTEXT: contextvars.ContextVar[AgentContext | None] = contextvars.ContextVar(
    "mcp_code_active_context", default=None
)


class AgentContext:
    """Explicit result & artifact channel used inside agent-written scripts.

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
    ) -> None:
        env_path = os.environ.get(ENV_RESULT_FILE)
        resolved = result_file if result_file is not None else env_path
        self._result_file: Path | None = Path(resolved) if resolved else None
        env_scratch = os.environ.get("MCP_CODE_SCRATCH_DIR")
        scratch = scratch_dir if scratch_dir is not None else env_scratch
        self._scratch_dir: Path | None = Path(scratch).resolve() if scratch else None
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
        size, schema, preview = _inspect_file(p)
        ref = ArtifactRef(
            name=name,
            path=str(p),
            mime_type=resolved_mime,
            size_bytes=size,
            summary=summary,
            schema=schema,
            preview=preview,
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
        self._result_file.write_text(
            json.dumps(data, default=str, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
