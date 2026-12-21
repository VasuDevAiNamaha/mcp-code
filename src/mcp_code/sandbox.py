"""Pluggable ``Sandbox`` execution layer bridged to :class:`~mcp_code.broker.MCPHostBroker`.

Every sandbox runs normal Python code and talks back to the host's
``MCPRegistry`` strictly through ``MCP_CODE_BRIDGE_URL`` + ``MCP_CODE_BRIDGE_TOKEN``
(or direct host external functions in :class:`MontySandbox`). Subclass
:class:`BaseSandbox` to add custom runtimes (e.g. E2B, Modal, Firecracker).
"""

from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import threading
import traceback
import uuid
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Protocol, runtime_checkable

from mcp_code._env import (
    DEFAULT_ENV_ALLOWLIST,
    ENV_RUN_ID,
    build_clean_env,
    write_env_file,
)
from mcp_code._exec import exec_script_source
from mcp_code.broker import MCPHostBroker
from mcp_code.caller import ToolCaller
from mcp_code.context import ENV_RESULT_FILE, AgentContext, ArtifactInspector
from mcp_code.types import ToolSpec

if TYPE_CHECKING:
    from mcp_code.extensions import RuntimeExtension

__all__ = [
    "BaseSandbox",
    "DEFAULT_ENV_ALLOWLIST",
    "DockerSandbox",
    "InProcessSandbox",
    "MontySandbox",
    "Sandbox",
    "SandboxResult",
    "SubprocessSandbox",
    "exec_script_source",
]


@dataclass(frozen=True)
class SandboxResult:
    """Raw output of executing one Python script inside a :class:`Sandbox`."""

    ok: bool
    stdout: str = ""
    stderr: str = ""
    exit_code: int = 0
    timed_out: bool = False


@runtime_checkable
class Sandbox(Protocol):
    """Protocol for executing a Python script connected to an :class:`MCPHostBroker`."""

    def execute(
        self,
        code: str,
        *,
        broker: MCPHostBroker,
        scratch_dir: Path,
        result_file: Path,
        prebind_connectors: Sequence[str] = (),
        timeout_seconds: float = 30.0,
        extra_env: Mapping[str, str] | None = None,
        extensions: Sequence[RuntimeExtension] = (),
    ) -> SandboxResult:
        """Execute ``code`` connected to ``broker`` and return captured output."""


def _decode_stream(data: str | bytes | None) -> str:
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data or ""


class BaseSandbox(ABC):
    """Extensible base class for custom sandboxes (subprocess, Docker, Monty, E2B, Modal)."""

    container_scratch_prefix: ClassVar[str | None] = None

    def build_prelude(
        self,
        prebind_connectors: Sequence[str],
        scratch_dir: Path,
        *,
        extensions: Sequence[RuntimeExtension] = (),
    ) -> str:
        """Build the Python prelude injected before agent code. Override to customize."""
        lines = [
            "from pathlib import Path as _MCPPath",
            "from mcp_code import AgentContext, ToolCaller, connect",
            "from mcp_code._exec import exec_script_source as _mcp_exec_script_source",
            "ctx = AgentContext.current()",
            f"scratch_dir = _MCPPath({str(scratch_dir)!r})",
        ]
        for name in prebind_connectors:
            if name.isidentifier():
                lines.append(f"{name} = connect({name!r})")
        for ext in extensions:
            lines.extend(ext.prelude_lines(scratch_dir))
        return "\n".join(lines) + "\n\n"

    def prepare_code(
        self,
        code: str,
        prebind_connectors: Sequence[str],
        scratch_dir: Path,
        *,
        extensions: Sequence[RuntimeExtension] = (),
    ) -> str:
        prelude = self.build_prelude(prebind_connectors, scratch_dir, extensions=extensions)
        return f"{prelude}_mcp_exec_script_source({code!r}, globals(), ctx)\n"

    @abstractmethod
    def execute(
        self,
        code: str,
        *,
        broker: MCPHostBroker,
        scratch_dir: Path,
        result_file: Path,
        prebind_connectors: Sequence[str] = (),
        timeout_seconds: float = 30.0,
        extra_env: Mapping[str, str] | None = None,
        extensions: Sequence[RuntimeExtension] = (),
    ) -> SandboxResult:
        """Execute ``code`` connected to ``broker`` and return captured output."""
        raise NotImplementedError


