"""Exception hierarchy for mcp-code."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mcp_code.types import ToolResult


class MCPCodeError(Exception):
    """Base class for every error raised by mcp-code."""


class ConfigError(MCPCodeError):
    """Invalid or unsupported MCP server configuration."""


class ServerConnectionError(MCPCodeError):
    """Could not connect to (or lost connection with) an MCP server."""


class UnknownToolError(MCPCodeError, AttributeError):
    """The requested tool does not exist on the server.

    Subclasses ``AttributeError`` so ``getattr(connector, "x", default)`` and
    ``hasattr`` behave naturally on :class:`~mcp_code.Connector`.
    """

    def __init__(self, server: str, tool: str, suggestions: list[str] | None = None) -> None:
        self.server = server
        self.tool = tool
        self.suggestions = suggestions or []
        msg = f"Server {server!r} has no tool {tool!r}."
        if self.suggestions:
            msg += f" Did you mean: {', '.join(self.suggestions)}?"
        super().__init__(msg)


class ToolCallError(MCPCodeError):
    """A tool call failed (the server returned ``isError`` or the call raised)."""

    def __init__(self, message: str, result: ToolResult | None = None) -> None:
        super().__init__(message)
        self.result = result


class PolicyViolation(MCPCodeError):
    """A call was blocked by a :class:`~mcp_code.middleware.PolicyGate`."""
