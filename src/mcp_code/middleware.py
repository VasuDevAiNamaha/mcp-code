"""Composable middleware wrapped around every tool call.

A middleware is any async callable ``(request, call_next) -> ToolResult``.
Middlewares compose like an onion: the first one in the chain is the
outermost. They run on the registry's private event loop.

Write your own in a few lines::

    class Audit(Middleware):
        async def __call__(self, req, call_next):
            print("calling", req.server, req.tool)
            return await call_next(req)
"""

from __future__ import annotations

import asyncio
import fnmatch
import inspect
import json
import threading
import time
from abc import ABC, abstractmethod
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from mcp_code._json import dumps_bytes
from mcp_code.errors import PolicyViolation
from mcp_code.types import CallRequest, ToolCallRecord, ToolResult, to_snake

__all__ = [
    "BaseMiddleware",
    "CacheMiddleware",
    "CallNext",
    "DryRun",
    "FileSink",
    "FileWriter",
    "Middleware",
    "PolicyGate",
    "Retry",
    "Trace",
    "Transform",
    "build_chain",
    "register_file_writer",
    "unregister_file_writer",
]

CallNext = Callable[[CallRequest], Awaitable[ToolResult]]


@runtime_checkable
class Middleware(Protocol):
    """Callable interceptor around an MCP tool call."""

    async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult:
        """Intercept ``request`` and delegate to ``call_next``."""


class BaseMiddleware(ABC):
    """Base class for user-defined middlewares."""

    @abstractmethod
    async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult:
        """Intercept ``request`` and delegate to ``call_next``."""
        raise NotImplementedError


def build_chain(middlewares: Sequence[Middleware], terminal: CallNext) -> CallNext:
    """Fold ``middlewares`` around ``terminal`` (first middleware = outermost)."""
    handler = terminal
    for mw in reversed(middlewares):

        def _bind(m: Middleware, nxt: CallNext) -> CallNext:
            async def _call(req: CallRequest) -> ToolResult:
                return await m(req, nxt)

            return _call

        handler = _bind(mw, handler)
    return handler


# --------------------------------------------------------------------------- built-ins
@dataclass(frozen=True)
class Retry:
    """Retry failed calls with exponential backoff."""

    attempts: int = 3
    backoff: float = 0.5
    max_backoff: float = 10.0

    async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult:
        delay = self.backoff
        result = await call_next(request)
        for attempt in range(1, max(self.attempts, 1)):
            if result.ok:
                break
            await asyncio.sleep(delay)
            delay = min(delay * 2, self.max_backoff)
            result = (await call_next(request)).with_meta(attempt=attempt + 1)
        return result


FileWriter = Callable[[Path, ToolResult[Any], bool], None]

_FILE_WRITER_LOCK = threading.RLock()
_FILE_WRITERS: dict[str, FileWriter] = {}


def register_file_writer(fmt: str, writer: FileWriter) -> None:
    """Register a custom :class:`FileSink` format writer (e.g. ``'parquet'``, ``'arrow'``)."""
    key = fmt.strip().lower()
    if not key:
        raise ValueError("File writer format name must be non-empty")
    with _FILE_WRITER_LOCK:
        _FILE_WRITERS[key] = writer


def unregister_file_writer(fmt: str) -> None:
    """Remove a previously registered custom :class:`FileSink` format writer."""
    with _FILE_WRITER_LOCK:
        _FILE_WRITERS.pop(fmt.strip().lower(), None)


@dataclass(frozen=True)
class FileSink:
    """Write the result's data to a file and record the path in ``result.meta["path"]``.

    The file is written only for successful calls. Built-in ``format`` values:

    * ``"json"``  - ``json.dump(data)`` (pretty-printed)
    * ``"jsonl"`` - one JSON document per line; lists are expanded, appends when
      ``append=True`` (great for scrape/batch loops)
    * ``"text"``  - the raw text content

    Custom formats (e.g. ``"parquet"``) can be added via :func:`register_file_writer`.
    """

    path: str | Path
    format: str = "json"
    append: bool = False

    async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult:
        result = await call_next(request)
        if not result.ok:
            return result
        path = Path(self.path)
        await asyncio.to_thread(self._write, path, result)
        return result.with_meta(path=str(path))

    def _write(self, path: Path, result: ToolResult) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fmt = self.format.strip().lower()
        with _FILE_WRITER_LOCK:
            custom_writer = _FILE_WRITERS.get(fmt)
        if custom_writer is not None:
            custom_writer(path, result, self.append)
            return
        if fmt == "text":
            content = result.text if result.text else _dumps(result.data)
            mode = "a" if self.append else "w"
            with path.open(mode, encoding="utf-8") as f:
                f.write(content if not self.append else content + "\n")
        elif fmt == "jsonl":
            rows: Iterable[Any] = result.data if isinstance(result.data, list) else [result.data]
            with path.open("ab" if self.append else "wb") as f:
                for row in rows:
                    f.write(dumps_bytes(row))
                    f.write(b"\n")
        elif fmt == "json":
            path.write_text(_dumps(result.data, indent=2), encoding="utf-8")
        else:
            raise ValueError(
                f"Unsupported FileSink format {self.format!r}. "
                "Use 'json', 'jsonl', 'text', or register a writer via register_file_writer()."
            )


