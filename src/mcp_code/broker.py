"""Host-side zero-secret MCP Broker daemon for sandboxed Python execution.

Runs inside the trusted host process alongside :class:`~mcp_code.MCPRegistry`
and exposes a tiny authenticated HTTP JSON API over ``127.0.0.1`` (or a bind
address reachable from a Docker container).

Sandboxed scripts (subprocess, Docker, DeepAgents ``SandboxBackendProtocol``,
Google ADK ``BaseCodeExecutor``, E2B/Modal) receive **only** two env vars:

* ``MCP_CODE_BRIDGE_URL``   — e.g. ``http://127.0.0.1:54321``
* ``MCP_CODE_BRIDGE_TOKEN`` — per-session random bearer token

All real base-SDK MCP sessions, OAuth credentials, :class:`PolicyGate` budgets,
and :class:`Trace` audit logs stay strictly on the host.
"""

from __future__ import annotations

import hmac
import json
import secrets
import threading
from collections.abc import Mapping, Sequence
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import Any
from urllib.parse import unquote

from mcp_code.backend.bridge import ENV_BRIDGE_TOKEN, ENV_BRIDGE_URL
from mcp_code.errors import ConfigError, MCPCodeError, PolicyViolation
from mcp_code.middleware import Middleware, PolicyGate, Trace
from mcp_code.registry import MCPRegistry
from mcp_code.types import ToolSpec

__all__ = [
    "ENV_BRIDGE_TOKEN",
    "ENV_BRIDGE_URL",
    "MCPHostBroker",
]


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


class MCPHostBroker:
    """Trusted host HTTP/JSON bridge exposing an :class:`MCPRegistry` to any sandbox.

    Usage::

        with MCPHostBroker(registry, policy=PolicyGate(max_calls=30)) as broker:
            env = broker.sandbox_env()
            # Pass `env` to subprocess, Docker, DeepAgents sandbox, ADK executor, etc.
    """

    def __init__(
        self,
        registry: MCPRegistry,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        policy: PolicyGate | None = None,
        middlewares: Sequence[Middleware] = (),
        token: str | None = None,
    ) -> None:
        self.registry = registry
        self._bind_host = host
        self._bind_port = port
        self.policy = policy
        self._extra_middlewares = tuple(middlewares)
        self.trace = Trace()
        self.token = token or secrets.token_urlsafe(32)
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._context_events: list[dict[str, Any]] = []
        self._events_lock = threading.Lock()

    @property
    def url(self) -> str:
        if self._server is None:
            raise MCPCodeError("MCPHostBroker is not running; call start() or use `with broker:`.")
        addr, port = self._server.server_address[:2]
        host_str = addr.decode("ascii") if isinstance(addr, bytes) else str(addr)
        if host_str == "0.0.0.0":
            host_str = "127.0.0.1"
        return f"http://{host_str}:{port}"

    @property
    def port(self) -> int:
        if self._server is None:
            raise MCPCodeError("MCPHostBroker is not running.")
        return int(self._server.server_address[1])

    def sandbox_env(self, *, host_override: str | None = None) -> dict[str, str]:
        """Return the minimal zero-secret env vars to inject into a sandbox."""
        base_url = f"http://{host_override}:{self.port}" if host_override else self.url
        return {
            ENV_BRIDGE_URL: base_url,
            ENV_BRIDGE_TOKEN: self.token,
        }

    def drain_context_events(self) -> list[dict[str, Any]]:
        """Pop and return any remote ``AgentContext`` events emitted over the bridge."""
        with self._events_lock:
            items = list(self._context_events)
            self._context_events.clear()
            return items

    def _middlewares_for_call(self) -> tuple[Middleware, ...]:
        mws: list[Middleware] = [self.trace, *self._extra_middlewares]
        if self.policy is not None:
            mws.append(self.policy)
        return tuple(mws)

    def start(self) -> MCPHostBroker:
        if self._server is not None:
            return self
        broker = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return  # keep host stdout clean

            def _authorized(self) -> bool:
                auth = self.headers.get("Authorization", "")
                expected = f"Bearer {broker.token}"
                return hmac.compare_digest(auth, expected)

            def _send_json(self, status: int, body: Mapping[str, Any]) -> None:
                raw = json.dumps(body, default=str, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0:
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
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"invalid json: {exc}"})
                    return

                if path == "/v1/context/emit":
                    with broker._events_lock:
                        broker._context_events.append(body)
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if path.startswith("/v1/servers/") and path.endswith("/call"):
                    server_name = unquote(path[len("/v1/servers/") : -len("/call")])
                    tool_name = str(body.get("tool", ""))
                    arguments = body.get("arguments") or {}
                    if not tool_name:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "missing 'tool'"})
                        return
                    try:
                        conn = broker.registry.connector(server_name).use(
                            *broker._middlewares_for_call()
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

                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "server": res.server,
                            "tool": res.tool,
                            "ok": res.ok,
                            "data": res.data,
                            "text": res.text,
                            "error": res.error,
                            "duration_ms": res.duration_ms,
                            "meta": dict(res.meta),
                        },
                    )
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"unknown path: {path}"})

        server = ThreadingHTTPServer((self._bind_host, self._bind_port), _Handler)
        server.daemon_threads = True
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

    def __enter__(self) -> MCPHostBroker:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.stop()
