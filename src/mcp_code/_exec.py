"""Lightweight script execution helper with last-expression capture."""

from __future__ import annotations

import ast
import contextlib
import sys
from typing import Any

from mcp_code.context import AgentContext
from mcp_code.types import ToolResult

__all__ = ["exec_script_source"]


class _TrackingStdout:
    """Forwards writes to the underlying stdout while tracking non-empty output."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.wrote_non_empty = False

    def write(self, s: str) -> int:
        if s and s.strip():
            self.wrote_non_empty = True
        return int(self._inner.write(s))

    def flush(self) -> None:
        self._inner.flush()

    def __getattr__(self, item: str) -> Any:
        return getattr(self._inner, item)


def exec_script_source(code: str, namespace: dict[str, Any], ctx: AgentContext) -> None:
    """Execute ``code`` in ``namespace`` with REPL-style last-expression capture.

    If the final top-level statement is a bare expression and the script neither
    calls ``ctx.return_result(...)`` nor prints to ``stdout``, its value is
    captured (unwrapping :class:`ToolResult` instances) and forwarded to
    ``ctx.return_result(...)``.
    """
    tree = ast.parse(code, "<mcp-code>", "exec")
    captured_expr = False
    if tree.body and isinstance(tree.body[-1], ast.Expr):
        last_expr = tree.body[-1]
        is_bare_docstring = isinstance(last_expr.value, ast.Constant) and isinstance(
            last_expr.value.value, str
        )
        if not is_bare_docstring:
            assign = ast.Assign(
                targets=[ast.Name(id="_mcp_code_last_expr_", ctx=ast.Store())],
                value=last_expr.value,
            )
            ast.copy_location(assign, last_expr)
            ast.fix_missing_locations(assign)
            tree.body[-1] = assign
            captured_expr = True

    compiled = compile(tree, "<mcp-code>", "exec")
    tracker = _TrackingStdout(sys.stdout)
    with contextlib.redirect_stdout(tracker):
        exec(compiled, namespace)  # noqa: S102

    if captured_expr and ctx.envelope.llm_content is None and not tracker.wrote_non_empty:
        val = namespace.get("_mcp_code_last_expr_")
        if val is not None:
            if isinstance(val, ToolResult):
                val = val.data if val.ok else {"ok": False, "error": val.error}
            ctx.return_result(val)
