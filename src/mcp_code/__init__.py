"""mcp-code: Turn any MCP server into a composable, idiomatic coding interface."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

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

__all__ = [
    "__version__",
    # Registry, Connectors & Sandbox Connect
    "MCPRegistry",
    "connect",
    "Connector",
    "BoundTool",
    "ToolCaller",
    "CallItem",
    # Backends, Broker & Sandboxes
    "MCPBackend",
    "BaseBackend",
    "ClientBackend",
    "BridgeBackend",
    "MCPHostBroker",
    "Sandbox",
    "BaseSandbox",
    "SandboxResult",
    "DEFAULT_ENV_ALLOWLIST",
    "SubprocessSandbox",
    "DockerSandbox",
    "MontySandbox",
    "InProcessSandbox",
    "load_config",
    "expand_env",
    # Tool Search
    "ToolSearcher",
    "BM25ToolSearcher",
    "SearchMatch",
    # Middleware
    "Middleware",
    "BaseMiddleware",
    "CacheMiddleware",
    "FileSink",
    "Retry",
    "Transform",
    "Trace",
    "DryRun",
    "PolicyGate",
    # Agent Context, Runner, Live Class Renderer & Envelope
    "ScriptRunner",
    "AgentContext",
    "PythonClassRenderer",
    "render_connector_class",
    "render_registry_api",
    "ExecutionEnvelope",
    "ArtifactRef",
    "ControlSignal",
    "ContextBudgetGuard",
    # Core Types
    "ToolSpec",
    "CallRequest",
    "ToolResult",
    "ToolCallRecord",
    # Errors
    "MCPCodeError",
    "ConfigError",
    "ServerConnectionError",
    "UnknownToolError",
    "ToolCallError",
    "PolicyViolation",
]
