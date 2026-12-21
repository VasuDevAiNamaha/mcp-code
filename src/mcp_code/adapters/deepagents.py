"""LangChain DeepAgents integration for ``mcp-code``.

Wraps DeepAgents' native ``SandboxBackendProtocol`` (``LocalShellBackend``,
Docker, Modal, Daytona, E2B) so the DeepAgent's own ``write_file`` + ``execute``
tools talk securely to host MCP servers via :class:`~mcp_code.broker.MCPHostBroker`.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import re
import shlex
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

from mcp_code._env import build_clean_env, validate_env_key
from mcp_code.adapters.base import BaseSDKIntegration
from mcp_code.adapters.langgraph import create_langgraph_tools
from mcp_code.broker import MCPHostBroker

if TYPE_CHECKING:
    _SandboxBase = object
    _DeepAgentsBackendProtocol: Any = None
    _DeepAgentsDeleteResult: Any = None
    _DeepAgentsReadResult: Any = None
    _deepagents_slice_read_response: Any = None
    _deepagents_grep_call_kwargs: Any = None
    _deepagents_apply_grep_max_count: Any = None
    _deepagents_execute_accepts_timeout: Any = None
else:
    try:
        from deepagents.backends.protocol import (
            BackendProtocol as _DeepAgentsBackendProtocol,
        )
        from deepagents.backends.protocol import (
            SandboxBackendProtocol as _SandboxBase,
        )
    except ImportError:  # pragma: no cover - optional dependency
        _DeepAgentsBackendProtocol = None
        _SandboxBase = object

    try:
        from deepagents.backends.protocol import (
            DeleteResult as _DeepAgentsDeleteResult,
        )
        from deepagents.backends.protocol import (
            ReadResult as _DeepAgentsReadResult,
        )
        from deepagents.backends.protocol import (
            _apply_grep_max_count as _deepagents_apply_grep_max_count,
        )
        from deepagents.backends.protocol import (
            _grep_call_kwargs as _deepagents_grep_call_kwargs,
        )
        from deepagents.backends.protocol import (
            execute_accepts_timeout as _deepagents_execute_accepts_timeout,
        )
    except ImportError:  # pragma: no cover - optional dependency / older deepagents
        _DeepAgentsDeleteResult = None
        _DeepAgentsReadResult = None
        _deepagents_apply_grep_max_count = None
        _deepagents_grep_call_kwargs = None
        _deepagents_execute_accepts_timeout = None

    try:
        from deepagents.backends.utils import (
            slice_read_response as _deepagents_slice_read_response,
        )
    except ImportError:  # pragma: no cover - optional dependency / older deepagents
        _deepagents_slice_read_response = None

__all__ = ["MCPCodeDeepAgent", "MCPCodeSandboxBackend"]

_VIRTUAL_API_PATH = "/mcp/API.py"


def _is_deepagents_backend(backend: Any) -> bool:
    """Return ``True`` when ``backend`` is an instance of ``deepagents`` ``BackendProtocol``."""
    return _DeepAgentsBackendProtocol is not None and isinstance(
        backend, _DeepAgentsBackendProtocol
    )


def _callable_accepts_kwarg(fn: Any, name: str) -> bool:
    """Return ``True`` if ``fn`` accepts keyword argument ``name`` or ``**kwargs``."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    return name in sig.parameters or any(
        param.kind is inspect.Parameter.VAR_KEYWORD for param in sig.parameters.values()
    )


def _render_virtual_read(
    content: str,
    *,
    offset: int,
    limit: int,
    as_read_result: bool,
) -> Any:
    """Format virtual ``/mcp/API.py`` content as ``ReadResult`` for DeepAgents or ``str``."""
    if not as_read_result or _DeepAgentsReadResult is None:
        return content
    file_data = {"content": content, "encoding": "utf-8"}
    if _deepagents_slice_read_response is not None:
        return _deepagents_slice_read_response(file_data, offset, limit)
    return _DeepAgentsReadResult(file_data=file_data)


_LEADING_SLASH_TOKEN = re.compile(r'(?P<pre>(?:^|[\s"\'=]))/(?P<rel>[A-Za-z0-9_.\-/]+)')