def _dumps(data: Any, indent: int | None = None) -> str:
    if isinstance(data, str):
        return data
    return json.dumps(data, default=str, ensure_ascii=False, indent=indent)


@dataclass(frozen=True)
class Transform:
    """Post-process successful results: ``result.data = fn(result.data)``.

    ``fn`` may be sync or async.
    """

    fn: Callable[[Any], Any]

    async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult:
        result = await call_next(request)
        if not result.ok:
            return result
        value = self.fn(result.data)
        if inspect.isawaitable(value):
            value = await value
        return result.with_data(value)


@dataclass
class Trace:
    """Record every call (arguments, outcome, duration) into ``records``."""

    records: list[ToolCallRecord] = field(default_factory=list)

    async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult:
        start = time.perf_counter()
        try:
            result = await call_next(request)
        except Exception as exc:
            self.records.append(
                ToolCallRecord(
                    server=request.server,
                    tool=request.tool,
                    arguments=dict(request.arguments),
                    ok=False,
                    duration_ms=(time.perf_counter() - start) * 1000,
                    error=f"{type(exc).__name__}: {exc}",
                    dry_run=False,
                    run_id=request.run_id,
                )
            )
            raise
        self.records.append(
            ToolCallRecord(
                server=request.server,
                tool=request.tool,
                arguments=dict(request.arguments),
                ok=result.ok,
                duration_ms=(time.perf_counter() - start) * 1000,
                error=result.error,
                dry_run=bool(result.meta.get("dry_run")),
                run_id=request.run_id,
            )
        )
        return result


@dataclass(frozen=True)
class DryRun:
    """Do not execute; return a preview of the call that *would* happen.

    With ``mutating_only=True`` (default), tools annotated ``readOnlyHint=True``
    still execute so scripts can read real data while writes are only previewed.
    """

    mutating_only: bool = True

    async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult:
        spec = request.spec
        if self.mutating_only and spec is not None and spec.read_only:
            return await call_next(request)
        return ToolResult(
            server=request.server,
            tool=request.tool,
            ok=True,
            data={"dry_run": True, "tool": request.tool, "arguments": dict(request.arguments)},
            meta={"dry_run": True},
        )


