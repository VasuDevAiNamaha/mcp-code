"""Core value types: tool specs, call requests, and smart tool results."""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Generic

if TYPE_CHECKING:
    from mcp_types import CallToolResult, Tool
    from typing_extensions import TypeVar
else:
    try:
        from typing_extensions import TypeVar
    except ImportError:
        from typing import TypeVar as _StdlibTypeVar

        def TypeVar(name: str, *_args: Any, **_kwargs: Any) -> Any:
            return _StdlibTypeVar(name)


T = TypeVar("T", default=Any)

__all__ = ["CallRequest", "ToolCallRecord", "ToolResult", "ToolSpec", "to_snake"]

_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_NON_IDENT = re.compile(r"[^0-9a-zA-Z]+")


@functools.lru_cache(maxsize=2048)
def to_snake(name: str) -> str:
    """Normalise any tool / parameter name to ``snake_case``.

    >>> to_snake("getJiraTicket"), to_snake("jira-get.issue"), to_snake("HTTPRequest")
    ('get_jira_ticket', 'jira_get_issue', 'http_request')
    """
    name = _CAMEL_BOUNDARY.sub("_", name)
    name = _NON_IDENT.sub("_", name).strip("_").lower()
    if name and name[0].isdigit():
        name = f"_{name}"
    return name


@dataclass(frozen=True)
class ToolSpec:
    """Language-neutral description of one MCP tool (the canonical IR)."""

    server: str
    name: str
    description: str = ""
    input_schema: Mapping[str, Any] = field(default_factory=dict)
    output_schema: Mapping[str, Any] | None = None
    title: str | None = None
    read_only: bool | None = None
    destructive: bool | None = None
    idempotent: bool | None = None

    @property
    def method_name(self) -> str:
        """Pythonic method name used by :class:`~mcp_code.Connector`."""
        return to_snake(self.name)

    @property
    def parameters(self) -> dict[str, Any]:
        props = self.input_schema.get("properties")
        return dict(props) if isinstance(props, Mapping) else {}

    @property
    def required(self) -> list[str]:
        req = self.input_schema.get("required")
        return list(req) if isinstance(req, list) else []

    @classmethod
    def from_mcp(cls, server: str, tool: Tool) -> ToolSpec:
        ann = tool.annotations
        return cls(
            server=server,
            name=tool.name,
            description=tool.description or "",
            input_schema=tool.input_schema or {},
            output_schema=tool.output_schema,
            title=tool.title or (ann.title if ann else None),
            read_only=ann.read_only_hint if ann else None,
            destructive=ann.destructive_hint if ann else None,
            idempotent=ann.idempotent_hint if ann else None,
        )

    def map_arguments(self, kwargs: Mapping[str, Any]) -> dict[str, Any]:
        """Map Pythonic keyword names onto the schema's real parameter names.

        ``issue_key`` -> ``issueKey`` when the schema declares ``issueKey``.
        Unknown names are passed through untouched (the server validates).
        """
        params = self.parameters
        if not params:
            return dict(kwargs)
        by_snake = {to_snake(p): p for p in params}
        out: dict[str, Any] = {}
        for key, value in kwargs.items():
            if key in params:
                out[key] = value
            else:
                out[by_snake.get(to_snake(key), key)] = value
        return out


@dataclass(frozen=True)
class CallRequest:
    """One tool invocation flowing through the middleware pipeline."""

    server: str
    tool: str
    arguments: Mapping[str, Any] = field(default_factory=dict)
    spec: ToolSpec | None = None
    meta: Mapping[str, Any] = field(default_factory=dict)
    run_id: str | None = None

    def with_arguments(self, arguments: Mapping[str, Any]) -> CallRequest:
        return replace(self, arguments=dict(arguments))

    def with_meta(self, **meta: Any) -> CallRequest:
        return replace(self, meta={**self.meta, **meta})


def _maybe_json(text: str) -> Any:
    stripped = text.strip()
    if not stripped or stripped[0] not in "[{":
        return text
    try:
        return json.loads(stripped)
    except ValueError:
        return text


def _is_wrapped_result(structured: Any, output_schema: Mapping[str, Any] | None) -> bool:
    """True when the server wrapped a non-object return as ``{"result": value}``."""
    if not (isinstance(structured, dict) and set(structured) == {"result"}):
        return False
    if output_schema is None:
        return False
    props = output_schema.get("properties")
    return isinstance(props, Mapping) and set(props) == {"result"}


