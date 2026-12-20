"""Zero-secret client backend talking to a host :class:`~mcp_code.broker.MCPHostBroker`.

Uses only Python's standard library (``http.client`` with persistent HTTP/1.1
keep-alive connection pooling and optional ``AF_UNIX`` Unix-domain socket
support) so sandboxed scripts need zero extra dependencies, achieve high
multi-MB throughput, and never touch MCP credentials.
"""

from __future__ import annotations

import asyncio
import contextlib
import http.client
import json
import os
import queue
import socket
import threading
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlsplit

from mcp_code._env import ENV_RUN_ID
from mcp_code.errors import ConfigError, PolicyViolation, ServerConnectionError
from mcp_code.types import ToolResult, ToolSpec

__all__ = [
    "ENV_BRIDGE_TOKEN",
    "ENV_BRIDGE_URL",
    "HEADER_RUN_ID",
    "BridgeBackend",
    "list_bridge_servers",
]

ENV_BRIDGE_URL = "MCP_CODE_BRIDGE_URL"
ENV_BRIDGE_TOKEN = "MCP_CODE_BRIDGE_TOKEN"  # noqa: S105
HEADER_RUN_ID = "X-MCP-Code-Run-Id"


class _UnixHTTPConnection(http.client.HTTPConnection):
    """Stdlib ``HTTPConnection`` communicating over an ``AF_UNIX`` stream socket."""

    def __init__(self, socket_path: str, timeout: float = 60.0) -> None:
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        if not hasattr(socket, "AF_UNIX"):
            raise ServerConnectionError("AF_UNIX sockets are not supported on this platform.")
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._socket_path)
        self.sock = sock


class _BridgeConnectionPool:
    """Thread-safe HTTP/1.1 keep-alive connection pool for TCP or Unix-domain sockets."""

    def __init__(self, base_url: str, *, timeout: float = 60.0, max_size: int = 8) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._max_size = max(1, max_size)
        self._pool: queue.LifoQueue[http.client.HTTPConnection] = queue.LifoQueue(
            maxsize=self._max_size
        )
        self._unix_path: str | None = None
        self._scheme: str = "http"
        self._host: str = "127.0.0.1"
        self._port: int = 80
        self._base_path: str = ""

        if self.base_url.startswith("unix://"):
            self._scheme = "unix"
            self._unix_path = self.base_url[len("unix://") :]
            if not self._unix_path:
                raise ConfigError(f"Invalid unix bridge URL: {base_url!r}")
        else:
            parsed = urlsplit(self.base_url)
            if parsed.scheme not in ("http", "https"):
                raise ConfigError(
                    f"Unsupported bridge URL scheme {parsed.scheme!r}; "
                    "expected 'http', 'https', or 'unix'."
                )
            if not parsed.hostname:
                raise ConfigError(f"Bridge URL missing host: {base_url!r}")
            self._scheme = parsed.scheme
            self._host = parsed.hostname
            self._port = parsed.port or (443 if parsed.scheme == "https" else 80)
            self._base_path = parsed.path.rstrip("/")

    def _new_connection(self) -> http.client.HTTPConnection:
        if self._scheme == "unix":
            if self._unix_path is None:
                raise ConfigError("Unix socket bridge path is not configured.")
            return _UnixHTTPConnection(self._unix_path, timeout=self.timeout)
        if self._scheme == "https":
            return http.client.HTTPSConnection(self._host, self._port, timeout=self.timeout)
        return http.client.HTTPConnection(self._host, self._port, timeout=self.timeout)

    def _acquire(self) -> http.client.HTTPConnection:
        try:
            conn = self._pool.get_nowait()
        except queue.Empty:
            return self._new_connection()
        if conn.sock is not None:
            try:
                if conn.sock.fileno() != -1:
                    return conn
            except OSError:
                pass
            with contextlib.suppress(Exception):
                conn.close()
        return self._new_connection()

    def _release(self, conn: http.client.HTTPConnection) -> None:
        if conn.sock is None:
            return
        try:
            self._pool.put_nowait(conn)
        except queue.Full:
            with contextlib.suppress(Exception):
                conn.close()

    def close(self) -> None:
        while True:
            try:
                conn = self._pool.get_nowait()
            except queue.Empty:
                break
            with contextlib.suppress(Exception):
                conn.close()

    def request_json(
        self,
        method: str,
        path: str,
        token: str,
        payload: Mapping[str, Any] | None = None,
        *,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        full_path = f"{self._base_path}{path}" if self._base_path else path
        body_bytes = (
            json.dumps(payload, default=str, ensure_ascii=False).encode("utf-8")
            if payload is not None
            else None
        )
        headers: dict[str, str] = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Connection": "keep-alive",
        }
        if body_bytes is not None:
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(body_bytes))
        effective_run_id = run_id or os.environ.get(ENV_RUN_ID)
        if effective_run_id:
            headers[HEADER_RUN_ID] = effective_run_id

        last_exc: Exception | None = None
        for attempt in range(2):
            conn = self._acquire()
            reused = conn.sock is not None
            try:
                conn.request(method, full_path, body=body_bytes, headers=headers)
                resp = conn.getresponse()
                raw_bytes = resp.read()
                status = resp.status
                reason = resp.reason
                should_close = resp.will_close or (
                    resp.getheader("Connection", "").lower() == "close"
                )
            except (
                http.client.RemoteDisconnected,
                http.client.CannotSendRequest,
                http.client.ResponseNotReady,
                http.client.BadStatusLine,
                BrokenPipeError,
                ConnectionResetError,
            ) as exc:
                with contextlib.suppress(Exception):
                    conn.close()
                last_exc = exc
                # Retry once seamlessly when a pooled keep-alive connection was closed by peer
                if attempt == 0 and reused:
                    continue
                raise ServerConnectionError(
                    f"Could not reach MCPHostBroker at {self.base_url}: {exc}"
                ) from exc
            except OSError as exc:
                with contextlib.suppress(Exception):
                    conn.close()
                raise ServerConnectionError(
                    f"Could not reach MCPHostBroker at {self.base_url}: {exc}"
                ) from exc

            if should_close:
                with contextlib.suppress(Exception):
                    conn.close()
            else:
                self._release(conn)

            body_text = raw_bytes.decode("utf-8", errors="replace")
            if status >= 400:
                try:
                    err_body = json.loads(body_text)
                except ValueError:
                    err_body = {"error": body_text}
                msg = str(err_body.get("error") or reason)
                if status == 403 and err_body.get("code") == "policy_violation":
                    raise PolicyViolation(msg)
                if status == 404:
                    raise ConfigError(msg)
                raise ServerConnectionError(f"Bridge HTTP {status}: {msg}")

            parsed = json.loads(body_text)
            return parsed if isinstance(parsed, dict) else {}

        raise ServerConnectionError(f"Could not reach MCPHostBroker at {self.base_url}: {last_exc}")


