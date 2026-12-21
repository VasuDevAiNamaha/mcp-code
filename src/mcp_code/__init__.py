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
    from mcp_code.context import (
        AgentContext,
        ArtifactInspection,
        ArtifactInspector,
        register_artifact_inspector,
        unregister_artifact_inspector,
    )
    from mcp_code.envelope import (
        ArtifactKind,
        ArtifactRef,
        ContextBudgetGuard,
        ControlSignal,
        ExecutionEnvelope,
    )
    from mcp_code.errors import (
        ConfigError,
        MCPCodeError,
        PolicyViolation,
        ServerConnectionError,
        ToolCallError,
        UnknownToolError,
    )
    from mcp_code.extensions import (
        ENTRY_POINT_GROUP,
        BaseRuntimeExtension,
        RuntimeExtension,
        discover_extension_factories,
        load_extension,
        load_extensions_from_config,
    )
    from mcp_code.middleware import (
        BaseMiddleware,
        CacheMiddleware,
        DryRun,
        FileSink,
        FileWriter,
        Middleware,
        PolicyGate,
        Retry,
        Trace,
        Transform,
        register_file_writer,
        unregister_file_writer,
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
    from mcp_code.spill import (
        LocalJsonlSpillStore,
        SpillMiddleware,
        SpillStore,
        build_data_manifest,
    )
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
    "FileWriter": ("mcp_code.middleware", "FileWriter"),
    "register_file_writer": ("mcp_code.middleware", "register_file_writer"),
    "unregister_file_writer": ("mcp_code.middleware", "unregister_file_writer"),
    "Retry": ("mcp_code.middleware", "Retry"),
    "Transform": ("mcp_code.middleware", "Transform"),
    "Trace": ("mcp_code.middleware", "Trace"),
    "DryRun": ("mcp_code.middleware", "DryRun"),
    "PolicyGate": ("mcp_code.middleware", "PolicyGate"),
    # Runtime Extensions & Host Spilling
    "ENTRY_POINT_GROUP": ("mcp_code.extensions", "ENTRY_POINT_GROUP"),
    "RuntimeExtension": ("mcp_code.extensions", "RuntimeExtension"),
    "BaseRuntimeExtension": ("mcp_code.extensions", "BaseRuntimeExtension"),
    "discover_extension_factories": ("mcp_code.extensions", "discover_extension_factories"),
    "load_extension": ("mcp_code.extensions", "load_extension"),
    "load_extensions_from_config": ("mcp_code.extensions", "load_extensions_from_config"),
    "SpillStore": ("mcp_code.spill", "SpillStore"),
    "LocalJsonlSpillStore": ("mcp_code.spill", "LocalJsonlSpillStore"),
    "SpillMiddleware": ("mcp_code.spill", "SpillMiddleware"),
    "build_data_manifest": ("mcp_code.spill", "build_data_manifest"),
    # Agent Context, Runner, Live Class Renderer & Envelope
    "ScriptRunner": ("mcp_code.runner", "ScriptRunner"),
    "AgentContext": ("mcp_code.context", "AgentContext"),
    "ArtifactInspection": ("mcp_code.context", "ArtifactInspection"),
    "ArtifactInspector": ("mcp_code.context", "ArtifactInspector"),
    "register_artifact_inspector": ("mcp_code.context", "register_artifact_inspector"),
    "unregister_artifact_inspector": ("mcp_code.context", "unregister_artifact_inspector"),
    "PythonClassRenderer": ("mcp_code.render", "PythonClassRenderer"),
    "render_connector_class": ("mcp_code.render", "render_connector_class"),
    "render_registry_api": ("mcp_code.render", "render_registry_api"),
    "ExecutionEnvelope": ("mcp_code.envelope", "ExecutionEnvelope"),
    "ArtifactKind": ("mcp_code.envelope", "ArtifactKind"),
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
    "ENTRY_POINT_GROUP",
    "AgentContext",
    "ArtifactInspection",
    "ArtifactInspector",
    "ArtifactKind",
    "ArtifactRef",
    "BM25ToolSearcher",
    "BaseBackend",
    "BaseMiddleware",
    "BaseRuntimeExtension",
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
    "FileWriter",
    "InProcessSandbox",
    "LocalJsonlSpillStore",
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
    "RuntimeExtension",
    "Sandbox",
    "SandboxResult",
    "ScriptRunner",
    "SearchMatch",
    "ServerConnectionError",
    "SpillMiddleware",
    "SpillStore",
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
    "build_data_manifest",
    "connect",
    "discover_extension_factories",
    "expand_env",
    "load_config",
    "load_extension",
    "load_extensions_from_config",
    "register_artifact_inspector",
    "register_file_writer",
    "render_connector_class",
    "render_registry_api",
    "unregister_artifact_inspector",
    "unregister_file_writer",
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
