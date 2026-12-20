"""Google ADK integration for ``mcp-code``.

Provides :class:`MCPCodeADK` with both:
1. Native ADK ``BaseCodeExecutor`` (``mcp_adk.code_executor()``) for ``LlmAgent``.
2. ADK function tools (``mcp_adk.tools(inline_api=True)``) mapping onto
   ``tool_context.save_artifact()``, ``tool_context.state``, and ``skip_summarization``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mcp_code._env import resolve_contained_path
from mcp_code.adapters.base import BaseSDKIntegration
from mcp_code.runner import ScriptRunner

__all__ = ["MCPCodeADK", "create_adk_tools"]

DEFAULT_MAX_ARTIFACT_BYTES = 10 * 1024 * 1024  # 10 MiB safety cap on host artifact reads


@dataclass
class _FallbackCodeExecutionResult:
    """Matches Google ADK's ``CodeExecutionResult`` shape when ``google-adk`` is not installed."""

    stdout: str = ""
    stderr: str = ""
    output_files: list[dict[str, Any]] = field(default_factory=list)


def _safe_read_artifact_bytes(
    path: str | Path,
    scratch_dir: Path,
    *,
    max_bytes: int = DEFAULT_MAX_ARTIFACT_BYTES,
) -> bytes | None:
    """Read artifact bytes strictly inside ``scratch_dir`` up to ``max_bytes``."""
    try:
        safe_path = resolve_contained_path(path, scratch_dir)
    except ValueError:
        return None
    if not safe_path.is_file():
        return None
    try:
        if safe_path.stat().st_size > max_bytes:
            return None
        return safe_path.read_bytes()
    except OSError:
        return None


class MCPCodeADK(BaseSDKIntegration):
    """First-class Google ADK integration (``LlmAgent(code_executor=...)`` + ``tools``).

    Usage::

        with MCPCodeADK.from_config("mcp.json") as mcp_adk:
            agent = LlmAgent(
                name="ops_agent",
                model="gemini-2.5-flash",
                instruction=mcp_adk.instruction("Triage Sprint 14 blockers."),
                code_executor=mcp_adk.code_executor(),
            )
    """

    def instruction(
        self,
        base_instruction: str = "",
        *,
        include_api: bool | None = None,
    ) -> str:
        """Append MCP coding instructions (and Python classes unless already in ``tools()``)."""
        if include_api is None and self._should_use_progressive_search():
            include_api = False
        return self.build_prompt(
            base_instruction,
            "Write Python code blocks using the pre-bound MCP connector classes below "
            "(or `from mcp_code import connect`). Call `ctx.return_result(...)` for the final "
            "answer and `ctx.register_artifact(name, path)` for large files.",
            include_api=include_api,
        )

    def tools(
        self,
        *,
        inline_api: bool | None = None,
        max_artifact_bytes: int = DEFAULT_MAX_ARTIFACT_BYTES,
    ) -> list[Callable[..., Any]]:
        """Return ADK-compatible async tool functions backed by this integration."""
        if inline_api is None:
            if self._should_use_progressive_search():
                return create_adk_tools(
                    self.runner, inline_api=False, max_artifact_bytes=max_artifact_bytes
                )
            if self._api_in_system_prompt:
                return create_adk_tools(
                    self.runner,
                    inline_api=False,
                    single_tool=True,
                    max_artifact_bytes=max_artifact_bytes,
                )
            self._api_inlined_in_tools = True
            return create_adk_tools(
                self.runner, inline_api=True, max_artifact_bytes=max_artifact_bytes
            )
        if inline_api:
            self._api_inlined_in_tools = True
        return create_adk_tools(
            self.runner, inline_api=inline_api, max_artifact_bytes=max_artifact_bytes
        )

    def code_executor(self, *, max_artifact_bytes: int = DEFAULT_MAX_ARTIFACT_BYTES) -> Any:
        """Return a Google ADK ``BaseCodeExecutor`` subclass wired to ``self.runner``."""
        runner = self.runner

        def _exec_impl(invocation_context: Any, code_execution_input: Any) -> Any:
            code = getattr(code_execution_input, "code", str(code_execution_input))
            env = runner.run(code)

            session = getattr(invocation_context, "session", None)
            state = getattr(session, "state", None)
            if state is not None and env.state_updates:
                state.update(env.state_updates)

            stdout = env.to_llm_text() if env.llm_content is not None else env.stdout
            stderr = env.stderr

            try:
                from google.adk.code_executors.code_execution_utils import (
                    CodeExecutionResult,
                    File,
                )

                out_files = []
                for art in env.artifacts:
                    data = _safe_read_artifact_bytes(
                        art.path, runner.scratch_dir, max_bytes=max_artifact_bytes
                    )
                    if data is not None:
                        out_files.append(File(name=art.name, content=data, mime_type=art.mime_type))
                return CodeExecutionResult(stdout=stdout, stderr=stderr, output_files=out_files)
            except ImportError:
                return _FallbackCodeExecutionResult(
                    stdout=stdout,
                    stderr=stderr,
                    output_files=[a.to_dict() for a in env.artifacts],
                )

        try:
            from google.adk.code_executors import BaseCodeExecutor

            class MCPADKCodeExecutor(BaseCodeExecutor):  # type: ignore[misc]
                def execute_code(
                    self,
                    invocation_context: Any,
                    code_execution_input: Any,
                ) -> Any:
                    return _exec_impl(invocation_context, code_execution_input)

            return MCPADKCodeExecutor()
        except ImportError:

            class _StandaloneADKExecutor:
                def execute_code(
                    self,
                    invocation_context: Any,
                    code_execution_input: Any,
                ) -> Any:
                    return _exec_impl(invocation_context, code_execution_input)

            return _StandaloneADKExecutor()


