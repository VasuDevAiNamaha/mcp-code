"""Backend built directly on the official ``mcp.Client``."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from typing import Any

from mcp import Client

from mcp_code.errors import ServerConnectionError
from mcp_code.types import ToolResult, ToolSpec

_MAX_TOOL_PAGES = 100


class ClientBackend:
    """Connects lazily to one MCP server through the base SDK's ``mcp.Client``.

    ``target`` is anything ``mcp.Client`` accepts: a Streamable HTTP URL, a
    ``StdioServerParameters``, a ``Transport``, or (handy in tests) an in-process
    ``Server`` / ``MCPServer`` instance.

    The client context is entered and exited by one long-lived *owner task*, so
    the SDK's anyio cancel scopes are always closed by the task that opened
    them, no matter which task issues calls or closes the backend.
    """

    def __init__(
        self,
        name: str,
        target: Any,
        *,
        read_timeout_seconds: float | None = None,
        client_kwargs: Mapping[str, Any] | None = None,
    ) -> None:
        self.name = name
        self._target = target
        self._client_kwargs: dict[str, Any] = dict(client_kwargs or {})
        if read_timeout_seconds is not None:
            self._client_kwargs["read_timeout_seconds"] = read_timeout_seconds
        self._client: Client | None = None
        self._owner: asyncio.Task[None] | None = None
        self._ready: asyncio.Event | None = None
        self._closing: asyncio.Event | None = None
        self._connect_error: BaseException | None = None
        self._lock: asyncio.Lock | None = None
        self._tools: list[ToolSpec] | None = None

    def __repr__(self) -> str:
        state = "connected" if self._client is not None else "idle"
        return f"ClientBackend(name={self.name!r}, {state})"

    # ------------------------------------------------------------------ lifecycle
    async def _owner_main(self) -> None:
        if self._ready is None or self._closing is None:
            raise RuntimeError("ClientBackend owner started without lifecycle events.")
        try:
            async with Client(self._target, **self._client_kwargs) as client:
                self._client = client
                self._ready.set()
                await self._closing.wait()
        except Exception as exc:  # recorded and re-raised by connect()
            self._connect_error = exc
        finally:
            self._client = None
            self._ready.set()

    async def connect(self) -> Client:
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self._client is not None:
                return self._client
            self._ready, self._closing = asyncio.Event(), asyncio.Event()
            self._connect_error = None
            self._owner = asyncio.create_task(self._owner_main(), name=f"mcp-code:{self.name}")
            await self._ready.wait()
            client = self._connected_client()
            if client is None:
                err = self._connect_error
                raise ServerConnectionError(
                    f"Could not connect to MCP server {self.name!r}: {err!r}"
                ) from err
            return client

    def _connected_client(self) -> Client | None:
        return self._client

    async def aclose(self) -> None:
        owner, closing = self._owner, self._closing
        self._owner = None
        self._tools = None
        if owner is None or closing is None:
            return
        closing.set()
        try:
            await asyncio.wait_for(owner, timeout=10)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            owner.cancel()

    # ------------------------------------------------------------------ operations
    async def list_tools(self) -> list[ToolSpec]:
        if self._tools is not None:
            return self._tools
        client = await self.connect()
        specs: list[ToolSpec] = []
        cursor: str | None = None
        for _ in range(_MAX_TOOL_PAGES):
            page = await client.list_tools(cursor=cursor)
            specs.extend(ToolSpec.from_mcp(self.name, t) for t in page.tools)
            cursor = page.next_cursor
            if cursor is None:
                break
        self._tools = specs
        return specs

    async def refresh_tools(self) -> list[ToolSpec]:
        self._tools = None
        return await self.list_tools()

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult:
        client = await self.connect()
        output_schema = None
        if self._tools is not None:
            spec = next((t for t in self._tools if t.name == name), None)
            output_schema = spec.output_schema if spec else None
        start = time.perf_counter()
        try:
            raw = await client.call_tool(name, dict(arguments))
        except Exception as exc:
            return ToolResult.failure(
                self.name, name, exc, duration_ms=(time.perf_counter() - start) * 1000
            )
        return ToolResult.from_mcp(
            self.name,
            name,
            raw,
            output_schema=output_schema,
            duration_ms=(time.perf_counter() - start) * 1000,
        )
