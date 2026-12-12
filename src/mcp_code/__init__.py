"""mcp-code: Turn any MCP server into a composable, idiomatic coding interface."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

from mcp_code.backend import ClientBackend, MCPBackend, expand_env, load_config
from mcp_code.caller import CallItem, ToolCaller
from mcp_code.connector import Connector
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
from mcp_code.middleware import DryRun, FileSink, Middleware, PolicyGate, Retry, Trace, Transform
from mcp_code.registry import MCPRegistry
from mcp_code.render import render_connector_class, render_registry_api
from mcp_code.runner import ScriptRunner
from mcp_code.types import CallRequest, ToolCallRecord, ToolResult, ToolSpec

try:
    __version__ = version("mcp-code")
except PackageNotFoundError:
    __version__ = "0.0.0"

__all__ = [
    "__version__",
    # Registry & Connectors
    "MCPRegistry",
    "Connector",
    "ToolCaller",
    "CallItem",
    # Backends & Config
    "MCPBackend",
    "ClientBackend",
    "load_config",
    "expand_env",
    # Middleware
    "Middleware",
    "FileSink",
    "Retry",
    "Transform",
    "Trace",
    "DryRun",
    "PolicyGate",
    # Agent Context, Runner, Live Class Renderer & Envelope
    "ScriptRunner",
    "AgentContext",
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