def create_adk_tools(
    runner: ScriptRunner,
    *,
    inline_api: bool = False,
    single_tool: bool = False,
    max_artifact_bytes: int = DEFAULT_MAX_ARTIFACT_BYTES,
) -> list[Callable[..., Any]]:
    """Return Google ADK-compatible tool functions backed by ``runner``."""

    def list_mcp_connectors() -> str:
        """List all connected MCP servers and a brief preview of their methods."""
        return runner.list_connectors()

    def search_mcp_tools(
        query: str,
        server: str | None = None,
        top_k: int = 10,
        read_only_only: bool = False,
    ) -> str:
        """Search connected MCP tools by keyword or 'regex:<pattern>' and return top matches."""
        return runner.search_tools(query, server=server, top_k=top_k, read_only_only=read_only_only)

    def inspect_mcp_connector(
        connector_name: str,
        pattern: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> str:
        """Inspect Python method signatures for one MCP connector before writing code."""
        return runner.inspect_connector(connector_name, pattern=pattern, offset=offset, limit=limit)

    async def run_mcp_code(code: str, tool_context: Any = None) -> dict[str, Any]:
        """Run Python code with MCP connectors, ToolCaller, and ctx pre-bound."""
        env = runner.run(code)
        saved_artifacts: list[dict[str, Any]] = []

        if tool_context is not None:
            save_artifact = getattr(tool_context, "save_artifact", None)
            if callable(save_artifact) and env.artifacts:
                for art in env.artifacts:
                    data_bytes = await asyncio.to_thread(
                        _safe_read_artifact_bytes,
                        art.path,
                        runner.scratch_dir,
                        max_bytes=max_artifact_bytes,
                    )
                    if data_bytes is None:
                        continue
                    part: Any = data_bytes
                    try:
                        from google.genai import types as genai_types

                        part = genai_types.Part.from_bytes(data=data_bytes, mime_type=art.mime_type)
                    except ImportError:
                        part = {"data": data_bytes, "mime_type": art.mime_type}
                    version = await save_artifact(filename=art.name, artifact=part)
                    saved_artifacts.append({"name": art.name, "version": version, "path": art.path})

            state = getattr(tool_context, "state", None)
            if state is not None and env.state_updates:
                state.update(env.state_updates)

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
    if single_tool:
        return [run_mcp_code]
    return [list_mcp_connectors, search_mcp_tools, inspect_mcp_connector, run_mcp_code]
