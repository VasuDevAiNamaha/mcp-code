"""mcp-code: Turn any MCP server into a composable, idiomatic coding interface."""

from __future__ import annotations

import importlib
from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mcp_code.backend import (
        BaseBackend,
        BridgeBackend,
        ClientBackend,
        MCPBackend,
        expand_env,
        load_config,
    )
    from mcp_code.broker import MCPHostBroker
    from mcp_code.caller import CallItem, ToolCaller
    from mcp_code.connector import BoundTool, Connector
    from mcp_code.context import AgentContext
    from mcp_code.envelope import ArtifactRef, ContextBudgetGuard, ControlSignal, ExecutionEnvelope
    from mcp_code.errors import (
        ConfigError,
        MCPCodeError,
        PolicyViolation,
        ServerConnectionError,
        ToolCallError,
        UnknownToolError,
    )
    from mcp_code.middleware import (
        BaseMiddleware,
        CacheMiddleware,
        DryRun,
        FileSink,
        Middleware,
        PolicyGate,
        Retry,
        Trace,
        Transform,
    )
    from mcp_code.registry import MCPRegistry, connect
    from mcp_code.render import PythonClassRenderer, render_connector_class, render_registry_api
    from mcp_code.runner import ScriptRunner
    from mcp_code.sandbox import (
        DEFAULT_ENV_ALLOWLIST,
        BaseSandbox,
        DockerSandbox,
        InProcessSandbox,
        MontySandbox,
        Sandbox,
        SandboxResult,
        SubprocessSandbox,
    )
    from mcp_code.search import BM25ToolSearcher, SearchMatch, ToolSearcher
    from mcp_code.types import CallRequest, ToolCallRecord, ToolResult, ToolSpec

try:
    from mcp_code._version import __version__
except ImportError:
    try:
        __version__ = version("mcp-code")
    except PackageNotFoundError:
        __version__ = "0.1.0.dev0"

_EXPORTS: dict[str, tuple[str, str]] = {
    # Registry, Connectors & Sandbox Connect
    "MCPRegistry": ("mcp_code.registry", "MCPRegistry"),
    "connect": ("mcp_code.registry", "connect"),
    "Connector": ("mcp_code.connector", "Connector"),
    "BoundTool": ("mcp_code.connector", "BoundTool"),
    "ToolCaller": ("mcp_code.caller", "ToolCaller"),
    "CallItem": ("mcp_code.caller", "CallItem"),
    # Backends, Broker & Sandboxes
    "MCPBackend": ("mcp_code.backend.base", "MCPBackend"),
    "BaseBackend": ("mcp_code.backend.base", "BaseBackend"),
    "ClientBackend": ("mcp_code.backend.client", "ClientBackend"),
    "BridgeBackend": ("mcp_code.backend.bridge", "BridgeBackend"),
    "MCPHostBroker": ("mcp_code.broker", "MCPHostBroker"),
    "Sandbox": ("mcp_code.sandbox", "Sandbox"),
    "BaseSandbox": ("mcp_code.sandbox", "BaseSandbox"),
    "SandboxResult": ("mcp_code.sandbox", "SandboxResult"),
    "DEFAULT_ENV_ALLOWLIST": ("mcp_code._env", "DEFAULT_ENV_ALLOWLIST"),
    "SubprocessSandbox": ("mcp_code.sandbox", "SubprocessSandbox"),
    "DockerSandbox": ("mcp_code.sandbox", "DockerSandbox"),
    "MontySandbox": ("mcp_code.sandbox", "MontySandbox"),
    "InProcessSandbox": ("mcp_code.sandbox", "InProcessSandbox"),
    "load_config": ("mcp_code.backend.config", "load_config"),
    "expand_env": ("mcp_code.backend.config", "expand_env"),
    # Tool Search
    "ToolSearcher": ("mcp_code.search", "ToolSearcher"),
    "BM25ToolSearcher": ("mcp_code.search", "BM25ToolSearcher"),
    "SearchMatch": ("mcp_code.search", "SearchMatch"),
    # Middleware
    "Middleware": ("mcp_code.middleware", "Middleware"),
    "BaseMiddleware": ("mcp_code.middleware", "BaseMiddleware"),
    "CacheMiddleware": ("mcp_code.middleware", "CacheMiddleware"),
    "FileSink": ("mcp_code.middleware", "FileSink"),
    "Retry": ("mcp_code.middleware", "Retry"),
    "Transform": ("mcp_code.middleware", "Transform"),
    "Trace": ("mcp_code.middleware", "Trace"),
    "DryRun": ("mcp_code.middleware", "DryRun"),
    "PolicyGate": ("mcp_code.middleware", "PolicyGate"),
    # Agent Context, Runner, Live Class Renderer & Envelope
    "ScriptRunner": ("mcp_code.runner", "ScriptRunner"),
    "AgentContext": ("mcp_code.context", "AgentContext"),
    "PythonClassRenderer": ("mcp_code.render", "PythonClassRenderer"),
    "render_connector_class": ("mcp_code.render", "render_connector_class"),
    "render_registry_api": ("mcp_code.render", "render_registry_api"),
    "ExecutionEnvelope": ("mcp_code.envelope", "ExecutionEnvelope"),
    "ArtifactRef": ("mcp_code.envelope", "ArtifactRef"),
    "ControlSignal": ("mcp_code.envelope", "ControlSignal"),
    "ContextBudgetGuard": ("mcp_code.envelope", "ContextBudgetGuard"),
    # Core Types
    "ToolSpec": ("mcp_code.types", "ToolSpec"),
    "CallRequest": ("mcp_code.types", "CallRequest"),
    "ToolResult": ("mcp_code.types", "ToolResult"),
    "ToolCallRecord": ("mcp_code.types", "ToolCallRecord"),
    # Errors
    "MCPCodeError": ("mcp_code.errors", "MCPCodeError"),
    "ConfigError": ("mcp_code.errors", "ConfigError"),
    "ServerConnectionError": ("mcp_code.errors", "ServerConnectionError"),
    "UnknownToolError": ("mcp_code.errors", "UnknownToolError"),
    "ToolCallError": ("mcp_code.errors", "ToolCallError"),
    "PolicyViolation": ("mcp_code.errors", "PolicyViolation"),
}

__all__ = [
    "DEFAULT_ENV_ALLOWLIST",
    "AgentContext",
    "ArtifactRef",
    "BM25ToolSearcher",
    "BaseBackend",
    "BaseMiddleware",
    "BaseSandbox",
    "BoundTool",
    "BridgeBackend",
    "CacheMiddleware",
    "CallItem",
    "CallRequest",
    "ClientBackend",
    "ConfigError",
    "Connector",
    "ContextBudgetGuard",
    "ControlSignal",
    "DockerSandbox",
    "DryRun",
    "ExecutionEnvelope",
    "FileSink",
    "InProcessSandbox",
    "MCPBackend",
    "MCPCodeError",
    "MCPHostBroker",
    "MCPRegistry",
    "Middleware",
    "MontySandbox",
    "PolicyGate",
    "PolicyViolation",
    "PythonClassRenderer",
    "Retry",
    "Sandbox",
    "SandboxResult",
    "ScriptRunner",
    "SearchMatch",
    "ServerConnectionError",
    "SubprocessSandbox",
    "ToolCallError",
    "ToolCallRecord",
    "ToolCaller",
    "ToolResult",
    "ToolSearcher",
    "ToolSpec",
    "Trace",
    "Transform",
    "UnknownToolError",
    "__version__",
    "connect",
    "expand_env",
    "load_config",
    "render_connector_class",
    "render_registry_api",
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
