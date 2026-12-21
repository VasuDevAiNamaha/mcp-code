"""Tier-2 zero-JVM Spark Connect :class:`~mcp_code.extensions.RuntimeExtension`.

Requires ``pip install "mcp-code[spark]"`` (uses Spark 4.x thin ``pyspark-client``
with zero local JVM).
"""

from __future__ import annotations

import contextlib
import os
import socket
import tempfile
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from mcp_code._env import ENV_RUN_ID
from mcp_code.errors import ConfigError
from mcp_code.ext.spark.policy import SparkPolicyGate
from mcp_code.ext.spark.proxy import (
    ENV_SPARK_PROXY_TARGET,
    ENV_SPARK_PROXY_TOKEN,
    HEADER_RUN_ID,
    SparkConnectProxy,
)
from mcp_code.ext.spark.staging import (
    DEFAULT_LOCAL_FALLBACK_MAX_BYTES,
    RemoteStageSpillStore,
    load_spark_handle,
)
from mcp_code.extensions import BaseRuntimeExtension
from mcp_code.middleware import Middleware
from mcp_code.sandbox import DockerSandbox, MontySandbox, Sandbox
from mcp_code.spill import SpillMiddleware, SpillStore
from mcp_code.types import ToolCallRecord

__all__ = [
    "SparkExtension",
    "build_proxy_spark_session",
]

ENV_SPARK_IS_REMOTE = "MCP_CODE_SPARK_IS_REMOTE"
ENV_SPARK_DIRECT_URL = "MCP_CODE_SPARK_DIRECT_URL"


def _make_proxy_channel_builder(target: str, token: str, run_id: str) -> Any:
    """Create a Spark Connect ``ChannelBuilder`` targeting our host proxy (TCP or ``unix://``)."""
    import grpc
    from pyspark.sql.connect.client.core import ChannelBuilder

    def _init(self: Any) -> None:
        ChannelBuilder.__init__(self)
        self._target = target
        self._token = token
        self._run_id = run_id

    def _endpoint(self: Any) -> str:
        return str(self._target)

    def _secure(self: Any) -> bool:
        return False

    def _metadata(self: Any) -> list[tuple[str, str]]:
        md = [("authorization", f"Bearer {self._token}")]
        if self._run_id:
            md.append((HEADER_RUN_ID, self._run_id))
        return md

    def _to_channel(self: Any) -> Any:
        opts = [
            ("grpc.max_send_message_length", 128 * 1024 * 1024),
            ("grpc.max_receive_message_length", 128 * 1024 * 1024),
        ]
        return grpc.insecure_channel(self._target, options=opts)

    cls = type(
        "_MCPProxyChannelBuilder",
        (ChannelBuilder,),
        {
            "__init__": _init,
            "endpoint": property(_endpoint),
            "secure": property(_secure),
            "metadata": _metadata,
            "toChannel": _to_channel,
        },
    )
    return cls()


def build_proxy_spark_session(
    *,
    target: str | None = None,
    token: str | None = None,
    run_id: str | None = None,
    direct_url: str | None = None,
) -> Any:
    """Create a ``pyspark-client`` ``SparkSession`` bound to ``SparkConnectProxy`` or direct URL."""
    from pyspark.sql.connect.session import SparkSession

    resolved_direct = direct_url or os.environ.get(ENV_SPARK_DIRECT_URL)
    if resolved_direct:
        return SparkSession.builder.remote(resolved_direct).create()

    resolved_target = target or os.environ.get(ENV_SPARK_PROXY_TARGET, "")
    resolved_token = token or os.environ.get(ENV_SPARK_PROXY_TOKEN, "")
    resolved_run = run_id if run_id is not None else os.environ.get(ENV_RUN_ID, "")
    if not resolved_target:
        raise RuntimeError(
            f"{ENV_SPARK_PROXY_TARGET} is not set; ensure SparkExtension is started."
        )
    cb = _make_proxy_channel_builder(resolved_target, resolved_token, resolved_run)
    return SparkSession.builder.channelBuilder(cb).create()


