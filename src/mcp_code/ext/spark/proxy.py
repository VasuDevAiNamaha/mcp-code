"""Zero-secret host-side gRPC reverse proxy for Spark Connect (TCP & ``AF_UNIX``).

Mirrors :class:`~mcp_code.broker.MCPHostBroker`:
* Sandboxes receive only a local proxy endpoint (``unix:///...`` or loopback TCP)
  and an ephemeral per-proxy bearer token.
* Real Databricks / EMR / cluster tokens and TLS credentials stay strictly on
  the host and are injected on the upstream gRPC channel.
* Every ``ExecutePlan`` RPC is validated against :class:`SparkPolicyGate` on the
  host, tagged with ``mcp_code_run:<run_id>`` for deterministic timeout
  cancellation via ``InterruptRequest``, and monitored for Arrow collect caps.
"""

from __future__ import annotations

import contextlib
import hmac
import os
import secrets
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from mcp_code.errors import MCPCodeError
from mcp_code.ext.spark.policy import SparkPolicyGate
from mcp_code.spill import SpillStore
from mcp_code.types import ToolCallRecord

__all__ = [
    "ENV_SPARK_PROXY_TARGET",
    "ENV_SPARK_PROXY_TOKEN",
    "HEADER_RUN_ID",
    "SparkConnectProxy",
]

ENV_SPARK_PROXY_TARGET = "MCP_CODE_SPARK_PROXY_TARGET"
ENV_SPARK_PROXY_TOKEN = "MCP_CODE_SPARK_PROXY_TOKEN"  # noqa: S105
HEADER_RUN_ID = "x-mcp-code-run-id"

_SERVICE_PREFIX = "/spark.connect.SparkConnectService/"
_UNARY_STREAM_METHODS = frozenset({"ExecutePlan", "ReattachExecute"})
_STREAM_UNARY_METHODS = frozenset({"AddArtifacts"})


def _require_spark_deps() -> tuple[Any, Any]:
    try:
        import grpc
        import pyspark.sql.connect.proto as pb2
    except ImportError as exc:
        raise ImportError(
            "SparkConnectProxy requires pyspark-client and grpcio. "
            'Install with `pip install "mcp-code[spark]"`.'
        ) from exc
    return grpc, pb2


def _extract_meta(context: Any, key: str) -> str:
    low = key.lower()
    for k, v in context.invocation_metadata() or ():
        if k.lower() == low:
            return v.decode("utf-8", errors="replace") if isinstance(v, bytes) else str(v)
    return ""


def _tag_for_run(run_id: str) -> str:
    return f"mcp_code_run:{run_id}"


def _spill_arrow_batches(
    arrow_chunks: Sequence[bytes],
    store: SpillStore,
    *,
    run_id: str,
) -> str:
    """Decode buffered Arrow IPC stream bytes and write them to ``store``."""
    import pyarrow as pa

    tables: list[Any] = []
    for chunk in arrow_chunks:
        if not chunk:
            continue
        with pa.ipc.open_stream(chunk) as reader:
            tables.append(reader.read_all())
    if not tables:
        return ""
    combined = pa.concat_tables(tables, promote_options="default") if len(tables) > 1 else tables[0]
    rows = combined.to_pylist()
    ref = store.write_rows(rows, name="spark_collect_overflow", run_id=run_id or None)
    return ref.uri or ref.path


