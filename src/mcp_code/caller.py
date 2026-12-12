"""Composable, iterable, fluent ``ToolCaller`` over any MCP backend or connector."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from mcp_code._loop import LoopThread
from mcp_code.backend.base import MCPBackend
from mcp_code.errors import ToolCallError
from mcp_code.middleware import (
    DryRun,
    FileSink,
    Middleware,
    PolicyGate,
    Retry,
    Trace,
    Transform,
    build_chain,
)
from mcp_code.types import CallRequest, ToolResult, ToolSpec

if TYPE_CHECKING:
    from mcp_code.connector import Connector

__all__ = ["CallItem", "ToolCaller"]

ErrorPolicy = Literal["raise", "collect"]
FileFormat = Literal["json", "jsonl", "text"]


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


class ToolCaller:
    """Composable, immutable-style caller for one MCP backend or :class:`Connector`.

    Supports both direct calls and lazy/parallel iteration over queued calls::

        # Fluent single call + file sink
        res = ToolCaller(atlassian).save_to_file("out.json")("jira_search", {"jql": "sprint = 14"})

        # Iterable batch (sync or async)
        batch = ToolCaller(atlassian, [
            ("jira_get_issue", {"issueKey": "ENG-1"}),
            ("jira_get_issue", {"issueKey": "ENG-2"}),
        ])
        for result in batch.parallel(max_concurrency=4):
            print(result.data)
    """

    def __init__(
        self,
        target: Connector | MCPBackend,
        calls: Iterable[CallLike] | None = None,
        *,
        loop: LoopThread | None = None,
        middlewares: Sequence[Middleware] = (),
        max_concurrency: int = 1,
        on_error: ErrorPolicy = "collect",
    ) -> None:
        from mcp_code.connector import Connector

        if isinstance(target, Connector):
            self._backend: MCPBackend = target._backend
            self._loop: LoopThread = loop or target._loop
            self._middlewares: tuple[Middleware, ...] = (*target._middlewares, *middlewares)
            self._connector: Connector | None = target
        else:
            self._backend = target
            self._loop = loop or LoopThread()
            self._middlewares = tuple(middlewares)
            self._connector = None

        self._calls: tuple[CallItem, ...] = (
            tuple(_normalize_call(c) for c in calls) if calls is not None else ()
        )
        self._max_concurrency = max(1, max_concurrency)
        self._on_error: ErrorPolicy = on_error

    def _clone(
        self,
        *,
        calls: tuple[CallItem, ...] | None = None,
        middlewares: tuple[Middleware, ...] | None = None,
        max_concurrency: int | None = None,
        on_error: ErrorPolicy | None = None,
    ) -> ToolCaller:
        obj = object.__new__(ToolCaller)
        obj._backend = self._backend
        obj._loop = self._loop
        obj._connector = self._connector
        obj._calls = self._calls if calls is None else calls
        obj._middlewares = self._middlewares if middlewares is None else middlewares
        obj._max_concurrency = (
            self._max_concurrency if max_concurrency is None else max(1, max_concurrency)
        )
        obj._on_error = self._on_error if on_error is None else on_error
        return obj

    # ------------------------------------------------------------------ fluent modifiers
    def use(self, *middlewares: Middleware) -> ToolCaller:
        """Return a new caller with additional middleware appended."""
        return self._clone(middlewares=(*self._middlewares, *middlewares))

    def save_to_file(
        self,
        path: str | Path,
        *,
        format: FileFormat = "json",
        append: bool = False,
    ) -> ToolCaller:
        """Write successful tool results to ``path`` (sets ``result.meta['path']``)."""
        return self.use(FileSink(path=path, format=format, append=append))

    def retry(
        self,
        attempts: int = 3,
        *,
        backoff: float = 0.5,
        max_backoff: float = 10.0,
    ) -> ToolCaller:
        """Retry failed calls with exponential backoff."""
        return self.use(Retry(attempts=attempts, backoff=backoff, max_backoff=max_backoff))

    def transform(self, fn: Callable[[Any], Any]) -> ToolCaller:
        """Post-process ``result.data`` for every successful call."""
        return self.use(Transform(fn=fn))

    def dry_run(self, *, mutating_only: bool = True) -> ToolCaller:
        """Preview calls without executing them (by default, read-only tools still run)."""
        return self.use(DryRun(mutating_only=mutating_only))

    def with_policy(self, gate: PolicyGate) -> ToolCaller:
        """Attach a :class:`~mcp_code.middleware.PolicyGate`."""
        return self.use(gate)

    def with_trace(self, trace: Trace) -> ToolCaller:
        """Record every call into ``trace.records``."""
        return self.use(trace)

    def parallel(self, max_concurrency: int = 5) -> ToolCaller:
        """Execute queued batch calls concurrently (up to ``max_concurrency``)."""
        return self._clone(max_concurrency=max_concurrency)

    def on_error(self, policy: ErrorPolicy) -> ToolCaller:
        """Choose whether failed calls ``'raise'`` :class:`ToolCallError` or ``'collect'``."""
        return self._clone(on_error=policy)

    def queue(self, calls: Iterable[CallLike]) -> ToolCaller:
        """Return a new caller with ``calls`` queued for iteration."""
        return self._clone(calls=tuple(_normalize_call(c) for c in calls))

    # ------------------------------------------------------------------ execution
    async def _resolve_spec(self, tool_name: str) -> ToolSpec | None:
        tools = await self._backend.list_tools()
        for spec in tools:
            if spec.name == tool_name or spec.method_name == tool_name:
                return spec
        return None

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
            call_args = dict(base_args)
            if cursor is not None:
                call_args[cursor_param] = cursor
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
            call_args = dict(base_args)
            if cursor is not None:
                call_args[cursor_param] = cursor
            result = await self.acall(tool, call_args)
            yield result
            if not result.ok:
                break
            cursor = _extract_path(result.data, cursor_path)
            if not cursor:
                break
