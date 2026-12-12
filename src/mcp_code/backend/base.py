"""Pluggable backend contract and extensible :class:`BaseBackend` ABC."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from mcp_code.types import ToolResult, ToolSpec

__all__ = ["BaseBackend", "MCPBackend"]


@runtime_checkable
class MCPBackend(Protocol):
    """Minimal structural protocol for anything that lists and calls tools for one server."""

    name: str

    async def list_tools(self) -> list[ToolSpec]: ...

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult: ...

    async def aclose(self) -> None: ...


class BaseBackend(ABC):
    """Optional base class for custom MCP or non-MCP (OpenAPI, gRPC, local) backends.

    Subclass and implement :meth:`list_tools` and :meth:`call_tool`::

        class CustomAPIBackend(BaseBackend):
            async def list_tools(self) -> list[ToolSpec]: ...
            async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult: ...
    """

    def __init__(self, name: str) -> None:
        self.name = name

    @abstractmethod
    async def list_tools(self) -> list[ToolSpec]: ...

    @abstractmethod
    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult: ...

    async def aclose(self) -> None:
        return None