class _SparkConnectGenericHandler:
    """``grpc.GenericRpcHandler`` forwarding all Spark Connect RPCs with auth & policy."""

    def __init__(self, proxy: SparkConnectProxy, grpc: Any, pb2: Any) -> None:
        self._proxy = proxy
        self._grpc = grpc
        self._pb2 = pb2

    def service(self, handler_call_details: Any) -> Any:
        full_method: str = handler_call_details.method
        if not full_method.startswith(_SERVICE_PREFIX):
            return None
        rpc_name = full_method[len(_SERVICE_PREFIX) :]
        if rpc_name in _UNARY_STREAM_METHODS:
            return self._grpc.unary_stream_rpc_method_handler(
                lambda req, ctx: self._handle_unary_stream(full_method, rpc_name, req, ctx)
            )
        if rpc_name in _STREAM_UNARY_METHODS:
            return self._grpc.stream_unary_rpc_method_handler(
                lambda req_iter, ctx: self._handle_stream_unary(
                    full_method, rpc_name, req_iter, ctx
                )
            )
        return self._grpc.unary_unary_rpc_method_handler(
            lambda req, ctx: self._handle_unary_unary(full_method, rpc_name, req, ctx)
        )

    def _authorize(self, context: Any) -> str:
        auth = _extract_meta(context, "authorization")
        expected = f"Bearer {self._proxy.token}"
        if not auth or not hmac.compare_digest(auth, expected):
            context.abort(self._grpc.StatusCode.UNAUTHENTICATED, "Invalid Spark proxy token")
        return _extract_meta(context, HEADER_RUN_ID)

    def _upstream_metadata(self, context: Any) -> list[tuple[str, str]]:
        # Strip sandbox auth & transport pseudo-headers, then inject host-side credentials.
        forwarded: list[tuple[str, str]] = []
        skip = {"authorization", HEADER_RUN_ID, "host", "user-agent", "content-type", "te"}
        for k, v in context.invocation_metadata() or ():
            kl = k.lower()
            if kl in skip or kl.startswith(":"):
                continue
            val = v.decode("utf-8", errors="replace") if isinstance(v, bytes) else str(v)
            forwarded.append((kl, val))
        if self._proxy.upstream_token:
            forwarded.append(("authorization", f"Bearer {self._proxy.upstream_token}"))
        for hk, hv in self._proxy.upstream_headers.items():
            forwarded.append((hk.lower(), hv))
        return forwarded

    def _handle_unary_unary(
        self,
        full_method: str,
        rpc_name: str,
        req_bytes: bytes,
        context: Any,
    ) -> bytes:
        run_id = self._authorize(context)
        if rpc_name == "AnalyzePlan" and self._proxy.policy is not None:
            analyze_req = self._pb2.AnalyzePlanRequest()
            analyze_req.ParseFromString(req_bytes)
            if analyze_req.HasField("schema") and analyze_req.schema.HasField("plan"):
                reason = self._proxy.policy.check_plan(analyze_req.schema.plan)
                if reason is not None:
                    self._proxy._record(run_id, rpc_name, ok=False, duration_ms=0.0, error=reason)
                    context.abort(
                        self._grpc.StatusCode.PERMISSION_DENIED,
                        f"SparkPolicyViolation: {reason}",
                    )
        caller = self._proxy.upstream_channel.unary_unary(full_method)
        try:
            return bytes(caller(req_bytes, metadata=self._upstream_metadata(context)))
        except self._grpc.RpcError as exc:
            context.abort(exc.code(), exc.details() or str(exc))
            raise  # pragma: no cover

    def _handle_stream_unary(
        self,
        full_method: str,
        rpc_name: str,
        req_iter: Iterator[bytes],
        context: Any,
    ) -> bytes:
        run_id = self._authorize(context)
        if self._proxy.policy is not None and not self._proxy.policy.allow_udfs:
            reason = "AddArtifacts is blocked when SparkPolicyGate.allow_udfs=False"
            self._proxy._record(run_id, rpc_name, ok=False, duration_ms=0.0, error=reason)
            context.abort(
                self._grpc.StatusCode.PERMISSION_DENIED, f"SparkPolicyViolation: {reason}"
            )
        caller = self._proxy.upstream_channel.stream_unary(full_method)
        try:
            return bytes(caller(req_iter, metadata=self._upstream_metadata(context)))
        except self._grpc.RpcError as exc:
            context.abort(exc.code(), exc.details() or str(exc))
            raise  # pragma: no cover

    def _handle_unary_stream(
        self,
        full_method: str,
        rpc_name: str,
        req_bytes: bytes,
        context: Any,
    ) -> Iterator[bytes]:
        run_id = self._authorize(context)
        t0 = time.perf_counter()
        policy = self._proxy.policy

        wire_req = req_bytes
        session_id = ""
        if rpc_name == "ExecutePlan":
            exec_req = self._pb2.ExecutePlanRequest()
            exec_req.ParseFromString(req_bytes)
            session_id = exec_req.session_id
            if run_id and session_id:
                self._proxy._track_session(run_id, session_id)
                tag = _tag_for_run(run_id)
                if tag not in exec_req.tags:
                    exec_req.tags.append(tag)
                wire_req = exec_req.SerializeToString()

            if policy is not None:
                if (
                    policy.max_plans is not None
                    and self._proxy._increment_plans(run_id) > policy.max_plans
                ):
                    budget_msg = f"plan budget exhausted ({policy.max_plans} plans per run)"
                    self._proxy._record(
                        run_id, rpc_name, ok=False, duration_ms=0.0, error=budget_msg
                    )
                    context.abort(
                        self._grpc.StatusCode.PERMISSION_DENIED,
                        f"SparkPolicyViolation: {budget_msg}",
                    )
                plan_reason = policy.check_plan(exec_req.plan)
                if plan_reason is not None:
                    self._proxy._record(
                        run_id, rpc_name, ok=False, duration_ms=0.0, error=plan_reason
                    )
                    context.abort(
                        self._grpc.StatusCode.PERMISSION_DENIED,
                        f"SparkPolicyViolation: {plan_reason}",
                    )

        caller = self._proxy.upstream_channel.unary_stream(full_method)
        upstream_stream = caller(wire_req, metadata=self._upstream_metadata(context))

        total_rows = 0
        total_bytes = 0
        buffered_chunks: list[bytes] = []
        collect_spill = (
            policy is not None
            and policy.on_collect_overflow == "spill"
            and self._proxy.spill_store is not None
        )

        try:
            for resp_bytes in upstream_stream:
                if policy is not None and (
                    policy.max_collect_rows is not None or policy.max_collect_bytes is not None
                ):
                    resp = self._pb2.ExecutePlanResponse()
                    resp.ParseFromString(resp_bytes)
                    if resp.HasField("arrow_batch"):
                        batch = resp.arrow_batch
                        total_rows += int(batch.row_count)
                        total_bytes += len(batch.data)
                        if collect_spill:
                            buffered_chunks.append(bytes(batch.data))
                        overflow = policy.check_arrow_collect(
                            total_rows=total_rows,
                            total_bytes=total_bytes,
                        )
                        if overflow is not None:
                            upstream_stream.cancel()
                            msg = overflow
                            if collect_spill and self._proxy.spill_store is not None:
                                with contextlib.suppress(Exception):
                                    uri = _spill_arrow_batches(
                                        buffered_chunks,
                                        self._proxy.spill_store,
                                        run_id=run_id,
                                    )
                                    if uri:
                                        msg = f"{overflow} Partial Arrow stream spilled to: {uri}"
                            self._proxy._record(
                                run_id,
                                rpc_name,
                                ok=False,
                                duration_ms=(time.perf_counter() - t0) * 1000,
                                error=msg,
                            )
                            context.abort(
                                self._grpc.StatusCode.PERMISSION_DENIED,
                                f"SparkPolicyViolation: {msg}",
                            )
                yield bytes(resp_bytes)
            self._proxy._record(
                run_id,
                rpc_name,
                ok=True,
                duration_ms=(time.perf_counter() - t0) * 1000,
                error=None,
            )
        except self._grpc.RpcError as exc:
            self._proxy._record(
                run_id,
                rpc_name,
                ok=False,
                duration_ms=(time.perf_counter() - t0) * 1000,
                error=exc.details() or str(exc),
            )
            context.abort(exc.code(), exc.details() or str(exc))