class SubprocessSandbox(BaseSandbox):
    """Runs Python in a separate OS subprocess connected to :class:`MCPHostBroker`.

    By default (``inherit_env=False``), copies only :attr:`DEFAULT_ENV_ALLOWLIST`
    from the host environment plus the broker bridge variables. Pass
    ``env_allowlist`` to customize allowed keys or ``inherit_env=True`` to pass
    through the full host environment.
    """

    DEFAULT_ENV_ALLOWLIST: ClassVar[frozenset[str]] = DEFAULT_ENV_ALLOWLIST

    def __init__(
        self,
        *,
        python_executable: str | None = None,
        env_allowlist: Iterable[str] | None = None,
        inherit_env: bool = False,
    ) -> None:
        self.python_executable = python_executable or sys.executable
        self.env_allowlist: frozenset[str] | None = (
            frozenset(env_allowlist) if env_allowlist is not None else None
        )
        self.inherit_env = inherit_env

    def execute(
        self,
        code: str,
        *,
        broker: MCPHostBroker,
        scratch_dir: Path,
        result_file: Path,
        prebind_connectors: Sequence[str] = (),
        timeout_seconds: float = 30.0,
        extra_env: Mapping[str, str] | None = None,
        extensions: Sequence[RuntimeExtension] = (),
    ) -> SandboxResult:
        scratch_dir.mkdir(parents=True, exist_ok=True)
        result_file.parent.mkdir(parents=True, exist_ok=True)
        script_path = result_file.with_suffix(".py")
        script_path.write_text(
            self.prepare_code(code, prebind_connectors, scratch_dir, extensions=extensions),
            encoding="utf-8",
        )

        run_id = (extra_env or {}).get(ENV_RUN_ID, "")
        overlay: dict[str, str] = {
            **broker.sandbox_env(),
            ENV_RESULT_FILE: str(result_file),
            "MCP_CODE_SCRATCH_DIR": str(scratch_dir),
            **(dict(extra_env) if extra_env else {}),
        }
        for ext in extensions:
            overlay.update(ext.sandbox_env(run_id=run_id))
        env = build_clean_env(
            allowlist=self.env_allowlist,
            extra=overlay,
            inherit_env=self.inherit_env,
        )
        try:
            proc = subprocess.run(  # noqa: S603
                [self.python_executable, str(script_path)],
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                env=env,
                cwd=str(scratch_dir),
                check=False,
            )
            return SandboxResult(
                ok=proc.returncode == 0,
                stdout=proc.stdout,
                stderr=proc.stderr,
                exit_code=proc.returncode,
            )
        except subprocess.TimeoutExpired as exc:
            return SandboxResult(
                ok=False,
                stdout=_decode_stream(exc.stdout),
                stderr=f"TimeoutError: script exceeded {timeout_seconds}s limit",
                exit_code=-1,
                timed_out=True,
            )


