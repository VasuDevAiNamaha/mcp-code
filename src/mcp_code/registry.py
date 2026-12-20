"""Registry that owns named MCP backends and hands out :class:`Connector` objects."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from types import TracebackType
from typing import Any, overload

from mcp_code._loop import LoopThread
from mcp_code.backend.base import MCPBackend
from mcp_code.backend.bridge import BridgeBackend, list_bridge_servers
from mcp_code.caller import ErrorPolicy
from mcp_code.connector import Connector
from mcp_code.errors import ConfigError
from mcp_code.middleware import Middleware

__all__ = ["MCPRegistry", "connect"]

ENV_CONFIG_PATH = "MCP_CODE_CONFIG"


class MCPRegistry:
    """Manages one or more named MCP servers over a shared background event loop.

    Usage::

        with MCPRegistry.from_config("mcp.json") as reg:
            atlassian = reg.connector("atlassian")
            ticket = atlassian.get_jira_ticket(issue_key="ENG-42")
    """

    def __init__(
        self,
        *,
        middlewares: Sequence[Middleware] = (),
        on_error: ErrorPolicy = "collect",
    ) -> None:
        self._loop = LoopThread()
        self._backends: dict[str, MCPBackend] = {}
        self._middlewares: list[Middleware] = list(middlewares)
        self._on_error: ErrorPolicy = on_error
        self._closed = False

    @classmethod
    def from_config(
        cls,
        source: str | os.PathLike[str] | Mapping[str, Any],
        *,
        middlewares: Sequence[Middleware] = (),
        on_error: ErrorPolicy = "collect",
    ) -> MCPRegistry:
        """Create a registry from an ``mcp.json`` file path or parsed dict."""
        from mcp_code.backend.config import load_config, target_from_entry

        reg = cls(middlewares=middlewares, on_error=on_error)
        for name, entry in load_config(source).items():
            reg.add(name, target_from_entry(name, entry))
        return reg

    @classmethod
    def from_target(
        cls,
        name: str,
        target: Any,
        *,
        middlewares: Sequence[Middleware] = (),
        on_error: ErrorPolicy = "collect",
    ) -> MCPRegistry:
        """Convenience constructor for a single MCP target (URL, stdio, or in-proc server)."""
        reg = cls(middlewares=middlewares, on_error=on_error)
        reg.add(name, target)
        return reg

    @classmethod
    def from_bridge(
        cls,
        bridge_url: str | None = None,
        token: str | None = None,
        *,
        servers: Sequence[str] | None = None,
        middlewares: Sequence[Middleware] = (),
        on_error: ErrorPolicy = "collect",
    ) -> MCPRegistry:
        """Connect to a host :class:`~mcp_code.broker.MCPHostBroker` with zero secrets."""
        names = (
            list(servers)
            if servers is not None
            else list_bridge_servers(bridge_url=bridge_url, token=token)
        )
        reg = cls(middlewares=middlewares, on_error=on_error)
        for name in names:
            reg.add_backend(BridgeBackend(name, bridge_url=bridge_url, token=token))
        return reg

    @classmethod
    def from_env(
        cls,
        *,
        middlewares: Sequence[Middleware] = (),
        on_error: ErrorPolicy = "collect",
    ) -> MCPRegistry:
        """Auto-detect ``MCP_CODE_BRIDGE_URL`` (sandbox) or ``MCP_CODE_CONFIG`` (local)."""
        if os.environ.get("MCP_CODE_BRIDGE_URL"):
            return cls.from_bridge(middlewares=middlewares, on_error=on_error)
        cfg = os.environ.get(ENV_CONFIG_PATH)
        if cfg:
            return cls.from_config(cfg, middlewares=middlewares, on_error=on_error)
        raise ConfigError(
            "Neither MCP_CODE_BRIDGE_URL nor MCP_CODE_CONFIG is set in the environment."
        )

    def add(
        self,
        name: str,
        target: Any,
        *,
        read_timeout_seconds: float | None = None,
    ) -> MCPRegistry:
        """Register an MCP server target (URL, StdioServerParameters, Transport, or server)."""
        from mcp_code.backend.client import ClientBackend

        self._backends[name] = ClientBackend(
            name, target, read_timeout_seconds=read_timeout_seconds
        )
        return self

    def add_backend(self, backend: MCPBackend) -> MCPRegistry:
        """Register a custom :class:`~mcp_code.backend.MCPBackend` implementation."""
        self._backends[backend.name] = backend
        return self

    def use(self, *middlewares: Middleware) -> MCPRegistry:
        """Append global middleware applied to every connector handed out by this registry."""
        self._middlewares.extend(middlewares)
        return self

    @property
    def names(self) -> list[str]:
        return list(self._backends)

    def connector(self, name: str) -> Connector:
        """Return a :class:`Connector` for the registered server ``name``."""
        backend = self._backends.get(name)
        if backend is None:
            available = ", ".join(sorted(self._backends)) or "(none)"
            raise ConfigError(f"Unknown MCP server {name!r}. Registered: {available}")
        return Connector(
            backend,
            loop=self._loop,
            middlewares=tuple(self._middlewares),
            on_error=self._on_error,
        )

    def __getitem__(self, name: str) -> Connector:
        return self.connector(name)

    def __contains__(self, name: object) -> bool:
        return name in self._backends

    # ------------------------------------------------------------------ lifecycle
    async def _aclose_all(self) -> None:
        for backend in self._backends.values():
            await backend.aclose()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._loop.run(self._aclose_all())
        finally:
            self._loop.stop()

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            await self._loop.arun(self._aclose_all())
        finally:
            self._loop.stop()

    def __enter__(self) -> MCPRegistry:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    async def __aenter__(self) -> MCPRegistry:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.aclose()


_ENV_REGISTRY: MCPRegistry | None = None


@overload
def connect() -> MCPRegistry:
    """Return the active registry."""


@overload
def connect(name: str, /) -> Connector:
    """Return the named connector."""


@overload
def connect(name: str, second: str, /, *more: str) -> tuple[Connector, ...]:
    """Return a tuple of named connectors."""


def connect(*names: str) -> MCPRegistry | Connector | tuple[Connector, ...]:
    """One-line entry point for agent-written Python scripts running in any sandbox.

    Auto-connects to ``MCP_CODE_BRIDGE_URL`` (host broker) or ``MCP_CODE_CONFIG``:

    * ``connect()`` -> :class:`MCPRegistry`
    * ``connect("atlassian")`` -> :class:`Connector`
    * ``connect("atlassian", "github")`` -> ``(atlassian, github)``
    """
    global _ENV_REGISTRY
    if _ENV_REGISTRY is None or _ENV_REGISTRY._closed:
        _ENV_REGISTRY = MCPRegistry.from_env()
    if not names:
        return _ENV_REGISTRY
    if len(names) == 1:
        return _ENV_REGISTRY.connector(names[0])
    return tuple(_ENV_REGISTRY.connector(n) for n in names)
