"""Composable, iterable, fluent ``ToolCaller`` over any MCP backend or connector."""

from __future__ import annotations

import asyncio
import copy
from collections.abc import AsyncIterator, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from typing_extensions import Self

from mcp_code._loop import LoopThread
from mcp_code._pipeline import ErrorPolicy, FileFormat, PipelineMixin
from mcp_code.backend.base import MCPBackend
from mcp_code.errors import ToolCallError
from mcp_code.middleware import Middleware, build_chain
from mcp_code.types import CallRequest, ToolResult, ToolSpec

__all__ = ["CallItem", "CallLike", "ErrorPolicy", "FileFormat", "ToolCaller"]


@runtime_checkable
class _ConnectorLike(Protocol):
    """Structural interface satisfied by :class:`~mcp_code.connector.Connector`."""

    _backend: MCPBackend
    _loop: LoopThread
    _middlewares: tuple[Middleware, ...]


@dataclass(frozen=True)
class CallItem:
    """One queued tool call for batch / iterable :class:`ToolCaller` execution."""

    tool: str
    arguments: Mapping[str, Any]


CallLike = CallItem | tuple[str, Mapping[str, Any]] | Mapping[str, Any]


def _normalize_call(item: CallLike) -> CallItem:
    if isinstance(item, CallItem):
        return item
    if isinstance(item, tuple) and len(item) == 2:
        tool, args = item
        return CallItem(tool=str(tool), arguments=dict(args))
    if isinstance(item, Mapping):
        if "tool" in item:
            return CallItem(tool=str(item["tool"]), arguments=dict(item.get("arguments", {})))
        if len(item) == 1:
            ((tool, args),) = item.items()
            return CallItem(
                tool=str(tool), arguments=dict(args) if isinstance(args, Mapping) else {}
            )
    raise TypeError(
        "Each queued call must be CallItem, (tool_name, args_dict), "
        "or {'tool': ..., 'arguments': ...}"
    )


def _extract_path(data: Any, dotted_path: str) -> Any:
    cur = data
    for part in dotted_path.split("."):
        if isinstance(cur, Mapping) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


