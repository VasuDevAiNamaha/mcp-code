"""Host-side authenticated HTTP/1.1 MCP broker for sandboxed Python execution.

Runs in the host process alongside :class:`~mcp_code.MCPRegistry` and exposes a
JSON API over TCP loopback, a container-reachable interface, or a Unix-domain
socket (``AF_UNIX``). Sandboxed scripts receive only ``MCP_CODE_BRIDGE_URL`` and
``MCP_CODE_BRIDGE_TOKEN``, keeping MCP sessions, credentials, and host
middlewares inside the host process.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import os
import secrets
import socket
import socketserver
import stat
import sys
import threading
from collections.abc import Mapping, Sequence
from dataclasses import replace
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import TracebackType
from typing import Any
from urllib.parse import unquote

from mcp_code.backend.bridge import ENV_BRIDGE_TOKEN, ENV_BRIDGE_URL, HEADER_RUN_ID
from mcp_code.errors import ConfigError, MCPCodeError, PolicyViolation
from mcp_code.middleware import CacheMiddleware, CallNext, Middleware, PolicyGate, Trace
from mcp_code.registry import MCPRegistry
from mcp_code.types import CallRequest, ToolResult, ToolSpec

__all__ = [
    "ENV_BRIDGE_TOKEN",
    "ENV_BRIDGE_URL",
    "MCPHostBroker",
]

# Omit duplicate `text` above this byte size when `data` holds the parsed JSON payload.
_DUPLICATE_TEXT_OMIT_BYTES = 65_536


class _TagRunIdMiddleware:
    """Internal middleware attaching the caller's ``run_id`` to every ``CallRequest``."""

    def __init__(self, run_id: str) -> None:
        self._run_id = run_id

    async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult[Any]:
        return await call_next(replace(request, run_id=self._run_id))


def _spec_to_wire(spec: ToolSpec) -> dict[str, Any]:
    return {
        "server": spec.server,
        "name": spec.name,
        "description": spec.description,
        "input_schema": dict(spec.input_schema),
        "output_schema": dict(spec.output_schema) if spec.output_schema is not None else None,
        "title": spec.title,
        "read_only": spec.read_only,
        "destructive": spec.destructive,
        "idempotent": spec.idempotent,
    }


def _result_to_wire(res: ToolResult[Any]) -> dict[str, Any]:
    """Serialize ``ToolResult`` without duplicating multi-MB ``data`` and ``text``."""
    body: dict[str, Any] = {
        "server": res.server,
        "tool": res.tool,
        "ok": res.ok,
        "data": res.data,
        "error": res.error,
        "duration_ms": res.duration_ms,
        "meta": dict(res.meta),
    }
    if isinstance(res.data, str) and res.text == res.data:
        body["text_same_as_data"] = True
    elif len(res.text) <= _DUPLICATE_TEXT_OMIT_BYTES or res.data is None:
        body["text"] = res.text
    else:
        body["text"] = ""
    return body


class _PayloadTooLargeError(ValueError):
    """Raised when an incoming HTTP body exceeds ``max_body_bytes``."""


if sys.platform != "win32":

    class _ThreadingUnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True
        allow_reuse_address = True

else:  # pragma: no cover - Windows does not expose socketserver.UnixStreamServer
    _ThreadingUnixHTTPServer: Any = None


