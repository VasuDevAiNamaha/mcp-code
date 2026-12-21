"""Shared extensible base class for all agent-SDK integrations."""

from __future__ import annotations

import os
import weakref
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Any, ClassVar

if TYPE_CHECKING:
    from typing_extensions import Self

from mcp_code.envelope import ContextBudgetGuard, ExecutionEnvelope
from mcp_code.extensions import RuntimeExtension, load_extensions_from_config
from mcp_code.middleware import CacheMiddleware, Middleware, PolicyGate
from mcp_code.registry import MCPRegistry
from mcp_code.render import PythonClassRenderer
from mcp_code.runner import ScriptRunner
from mcp_code.sandbox import MontySandbox, Sandbox, SubprocessSandbox
from mcp_code.search import ToolSearcher
from mcp_code.types import ToolCallRecord

__all__ = ["BaseSDKIntegration"]

_PREBOUND_SCOPE_NOTE = (
    "Runtime scope: all listed connector instances, `scratch_dir` (`pathlib.Path`), "
    "`ToolCaller`, and `ctx` are already pre-bound in scope — DO NOT `import` them "
    "(only use `from mcp_code import connect` when running standalone scripts outside "
    "`run_mcp_code`). Each `run_mcp_code` invocation runs in a fresh Python process, "
    "so combine dependent steps in one script (or persist small state via `ctx.set_state`). "
    "Always invoke the execution tool rather than returning unexecuted code."
)
_PROGRESSIVE_SEARCH_NOTE = (
    "Discovery: use `search_mcp_tools(query)` (or `list_mcp_connectors` / "
    "`inspect_mcp_connector`) to inspect relevant methods before calling `run_mcp_code`."
)
_MONTY_RUNTIME_NOTE = (
    "Sandbox runtime: pure-Python Monty VM (no file I/O, network, or third-party imports; "
    "use built-in Python types and pre-bound connectors directly)."
)


