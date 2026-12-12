"""Dynamic, typed-feeling connector proxy over a single MCP server."""

from __future__ import annotations

import difflib
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from mcp_code._loop import LoopThread
from mcp_code.backend.base import MCPBackend
from mcp_code.caller import CallLike, ErrorPolicy, FileFormat, ToolCaller
from mcp_code.errors import UnknownToolError
from mcp_code.middleware import DryRun, FileSink, Middleware, PolicyGate, Retry, Trace, Transform
from mcp_code.types import ToolResult, ToolSpec, to_snake

__all__ = ["Connector"]


class _BoundTool:
    """Callable returned by ``connector.<tool_name>`` supporting sync and async."""

    def __init__(self, connector: Connector, spec: ToolSpec) -> None:
        self._connector = connector
        self.spec = spec
        self.__name__ = spec.method_name
        self.__doc__ = spec.description

    def __call__(self, *args: Any, **kwargs: Any) -> ToolResult:
        arguments = self._build_args(args, kwargs)
        return self._connector.caller().call(self.spec.name, arguments)

    async def acall(self, *args: Any, **kwargs: Any) -> ToolResult:
        arguments = self._build_args(args, kwargs)
        return await self._connector.caller().acall(self.spec.name, arguments)

    def _build_args(self, args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
        if len(args) > 1:
            raise TypeError(
                f"{self._connector.name}.{self.spec.method_name}() takes at most one "
                f"positional dict argument (got {len(args)}); pass keyword arguments instead."
            )
        merged: dict[str, Any] = {}
        if args:
            if not isinstance(args[0], Mapping):
                raise TypeError(
                    f"{self._connector.name}.{self.spec.method_name}() positional argument "
                    "must be a mapping of tool parameters."
                )
            merged.update(args[0])
        merged.update(kwargs)
        return self.spec.map_arguments(merged)


class Connector:
    """Ergonomic object interface for one MCP server.

    Exposes every tool on the server as a Python method::

        atlassian = registry.connector("atlassian")
        ticket = atlassian.get_jira_ticket(issue_key="ENG-42")
        atlassian.save_to_file("out.json").search_jira_tickets(jql="sprint = 14")
    """

    def __init__(
        self,
        backend: MCPBackend,
        *,
        loop: LoopThread | None = None,
        middlewares: Sequence[Middleware] = (),
        on_error: ErrorPolicy = "collect",
    ) -> None:
        self._backend = backend
        self._loop = loop or LoopThread()
        self._middlewares: tuple[Middleware, ...] = tuple(middlewares)
        self._on_error: ErrorPolicy = on_error

    @property
    def name(self) -> str:
        return self._backend.name

    def __repr__(self) -> str:
        return f"Connector(name={self.name!r}, middlewares={len(self._middlewares)})"

    def _clone(
        self,
        *,
        middlewares: tuple[Middleware, ...] | None = None,
        on_error: ErrorPolicy | None = None,
    ) -> Connector:
        return Connector(
            self._backend,
            loop=self._loop,
            middlewares=self._middlewares if middlewares is None else middlewares,
            on_error=self._on_error if on_error is None else on_error,
        )

    # ------------------------------------------------------------------ fluent modifiers
    def use(self, *middlewares: Middleware) -> Connector:
        return self._clone(middlewares=(*self._middlewares, *middlewares))

    def save_to_file(
        self,
        path: str | Path,
        *,
        format: FileFormat = "json",
        append: bool = False,
    ) -> Connector:
        return self.use(FileSink(path=path, format=format, append=append))

    def retry(
        self, attempts: int = 3, *, backoff: float = 0.5, max_backoff: float = 10.0
    ) -> Connector:
        return self.use(Retry(attempts=attempts, backoff=backoff, max_backoff=max_backoff))

    def transform(self, fn: Callable[[Any], Any]) -> Connector:
        return self.use(Transform(fn=fn))

    def dry_run(self, *, mutating_only: bool = True) -> Connector:
        return self.use(DryRun(mutating_only=mutating_only))

    def with_policy(self, gate: PolicyGate) -> Connector:
        return self.use(gate)

    def with_trace(self, trace: Trace) -> Connector:
        return self.use(trace)

    def on_error(self, policy: ErrorPolicy) -> Connector:
        return self._clone(on_error=policy)

    # ------------------------------------------------------------------ introspection & calls
    def tools(self) -> list[ToolSpec]:
        """List all tools advertised by this server."""
        return self._loop.run(self._backend.list_tools())

    async def atools(self) -> list[ToolSpec]:
        """Async counterpart to :meth:`tools`."""
        return await self._loop.arun(self._backend.list_tools())

    def caller(self, calls: Iterable[CallLike] | None = None) -> ToolCaller:
        """Create a :class:`ToolCaller` bound to this connector and its middlewares."""
        return ToolCaller(
            self,
            calls=calls,
            on_error=self._on_error,
        )

    def call(self, tool: str, arguments: Mapping[str, Any] | None = None) -> ToolResult:
        return self.caller().call(tool, arguments)

    async def acall(self, tool: str, arguments: Mapping[str, Any] | None = None) -> ToolResult:
        return await self.caller().acall(tool, arguments)

    def paginate(
        self,
        tool: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        cursor_param: str = "cursor",
        cursor_path: str = "next_cursor",
        max_pages: int = 20,
    ) -> Iterator[ToolResult]:
        return self.caller().paginate(
            tool,
            arguments,
            cursor_param=cursor_param,
            cursor_path=cursor_path,
            max_pages=max_pages,
        )

    def apaginate(
        self,
        tool: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        cursor_param: str = "cursor",
        cursor_path: str = "next_cursor",
        max_pages: int = 20,
    ) -> AsyncIterator[ToolResult]:
        return self.caller().apaginate(
            tool,
            arguments,
            cursor_param=cursor_param,
            cursor_path=cursor_path,
            max_pages=max_pages,
        )

    def __getattr__(self, item: str) -> _BoundTool:
        if item.startswith("_"):
            raise AttributeError(item)
        specs = self.tools()
        target_snake = to_snake(item)
        for spec in specs:
            if spec.name == item or spec.method_name == item or spec.method_name == target_snake:
                return _BoundTool(self, spec)
        names = [s.method_name for s in specs]
        suggestions = difflib.get_close_matches(target_snake, names, n=3, cutoff=0.5)
        raise UnknownToolError(self.name, item, suggestions)