def _normalize_windows_virtual_paths(command: str, workspace_root: Path | None) -> str:
    """Rewrite virtual ``/file.py`` tokens to relative ``file.py`` when they exist in workspace.

    DeepAgents' ``LocalShellBackend(virtual_mode=True)`` writes virtual paths such as
    ``/analyze.py`` or ``/tmp/run.py`` under ``root_dir``. On Windows, ``cmd.exe``
    interprets ``python /analyze.py`` as ``C:\\analyze.py`` (``Errno 2``). Only tokens
    whose relative path actually exists inside ``workspace_root`` are rewritten, leaving
    Windows flags (``/c``, ``/s``) and URLs untouched.
    """
    if workspace_root is None:
        return command

    def _replace(match: re.Match[str]) -> str:
        pre = match.group("pre")
        rel = match.group("rel")
        if not rel or rel.startswith("/"):
            return match.group(0)
        candidate = workspace_root / Path(rel)
        if candidate.exists():
            return f"{pre}{rel}"
        return match.group(0)

    return _LEADING_SLASH_TOKEN.sub(_replace, command)


def _sanitize_windows_set_value(key: str, value: str) -> str:
    """Validate/escape ``value`` for Windows ``cmd.exe`` ``set "K=V"`` assignments."""
    if "\r" in value or "\n" in value or '"' in value:
        raise ValueError(f"Unsafe character in Windows environment value for {key!r}")
    return value


def _prefix_env_command(command: str, env: dict[str, str], *, shell: str = "auto") -> str:
    """Prefix ``command`` with bridge environment variable assignments for POSIX or Windows."""
    if not env:
        return command
    for k in env:
        validate_env_key(k)
    resolved = ("windows" if os.name == "nt" else "posix") if shell == "auto" else shell
    if resolved == "windows":
        assigns = " && ".join(
            f'set "{k}={_sanitize_windows_set_value(k, v)}"' for k, v in env.items()
        )
        return f"{assigns} && {command}"
    assigns = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())
    return f"env {assigns} sh -c {shlex.quote(command)}"