class MCPHostBroker:
    """Host HTTP/1.1 JSON bridge exposing an :class:`MCPRegistry` to sandboxes.

    Supports TCP (``host``/``port``) and Unix-domain socket (``unix_socket``)
    transports with persistent keep-alive connections, request size limits,
    and per-run trace correlation.
    """

    def __init__(
        self,
        registry: MCPRegistry,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        unix_socket: str | Path | None = None,
        policy: PolicyGate | None = None,
        cache: CacheMiddleware | bool = False,
        middlewares: Sequence[Middleware] = (),
        token: str | None = None,
        max_body_bytes: int = 64 * 1024 * 1024,
    ) -> None:
        self.registry = registry
        self._bind_host = host
        self._bind_port = port
        self._unix_socket = Path(unix_socket) if unix_socket is not None else None
        self.policy = policy
        self.cache: CacheMiddleware | None = (
            CacheMiddleware()
            if cache is True
            else (cache if isinstance(cache, CacheMiddleware) else None)
        )
        self._extra_middlewares = tuple(middlewares)
        self.trace = Trace()
        self.token = token or secrets.token_urlsafe(32)
        self.max_body_bytes = max(1024, max_body_bytes)
        self._server: socketserver.BaseServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def unix_socket_path(self) -> Path | None:
        return self._unix_socket

    @property
    def url(self) -> str:
        if self._server is None:
            raise MCPCodeError("MCPHostBroker is not running; call start() or use `with broker:`.")
        if self._unix_socket is not None:
            return f"unix://{self._unix_socket.as_posix()}"
        if not isinstance(self._server, ThreadingHTTPServer):
            raise MCPCodeError("MCPHostBroker is not bound to a TCP address.")
        addr, port = self._server.server_address[:2]
        host_str = addr.decode("ascii") if isinstance(addr, bytes) else str(addr)
        if host_str in ("0.0.0.0", "::", ""):  # noqa: S104
            host_str = "127.0.0.1"
        return f"http://{host_str}:{port}"

    @property
    def port(self) -> int:
        if not isinstance(self._server, ThreadingHTTPServer) or self._unix_socket is not None:
            raise MCPCodeError("MCPHostBroker is not running on a TCP port.")
        return int(self._server.server_address[1])

    def sandbox_env(
        self,
        *,
        host_override: str | None = None,
        unix_socket_override: str | None = None,
    ) -> dict[str, str]:
        """Return the bridge URL and bearer token environment variables."""
        if unix_socket_override is not None:
            base_url = f"unix://{unix_socket_override}"
        elif self._unix_socket is not None:
            base_url = self.url
        elif host_override:
            base_url = f"http://{host_override}:{self.port}"
        else:
            base_url = self.url
        return {
            ENV_BRIDGE_URL: base_url,
            ENV_BRIDGE_TOKEN: self.token,
        }

    def _middlewares_for_call(self, *, run_id: str | None = None) -> tuple[Middleware, ...]:
        mws: list[Middleware] = []
        if run_id:
            mws.append(_TagRunIdMiddleware(run_id))
        mws.append(self.trace)
        if self.policy is not None:
            mws.append(self.policy)
        if self.cache is not None:
            mws.append(self.cache)
        mws.extend(self._extra_middlewares)
        return tuple(mws)

    def start(self) -> MCPHostBroker:
        if self._server is not None:
            return self
        broker = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return  # keep host stdout clean

            def address_string(self) -> str:
                client_addr: Any = self.client_address
                if isinstance(client_addr, str):
                    return client_addr or "unix"
                if not client_addr:
                    return "unix"
                return str(client_addr[0])

            def _authorized(self) -> bool:
                auth = self.headers.get("Authorization", "")
                expected = f"Bearer {broker.token}"
                return hmac.compare_digest(auth, expected)

            def _send_json(
                self,
                status: int,
                body: Mapping[str, Any],
                *,
                close: bool = False,
            ) -> None:
                raw = json.dumps(body, default=str, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Connection", "close" if close else "keep-alive")
                self.end_headers()
                self.wfile.write(raw)
                self.wfile.flush()
                if close:
                    self.close_connection = True
                    # Half-close write side and drain bounded input so the client reads the error.
                    with contextlib.suppress(OSError):
                        self.connection.shutdown(socket.SHUT_WR)
                        self.connection.settimeout(0.1)
                        remaining = 65_536
                        while remaining > 0:
                            chunk = self.connection.recv(min(8192, remaining))
                            if not chunk:
                                break
                            remaining -= len(chunk)

            def _read_json(self) -> dict[str, Any]:
                raw_len = self.headers.get("Content-Length", "0")
                try:
                    length = int(raw_len)
                except ValueError as exc:
                    raise ValueError(f"invalid Content-Length: {raw_len!r}") from exc
                if length < 0:
                    raise ValueError(f"negative Content-Length: {length}")
                if length > broker.max_body_bytes:
                    raise _PayloadTooLargeError(
                        f"request body ({length} bytes) exceeds limit ({broker.max_body_bytes})"
                    )
                if length == 0:
                    return {}
                raw = self.rfile.read(length)
                data = json.loads(raw.decode("utf-8"))
                return data if isinstance(data, dict) else {}

            def do_GET(self) -> None:
                if not self._authorized():
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
                    return
                path = self.path.split("?", 1)[0].rstrip("/")
                if path == "/v1/servers":
                    self._send_json(HTTPStatus.OK, {"servers": broker.registry.names})
                    return
                if path.startswith("/v1/servers/") and path.endswith("/tools"):
                    server_name = unquote(path[len("/v1/servers/") : -len("/tools")])
                    try:
                        specs = broker.registry.connector(server_name).tools()
                    except ConfigError as exc:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                        return
                    except Exception as exc:
                        self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
                        return
                    self._send_json(
                        HTTPStatus.OK,
                        {"server": server_name, "tools": [_spec_to_wire(s) for s in specs]},
                    )
                    return
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"unknown path: {path}"})

            def do_POST(self) -> None:
                if not self._authorized():
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
                    return
                path = self.path.split("?", 1)[0].rstrip("/")
                try:
                    body = self._read_json()
                except _PayloadTooLargeError as exc:
                    self._send_json(
                        HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                        {"error": str(exc)},
                        close=True,
                    )
                    return
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"invalid request: {exc}"})
                    return

                if path.startswith("/v1/servers/") and path.endswith("/call"):
                    server_name = unquote(path[len("/v1/servers/") : -len("/call")])
                    tool_name = str(body.get("tool", ""))
                    arguments = body.get("arguments") or {}
                    run_id = self.headers.get(HEADER_RUN_ID) or None
                    if not tool_name:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "missing 'tool'"})
                        return
                    try:
                        conn = broker.registry.connector(server_name).use(
                            *broker._middlewares_for_call(run_id=run_id)
                        )
                        res = conn.call(tool_name, arguments)
                    except PolicyViolation as exc:
                        self._send_json(
                            HTTPStatus.FORBIDDEN,
                            {"error": str(exc), "code": "policy_violation"},
                        )
                        return
                    except ConfigError as exc:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                        return
                    except Exception as exc:
                        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                        return

                    self._send_json(HTTPStatus.OK, _result_to_wire(res))
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"unknown path: {path}"})

        server: socketserver.BaseServer
        if self._unix_socket is not None:
            if not hasattr(socket, "AF_UNIX") or _ThreadingUnixHTTPServer is None:
                raise MCPCodeError("Unix-domain sockets are not supported on this platform.")
            self._unix_socket.parent.mkdir(parents=True, exist_ok=True)
            with contextlib.suppress(FileNotFoundError):
                self._unix_socket.unlink()
            server = _ThreadingUnixHTTPServer(str(self._unix_socket), _Handler)
            with contextlib.suppress(OSError):
                os.chmod(self._unix_socket, stat.S_IRUSR | stat.S_IWUSR)
        else:
            tcp_server = ThreadingHTTPServer((self._bind_host, self._bind_port), _Handler)
            tcp_server.daemon_threads = True
            server = tcp_server

        self._server = server
        self._thread = threading.Thread(
            target=server.serve_forever,
            name="mcp-code-broker",
            daemon=True,
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        server, thread = self._server, self._thread
        self._server = None
        self._thread = None
        if server is None:
            return
        server.shutdown()
        server.server_close()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)
        if self._unix_socket is not None:
            with contextlib.suppress(OSError):
                self._unix_socket.unlink()

    def __enter__(self) -> MCPHostBroker:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.stop()