class ToolCaller(PipelineMixin):
    """Composable, subclass-friendly caller for one MCP backend or :class:`Connector`.

    Supports direct calls, fluent middleware chains, lazy/parallel batch iteration,
    and cursor pagination::

        res = ToolCaller(atlassian).save_to_file("out.json")("jira_search", {"jql": "sprint = 14"})

        batch = ToolCaller(atlassian, [
            ("jira_get_issue", {"issueKey": "ENG-1"}),
            ("jira_get_issue", {"issueKey": "ENG-2"}),
        ])
        for result in batch.parallel(max_concurrency=4):
            print(result.data)
    """

    def __init__(
        self,
        target: _ConnectorLike | MCPBackend,
        calls: Iterable[CallLike] | None = None,
        *,
        loop: LoopThread | None = None,
        middlewares: Sequence[Middleware] = (),
        max_concurrency: int = 1,
        on_error: ErrorPolicy = "collect",
    ) -> None:
        if isinstance(target, _ConnectorLike):
            self._backend: MCPBackend = target._backend
            self._loop: LoopThread = loop or target._loop
            self._middlewares: tuple[Middleware, ...] = (*target._middlewares, *middlewares)
        else:
            self._backend = target
            self._loop = loop or LoopThread()
            self._middlewares = tuple(middlewares)

        self._calls: tuple[CallItem, ...] = (
            tuple(_normalize_call(c) for c in calls) if calls is not None else ()
        )
        self._max_concurrency = max(1, max_concurrency)
        self._on_error: ErrorPolicy = on_error
        self._spec_cache_source: list[ToolSpec] | None = None
        self._spec_index: dict[str, ToolSpec] = {}

    def _clone(
        self,
        *,
        calls: tuple[CallItem, ...] | None = None,
        middlewares: tuple[Middleware, ...] | None = None,
        max_concurrency: int | None = None,
        on_error: ErrorPolicy | None = None,
    ) -> Self:
        obj = copy.copy(self)
        if calls is not None:
            obj._calls = calls
        if middlewares is not None:
            obj._middlewares = middlewares
        if max_concurrency is not None:
            obj._max_concurrency = max(1, max_concurrency)
        if on_error is not None:
            obj._on_error = on_error
        return obj

    def _with_pipeline(
        self,
        *,
        middlewares: tuple[Middleware, ...] | None = None,
        on_error: ErrorPolicy | None = None,
    ) -> Self:
        return self._clone(middlewares=middlewares, on_error=on_error)

    # ------------------------------------------------------------------ batch modifiers
    def parallel(self, max_concurrency: int = 5) -> Self:
        """Execute queued batch calls concurrently (up to ``max_concurrency``)."""
        return self._clone(max_concurrency=max_concurrency)

    def queue(self, calls: Iterable[CallLike]) -> Self:
        """Return a new caller with ``calls`` queued for iteration."""
        return self._clone(calls=tuple(_normalize_call(c) for c in calls))

    # ------------------------------------------------------------------ execution
    async def _resolve_spec(self, tool_name: str) -> ToolSpec | None:
        tools = await self._backend.list_tools()
        if tools is not self._spec_cache_source:
            index: dict[str, ToolSpec] = {}
            for spec in tools:
                index[spec.name] = spec
                index[spec.method_name] = spec
            self._spec_cache_source = tools
            self._spec_index = index
        return self._spec_index.get(tool_name)

    async def _dispatch_on_loop(
        self, tool: str, arguments: Mapping[str, Any] | None = None
    ) -> ToolResult:
        spec = await self._resolve_spec(tool)
        actual_name = spec.name if spec is not None else tool
        mapped_args = (
            spec.map_arguments(arguments or {}) if spec is not None else dict(arguments or {})
        )
        req = CallRequest(
            server=self._backend.name,
            tool=actual_name,
            arguments=mapped_args,
            spec=spec,
        )

        async def _terminal(r: CallRequest) -> ToolResult:
            return await self._backend.call_tool(r.tool, r.arguments)

        chain = build_chain(self._middlewares, _terminal)
        result = await chain(req)
        if not result.ok and self._on_error == "raise":
            raise ToolCallError(f"{result.server}.{result.tool} failed: {result.error}", result)
        return result

    async def acall(self, tool: str, arguments: Mapping[str, Any] | None = None) -> ToolResult:
        """Execute one tool call asynchronously."""
        return await self._loop.arun(self._dispatch_on_loop(tool, arguments))

    def call(self, tool: str, arguments: Mapping[str, Any] | None = None) -> ToolResult:
        """Execute one tool call synchronously."""
        return self._loop.run(self._dispatch_on_loop(tool, arguments))

    def __call__(self, tool: str, arguments: Mapping[str, Any] | None = None) -> ToolResult:
        """Shorthand for :meth:`call`: ``caller("jira_search", {"jql": "..."})``."""
        return self.call(tool, arguments)

    # ------------------------------------------------------------------ batch & iteration
    async def _run_batch_on_loop(self) -> list[ToolResult]:
        if not self._calls:
            return []
        if self._max_concurrency <= 1:
            return [await self._dispatch_on_loop(c.tool, c.arguments) for c in self._calls]
        sem = asyncio.Semaphore(self._max_concurrency)

        async def _one(item: CallItem) -> ToolResult:
            async with sem:
                return await self._dispatch_on_loop(item.tool, item.arguments)

        return list(await asyncio.gather(*(_one(c) for c in self._calls)))

    def collect(self) -> list[ToolResult]:
        """Run all queued calls and return the list of results."""
        return self._loop.run(self._run_batch_on_loop())

    async def acollect(self) -> list[ToolResult]:
        """Run all queued calls asynchronously and return the list of results."""
        return await self._loop.arun(self._run_batch_on_loop())

    def __iter__(self) -> Iterator[ToolResult]:
        if self._max_concurrency > 1:
            yield from self.collect()
            return
        for item in self._calls:
            yield self.call(item.tool, item.arguments)

    async def __aiter__(self) -> AsyncIterator[ToolResult]:
        if self._max_concurrency > 1:
            for result in await self.acollect():
                yield result
            return
        for item in self._calls:
            yield await self.acall(item.tool, item.arguments)

    # ------------------------------------------------------------------ pagination
    def paginate(
        self,
        tool: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        cursor_param: str = "cursor",
        cursor_path: str = "next_cursor",
        max_pages: int = 20,
    ) -> Iterator[ToolResult]:
        """Lazily iterate over paginated tool calls until no cursor is returned."""
        base_args = dict(arguments or {})
        cursor: Any = None
        for _ in range(max_pages):
            call_args = {**base_args, cursor_param: cursor} if cursor is not None else base_args
            result = self.call(tool, call_args)
            yield result
            if not result.ok:
                break
            cursor = _extract_path(result.data, cursor_path)
            if not cursor:
                break

    async def apaginate(
        self,
        tool: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        cursor_param: str = "cursor",
        cursor_path: str = "next_cursor",
        max_pages: int = 20,
    ) -> AsyncIterator[ToolResult]:
        """Async counterpart to :meth:`paginate`."""
        base_args = dict(arguments or {})
        cursor: Any = None
        for _ in range(max_pages):
            call_args = {**base_args, cursor_param: cursor} if cursor is not None else base_args
            result = await self.acall(tool, call_args)
            yield result
            if not result.ok:
                break
            cursor = _extract_path(result.data, cursor_path)
            if not cursor:
                break
