"""The pluggable backend contract every connector talks to."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from mcp_code.types import ToolResult, ToolSpec


@runtime_checkable
class MCPBackend(Protocol):
    """Anything that can list and call tools for one named server.

    Implementations:

    * :class:`~mcp_code.backend.ClientBackend` - wraps the official ``mcp.Client``
      (stdio, Streamable HTTP, any ``Transport``, or an in-process server).
    * *(planned)* ``BridgeBackend`` - zero-secret JSON-RPC bridge to a host broker,
      for code running inside containers / micro-VMs.

    All methods are called on the registry's private event loop.
    """

    name: str

    async def list_tools(self) -> list[ToolSpec]: ...

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult: ...

    async def aclose(self) -> None: ...
