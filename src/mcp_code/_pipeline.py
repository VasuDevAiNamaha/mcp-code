"""Shared fluent middleware-pipeline mixin for :class:`Connector` and :class:`ToolCaller`."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from typing_extensions import Self

from mcp_code.middleware import DryRun, FileSink, Middleware, PolicyGate, Retry, Trace, Transform

__all__ = ["ErrorPolicy", "FileFormat", "PipelineMixin"]

ErrorPolicy = Literal["raise", "collect"]
FileFormat = Literal["json", "jsonl", "text"]


class PipelineMixin(ABC):
    """Fluent middleware-pipeline builder shared by :class:`Connector` and :class:`ToolCaller`.

    Each modifier returns a cloned instance of ``type(self)`` via
    :meth:`_with_pipeline`, preserving subclass types across chained calls.
    """

    _middlewares: tuple[Middleware, ...]
    _on_error: ErrorPolicy

    @abstractmethod
    def _with_pipeline(
        self,
        *,
        middlewares: tuple[Middleware, ...] | None = None,
        on_error: ErrorPolicy | None = None,
    ) -> Self:
        raise NotImplementedError

    def use(self, *middlewares: Middleware) -> Self:
        """Return a new instance with ``middlewares`` appended."""
        return self._with_pipeline(middlewares=(*self._middlewares, *middlewares))

    def save_to_file(
        self,
        path: str | Path,
        *,
        format: FileFormat = "json",
        append: bool = False,
    ) -> Self:
        """Write successful tool results to ``path`` (sets ``result.meta['path']``)."""
        return self.use(FileSink(path=path, format=format, append=append))

    def retry(
        self,
        attempts: int = 3,
        *,
        backoff: float = 0.5,
        max_backoff: float = 10.0,
    ) -> Self:
        """Retry failed calls with exponential backoff."""
        return self.use(Retry(attempts=attempts, backoff=backoff, max_backoff=max_backoff))

    def transform(self, fn: Callable[[Any], Any]) -> Self:
        """Post-process ``result.data`` for every successful call."""
        return self.use(Transform(fn=fn))

    def dry_run(self, *, mutating_only: bool = True) -> Self:
        """Preview calls without executing them (by default, read-only tools still run)."""
        return self.use(DryRun(mutating_only=mutating_only))

    def with_policy(self, gate: PolicyGate) -> Self:
        """Attach a :class:`~mcp_code.middleware.PolicyGate`."""
        return self.use(gate)

    def with_trace(self, trace: Trace) -> Self:
        """Record every call into ``trace.records``."""
        return self.use(trace)

    def on_error(self, policy: ErrorPolicy) -> Self:
        """Choose whether failed calls ``'raise'`` :class:`ToolCallError` or ``'collect'``."""
        return self._with_pipeline(on_error=policy)