@dataclass(frozen=True)
class ToolResult(Generic[T]):
    """Normalised result of a tool call.

    ``data`` is the most useful Python value available:

    1. the structured content (unwrapped from ``{"result": ...}`` when the
       server wrapped a scalar/list return per MCP ``outputSchema`` rules),
    2. otherwise the text content parsed as JSON when it *is* JSON (many
       real-world MCP servers return JSON inside ``TextContent``),
    3. otherwise the plain text (or resource links when only resource links
       were returned).
    """

    server: str
    tool: str
    ok: bool
    data: T = None  # type: ignore[assignment]
    text: str = ""
    error: str | None = None
    duration_ms: float = 0.0
    meta: Mapping[str, Any] = field(default_factory=dict)
    raw: Any = field(default=None, repr=False, compare=False)

    @classmethod
    def from_mcp(
        cls,
        server: str,
        tool: str,
        result: CallToolResult,
        *,
        output_schema: Mapping[str, Any] | None = None,
        duration_ms: float = 0.0,
    ) -> ToolResult[Any]:
        from mcp_types import (
            AudioContent,
            BlobResourceContents,
            EmbeddedResource,
            ImageContent,
            ResourceLink,
            TextContent,
            TextResourceContents,
        )

        texts: list[str] = []
        resources: list[dict[str, Any]] = []
        attachments: list[dict[str, Any]] = []

        for block in result.content:
            if isinstance(block, TextContent):
                texts.append(block.text)
            elif isinstance(block, EmbeddedResource):
                if isinstance(block.resource, TextResourceContents):
                    texts.append(block.resource.text)
                elif isinstance(block.resource, BlobResourceContents):
                    attachments.append(
                        {
                            "type": "blob",
                            "uri": str(block.resource.uri),
                            "mime_type": block.resource.mime_type or "application/octet-stream",
                            "size_bytes": len(block.resource.blob),
                        }
                    )
            elif isinstance(block, ResourceLink):
                resources.append(
                    {
                        "uri": str(block.uri),
                        "name": block.name,
                        "mime_type": block.mime_type,
                        "description": block.description,
                    }
                )
            elif isinstance(block, ImageContent):
                attachments.append(
                    {
                        "type": "image",
                        "mime_type": block.mime_type,
                        "size_bytes": len(block.data),
                    }
                )
            elif isinstance(block, AudioContent):
                attachments.append(
                    {
                        "type": "audio",
                        "mime_type": block.mime_type,
                        "size_bytes": len(block.data),
                    }
                )

        text = "\n".join(texts)
        meta: dict[str, Any] = {}
        if resources:
            meta["resources"] = resources
        if attachments:
            meta["attachments"] = attachments

        structured = result.structured_content
        if structured is not None:
            data: Any = (
                structured["result"]
                if _is_wrapped_result(structured, output_schema)
                else structured
            )
        elif text:
            data = _maybe_json(text)
        elif resources:
            data = resources
        else:
            data = ""

        return ToolResult(
            server=server,
            tool=tool,
            ok=not result.is_error,
            data=None if result.is_error else data,
            text=text,
            error=(text or "tool returned an error") if result.is_error else None,
            duration_ms=duration_ms,
            meta=meta,
            raw=result,
        )

    @classmethod
    def failure(
        cls, server: str, tool: str, error: str | BaseException, *, duration_ms: float = 0.0
    ) -> ToolResult[Any]:
        return ToolResult(
            server=server,
            tool=tool,
            ok=False,
            error=error if isinstance(error, str) else f"{type(error).__name__}: {error}",
            duration_ms=duration_ms,
        )

    def unwrap(self) -> T:
        """Return ``data`` or raise :class:`~mcp_code.errors.ToolCallError`."""
        if not self.ok:
            from mcp_code.errors import ToolCallError

            raise ToolCallError(f"{self.server}.{self.tool} failed: {self.error}", self)
        return self.data

    def with_data(self, data: Any) -> ToolResult[Any]:
        return replace(self, data=data)

    def with_meta(self, **meta: Any) -> ToolResult[T]:
        return replace(self, meta={**self.meta, **meta})

    def to_dict(self) -> dict[str, Any]:
        return {
            "server": self.server,
            "tool": self.tool,
            "ok": self.ok,
            "data": self.data,
            "error": self.error,
            "duration_ms": round(self.duration_ms, 2),
            "meta": dict(self.meta),
        }


@dataclass(frozen=True)
class ToolCallRecord:
    """Audit-trail entry recorded by :class:`~mcp_code.middleware.Trace`."""

    server: str
    tool: str
    arguments: Mapping[str, Any]
    ok: bool
    duration_ms: float
    error: str | None = None
    dry_run: bool = False
    run_id: str | None = None
