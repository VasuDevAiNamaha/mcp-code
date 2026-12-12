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
from types import TracebackType
from typing import Any

from mcp_code.middleware import PolicyGate
from mcp_code.registry import MCPRegistry
from mcp_code.runner import ScriptRunner
from mcp_code.sandbox import Sandbox, SubprocessSandbox
from mcp_code.types import ToolCallRecord

__all__ = ["MCPCodeADK", "create_adk_tools"]


@dataclass
class _FallbackCodeExecutionResult:
    """Matches Google ADK's ``CodeExecutionResult`` shape when ``google-adk`` is not installed."""

    stdout: str = ""
    stderr: str = ""
    output_files: list[dict[str, Any]] = field(default_factory=list)


class MCPCodeADK:
    """First-class Google ADK integration (``LlmAgent(code_executor=...)`` + ``tools``)."""

    def __init__(
        self,
        registry: MCPRegistry,
        *,
        sandbox: Sandbox | None = None,
        scratch_dir: str | Path | None = None,
        policy: PolicyGate | None = None,
        max_context_chars: int = 16_000,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.registry = registry
        self.runner = ScriptRunner(
            registry,
            sandbox=sandbox or SubprocessSandbox(),
            scratch_dir=scratch_dir,
            policy=policy,
            max_context_chars=max_context_chars,
            timeout_seconds=timeout_seconds,
        )

    def start(self) -> MCPCodeADK:
        self.runner.start()
        return self

    def close(self) -> None:
        self.runner.close()

    def __enter__(self) -> MCPCodeADK:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    @property
    def trace(self) -> list[ToolCallRecord]:
        return list(self.runner.broker.trace.records)

    def instruction(self, base_instruction: str = "") -> str:
        """Append live rendered Python MCP classes to an ADK ``LlmAgent`` instruction."""
        api = self.runner.render_api()
        block = (
            "Write Python code blocks using the pre-bound MCP connector classes below "
            "(or `from mcp_code import connect`). Call `ctx.return_result(...)` for the final "
            "answer and `ctx.register_artifact(name, path)` for large files.\n\n"
            f"```python\n{api}\n```"
        )
        return f"{base_instruction.rstrip()}\n\n{block}" if base_instruction.strip() else block

    def tools(self, *, inline_api: bool = True) -> list[Callable[..., Any]]:
        """Return ADK-compatible async tool functions backed by this integration."""
        return create_adk_tools(self.runner, inline_api=inline_api)

    def code_executor(self) -> Any:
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
                from google.adk.code_executors.code_execution_utils import (  # type: ignore[import-not-found]
                    CodeExecutionResult,
                    File,
                )

                out_files = []
                for art in env.artifacts:
                    p = Path(art.path)
                    if p.exists():
                        out_files.append(
                            File(name=art.name, content=p.read_bytes(), mime_type=art.mime_type)
                        )
                return CodeExecutionResult(stdout=stdout, stderr=stderr, output_files=out_files)
            except ImportError:
                return _FallbackCodeExecutionResult(
                    stdout=stdout,
                    stderr=stderr,
                    output_files=[a.to_dict() for a in env.artifacts],
                )

        try:
            from google.adk.code_executors import BaseCodeExecutor  # type: ignore[import-not-found]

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
) -> list[Callable[..., Any]]:
    """Return Google ADK-compatible tool functions backed by ``runner``."""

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
            save_artifact = getattr(tool_context, "save_artifact", None)
            if callable(save_artifact) and env.artifacts:
                for art in env.artifacts:
                    art_path = Path(art.path)
                    data_bytes = await asyncio.to_thread(_read_bytes_if_exists, art_path)
                    if data_bytes is None:
                        continue
                    part: Any = data_bytes
                    try:
                        from google.genai import (  # type: ignore[import-not-found]
                            types as genai_types,
                        )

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
    return [list_mcp_connectors, inspect_mcp_connector, run_mcp_code]


def _read_bytes_if_exists(path: Path) -> bytes | None:
    if not path.exists():
        return None
    return path.read_bytes()