class SparkConnectProxy:
    """Host-side zero-secret Spark Connect gRPC reverse proxy.

    Listens on loopback TCP (``host``/``port``) or a Unix-domain socket
    (``unix_socket``) so hardened ``--network=none`` Docker sandboxes can drive
    remote Databricks, EMR, or Kubernetes Spark Connect clusters with zero
    credentials inside the sandbox.
    """

    def __init__(
        self,
        upstream_target: str,
        *,
        upstream_token: str | None = None,
        upstream_headers: Mapping[str, str] | None = None,
        upstream_use_ssl: bool = False,
        host: str = "127.0.0.1",
        port: int = 0,
        unix_socket: str | Path | None = None,
        policy: SparkPolicyGate | None = None,
        spill_store: SpillStore | None = None,
        token: str | None = None,
        max_workers: int = 16,
        max_message_bytes: int = 128 * 1024 * 1024,
    ) -> None:
        self.upstream_target = upstream_target
        self.upstream_token = upstream_token
        self.upstream_headers = dict(upstream_headers) if upstream_headers else {}
        self.upstream_use_ssl = upstream_use_ssl
        self._bind_host = host
        self._bind_port = port
        self._unix_socket = Path(unix_socket) if unix_socket is not None else None
        self.policy = policy
        self.spill_store = spill_store
        self.token = token or secrets.token_urlsafe(32)
        self.max_workers = max(2, max_workers)
        self.max_message_bytes = max(1024 * 1024, max_message_bytes)

        self._server: Any = None
        self._upstream_channel: Any = None
        self._bound_port: int | None = None
        self._lock = threading.Lock()
        self._run_sessions: dict[str, set[str]] = {}
        self._run_plans: dict[str, int] = {}
        self._run_records: dict[str, list[ToolCallRecord]] = {}

    @property
    def unix_socket_path(self) -> Path | None:
        return self._unix_socket

    @property
    def upstream_channel(self) -> Any:
        if self._upstream_channel is None:
            raise MCPCodeError("SparkConnectProxy is not running; call start() first.")
        return self._upstream_channel

    @property
    def target(self) -> str:
        if self._server is None:
            raise MCPCodeError("SparkConnectProxy is not running; call start() first.")
        if self._unix_socket is not None:
            return f"unix://{self._unix_socket.as_posix()}"
        host = "127.0.0.1" if self._bind_host in ("0.0.0.0", "::", "") else self._bind_host  # noqa: S104
        return f"{host}:{self._bound_port}"

    def start(self) -> SparkConnectProxy:
        if self._server is not None:
            return self
        grpc, pb2 = _require_spark_deps()
        chan_opts = [
            ("grpc.max_send_message_length", self.max_message_bytes),
            ("grpc.max_receive_message_length", self.max_message_bytes),
        ]
        if self.upstream_use_ssl:
            creds = grpc.ssl_channel_credentials()
            self._upstream_channel = grpc.secure_channel(
                self.upstream_target, creds, options=chan_opts
            )
        else:
            self._upstream_channel = grpc.insecure_channel(self.upstream_target, options=chan_opts)

        server = grpc.server(ThreadPoolExecutor(max_workers=self.max_workers), options=chan_opts)
        server.add_generic_rpc_handlers((_SparkConnectGenericHandler(self, grpc, pb2),))

        if self._unix_socket is not None:
            self._unix_socket.parent.mkdir(parents=True, exist_ok=True)
            if self._unix_socket.exists():
                self._unix_socket.unlink()
            server.add_insecure_port(f"unix://{self._unix_socket.as_posix()}")
            with contextlib.suppress(OSError):
                os.chmod(self._unix_socket, 0o600)
        else:
            self._bound_port = server.add_insecure_port(f"{self._bind_host}:{self._bind_port}")

        server.start()
        self._server = server
        return self

    def stop(self) -> None:
        if self._server is not None:
            with contextlib.suppress(Exception):
                self._server.stop(grace=1.0).wait(timeout=2.0)
            self._server = None
        if self._upstream_channel is not None:
            with contextlib.suppress(Exception):
                self._upstream_channel.close()
            self._upstream_channel = None
        if self._unix_socket is not None:
            with contextlib.suppress(OSError):
                self._unix_socket.unlink()
        self._bound_port = None

    def sandbox_env(
        self,
        *,
        host_override: str | None = None,
        unix_socket_override: str | None = None,
    ) -> dict[str, str]:
        if unix_socket_override is not None:
            target = f"unix://{unix_socket_override}"
        elif self._unix_socket is not None:
            target = f"unix://{self._unix_socket.as_posix()}"
        else:
            host = host_override or (
                "127.0.0.1" if self._bind_host in ("0.0.0.0", "::", "") else self._bind_host  # noqa: S104
            )
            target = f"{host}:{self._bound_port}"
        return {
            ENV_SPARK_PROXY_TARGET: target,
            ENV_SPARK_PROXY_TOKEN: self.token,
        }

    def _track_session(self, run_id: str, session_id: str) -> None:
        with self._lock:
            self._run_sessions.setdefault(run_id, set()).add(session_id)

    def _increment_plans(self, run_id: str) -> int:
        with self._lock:
            count = self._run_plans.get(run_id, 0) + 1
            self._run_plans[run_id] = count
            return count

    def _record(
        self,
        run_id: str,
        rpc_name: str,
        *,
        ok: bool,
        duration_ms: float,
        error: str | None,
    ) -> None:
        rec = ToolCallRecord(
            server="spark",
            tool=rpc_name,
            arguments={"run_id": run_id} if run_id else {},
            ok=ok,
            duration_ms=duration_ms,
            error=error,
            run_id=run_id or None,
        )
        with self._lock:
            self._run_records.setdefault(run_id, []).append(rec)

    def pop_run_records(self, run_id: str) -> list[ToolCallRecord]:
        with self._lock:
            self._run_plans.pop(run_id, None)
            self._run_sessions.pop(run_id, None)
            return self._run_records.pop(run_id, [])

    def interrupt_run(self, run_id: str) -> int:
        """Send Spark Connect ``InterruptRequest`` for all active sessions of ``run_id``."""
        if not run_id or self._upstream_channel is None:
            return 0
        with self._lock:
            sessions = list(self._run_sessions.get(run_id, ()))
        if not sessions:
            return 0
        grpc, pb2 = _require_spark_deps()
        meta: list[tuple[str, str]] = []
        if self.upstream_token:
            meta.append(("authorization", f"Bearer {self.upstream_token}"))
        for hk, hv in self.upstream_headers.items():
            meta.append((hk.lower(), hv))

        caller = self._upstream_channel.unary_unary(f"{_SERVICE_PREFIX}Interrupt")
        cancelled = 0
        for sid in sessions:
            req = pb2.InterruptRequest(
                session_id=sid,
                interrupt_type=pb2.InterruptRequest.INTERRUPT_TYPE_TAG,
                operation_tag=_tag_for_run(run_id),
            )
            with contextlib.suppress(grpc.RpcError):
                caller(req.SerializeToString(), metadata=meta, timeout=5.0)
                cancelled += 1
        return cancelled