_POOL_LOCK = threading.Lock()
_POOLS: dict[tuple[str, float], _BridgeConnectionPool] = {}


def _get_pool(base_url: str, timeout: float) -> _BridgeConnectionPool:
    key = (base_url.rstrip("/"), timeout)
    with _POOL_LOCK:
        pool = _POOLS.get(key)
        if pool is None:
            pool = _BridgeConnectionPool(base_url, timeout=timeout)
            _POOLS[key] = pool
        return pool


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
    pool = _get_pool(url, timeout)
    data = pool.request_json("GET", "/v1/servers", tok)
    return [str(s) for s in data.get("servers", [])]


class BridgeBackend:
    """Implements :class:`~mcp_code.backend.MCPBackend` over the host HTTP/1.1 bridge."""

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
        self._pool = _BridgeConnectionPool(self._url, timeout=timeout)
        self._tools: list[ToolSpec] | None = None

    async def list_tools(self) -> list[ToolSpec]:
        if self._tools is not None:
            return self._tools
        path = f"/v1/servers/{quote(self.name, safe='')}/tools"
        data = await asyncio.to_thread(self._pool.request_json, "GET", path, self._token, None)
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

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult[Any]:
        path = f"/v1/servers/{quote(self.name, safe='')}/call"
        body = {"tool": name, "arguments": dict(arguments)}
        data = await asyncio.to_thread(self._pool.request_json, "POST", path, self._token, body)
        res_data = data.get("data")
        if data.get("text_same_as_data") and isinstance(res_data, str):
            res_text = res_data
        else:
            res_text = str(data.get("text", ""))
        return ToolResult(
            server=str(data.get("server", self.name)),
            tool=str(data.get("tool", name)),
            ok=bool(data.get("ok", False)),
            data=res_data,
            text=res_text,
            error=data.get("error"),
            duration_ms=float(data.get("duration_ms", 0.0)),
            meta=dict(data.get("meta") or {}),
        )

    async def aclose(self) -> None:
        self._tools = None
        self._pool.close()
