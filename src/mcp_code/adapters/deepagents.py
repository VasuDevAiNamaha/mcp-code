"""LangChain DeepAgents adapter for ``mcp-code``.

Shares ``runner.scratch_dir`` with DeepAgents' filesystem workspace so any file
saved via ``caller.save_to_file(...)`` or evicted by :class:`ContextBudgetGuard`
is immediately readable by DeepAgents' native ``read_file`` / ``grep`` tools.

Requires ``pip install "mcp-code[deepagents]"``.
"""

from __future__ import annotations

from typing import Any

from mcp_code.adapters.langgraph import create_langgraph_tools
from mcp_code.runner import ScriptRunner

__all__ = ["create_deepagents_tools"]


def create_deepagents_tools(
    runner: ScriptRunner,
    *,
    inline_api: bool = False,
) -> list[Any]:
    """Return DeepAgents-ready tools backed by ``runner``.

    Uses ``response_format="content_and_artifact"`` so large payloads stay on
    disk under ``runner.scratch_dir`` while the agent receives compact previews
    and exact file paths.
    """
    return create_langgraph_tools(runner, return_command=False, inline_api=inline_api)