class DockerSandbox(BaseSandbox):
    """Docker container sandbox connected to :class:`MCPHostBroker`.

    Configures containers with dropped Linux capabilities, ``no-new-privileges``,
    a read-only root filesystem with a bounded ``/tmp`` tmpfs, PID/memory/CPU
    limits, a non-root user, a mode-``0600`` ``--env-file``, and forced container
    removal on timeout. Uses ``--network=none`` over a mounted socket when
    ``broker`` binds a Unix-domain socket, and optionally bind-mounts
    ``mcp_code`` read-only into ``/opt/mcp_code_pkg``.
    """

    container_scratch_prefix: ClassVar[str | None] = "/scratch"

    def __init__(
        self,
        *,
        image: str = "python:3.12-slim",
        memory_limit: str = "512m",
        cpus: str = "1.0",
        pids_limit: int = 64,
        user: str | None = "65534:65534",
        read_only: bool = True,
        tmpfs_size: str = "64m",
        drop_capabilities: bool = True,
        network: str | None = None,
        host_gateway: str = "host.docker.internal",
        mount_mcp_code: bool = True,
        extra_docker_args: Sequence[str] = (),
    ) -> None:
        self.image = image
        self.memory_limit = memory_limit
        self.cpus = cpus
        self.pids_limit = pids_limit
        self.user = user
        self.read_only = read_only
        self.tmpfs_size = tmpfs_size
        self.drop_capabilities = drop_capabilities
        self.network = network
        self.host_gateway = host_gateway
        self.mount_mcp_code = mount_mcp_code
        self.extra_docker_args = tuple(extra_docker_args)

    def _build_docker_command(
        self,
        *,
        container_name: str,
        broker: MCPHostBroker,
        scratch_dir: Path,
        env_file: Path,
        container_script: Path,
        env: dict[str, str],
        extensions: Sequence[RuntimeExtension] = (),
        run_id: str = "",
    ) -> list[str]:
        cmd: list[str] = [
            "docker",
            "run",
            "--rm",
            "--name",
            container_name,
            "--memory",
            self.memory_limit,
            "--cpus",
            self.cpus,
            "--pids-limit",
            str(self.pids_limit),
        ]
        if self.drop_capabilities:
            cmd.extend(["--cap-drop=ALL", "--security-opt=no-new-privileges:true"])
        if self.read_only:
            cmd.extend(
                [
                    "--read-only",
                    "--tmpfs",
                    f"/tmp:rw,noexec,nosuid,size={self.tmpfs_size}",  # noqa: S108
                ]
            )
        if self.user:
            cmd.extend(["--user", self.user])

        use_unix = broker.unix_socket_path is not None
        effective_network = (
            self.network if self.network is not None else ("none" if use_unix else None)
        )
        if effective_network is not None:
            cmd.extend(["--network", effective_network])

        if use_unix and broker.unix_socket_path is not None:
            container_sock = "/run/mcp-code/bridge.sock"
            cmd.extend(["-v", f"{broker.unix_socket_path.resolve()}:{container_sock}"])
            env.update(broker.sandbox_env(unix_socket_override=container_sock))
        else:
            cmd.extend(["--add-host", f"{self.host_gateway}:host-gateway"])
            env.update(broker.sandbox_env(host_override=self.host_gateway))

        for ext in extensions:
            ext_sockets = ext.unix_sockets()
            if ext_sockets:
                for host_sock, container_sock in ext_sockets.items():
                    cmd.extend(["-v", f"{host_sock.resolve()}:{container_sock}"])
                env.update(
                    ext.sandbox_env(
                        run_id=run_id,
                        host_override=None if use_unix else self.host_gateway,
                        unix_socket_overrides=ext_sockets,
                    )
                )
            else:
                env.update(
                    ext.sandbox_env(
                        run_id=run_id,
                        host_override=None if use_unix else self.host_gateway,
                    )
                )

        if self.mount_mcp_code:
            pkg_parent = Path(__file__).resolve().parent.parent
            cmd.extend(["-v", f"{pkg_parent}:/opt/mcp_code_pkg:ro"])
            existing_pp = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = (
                f"/opt/mcp_code_pkg:{existing_pp}" if existing_pp else "/opt/mcp_code_pkg"
            )

        cmd.extend(
            [
                "-v",
                f"{scratch_dir.resolve()}:/scratch",
                "-w",
                "/scratch",
                "--env-file",
                str(env_file),
                *self.extra_docker_args,
                self.image,
                "python",
                container_script.as_posix(),
            ]
        )
        return cmd

    def execute(
        self,
        code: str,
        *,
        broker: MCPHostBroker,
        scratch_dir: Path,
        result_file: Path,
        prebind_connectors: Sequence[str] = (),
        timeout_seconds: float = 30.0,
        extra_env: Mapping[str, str] | None = None,
        extensions: Sequence[RuntimeExtension] = (),
    ) -> SandboxResult:
        scratch_dir.mkdir(parents=True, exist_ok=True)
        result_file.parent.mkdir(parents=True, exist_ok=True)
        rel_result = result_file.relative_to(scratch_dir)
        container_result = Path("/scratch") / rel_result
        container_script = container_result.with_suffix(".py")
        host_script = result_file.with_suffix(".py")
        host_script.write_text(
            self.prepare_code(code, prebind_connectors, Path("/scratch"), extensions=extensions),
            encoding="utf-8",
        )

        run_id = (extra_env or {}).get(ENV_RUN_ID, "")
        env: dict[str, str] = {
            ENV_RESULT_FILE: container_result.as_posix(),
            "MCP_CODE_SCRATCH_DIR": "/scratch",
            "PYTHONDONTWRITEBYTECODE": "1",
            **(dict(extra_env) if extra_env else {}),
        }
        container_name = f"mcp-code-{uuid.uuid4().hex[:12]}"
        env_file = result_file.with_suffix(".env")
        cmd = self._build_docker_command(
            container_name=container_name,
            broker=broker,
            scratch_dir=scratch_dir,
            env_file=env_file,
            container_script=container_script,
            env=env,
            extensions=extensions,
            run_id=run_id,
        )
        write_env_file(env_file, env)

        try:
            proc = subprocess.run(  # noqa: S603
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
            return SandboxResult(
                ok=proc.returncode == 0,
                stdout=proc.stdout,
                stderr=proc.stderr,
                exit_code=proc.returncode,
            )
        except subprocess.TimeoutExpired as exc:
            with contextlib.suppress(Exception):
                subprocess.run(  # noqa: S603
                    ["docker", "rm", "-f", container_name],  # noqa: S607
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
            return SandboxResult(
                ok=False,
                stdout=_decode_stream(exc.stdout),
                stderr=f"TimeoutError: container exceeded {timeout_seconds}s limit",
                exit_code=-1,
                timed_out=True,
            )
        finally:
            with contextlib.suppress(OSError):
                env_file.unlink()


class MontySandbox(BaseSandbox):
    """Zero-filesystem, zero-network pure-Python isolate powered by ``pydantic-monty``.

    Requires ``pip install "mcp-code[monty]"`` (Python 3.11+). Provides
    sub-millisecond startup with strict memory, duration, and recursion limits
    enforced inside Monty's Rust VM while bridging MCP calls directly through
    the host broker's ``PolicyGate``, ``CacheMiddleware``, and ``Trace``.
    """

    def __init__(
        self,
        *,
        max_memory: int = 64 * 1024 * 1024,
        max_recursion_depth: int = 1000,
    ) -> None:
        self.max_memory = max_memory
        self.max_recursion_depth = max_recursion_depth

    @staticmethod
    def _build_monty_prelude(server_tools: Mapping[str, Sequence[ToolSpec]]) -> str:
        lines: list[str] = [
            "class _MCPToolResult:",
            "    def __init__(self, r):",
            "        self.server = r['server']",
            "        self.tool = r['tool']",
            "        self.ok = r['ok']",
            "        self.data = r['data']",
            "        self.text = r['text']",
            "        self.error = r['error']",
            "        self.meta = r['meta']",
            "    def unwrap(self):",
            "        if not self.ok:",
            "            raise RuntimeError(f'{self.server}.{self.tool} failed: {self.error}')",
            "        return self.data",
            "",
            "class _MCPCtx:",
            "    def return_result(self, value):",
            "        return _mcp_ctx_return(value)",
            "    def register_handle(self, name, uri, **kwargs):",
            "        return _mcp_ctx_register_handle(name, uri, kwargs)",
            "    def set_state(self, key, value):",
            "        _mcp_ctx_set_state(key, value)",
            "    def update_state(self, updates):",
            "        _mcp_ctx_update_state(updates)",
            "    def set_control(self, kind, **payload):",
            "        _mcp_ctx_set_control(kind, payload)",
            "",
            "ctx = _MCPCtx()",
            "",
        ]
        for srv_name, specs in server_tools.items():
            if not srv_name.isidentifier():
                continue
            cls_name = f"_MCPConn_{srv_name}"
            lines.append(f"class {cls_name}:")
            lines.append("    def call(self, tool, arguments=None):")
            lines.append(
                f"        return _MCPToolResult(_mcp_call({srv_name!r}, tool, arguments or {{}}))"
            )
            for spec in specs:
                mname = spec.method_name
                if not mname.isidentifier():
                    continue
                lines.append(f"    def {mname}(self, **kwargs):")
                lines.append(
                    f"        return _MCPToolResult(_mcp_call({srv_name!r}, {spec.name!r}, kwargs))"
                )
            lines.append(f"{srv_name} = {cls_name}()")
            lines.append("")
        return "\n".join(lines)

    def execute(
        self,
        code: str,
        *,
        broker: MCPHostBroker,
        scratch_dir: Path,
        result_file: Path,
        prebind_connectors: Sequence[str] = (),
        timeout_seconds: float = 30.0,
        extra_env: Mapping[str, str] | None = None,
        extensions: Sequence[RuntimeExtension] = (),
    ) -> SandboxResult:
        try:
            import pydantic_monty as pm
        except ImportError as exc:
            raise ImportError(
                "MontySandbox requires pydantic-monty. "
                'Install with `pip install "mcp-code[monty]"`.'
            ) from exc

        scratch_dir.mkdir(parents=True, exist_ok=True)
        result_file.parent.mkdir(parents=True, exist_ok=True)
        run_id = (extra_env or {}).get(ENV_RUN_ID) or ""
        inspectors: dict[str, ArtifactInspector] = {}
        for ext in extensions:
            inspectors.update(ext.artifact_inspectors())
        ctx = AgentContext(
            result_file=result_file,
            scratch_dir=scratch_dir,
            artifact_inspectors=inspectors or None,
        )
        mws = list(broker._middlewares_for_call(run_id=run_id or None))

        connector_names = list(prebind_connectors or broker.registry.names)
        connectors = {name: broker.registry.connector(name).use(*mws) for name in connector_names}
        server_tools = {name: conn.tools() for name, conn in connectors.items()}

        def _mcp_call(server: str, tool: str, kwargs: dict[str, Any]) -> dict[str, Any]:
            conn = connectors[server]
            # Map snake_case kwargs to schema parameter names via ToolSpec
            spec = next((s for s in server_tools[server] if s.name == tool), None)
            mapped = spec.map_arguments(kwargs) if spec is not None else dict(kwargs)
            res = conn.call(tool, mapped)
            return {
                "server": res.server,
                "tool": res.tool,
                "ok": res.ok,
                "data": res.data,
                "text": res.text,
                "error": res.error,
                "meta": dict(res.meta),
            }

        def _ctx_return(value: Any) -> Any:
            return ctx.return_result(value)

        def _ctx_register_handle(name: str, uri: str, kwargs: dict[str, Any]) -> dict[str, Any]:
            return ctx.register_handle(name, uri, **kwargs).to_dict()

        def _ctx_set_state(key: str, value: Any) -> None:
            ctx.set_state(key, value)

        def _ctx_update_state(updates: dict[str, Any]) -> None:
            ctx.update_state(updates)

        def _ctx_set_control(kind: str, payload: dict[str, Any]) -> None:
            ctx.set_control(kind, **payload)  # type: ignore[arg-type]

        prelude = self._build_monty_prelude(server_tools)
        print_buf = pm.CollectString()
        limits: dict[str, Any] = {
            "max_memory": self.max_memory,
            "max_feed_duration_secs": timeout_seconds,
            "max_recursion_depth": self.max_recursion_depth,
        }
        external_lookup: dict[str, Any] = {
            "_mcp_call": _mcp_call,
            "_mcp_ctx_return": _ctx_return,
            "_mcp_ctx_register_handle": _ctx_register_handle,
            "_mcp_ctx_set_state": _ctx_set_state,
            "_mcp_ctx_update_state": _ctx_update_state,
            "_mcp_ctx_set_control": _ctx_set_control,
        }
        for ext in extensions:
            for fn_name, fn in ext.monty_functions(run_id=run_id, scratch_dir=scratch_dir).items():
                if fn_name not in external_lookup:
                    external_lookup[fn_name] = fn

        try:
            with pm.Monty() as pool, pool.checkout(limits=limits) as session:
                session.feed_run(prelude, external_lookup=external_lookup, print_callback=print_buf)
                final_val = session.feed_run(
                    code, external_lookup=external_lookup, print_callback=print_buf
                )
            stdout = str(print_buf.output)
            if ctx.envelope.llm_content is None and not stdout.strip() and final_val is not None:
                ctx.return_result(final_val)
            return SandboxResult(ok=True, stdout=stdout, stderr="", exit_code=0)
        except Exception as exc:
            msg = f"{type(exc).__name__}: {exc}"
            timed_out = "duration" in msg.lower() or "timeout" in msg.lower()
            return SandboxResult(
                ok=False,
                stdout=str(print_buf.output),
                stderr=msg,
                exit_code=-1 if timed_out else 1,
                timed_out=timed_out,
            )


class InProcessSandbox(BaseSandbox):
    """In-process sandbox for trusted local scripts and tests.

    Isolates :class:`AgentContext` per execution via ``ContextVar`` and runs
    scripts on a daemon worker thread bounded by ``timeout_seconds``.
    """

    def execute(
        self,
        code: str,
        *,
        broker: MCPHostBroker,
        scratch_dir: Path,
        result_file: Path,
        prebind_connectors: Sequence[str] = (),
        timeout_seconds: float = 30.0,
        extra_env: Mapping[str, str] | None = None,
        extensions: Sequence[RuntimeExtension] = (),
    ) -> SandboxResult:
        scratch_dir.mkdir(parents=True, exist_ok=True)
        run_id = (extra_env or {}).get(ENV_RUN_ID) or ""
        inspectors: dict[str, ArtifactInspector] = {}
        for ext in extensions:
            inspectors.update(ext.artifact_inspectors())
        ctx = AgentContext(
            result_file=result_file,
            scratch_dir=scratch_dir,
            artifact_inspectors=inspectors or None,
        )
        mws = list(broker._middlewares_for_call(run_id=run_id or None))

        namespace: dict[str, Any] = {
            "__name__": "__mcp_code_script__",
            "registry": broker.registry,
            "ToolCaller": ToolCaller,
            "ctx": ctx,
            "scratch_dir": scratch_dir,
        }
        for cname in prebind_connectors or broker.registry.names:
            namespace[cname] = broker.registry.connector(cname).use(*mws)
        for ext in extensions:
            namespace.update(ext.in_process_globals(run_id=run_id, scratch_dir=scratch_dir))

        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        outcome: dict[str, Any] = {"ok": True}

        def _worker() -> None:
            with (
                AgentContext.activate(ctx),
                contextlib.redirect_stdout(stdout_buf),
                contextlib.redirect_stderr(stderr_buf),
            ):
                try:
                    exec_script_source(code, namespace, ctx)
                except Exception:
                    outcome["ok"] = False
                    stderr_buf.write(traceback.format_exc())

        thread = threading.Thread(target=_worker, name="mcp-code-inproc", daemon=True)
        thread.start()
        thread.join(timeout=timeout_seconds)
        if thread.is_alive():
            return SandboxResult(
                ok=False,
                stdout=stdout_buf.getvalue(),
                stderr=f"TimeoutError: in-process script exceeded {timeout_seconds}s limit",
                exit_code=-1,
                timed_out=True,
            )

        ok = bool(outcome["ok"])
        return SandboxResult(
            ok=ok,
            stdout=stdout_buf.getvalue(),
            stderr=stderr_buf.getvalue(),
            exit_code=0 if ok else 1,
        )
