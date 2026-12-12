"""A dedicated background event loop that owns every MCP session.

The official MCP SDK is fully async and its sessions are bound to the event
loop (and task) they were opened on. Agent-written scripts, however, are often
plain synchronous Python (``for r in caller: ...``). To support both styles
without event-loop mix-ups, *all* MCP I/O for a registry runs on one private
loop in a daemon thread:

* the sync API blocks on ``run(coro)``;
* the async API awaits ``arun(coro)``, which hops onto the same loop.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Coroutine
from concurrent.futures import Future
from typing import Any, TypeVar

from mcp_code.errors import MCPCodeError

T = TypeVar("T")


class LoopThread:
    """Owns a private asyncio loop running forever in a daemon thread."""

    def __init__(self, name: str = "mcp-code-loop") -> None:
        self._name = name
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is None or self._loop.is_closed():
                ready = threading.Event()
                loop = asyncio.new_event_loop()

                def _run() -> None:
                    asyncio.set_event_loop(loop)
                    loop.call_soon(ready.set)
                    loop.run_forever()

                self._thread = threading.Thread(target=_run, name=self._name, daemon=True)
                self._thread.start()
                ready.wait()
                self._loop = loop
            return self._loop

    def _in_loop_thread(self) -> bool:
        return self._thread is not None and threading.current_thread() is self._thread

    def submit(self, coro: Coroutine[Any, Any, T]) -> Future[T]:
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def run(self, coro: Coroutine[Any, Any, T], timeout: float | None = None) -> T:
        """Run ``coro`` on the owned loop and block until it finishes."""
        if self._in_loop_thread():
            coro.close()
            raise MCPCodeError(
                "Synchronous mcp-code call made from inside the mcp-code loop "
                "(e.g. from a middleware or transform). Use the async API there."
            )
        return self.submit(coro).result(timeout)

    async def arun(self, coro: Coroutine[Any, Any, T]) -> T:
        """Await ``coro`` on the owned loop from any other event loop."""
        if self._in_loop_thread():
            return await coro
        return await asyncio.wrap_future(self.submit(coro))

    def stop(self) -> None:
        with self._lock:
            loop, thread = self._loop, self._thread
            self._loop = self._thread = None
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(loop.stop)
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)
        if not loop.is_running():
            loop.close()
