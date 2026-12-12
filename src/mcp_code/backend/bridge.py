"""Zero-secret client backend that talks to a host :class:`~mcp_code.broker.MCPHostBroker`.

Uses only Python's standard library (``urllib.request``) so sandboxed scripts
need zero extra dependencies and never touch MCP credentials.
"""

from __future__ import annotations

import asyncio
import json
import os
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from mcp_code.errors import ConfigError, PolicyViolation, ServerConnectionError
from mcp_code.types import ToolResult, ToolSpec

__all__ = ["ENV_BRIDGE_TOKEN", "ENV_BRIDGE_URL", "BridgeBackend", "list_bridge_servers"]

ENV_BRIDGE_URL = "MCP_CODE_BRIDGE_URL"
ENV_BRIDGE_TOKEN = "MCP_CODE_BRIDGE_TOKEN"


def _http_json(
    method: str,
    url: str,
    token: str,
    payload: Mapping[str, Any] | None = None,
    timeout: float = 60.0,
) -> dict[str, Any]:
    data = (
        json.dumps(payload, default=str, ensure_ascii=False).encode("utf-8")
        if payload is not None
        else None
    )
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")
        try:
            err_body = json.loads(body_text)
        except ValueError:
            err_body = {"error": body_text}
        msg = str(err_body.get("error") or exc.reason)
        if exc.code == 403 and err_body.get("code") == "policy_violation":
            raise PolicyViolation(msg) from exc
        if exc.code == 404:
            raise ConfigError(msg) from exc
        raise ServerConnectionError(f"Bridge HTTP {exc.code}: {msg}") from exc
    except urllib.error.URLError as exc:
        raise ServerConnectionError(f"Could not reach MCPHostBroker at {url}: {exc}") from exc


def list_bridge_servers(
    bridge_url: str | None = None,
    token: str | None = None,
    *,
    timeout: float = 15.0,
) -> list[str]:
    """Ask the host broker for all registered MCP server names."""
    url = (bridge_url or os.environ.get(ENV_BRIDGE_URL, "")).rstrip("/")
    tok = token or os.environ.get(ENV_BRIDGE_TOKEN, "")
    if not url or not tok:
        raise ConfigError(
            f"Bridge not configured: set {ENV_BRIDGE_URL} and {ENV_BRIDGE_TOKEN} "
            "or pass bridge_url and token explicitly."
        )
    data = _http_json("GET", f"{url}/v1/servers", tok, timeout=timeout)
    return [str(s) for s in data.get("servers", [])]


class BridgeBackend:
    """Implements :class:`~mcp_code.backend.MCPBackend` over the host HTTP bridge."""

    def __init__(
        self,
        name: str,
        bridge_url: str | None = None,
        token: str | None = None,
        *,
        timeout: float = 60.0,
    ) -> None:
        self.name = name
        self._url = (bridge_url or os.environ.get(ENV_BRIDGE_URL, "")).rstrip("/")
        self._token = token or os.environ.get(ENV_BRIDGE_TOKEN, "")
        if not self._url or not self._token:
            raise ConfigError(
                f"BridgeBackend({name!r}) requires {ENV_BRIDGE_URL} and {ENV_BRIDGE_TOKEN}."
            )
        self._timeout = timeout
        self._tools: list[ToolSpec] | None = None

    async def list_tools(self) -> list[ToolSpec]:
        if self._tools is not None:
            return self._tools
        url = f"{self._url}/v1/servers/{quote(self.name, safe='')}/tools"
        data = await asyncio.to_thread(_http_json, "GET", url, self._token, None, self._timeout)
        specs = [
            ToolSpec(
                server=str(item.get("server", self.name)),
                name=str(item["name"]),
                description=str(item.get("description", "")),
                input_schema=item.get("input_schema") or {},
                output_schema=item.get("output_schema"),
                title=item.get("title"),
                read_only=item.get("read_only"),
                destructive=item.get("destructive"),
                idempotent=item.get("idempotent"),
            )
            for item in data.get("tools", [])
        ]
        self._tools = specs
        return specs

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult:
        url = f"{self._url}/v1/servers/{quote(self.name, safe='')}/call"
        body = {"tool": name, "arguments": dict(arguments)}
        data = await asyncio.to_thread(_http_json, "POST", url, self._token, body, self._timeout)
        return ToolResult(
            server=str(data.get("server", self.name)),
            tool=str(data.get("tool", name)),
            ok=bool(data.get("ok", False)),
            data=data.get("data"),
            text=str(data.get("text", "")),
            error=data.get("error"),
            duration_ms=float(data.get("duration_ms", 0.0)),
            meta=dict(data.get("meta") or {}),
        )

    async def aclose(self) -> None:
        self._tools = None