class MCPCodeSandboxBackend(_SandboxBase):
    """Wraps any DeepAgents ``SandboxBackendProtocol`` to inject live MCP bridge access."""

    virtual_api_path: str = _VIRTUAL_API_PATH
    virtual_search_prefix: str = "/mcp/search"

    def __init__(
        self,
        inner: Any,
        broker: MCPHostBroker,
        *,
        shell: str = "auto",
        host_override: str | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> None:
        self._inner = inner
        self._broker = broker
        self._shell = shell
        self._host_override = host_override
        self._extra_env = dict(extra_env) if extra_env else {}

    @property
    def id(self) -> str:
        inner_id = getattr(self._inner, "id", None)
        if isinstance(inner_id, str):
            return inner_id
        return f"mcp-code-{id(self):x}"

    def _inner_accepts_execute_timeout(self) -> bool:
        if _deepagents_execute_accepts_timeout is not None and _is_deepagents_backend(self._inner):
            return bool(_deepagents_execute_accepts_timeout(type(self._inner)))
        return _callable_accepts_kwarg(self._inner.execute, "timeout")

    def _build_grep_kwargs(
        self,
        method_name: str,
        *,
        max_count: int | None,
        ignore_case: bool,
    ) -> dict[str, Any]:
        if _deepagents_grep_call_kwargs is not None and _is_deepagents_backend(self._inner):
            return dict(
                _deepagents_grep_call_kwargs(
                    type(self._inner),
                    method_name,
                    max_count=max_count,
                    ignore_case=ignore_case,
                )
            )
        method = getattr(self._inner, method_name, None)
        kwargs: dict[str, Any] = {}
        if method is not None:
            if _callable_accepts_kwarg(method, "max_count"):
                kwargs["max_count"] = max_count
            if ignore_case and _callable_accepts_kwarg(method, "ignore_case"):
                kwargs["ignore_case"] = True
        return kwargs

    def _read_virtual_api(self, *, offset: int = 0, limit: int = 2000) -> Any:
        from mcp_code.render import render_registry_api

        rendered = render_registry_api(self._broker.registry, standalone=True)
        return _render_virtual_read(
            rendered,
            offset=offset,
            limit=limit,
            as_read_result=_is_deepagents_backend(self._inner),
        )

    def _read_virtual_search(self, file_path: str, *, offset: int = 0, limit: int = 2000) -> Any:
        from mcp_code.render import PythonClassRenderer
        from mcp_code.search import BM25ToolSearcher

        parsed = urlsplit(file_path)
        params = parse_qs(parsed.query)
        query = params.get("q", [""])[0]
        server = params.get("server", [None])[0]
        top_k = int(params.get("top_k", ["10"])[0])
        all_specs = []
        for name in [server] if server else self._broker.registry.names:
            all_specs.extend(self._broker.registry.connector(name).tools())
        matches = BM25ToolSearcher().search(all_specs, query, server=server, top_k=top_k)
        grouped: dict[str, list[Any]] = {}
        for m in matches:
            grouped.setdefault(m.spec.server, []).append(m.spec)
        rendered = PythonClassRenderer().render_tool_subset(grouped, standalone=True)
        return _render_virtual_read(
            rendered,
            offset=offset,
            limit=limit,
            as_read_result=_is_deepagents_backend(self._inner),
        )

    def _inject_local_backend_env(self) -> bool:
        """Inject bridge env directly into ``inner.env`` when wrapping a local backend.

        Avoids placing ``MCP_CODE_BRIDGE_TOKEN`` inside shell command strings/argv.
        Returns ``True`` if injected natively, ``False`` if command prefixing is needed.
        """
        if self._host_override is not None:
            return False
        inner_env = getattr(self._inner, "env", None)
        if not isinstance(inner_env, dict):
            return False
        bridge_env = self._broker.sandbox_env()
        inner_env.update(bridge_env)
        if self._extra_env:
            inner_env.update(self._extra_env)
        bin_dir = str(Path(sys.executable).parent)
        existing_path = inner_env.get("PATH") or inner_env.get("Path") or ""
        if bin_dir not in existing_path.split(os.pathsep):
            inner_env["PATH"] = (
                f"{bin_dir}{os.pathsep}{existing_path}" if existing_path else bin_dir
            )
        return True

    def _execute_env(self) -> dict[str, str]:
        env = self._broker.sandbox_env(host_override=self._host_override)
        if self._extra_env:
            env.update(self._extra_env)
        if self._host_override is None:
            resolved = (
                ("windows" if os.name == "nt" else "posix")
                if self._shell == "auto"
                else self._shell
            )
            bin_dir = str(Path(sys.executable).parent)
            if resolved == "windows":
                env["PATH"] = f"{bin_dir};%PATH%"
            else:
                existing = os.environ.get("PATH", "")
                env["PATH"] = f"{bin_dir}{os.pathsep}{existing}" if existing else bin_dir
        return env

    def _workspace_root(self) -> Path | None:
        for attr in ("cwd", "root_dir"):
            val = getattr(self._inner, attr, None)
            if isinstance(val, (str, Path)):
                return Path(val)
        return None

    def _prepare_command(self, command: str) -> str:
        resolved = (
            ("windows" if os.name == "nt" else "posix") if self._shell == "auto" else self._shell
        )
        normalized = (
            _normalize_windows_virtual_paths(command, self._workspace_root())
            if resolved == "windows" and self._host_override is None
            else command
        )
        if self._inject_local_backend_env():
            return normalized
        return _prefix_env_command(normalized, self._execute_env(), shell=self._shell)

    def execute(
        self,
        command: str,
        *args: Any,
        timeout: int | None = None,
        **kwargs: Any,
    ) -> Any:
        wrapped = self._prepare_command(command)
        call_kwargs = dict(kwargs)
        if timeout is not None and self._inner_accepts_execute_timeout():
            call_kwargs["timeout"] = timeout
        return self._inner.execute(wrapped, *args, **call_kwargs)

    async def aexecute(
        self,
        command: str,
        *args: Any,
        timeout: int | None = None,
        **kwargs: Any,
    ) -> Any:
        wrapped = self._prepare_command(command)
        inner_aexecute = getattr(self._inner, "aexecute", None)
        if inner_aexecute is not None:
            call_kwargs = dict(kwargs)
            if timeout is not None and _callable_accepts_kwarg(inner_aexecute, "timeout"):
                call_kwargs["timeout"] = timeout
            return await inner_aexecute(wrapped, *args, **call_kwargs)
        return await asyncio.to_thread(self.execute, command, *args, timeout=timeout, **kwargs)

    def ls(self, path: str) -> Any:
        return self._inner.ls(path)

    async def als(self, path: str) -> Any:
        inner_als = getattr(self._inner, "als", None)
        if inner_als is not None:
            return await inner_als(path)
        return await asyncio.to_thread(self.ls, path)

    def read(
        self,
        file_path: str,
        offset: int = 0,
        limit: int = 2000,
    ) -> Any:
        if file_path.rstrip("/") == self.virtual_api_path:
            return self._read_virtual_api(offset=offset, limit=limit)
        if file_path.startswith("/mcp/search"):
            return self._read_virtual_search(file_path, offset=offset, limit=limit)
        if _is_deepagents_backend(self._inner) or _callable_accepts_kwarg(
            self._inner.read, "offset"
        ):
            return self._inner.read(file_path, offset=offset, limit=limit)
        return self._inner.read(file_path)

    async def aread(
        self,
        file_path: str,
        offset: int = 0,
        limit: int = 2000,
    ) -> Any:
        if file_path.rstrip("/") == self.virtual_api_path:
            return self._read_virtual_api(offset=offset, limit=limit)
        if file_path.startswith("/mcp/search"):
            return self._read_virtual_search(file_path, offset=offset, limit=limit)
        inner_aread = getattr(self._inner, "aread", None)
        if inner_aread is not None:
            if _is_deepagents_backend(self._inner) or _callable_accepts_kwarg(
                inner_aread, "offset"
            ):
                return await inner_aread(file_path, offset=offset, limit=limit)
            return await inner_aread(file_path)
        return await asyncio.to_thread(self.read, file_path, offset, limit)

    def write(self, file_path: str, content: str) -> Any:
        return self._inner.write(file_path, content)

    async def awrite(self, file_path: str, content: str) -> Any:
        inner_awrite = getattr(self._inner, "awrite", None)
        if inner_awrite is not None:
            return await inner_awrite(file_path, content)
        return await asyncio.to_thread(self.write, file_path, content)

    def edit(
        self,
        file_path: str,
        old_string: str,
        new_string: str,
        replace_all: bool = False,
    ) -> Any:
        return self._inner.edit(file_path, old_string, new_string, replace_all=replace_all)

    async def aedit(
        self,
        file_path: str,
        old_string: str,
        new_string: str,
        replace_all: bool = False,
    ) -> Any:
        inner_aedit = getattr(self._inner, "aedit", None)
        if inner_aedit is not None:
            return await inner_aedit(file_path, old_string, new_string, replace_all=replace_all)
        return await asyncio.to_thread(self.edit, file_path, old_string, new_string, replace_all)

    def delete(self, file_path: str) -> Any:
        try:
            return self._inner.delete(file_path)
        except NotImplementedError:
            if _DeepAgentsDeleteResult is not None:
                return _DeepAgentsDeleteResult(
                    error=f"Error: deletion is not supported for '{file_path}'."
                )
            raise

    async def adelete(self, file_path: str) -> Any:
        try:
            inner_adelete = getattr(self._inner, "adelete", None)
            if inner_adelete is not None:
                return await inner_adelete(file_path)
            return await asyncio.to_thread(self.delete, file_path)
        except NotImplementedError:
            if _DeepAgentsDeleteResult is not None:
                return _DeepAgentsDeleteResult(
                    error=f"Error: deletion is not supported for '{file_path}'."
                )
            raise

    def grep(
        self,
        pattern: str,
        path: str | None = None,
        glob: str | None = None,
        *,
        max_count: int | None = None,
        ignore_case: bool = False,
    ) -> Any:
        call_kwargs = self._build_grep_kwargs("grep", max_count=max_count, ignore_case=ignore_case)
        result = self._inner.grep(pattern, path, glob, **call_kwargs)
        if _deepagents_apply_grep_max_count is not None and _is_deepagents_backend(self._inner):
            return _deepagents_apply_grep_max_count(result, max_count)
        return result

    async def agrep(
        self,
        pattern: str,
        path: str | None = None,
        glob: str | None = None,
        *,
        max_count: int | None = None,
        ignore_case: bool = False,
    ) -> Any:
        inner_agrep = getattr(self._inner, "agrep", None)
        if inner_agrep is not None:
            call_kwargs = self._build_grep_kwargs(
                "agrep", max_count=max_count, ignore_case=ignore_case
            )
            result = await inner_agrep(pattern, path, glob, **call_kwargs)
            if _deepagents_apply_grep_max_count is not None and _is_deepagents_backend(self._inner):
                return _deepagents_apply_grep_max_count(result, max_count)
            return result
        return await asyncio.to_thread(
            self.grep,
            pattern,
            path,
            glob,
            max_count=max_count,
            ignore_case=ignore_case,
        )

    def glob(self, pattern: str, path: str | None = None) -> Any:
        return self._inner.glob(pattern, path=path)

    async def aglob(self, pattern: str, path: str | None = None) -> Any:
        inner_aglob = getattr(self._inner, "aglob", None)
        if inner_aglob is not None:
            return await inner_aglob(pattern, path=path)
        return await asyncio.to_thread(self.glob, pattern, path)

    def upload_files(self, files: list[tuple[str, bytes]]) -> Any:
        return self._inner.upload_files(files)

    async def aupload_files(self, files: list[tuple[str, bytes]]) -> Any:
        inner_aupload = getattr(self._inner, "aupload_files", None)
        if inner_aupload is not None:
            return await inner_aupload(files)
        return await asyncio.to_thread(self.upload_files, files)

    def download_files(self, paths: list[str]) -> Any:
        return self._inner.download_files(paths)

    async def adownload_files(self, paths: list[str]) -> Any:
        inner_adownload = getattr(self._inner, "adownload_files", None)
        if inner_adownload is not None:
            return await inner_adownload(paths)
        return await asyncio.to_thread(self.download_files, paths)

    def __getattr__(self, item: str) -> Any:
        return getattr(self._inner, item)


class MCPCodeDeepAgent(BaseSDKIntegration):
    """LangChain ``deepagents`` integration wrapping ``SandboxBackendProtocol`` backends."""

    backend_wrapper_cls: type[MCPCodeSandboxBackend] = MCPCodeSandboxBackend

    def safe_shell_env(
        self,
        *,
        host_override: str | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> dict[str, str]:
        """Build a filtered environment dict suitable for ``LocalShellBackend(inherit_env=False)``.

        Includes :data:`DEFAULT_ENV_ALLOWLIST`, the active Python executable
        directory on ``PATH``, and this integration's broker bridge variables.
        """
        bin_dir = str(Path(sys.executable).parent)
        base = build_clean_env()
        existing_path = base.get("PATH") or base.get("Path") or ""
        if bin_dir not in existing_path.split(os.pathsep):
            base["PATH"] = f"{bin_dir}{os.pathsep}{existing_path}" if existing_path else bin_dir
        base.update(self.broker_env(host_override=host_override))
        for ext in self.runner.extensions:
            base.update(ext.sandbox_env(run_id="", host_override=host_override))
        if extra_env:
            base.update(extra_env)
        return base

    def wrap_backend(
        self,
        inner_backend: Any,
        *,
        shell: str = "auto",
        host_override: str | None = None,
    ) -> MCPCodeSandboxBackend:
        """Wrap any DeepAgents ``SandboxBackendProtocol`` (LocalShell, Docker, Modal, E2B)."""
        broker = self.runner.broker
        ext_env: dict[str, str] = {}
        for ext in self.runner.extensions:
            ext_env.update(ext.sandbox_env(run_id="", host_override=host_override))
        return self.backend_wrapper_cls(
            inner_backend,
            broker,
            shell=shell,
            host_override=host_override,
            extra_env=ext_env or None,
        )

    def system_prompt(
        self,
        base_prompt: str = "",
        *,
        include_api: bool | None = None,
    ) -> str:
        """Append MCP ``connect()`` instructions and live Python classes (or search guidance)."""
        should_include = (
            (not self._should_use_progressive_search()) if include_api is None else include_api
        )
        guidance = (
            "Connected MCP servers are remote services (NOT local files — do NOT search for them "
            "with `ls` or `glob`). To call them, write a Python script via `write_file` "
            "(e.g. `/run_mcp.py`) importing `from mcp_code import connect, ToolCaller`, "
            "call `server = connect('<server_name>')`, and run `python run_mcp.py` via `execute`.\n"
            f"(Full reference: `{self.backend_wrapper_cls.virtual_api_path}`; "
            f"search tools via `{self.backend_wrapper_cls.virtual_search_prefix}?q=<keywords>`.)"
        )
        prefix = f"{base_prompt.strip()}\n\n" if base_prompt.strip() else ""
        ext_docs = [doc.strip() for ext in self.runner.extensions if (doc := ext.prompt_docs())]
        ext_suffix = ("\n\n" + "\n\n".join(ext_docs)) if ext_docs else ""
        if should_include:
            rendered = self.runner.renderer.render_registry(self.registry, standalone=True)
            return f"{prefix}{guidance}\n\n```python\n{rendered}\n```{ext_suffix}"
        summary = self.runner.list_connectors()
        return f"{prefix}{guidance}\n\nConnected servers:\n{summary}{ext_suffix}"

    def tools(self, *, inline_api: bool | None = None) -> list[Any]:
        """Optional tool-based fallback when DeepAgents uses a non-shell ``StateBackend``."""
        effective_inline, single_tool = self._resolve_tool_mode(inline_api)
        return create_langgraph_tools(
            self.runner,
            return_command=False,
            inline_api=effective_inline,
            single_tool=single_tool,
        )