class BaseSDKIntegration:
    """DRY base class owning broker, sandbox, policy, trace, and prompt rendering.

    Subclass this to integrate ``mcp-code`` with **any** agent SDK (PydanticAI,
    OpenAI Agents SDK, AutoGen, LlamaIndex, or an in-house loop) in ~15 lines::

        class MCPCodePydanticAI(BaseSDKIntegration):
            def tools(self): ...

    Supports 1-line setup with sensible defaults::

        with MCPCodeLangGraph.from_config("mcp.json") as mcp_lg:
            ...
    """

    DEFAULT_INLINE_THRESHOLD: ClassVar[int] = 30

    def __init__(
        self,
        registry: MCPRegistry,
        *,
        sandbox: Sandbox | None = None,
        broker_host: str | None = None,
        broker_unix_socket: str | Path | None = None,
        scratch_dir: str | Path | None = None,
        policy: PolicyGate | None = None,
        cache: CacheMiddleware | bool = True,
        guard: ContextBudgetGuard | None = None,
        renderer: PythonClassRenderer | None = None,
        searcher: ToolSearcher | None = None,
        extra_middlewares: Sequence[Middleware] = (),
        extensions: Sequence[RuntimeExtension] = (),
        max_context_chars: int = 16_000,
        evict_stderr: bool = True,
        retain_evicted_stderr: bool = True,
        timeout_seconds: float = 30.0,
        inline_threshold: int | None = DEFAULT_INLINE_THRESHOLD,
        owns_registry: bool = False,
    ) -> None:
        self.registry = registry
        self._owns_registry = owns_registry
        self._inline_threshold = inline_threshold
        self._api_inlined_in_tools = False
        self._api_in_system_prompt = False
        self._registry_finalizer: weakref.finalize[Any, Any] | None = (
            weakref.finalize(self, registry.close) if owns_registry else None
        )
        self.runner = ScriptRunner(
            registry,
            sandbox=sandbox if sandbox is not None else self.default_sandbox(),
            broker_host=broker_host,
            broker_unix_socket=broker_unix_socket,
            scratch_dir=scratch_dir,
            policy=policy if policy is not None else self.default_policy(),
            cache=cache,
            guard=guard,
            renderer=renderer,
            searcher=searcher,
            extra_middlewares=extra_middlewares,
            extensions=extensions,
            max_context_chars=max_context_chars,
            evict_stderr=evict_stderr,
            retain_evicted_stderr=retain_evicted_stderr,
            timeout_seconds=timeout_seconds,
        )

    @classmethod
    def default_sandbox(cls) -> Sandbox:
        """Default sandbox for SDK integrations. Override in subclasses to change."""
        return SubprocessSandbox()

    @classmethod
    def default_policy(cls) -> PolicyGate:
        """Default safety policy (bounded calls/writes, destructive blocked)."""
        return PolicyGate.safe_default()

    @classmethod
    def from_config(
        cls,
        source: str | os.PathLike[str] | Mapping[str, Any],
        *,
        sandbox: Sandbox | None = None,
        scratch_dir: str | Path | None = None,
        policy: PolicyGate | None = None,
        cache: CacheMiddleware | bool = True,
        extensions: Sequence[RuntimeExtension] = (),
        max_context_chars: int = 16_000,
        timeout_seconds: float = 30.0,
        inline_threshold: int | None = DEFAULT_INLINE_THRESHOLD,
    ) -> Self:
        """1-line factory: loads ``mcp.json`` (including optional ``extensions``)."""
        config_extensions = load_extensions_from_config(source)
        merged_extensions = (*config_extensions, *extensions)
        registry = MCPRegistry.from_config(source)
        return cls(
            registry,
            sandbox=sandbox,
            scratch_dir=scratch_dir,
            policy=policy,
            cache=cache,
            extensions=merged_extensions,
            max_context_chars=max_context_chars,
            timeout_seconds=timeout_seconds,
            inline_threshold=inline_threshold,
            owns_registry=True,
        )

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> Self:
        self.runner.start()
        return self

    def close(self) -> None:
        if self._registry_finalizer is not None:
            self._registry_finalizer.detach()
            self._registry_finalizer = None
        try:
            self.runner.close()
        finally:
            if self._owns_registry:
                self.registry.close()

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    # ------------------------------------------------------------------ shared helpers
    @property
    def trace(self) -> list[ToolCallRecord]:
        """Authoritative host-side audit trail of every MCP call made by the agent."""
        return list(self.runner.broker.trace.records)

    def broker_env(self, *, host_override: str | None = None) -> dict[str, str]:
        """Return bridge URL and bearer token environment variables for external sandboxes."""
        return self.runner.broker.sandbox_env(host_override=host_override)

    def _should_use_progressive_search(self) -> bool:
        return (
            self._inline_threshold is not None
            and self.runner.total_tool_count() > self._inline_threshold
        )

    def _resolve_tool_mode(self, inline_api: bool | None) -> tuple[bool, bool]:
        """Resolve ``(effective_inline_api, single_tool)`` and record prompt-dedup state."""
        if inline_api is None:
            if self._should_use_progressive_search():
                return False, False
            if self._api_in_system_prompt:
                return False, True
            self._api_inlined_in_tools = True
            return True, False
        if inline_api:
            self._api_inlined_in_tools = True
        return inline_api, False

    def search_tools(
        self,
        query: str,
        *,
        server: str | None = None,
        top_k: int = 10,
        read_only_only: bool = False,
    ) -> str:
        """Search connected MCP tools by keyword/BM25 or ``regex:``."""
        return self.runner.search_tools(
            query, server=server, top_k=top_k, read_only_only=read_only_only
        )

    def render_api(self, *, connectors: Sequence[str] | None = None) -> str:
        """Render connected MCP servers as live Python class definitions."""
        return self.runner.render_api(connectors=connectors)

    def run(self, code: str) -> ExecutionEnvelope:
        """Execute a Python snippet directly through this integration's runner."""
        return self.runner.run(code)

    def build_prompt(
        self,
        base: str,
        header: str,
        *,
        include_api: bool | None = None,
    ) -> str:
        """Compose base instructions with live Python classes (deduplicating when in tools)."""
        should_include = (not self._api_inlined_in_tools) if include_api is None else include_api
        notes: list[str] = [_PREBOUND_SCOPE_NOTE]
        if isinstance(self.runner.sandbox, MontySandbox):
            notes.append(_MONTY_RUNTIME_NOTE)
        if not should_include and not self._api_inlined_in_tools:
            notes.append(_PROGRESSIVE_SEARCH_NOTE)
        ext_docs = [doc.strip() for ext in self.runner.extensions if (doc := ext.prompt_docs())]
        notes_block = "\n".join(notes)
        if should_include:
            self._api_in_system_prompt = True
            api = self.render_api()
            block = f"{header.rstrip()}\n\n{notes_block}\n\n```python\n{api}\n```"
        else:
            block = f"{header.rstrip()}\n\n{notes_block}"
        if ext_docs:
            block = f"{block}\n\n" + "\n\n".join(ext_docs)
        return f"{base.rstrip()}\n\n{block}" if base.strip() else block
