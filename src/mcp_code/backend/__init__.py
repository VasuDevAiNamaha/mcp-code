"""Pluggable MCP backends."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mcp_code.backend.base import BaseBackend, MCPBackend
    from mcp_code.backend.bridge import BridgeBackend, list_bridge_servers
    from mcp_code.backend.client import ClientBackend
    from mcp_code.backend.config import expand_env, load_config, target_from_entry

_EXPORTS: dict[str, tuple[str, str]] = {
    "BaseBackend": ("mcp_code.backend.base", "BaseBackend"),
    "MCPBackend": ("mcp_code.backend.base", "MCPBackend"),
    "BridgeBackend": ("mcp_code.backend.bridge", "BridgeBackend"),
    "list_bridge_servers": ("mcp_code.backend.bridge", "list_bridge_servers"),
    "ClientBackend": ("mcp_code.backend.client", "ClientBackend"),
    "expand_env": ("mcp_code.backend.config", "expand_env"),
    "load_config": ("mcp_code.backend.config", "load_config"),
    "target_from_entry": ("mcp_code.backend.config", "target_from_entry"),
}

__all__ = [
    "BaseBackend",
    "BridgeBackend",
    "ClientBackend",
    "MCPBackend",
    "expand_env",
    "list_bridge_servers",
    "load_config",
    "target_from_entry",
]


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    value = getattr(importlib.import_module(mod_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