class _LazySparkSession:
    """Defers Spark Connect channel handshake until agent code actually accesses ``spark``."""

    def __init__(self, factory: Callable[[], Any]) -> None:
        self._factory = factory
        self._session: Any = None

    def _get(self) -> Any:
        if self._session is None:
            self._session = self._factory()
        return self._session

    def __getattr__(self, name: str) -> Any:
        return getattr(self._get(), name)

    def close(self) -> None:
        if self._session is not None:
            with contextlib.suppress(Exception):
                self._session.stop()
            self._session = None


class SparkExtension(BaseRuntimeExtension):
    """Zero-JVM, zero-secret Spark Connect extension for enterprise big-data workloads.

    Supports three connection modes:
    1. **Host-Proxy default** (``direct_mode=False``): launches a host-side
       :class:`SparkConnectProxy` enforcing :class:`SparkPolicyGate` with zero
       cluster credentials inside the sandbox (``AF_UNIX`` mounted for Docker
       ``--network=none``).
    2. **External Gateway mode** (``external_proxy_url=...``): connects to a
       running standalone proxy/sidecar (e.g. Rust ``mcp-code-gateway``).
    3. **Opt-in Direct Gateway mode** (``direct_mode=True``): passes a scoped
       ``sc://`` URI directly for organizations already enforcing guardrails at
       Databricks Unity Gateway or AWS AgentCore Gateway.
    """

    name = "spark"

    def __init__(
        self,
        upstream_target: str = "",
        *,
        upstream_token: str | None = None,
        upstream_headers: Mapping[str, str] | None = None,
        upstream_use_ssl: bool = False,
        policy: SparkPolicyGate | None = None,
        spill_store: SpillStore | None = None,
        auto_spill_bytes: int | None = None,
        is_remote_cluster: bool = True,
        max_local_fallback_bytes: int = DEFAULT_LOCAL_FALLBACK_MAX_BYTES,
        proxy_host: str | None = None,
        proxy_unix_socket: str | Path | None = None,
        external_proxy_url: str | None = None,
        external_proxy_token: str | None = None,
        direct_mode: bool = False,
        direct_url: str | None = None,
        enable_monty_sql: bool = False,
        monty_max_rows: int = 500,
    ) -> None:
        self.upstream_target = upstream_target
        self.upstream_token = upstream_token
        self.upstream_headers = dict(upstream_headers) if upstream_headers else {}
        self.upstream_use_ssl = upstream_use_ssl
        self.policy = policy if policy is not None else SparkPolicyGate()
        self.spill_store = spill_store
        self.auto_spill_bytes = auto_spill_bytes
        self.is_remote_cluster = is_remote_cluster
        self.max_local_fallback_bytes = max_local_fallback_bytes
        self._proxy_host = proxy_host
        self._proxy_unix_socket = Path(proxy_unix_socket) if proxy_unix_socket is not None else None
        self.external_proxy_url = external_proxy_url
        self.external_proxy_token = external_proxy_token
        self.direct_mode = direct_mode
        self.direct_url = direct_url
        self.enable_monty_sql = enable_monty_sql
        self.monty_max_rows = max(1, monty_max_rows)

        self._sandbox_is_docker = False
        self._proxy: SparkConnectProxy | None = None
        self._spill_mw: SpillMiddleware | None = None
        self._inproc_sessions: dict[str, _LazySparkSession] = {}

    # ------------------------------------------------------------------ enterprise presets
    @classmethod
    def from_databricks(
        cls,
        *,
        host: str,
        token: str,
        cluster_id: str = "serverless",
        policy: SparkPolicyGate | None = None,
        spill_store: RemoteStageSpillStore | None = None,
        auto_spill_bytes: int | None = None,
        enable_monty_sql: bool = False,
        monty_max_rows: int = 500,
    ) -> SparkExtension:
        """Connect securely to Databricks Serverless or All-Purpose Spark Connect."""
        cleaned = host.strip()
        if "://" in cleaned:
            parsed = urlsplit(cleaned)
            hostname = parsed.netloc or parsed.path
        else:
            hostname = cleaned.strip("/")
        target = hostname if ":" in hostname else f"{hostname}:443"
        headers: dict[str, str] = {}
        if cluster_id and cluster_id.lower() != "serverless":
            headers["x-databricks-cluster-id"] = cluster_id
        else:
            headers["x-databricks-use-serverless-compute"] = "true"
        return cls(
            upstream_target=target,
            upstream_token=token,
            upstream_headers=headers,
            upstream_use_ssl=True,
            policy=policy,
            spill_store=spill_store,
            auto_spill_bytes=auto_spill_bytes,
            is_remote_cluster=True,
            enable_monty_sql=enable_monty_sql,
            monty_max_rows=monty_max_rows,
        )

    @classmethod
    def from_emr(
        cls,
        *,
        endpoint: str,
        token: str | None = None,
        use_ssl: bool = True,
        headers: Mapping[str, str] | None = None,
        policy: SparkPolicyGate | None = None,
        spill_store: RemoteStageSpillStore | None = None,
        auto_spill_bytes: int | None = None,
        enable_monty_sql: bool = False,
        monty_max_rows: int = 500,
    ) -> SparkExtension:
        """Connect securely to Amazon EMR / EMR Serverless Spark Connect."""
        return cls(
            upstream_target=endpoint,
            upstream_token=token,
            upstream_headers=headers,
            upstream_use_ssl=use_ssl,
            policy=policy,
            spill_store=spill_store,
            auto_spill_bytes=auto_spill_bytes,
            is_remote_cluster=True,
            enable_monty_sql=enable_monty_sql,
            monty_max_rows=monty_max_rows,
        )

    @classmethod
    def from_remote(
        cls,
        endpoint: str,
        *,
        token: str | None = None,
        use_ssl: bool = False,
        is_remote_cluster: bool = True,
        policy: SparkPolicyGate | None = None,
        spill_store: SpillStore | None = None,
        auto_spill_bytes: int | None = None,
        enable_monty_sql: bool = False,
        monty_max_rows: int = 500,
    ) -> SparkExtension:
        """Connect to any Spark Connect server (local, Dataproc, K8s Spark Operator)."""
        return cls(
            upstream_target=endpoint,
            upstream_token=token,
            upstream_use_ssl=use_ssl,
            policy=policy,
            spill_store=spill_store,
            auto_spill_bytes=auto_spill_bytes,
            is_remote_cluster=is_remote_cluster,
            enable_monty_sql=enable_monty_sql,
            monty_max_rows=monty_max_rows,
        )

    @property
    def proxy(self) -> SparkConnectProxy | None:
        return self._proxy

    # ------------------------------------------------------------------ RuntimeExtension hooks
    def validate_sandbox(self, sandbox: Sandbox) -> None:
        self._sandbox_is_docker = isinstance(sandbox, DockerSandbox)
        if isinstance(sandbox, MontySandbox) and not self.enable_monty_sql:
            raise ConfigError(
                "SparkExtension cannot import pyspark-client inside MontySandbox. "
                "Use SubprocessSandbox / DockerSandbox, or pass enable_monty_sql=True "
                "for host-bridged spark_sql()."
            )

    def _resolve_proxy_bind(self) -> tuple[str, Path | None]:
        if self._proxy_unix_socket is not None:
            return "127.0.0.1", self._proxy_unix_socket
        if self._proxy_host is not None:
            return self._proxy_host, None
        if self._sandbox_is_docker:
            if os.name != "nt" and hasattr(socket, "AF_UNIX"):
                sock_name = f"mcpc-spark-{uuid.uuid4().hex[:10]}.sock"
                sock_path = Path(tempfile.gettempdir()) / sock_name
                if len(str(sock_path).encode("utf-8")) > 96:
                    sock_path = Path("/tmp") / sock_name  # noqa: S108
                return "127.0.0.1", sock_path
            return "0.0.0.0", None  # noqa: S104
        return "127.0.0.1", None

    def start(self, *, scratch_dir: Path) -> None:
        if self.spill_store is not None and self.auto_spill_bytes is not None:
            self._spill_mw = SpillMiddleware(
                self.spill_store,
                max_inline_bytes=self.auto_spill_bytes,
            )

        if self.direct_mode or self.external_proxy_url is not None:
            return

        if not self.upstream_target:
            raise ConfigError(
                "SparkExtension requires upstream_target (or external_proxy_url / direct_url)."
            )
        host, unix_sock = self._resolve_proxy_bind()
        self._proxy = SparkConnectProxy(
            self.upstream_target,
            upstream_token=self.upstream_token,
            upstream_headers=self.upstream_headers,
            upstream_use_ssl=self.upstream_use_ssl,
            host=host,
            unix_socket=unix_sock,
            policy=self.policy,
            spill_store=self.spill_store,
        )
        self._proxy.start()

    def stop(self) -> None:
        for sess in list(self._inproc_sessions.values()):
            sess.close()
        self._inproc_sessions.clear()
        if self._proxy is not None:
            self._proxy.stop()
            self._proxy = None
        self._spill_mw = None

    def middlewares(self) -> Sequence[Middleware]:
        return (self._spill_mw,) if self._spill_mw is not None else ()

    def unix_sockets(self) -> Mapping[Path, str]:
        if self._proxy is not None and self._proxy.unix_socket_path is not None:
            return {self._proxy.unix_socket_path: "/run/mcp-code/spark.sock"}
        if self.external_proxy_url and self.external_proxy_url.startswith("unix://"):
            sock = Path(self.external_proxy_url[len("unix://") :])
            return {sock: "/run/mcp-code/spark.sock"}
        return {}

    def sandbox_env(
        self,
        *,
        run_id: str,
        host_override: str | None = None,
        unix_socket_overrides: Mapping[Path, str] | None = None,
    ) -> Mapping[str, str]:
        env: dict[str, str] = {
            ENV_SPARK_IS_REMOTE: "1" if self.is_remote_cluster else "0",
        }
        if self.direct_mode and self.direct_url:
            env[ENV_SPARK_DIRECT_URL] = self.direct_url
            return env
        if self.external_proxy_url is not None:
            if unix_socket_overrides:
                container_sock = next(iter(unix_socket_overrides.values()))
                env[ENV_SPARK_PROXY_TARGET] = f"unix://{container_sock}"
            else:
                env[ENV_SPARK_PROXY_TARGET] = self.external_proxy_url
            if self.external_proxy_token:
                env[ENV_SPARK_PROXY_TOKEN] = self.external_proxy_token
            return env
        if self._proxy is not None:
            sock_override = (
                next(iter(unix_socket_overrides.values())) if unix_socket_overrides else None
            )
            env.update(
                self._proxy.sandbox_env(
                    host_override=host_override,
                    unix_socket_override=sock_override,
                )
            )
        return env

    def prelude_lines(self, scratch_dir: Path) -> Sequence[str]:
        scratch_posix = scratch_dir.as_posix()
        return (
            "import atexit as _spark_atexit",
            "import os as _spark_os",
            "from mcp_code.ext.spark.extension import ("
            "build_proxy_spark_session as _mcp_build_spark, "
            "_LazySparkSession as _MCPLazySpark)",
            "from mcp_code.ext.spark.staging import load_spark_handle as _mcp_load_spark_handle",
            "spark = _MCPLazySpark(_mcp_build_spark)",
            "_spark_atexit.register(spark.close)",
            "def load_spark_handle(handle, *, view=None):",
            "    return _mcp_load_spark_handle("
            "spark._get(), handle, view=view, "
            f"is_remote_cluster=_spark_os.environ.get({ENV_SPARK_IS_REMOTE!r}, '1') == '1', "
            f"max_local_bytes={self.max_local_fallback_bytes}, "
            f"scratch_dir={scratch_posix!r})",
        )

    def _create_inproc_session(self, run_id: str) -> _LazySparkSession:
        def _factory() -> Any:
            if self.direct_mode and self.direct_url:
                return build_proxy_spark_session(direct_url=self.direct_url)
            if self.external_proxy_url:
                return build_proxy_spark_session(
                    target=self.external_proxy_url,
                    token=self.external_proxy_token or "",
                    run_id=run_id,
                )
            if self._proxy is None:
                raise ConfigError("SparkExtension is not started")
            return build_proxy_spark_session(
                target=self._proxy.target,
                token=self._proxy.token,
                run_id=run_id,
            )

        sess = _LazySparkSession(_factory)
        self._inproc_sessions[run_id] = sess
        return sess

    def in_process_globals(self, *, run_id: str, scratch_dir: Path) -> Mapping[str, Any]:
        lazy_spark = self._create_inproc_session(run_id)

        def _bound_load(handle: Any, *, view: str | None = None) -> Any:
            return load_spark_handle(
                lazy_spark._get(),
                handle,
                view=view,
                is_remote_cluster=self.is_remote_cluster,
                max_local_bytes=self.max_local_fallback_bytes,
                scratch_dir=scratch_dir,
            )

        return {"spark": lazy_spark, "load_spark_handle": _bound_load}

    def monty_functions(
        self,
        *,
        run_id: str,
        scratch_dir: Path,
    ) -> Mapping[str, Callable[..., Any]]:
        if not self.enable_monty_sql:
            return {}
        lazy_spark = self._create_inproc_session(run_id)
        max_default = self.monty_max_rows

        def spark_sql(query: str, max_rows: int = max_default) -> list[dict[str, Any]]:
            cap = min(max(1, int(max_rows)), max_default)
            df = lazy_spark.sql(query).limit(cap)
            return [row.asDict(recursive=True) for row in df.collect()]

        return {"spark_sql": spark_sql}

    def allowed_handle_schemes(self) -> Sequence[str]:
        return ("uc", "s3", "s3a", "gs", "abfss", "dbfs", "spark-view", "table", "file")

    def prompt_docs(self) -> str:
        policy_bits = [
            f"read_only={self.policy.read_only}",
            f"allow_udfs={self.policy.allow_udfs}",
            f"max_collect_rows={self.policy.max_collect_rows}",
        ]
        return (
            "Spark Connect engine (pre-bound, zero-JVM): `spark` (lazy SparkSession) and "
            "`load_spark_handle(handle, view='name')` are pre-bound in scope - do NOT build a "
            "new SparkSession or use `spark.sparkContext` / `.rdd`. "
            f"Host policy: {', '.join(policy_bits)}. "
            "Use Spark 4 ANSI-safe functions (`try_cast`, `try_divide`), avoid Python `@udf`, "
            "aggregate/filter on the cluster before `.collect()`, and return compact results via "
            "`ctx.return_result(...)` or remote table URIs via `ctx.register_handle(...)`."
        )

    def on_run_end(self, *, run_id: str, timed_out: bool) -> Sequence[ToolCallRecord]:
        if self._proxy is not None and timed_out and self.policy.cancel_on_timeout:
            self._proxy.interrupt_run(run_id)
        sess = self._inproc_sessions.pop(run_id, None)
        if sess is not None:
            sess.close()
        if self._proxy is None:
            return ()
        return self._proxy.pop_run_records(run_id)
