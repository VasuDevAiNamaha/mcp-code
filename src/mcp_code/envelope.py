"""Multi-channel execution envelope and automatic context-budget guard.

Maps cleanly onto LangGraph (``ToolMessage(content, artifact)`` + ``Command``),
LangChain DeepAgents (``FilesystemMiddleware`` eviction), Google ADK
(``ToolContext.save_artifact`` + ``state`` + ``actions.skip_summarization``),
and raw MCP servers.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from mcp_code.types import ToolCallRecord

__all__ = [
    "ArtifactKind",
    "ArtifactRef",
    "ContextBudgetGuard",
    "ControlSignal",
    "ExecutionEnvelope",
]

ArtifactKind = Literal["file", "table", "dataset", "handle"]
_VALID_ARTIFACT_KINDS: frozenset[str] = frozenset({"file", "table", "dataset", "handle"})


@dataclass(frozen=True, slots=True)
class ArtifactRef:
    """Pointer to an off-context file, table, dataset, or remote data handle."""

    name: str
    path: str = ""
    mime_type: str = "application/json"
    size_bytes: int = 0
    summary: str = ""
    schema: list[str] = field(default_factory=list)
    preview: str = ""
    uri: str | None = None
    kind: ArtifactKind = "file"
    row_count: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "path": self.path,
            "mime_type": self.mime_type,
            "size_bytes": self.size_bytes,
        }
        if self.uri is not None:
            out["uri"] = self.uri
        if self.kind != "file":
            out["kind"] = self.kind
        if self.row_count is not None:
            out["row_count"] = self.row_count
        if self.summary:
            out["summary"] = self.summary
        if self.schema:
            out["schema"] = list(self.schema)
        if self.preview:
            out["preview"] = self.preview
        if self.metadata:
            out["metadata"] = dict(self.metadata)
        return out

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | Any) -> ArtifactRef:
        """Reconstruct an :class:`ArtifactRef` from a serialized dictionary."""
        raw_kind = str(raw.get("kind", "file"))
        kind: ArtifactKind = raw_kind if raw_kind in _VALID_ARTIFACT_KINDS else "file"  # type: ignore[assignment]
        raw_uri = raw.get("uri")
        raw_rows = raw.get("row_count")
        raw_meta = raw.get("metadata")
        return cls(
            name=str(raw.get("name", "")),
            path=str(raw.get("path", "")),
            mime_type=str(raw.get("mime_type", "application/json")),
            size_bytes=int(raw.get("size_bytes", 0)),
            summary=str(raw.get("summary", "")),
            schema=[str(c) for c in raw.get("schema", ())],
            preview=str(raw.get("preview", "")),
            uri=str(raw_uri) if raw_uri is not None else None,
            kind=kind,
            row_count=int(raw_rows) if raw_rows is not None else None,
            metadata=dict(raw_meta) if isinstance(raw_meta, dict) else {},
        )


@dataclass(frozen=True)
class ControlSignal:
    """Control-flow hint for the hosting agent loop."""

    type: Literal["skip_summarization", "approval_required", "goto"]
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "payload": dict(self.payload)}


@dataclass
class ExecutionEnvelope:
    """Structured callback returned from an agent script run to the host loop."""

    llm_content: Any = None
    artifacts: list[ArtifactRef] = field(default_factory=list)
    state_updates: dict[str, Any] = field(default_factory=dict)
    trace: list[ToolCallRecord] = field(default_factory=list)
    control: ControlSignal | None = None
    stdout: str = ""
    stderr: str = ""
    ok: bool = True

    def to_llm_dict(self) -> dict[str, Any]:
        """Compact dict safe to place inside a ``ToolMessage.content``."""
        payload: dict[str, Any] = {"ok": self.ok}
        if self.llm_content is not None:
            payload["result"] = self.llm_content
        if self.artifacts:
            payload["artifacts"] = [a.to_dict() for a in self.artifacts]
        if self.stdout:
            payload["stdout"] = self.stdout
        if self.stderr:
            payload["stderr"] = self.stderr
        if self.trace:
            payload["tool_calls"] = len(self.trace)
            failed = [r for r in self.trace if not r.ok]
            if failed:
                payload["failed_calls"] = [
                    {"server": r.server, "tool": r.tool, "error": r.error} for r in failed
                ]
        if self.control is not None:
            payload["control"] = self.control.to_dict()
        if (
            self.ok
            and self.llm_content is None
            and not self.stdout
            and not self.artifacts
            and not self.state_updates
            and self.control is None
        ):
            payload["hint"] = (
                "Script succeeded but produced no output. "
                "Call ctx.return_result(value) or print(...) to return data."
            )
        return payload

    def to_llm_text(self) -> str:
        return json.dumps(self.to_llm_dict(), default=str, ensure_ascii=False, indent=2)


_EXC_LINE_RE = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Warning|Exit|Interrupt|StopIteration))\b"
)


def _extract_exception_summary(stderr: str, max_len: int = 160) -> str | None:
    """Extract the final Python exception type & start of its message from a traceback."""
    for line in reversed(stderr.splitlines()):
        stripped = line.strip()
        if _EXC_LINE_RE.match(stripped):
            if len(stripped) > max_len:
                return stripped[:max_len] + "..."
            return stripped
    return None


class ContextBudgetGuard:
    """Enforces character budgets on model-facing execution outputs.

    Checks ``llm_content``, ``stdout``, and ``stderr`` independently against
    ``max_chars``. Any channel exceeding the budget is replaced with a bounded
    head/tail preview (preserving the trailing exception summary for ``stderr``)
    and optionally written to ``scratch_dir`` as an :class:`ArtifactRef`.
    """

    def __init__(
        self,
        *,
        scratch_dir: str | Path,
        max_chars: int = 16_000,
        preview_chars: int = 800,
        evict_stderr: bool = True,
        retain_evicted_stderr: bool = True,
    ) -> None:
        self.scratch_dir = Path(scratch_dir)
        self.max_chars = max_chars
        self.preview_chars = preview_chars
        self.evict_stderr = evict_stderr
        self.retain_evicted_stderr = retain_evicted_stderr

    def should_evict(self, text: str) -> bool:
        """Return True when ``text`` exceeds the context budget. Override for token counting."""
        return len(text) > self.max_chars

    def format_preview(self, text: str) -> str:
        """Build a bounded head/tail preview for an evicted payload. Override to customize."""
        if len(text) <= self.preview_chars:
            return text
        half = self.preview_chars // 2
        omitted = len(text) - self.preview_chars
        return f"{text[:half]}\n... [{omitted} chars omitted] ...\n{text[-half:]}"

    def apply(self, envelope: ExecutionEnvelope, *, run_id: str | None = None) -> ExecutionEnvelope:
        rid = run_id or uuid.uuid4().hex[:10]
        artifacts = list(envelope.artifacts)
        llm_content = envelope.llm_content
        stdout = envelope.stdout
        stderr = envelope.stderr

        if llm_content is not None:
            serialized = (
                llm_content
                if isinstance(llm_content, str)
                else json.dumps(llm_content, default=str, ensure_ascii=False, indent=2)
            )
            if self.should_evict(serialized):
                ext = "txt" if isinstance(llm_content, str) else "json"
                mime = "text/plain" if isinstance(llm_content, str) else "application/json"
                out_path = self._evict(f"{rid}_result.{ext}", serialized)
                preview = self.format_preview(serialized)
                artifacts.append(
                    ArtifactRef(
                        name=f"evicted_result_{rid}",
                        path=str(out_path),
                        mime_type=mime,
                        size_bytes=out_path.stat().st_size,
                        summary=(
                            f"Result exceeded {self.max_chars} chars ({len(serialized)} chars) "
                            "and was offloaded to disk."
                        ),
                        preview=preview,
                    )
                )
                llm_content = {
                    "evicted": True,
                    "path": str(out_path),
                    "total_chars": len(serialized),
                    "preview": preview,
                }

        if self.should_evict(stdout):
            out_path = self._evict(f"{rid}_stdout.log", stdout)
            preview = self.format_preview(stdout)
            artifacts.append(
                ArtifactRef(
                    name=f"evicted_stdout_{rid}",
                    path=str(out_path),
                    mime_type="text/plain",
                    size_bytes=out_path.stat().st_size,
                    summary=f"stdout exceeded {self.max_chars} chars and was offloaded to disk.",
                )
            )
            stdout = f"[evicted {len(stdout)} chars -> {out_path}]\n{preview}"

        if self.evict_stderr and self.should_evict(stderr):
            exc_summary = _extract_exception_summary(stderr)
            preview = self.format_preview(stderr)
            exc_prefix = f"{exc_summary}\n" if exc_summary and exc_summary not in preview else ""
            if self.retain_evicted_stderr:
                out_path = self._evict(f"{rid}_stderr.log", stderr)
                artifacts.append(
                    ArtifactRef(
                        name=f"evicted_stderr_{rid}",
                        path=str(out_path),
                        mime_type="text/plain",
                        size_bytes=out_path.stat().st_size,
                        summary=(
                            f"stderr exceeded {self.max_chars} chars ({len(stderr)} chars) "
                            "and was offloaded to disk."
                        ),
                    )
                )
                stderr = f"[evicted {len(stderr)} chars -> {out_path}]\n{exc_prefix}{preview}"
            else:
                stderr = f"[truncated stderr: {len(stderr)} chars total]\n{exc_prefix}{preview}"

        return ExecutionEnvelope(
            llm_content=llm_content,
            artifacts=artifacts,
            state_updates=dict(envelope.state_updates),
            trace=list(envelope.trace),
            control=envelope.control,
            stdout=stdout,
            stderr=stderr,
            ok=envelope.ok,
        )

    def _evict(self, filename: str, text: str) -> Path:
        self.scratch_dir.mkdir(parents=True, exist_ok=True)
        path = self.scratch_dir / filename
        path.write_text(text, encoding="utf-8")
        return path
