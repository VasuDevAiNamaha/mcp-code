"""Google ADK adapter for ``mcp-code``.

Maps :class:`~mcp_code.ExecutionEnvelope` onto Google ADK's native primitives:

* ``tool_context.save_artifact(...)`` <- off-context :class:`~mcp_code.ArtifactRef` files
* ``tool_context.state``              <- ``envelope.state_updates``
* ``tool_context.actions.skip_summarization`` <- ``ControlSignal("skip_summarization")``
* return dict                         <- compact, budget-guarded ``envelope.to_llm_dict()``

Requires ``pip install "mcp-code[google-adk]"`` when used inside a live ADK runner.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mcp_code.runner import ScriptRunner

__all__ = ["create_adk_tools"]


def create_adk_tools(
    runner: ScriptRunner,
    *,
    inline_api: bool = False,
) -> list[Callable[..., Any]]:
    """Return Google ADK-compatible tool functions backed by ``runner``.

    When ``inline_api=True``, embeds the live Python class definitions directly
    into ``run_mcp_code.__doc__`` and returns only ``[run_mcp_code]``.
    """

    def list_mcp_connectors() -> str:
        """List all connected MCP servers and a brief preview of their methods."""
        return runner.list_connectors()

    def inspect_mcp_connector(connector_name: str) -> str:
        """Inspect Python method signatures for one MCP connector before writing code."""
        return runner.inspect_connector(connector_name)

    async def run_mcp_code(code: str, tool_context: Any = None) -> dict[str, Any]:
        """Run Python code with MCP connectors, ToolCaller, and ctx pre-bound."""
        env = runner.run(code)
        saved_artifacts: list[dict[str, Any]] = []

        if tool_context is not None:
            # 1. Persist off-context files into ADK ArtifactService when available
            save_artifact = getattr(tool_context, "save_artifact", None)
            if callable(save_artifact) and env.artifacts:
                for art in env.artifacts:
                    art_path = Path(art.path)
                    data_bytes = await asyncio.to_thread(_read_bytes_if_exists, art_path)
                    if data_bytes is None:
                        continue
                    part: Any = data_bytes
                    try:
                        from google.genai import types as genai_types  # type: ignore[import-not-found]

                        part = genai_types.Part.from_bytes(data=data_bytes, mime_type=art.mime_type)
                    except ImportError:
                        part = {"data": data_bytes, "mime_type": art.mime_type}
                    version = await save_artifact(filename=art.name, artifact=part)
                    saved_artifacts.append({"name": art.name, "version": version, "path": art.path})

            # 2. Sync cross-turn state
            state = getattr(tool_context, "state", None)
            if state is not None and env.state_updates:
                state.update(env.state_updates)

            # 3. Honour skip_summarization control hint
            actions = getattr(tool_context, "actions", None)
            if (
                actions is not None
                and env.control is not None
                and env.control.type == "skip_summarization"
            ):
                actions.skip_summarization = True

        out = env.to_llm_dict()
        if saved_artifacts:
            out["adk_artifacts"] = saved_artifacts
        return out

    if inline_api:
        run_mcp_code.__doc__ = (
            "Run Python code with connected MCP classes, ToolCaller, and ctx pre-bound.\n\n"
            f"Connected MCP Python API:\n```python\n{runner.render_api()}\n```"
        )
        return [run_mcp_code]
    return [list_mcp_connectors, inspect_mcp_connector, run_mcp_code]


def _read_bytes_if_exists(path: Path) -> bytes | None:
    if not path.exists():
        return None
    return path.read_bytes()