class CacheMiddleware:
    """In-memory LRU + TTL cache for read-only MCP tool calls.

    Designed for host-side ``MCPHostBroker`` sessions so multi-turn agent scripts
    do not redundantly re-fetch large read-only payloads (e.g. multi-MB logs or
    database schemas) across fresh sandbox subprocess invocations.

    * Only caches successful (``result.ok``) responses.
    * When ``read_only_only=True`` (default), only tools annotated
      ``readOnlyHint=True`` are cached.
    * When ``invalidate_on_write=True`` (default), any non-read-only call to a
      server automatically invalidates cached entries for that server.
    """

    def __init__(
        self,
        *,
        ttl_seconds: float | None = 300.0,
        max_entries: int = 128,
        read_only_only: bool = True,
        invalidate_on_write: bool = True,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max(1, max_entries)
        self.read_only_only = read_only_only
        self.invalidate_on_write = invalidate_on_write
        self._store: OrderedDict[tuple[str, str, str], tuple[float, ToolResult]] = OrderedDict()
        self._lock = asyncio.Lock()
        self.hits = 0
        self.misses = 0

    def _make_key(self, request: CallRequest) -> tuple[str, str, str]:
        args_key = json.dumps(dict(request.arguments), sort_keys=True, default=str)
        return (request.server, request.tool, args_key)

    def clear(self, *, server: str | None = None) -> None:
        if server is None:
            self._store.clear()
            return
        for key in [k for k in self._store if k[0] == server]:
            self._store.pop(key, None)

    async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult:
        is_read_only = bool(request.spec is not None and request.spec.read_only)
        is_explicit_write = request.spec is not None and request.spec.read_only is False
        should_invalidate = self.invalidate_on_write and not is_read_only
        cacheable = is_read_only or (
            not self.read_only_only and not (is_explicit_write and self.invalidate_on_write)
        )

        key = self._make_key(request) if cacheable else None
        if cacheable and key is not None:
            now = time.monotonic()
            async with self._lock:
                entry = self._store.get(key)
                if entry is not None:
                    ts, cached_res = entry
                    if self.ttl_seconds is None or (now - ts) <= self.ttl_seconds:
                        self._store.move_to_end(key)
                        self.hits += 1
                        return cached_res.with_meta(cached=True)
                    self._store.pop(key, None)
                self.misses += 1

        result = await call_next(request)

        if should_invalidate:
            async with self._lock:
                self.clear(server=request.server)

        if result.ok and cacheable and key is not None:
            async with self._lock:
                self._store[key] = (time.monotonic(), result)
                self._store.move_to_end(key)
                while len(self._store) > self.max_entries:
                    self._store.popitem(last=False)
        return result


class PolicyGate:
    """Guard rails for agent-written loops.

    * ``max_calls`` - total calls allowed through this gate.
    * ``max_writes`` - calls to tools *not* annotated ``readOnlyHint=True``.
    * ``allow_destructive`` - when False, tools annotated ``destructiveHint=True``
      are blocked.
    * ``allow`` / ``deny`` - explicit tool-name allow/deny lists.

    Violations raise :class:`~mcp_code.errors.PolicyViolation` (``on_violation="raise"``)
    or return a failed result (``"fail"``).
    """

    def __init__(
        self,
        *,
        max_calls: int | None = None,
        max_writes: int | None = None,
        allow_destructive: bool = True,
        allow: Iterable[str] | None = None,
        deny: Iterable[str] | None = None,
        on_violation: Literal["raise", "fail"] = "raise",
    ) -> None:
        self.max_calls = max_calls
        self.max_writes = max_writes
        self.allow_destructive = allow_destructive
        self.allow = set(allow) if allow is not None else None
        self.deny = set(deny or ())
        self.on_violation = on_violation
        self.calls = 0
        self.writes = 0
        self._lock = asyncio.Lock()

    @classmethod
    def safe_default(cls, *, max_calls: int = 50, max_writes: int = 5) -> PolicyGate:
        """Sensible agent preset: bounded calls/writes, destructive tools blocked."""
        return cls(max_calls=max_calls, max_writes=max_writes, allow_destructive=False)

    @classmethod
    def read_only(cls, *, max_calls: int = 50) -> PolicyGate:
        """Strict read-only preset: only tools annotated ``readOnlyHint=True`` may run."""
        return cls(max_calls=max_calls, max_writes=0, allow_destructive=False)

    @classmethod
    def unrestricted(cls) -> PolicyGate:
        """No call, write, or destructive limits."""
        return cls()

    def reset(self) -> None:
        """Reset call and write counters (useful across independent runs)."""
        self.calls = 0
        self.writes = 0

    @staticmethod
    def _matches(server: str, tool: str, patterns: set[str]) -> bool:
        """Match raw name, ``snake_case`` name, ``server.tool``, and glob patterns."""
        snake = to_snake(tool)
        candidates = (
            tool,
            snake,
            f"{server}.{tool}",
            f"{server}.{snake}",
        )
        for pat in patterns:
            if pat in candidates:
                return True
            if any(ch in pat for ch in "*?["):
                if any(fnmatch.fnmatchcase(c, pat) for c in candidates):
                    return True
                continue
            if "." in pat:
                pat_srv, pat_tool = pat.split(".", 1)
                if pat_srv == server and to_snake(pat_tool) == snake:
                    return True
            elif to_snake(pat) == snake:
                return True
        return False

    def check(self, request: CallRequest) -> str | None:
        """Return a denial reason string, or ``None`` if allowed. Override in subclasses."""
        spec = request.spec
        if self.deny and self._matches(request.server, request.tool, self.deny):
            return f"tool {request.server}.{request.tool!r} is denied by policy"
        if self.allow is not None and not self._matches(request.server, request.tool, self.allow):
            return f"tool {request.server}.{request.tool!r} is not in the allow-list"
        if not self.allow_destructive and spec is not None and spec.destructive:
            return f"tool {request.tool!r} is destructive and destructive tools are disabled"
        if self.max_calls is not None and self.calls >= self.max_calls:
            return f"call budget exhausted ({self.max_calls} calls)"
        is_write = not (spec is not None and spec.read_only)
        if is_write and self.max_writes is not None and self.writes >= self.max_writes:
            return f"write budget exhausted ({self.max_writes} non-read-only calls)"
        return None

    async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult:
        async with self._lock:
            reason = self.check(request)
            if reason is None:
                self.calls += 1
                if not (request.spec is not None and request.spec.read_only):
                    self.writes += 1
        if reason is not None:
            if self.on_violation == "raise":
                raise PolicyViolation(f"{request.server}.{request.tool}: {reason}")
            return ToolResult.failure(request.server, request.tool, f"PolicyViolation: {reason}")
        return await call_next(request)
