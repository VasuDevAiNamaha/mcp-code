"""Dynamic, subclass-friendly connector proxy over a single MCP server."""

from __future__ import annotations

import copy
import difflib
from collections.abc import AsyncIterator, Iterable, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from typing_extensions import Self

from mcp_code._loop import LoopThread
from mcp_code._pipeline import ErrorPolicy, PipelineMixin
from mcp_code.backend.base import MCPBackend
from mcp_code.caller import CallLike, ToolCaller
from mcp_code.errors import UnknownToolError
from mcp_code.middleware import Middleware
from mcp_code.types import ToolResult, ToolSpec, to_snake

__all__ = ["BoundTool", "Connector"]


class BoundTool:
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


class Connector(PipelineMixin):
    """Ergonomic object interface for one MCP server.

    Subclassable: fluent methods (``.retry()``, ``.save_to_file()``, ``.use()``)
    preserve the concrete subclass type via ``copy.copy(self)``. Override
    ``caller_cls`` or ``bound_tool_cls`` to customize execution behavior.
    """

    caller_cls: type[ToolCaller] = ToolCaller
    bound_tool_cls: type[BoundTool] = BoundTool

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
        self._spec_cache_source: list[ToolSpec] | None = None
        self._spec_index: dict[str, ToolSpec] = {}

    @property
    def name(self) -> str:
        return self._backend.name

    def __repr__(self) -> str:
        return f"{type(self).__name__}(name={self.name!r}, middlewares={len(self._middlewares)})"

    def _with_pipeline(
        self,
        *,
        middlewares: tuple[Middleware, ...] | None = None,
        on_error: ErrorPolicy | None = None,
    ) -> Self:
        obj = copy.copy(self)
        if middlewares is not None:
            obj._middlewares = middlewares
        if on_error is not None:
            obj._on_error = on_error
        return obj

    # ------------------------------------------------------------------ introspection & calls
    def tools(self) -> list[ToolSpec]:
        """List all tools advertised by this server."""
        return self._loop.run(self._backend.list_tools())

    async def atools(self) -> list[ToolSpec]:
        """Async counterpart to :meth:`tools`."""
        return await self._loop.arun(self._backend.list_tools())

    def caller(self, calls: Iterable[CallLike] | None = None) -> ToolCaller:
        """Create a :class:`ToolCaller` bound to this connector and its middlewares."""
        return self.caller_cls(self, calls=calls, on_error=self._on_error)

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

    def _get_spec_index(self, specs: list[ToolSpec]) -> dict[str, ToolSpec]:
        if specs is not self._spec_cache_source:
            index: dict[str, ToolSpec] = {}
            for spec in specs:
                index[spec.name] = spec
                index[spec.method_name] = spec
            self._spec_cache_source = specs
            self._spec_index = index
        return self._spec_index

    def __getattr__(self, item: str) -> BoundTool:
        if item.startswith("_"):
            raise AttributeError(item)
        specs = self.tools()
        index = self._get_spec_index(specs)
        spec = index.get(item) or index.get(to_snake(item))
        if spec is not None:
            return self.bound_tool_cls(self, spec)
        target_snake = to_snake(item)
        names = [s.method_name for s in specs]
        suggestions = difflib.get_close_matches(target_snake, names, n=3, cutoff=0.5)
        raise UnknownToolError(self.name, item, suggestions)
