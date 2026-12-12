"""Tests for v0.1.2 agent ergonomics: REPL capture, hints, and DeepAgents standalone API."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp_code import (
    ExecutionEnvelope,
    MCPRegistry,
    ScriptRunner,
    SubprocessSandbox,
    render_registry_api,
)
from mcp_code.adapters import MCPCodeDeepAgent


def test_bare_expression_auto_captures_tool_result_in_process(
    registry: MCPRegistry, tmp_path: Path
) -> None:
    runner = ScriptRunner(registry, scratch_dir=tmp_path / "scratch")

    # Bare ToolResult expression is auto-unwrapped and captured as llm_content
    env = runner.run('atlassian.get_jira_ticket(issue_key="ENG-1")')
    assert env.ok, env.stderr
    assert isinstance(env.llm_content, dict)
    assert env.llm_content["key"] == "ENG-1"

    # Bare plain Python expression (dict/scalar) is captured directly
    env_dict = runner.run(
        't = atlassian.get_jira_ticket(issue_key="ENG-1").unwrap()\n{"k": t["key"]}'
    )
    assert env_dict.ok, env_dict.stderr
    assert env_dict.llm_content == {"k": "ENG-1"}


def test_bare_expression_auto_captures_in_subprocess(registry: MCPRegistry, tmp_path: Path) -> None:
    with ScriptRunner(
        registry,
        sandbox=SubprocessSandbox(),
        scratch_dir=tmp_path / "scratch",
    ) as runner:
        env = runner.run("atlassian.add_numbers(a=17, b=25)", timeout_seconds=30)
        assert env.ok, env.stderr
        assert env.llm_content == 42


def test_explicit_print_or_return_not_overridden_by_bare_expr(
    registry: MCPRegistry, tmp_path: Path
) -> None:
    runner = ScriptRunner(registry, scratch_dir=tmp_path / "scratch")

    # When print() produces output, bare trailing expression is NOT duplicated into result
    env_print = runner.run('print("hello")\n123')
    assert env_print.ok
    assert "hello" in env_print.stdout
    assert env_print.llm_content is None

    # When ctx.return_result() is called explicitly, bare trailing expression does not overwrite it
    env_ret = runner.run('ctx.return_result({"explicit": True})\n999')
    assert env_ret.ok
    assert env_ret.llm_content == {"explicit": True}


def test_empty_output_script_emits_actionable_hint(registry: MCPRegistry, tmp_path: Path) -> None:
    runner = ScriptRunner(registry, scratch_dir=tmp_path / "scratch")

    # Assignment-only script produces no stdout/result -> emits clear hint so LLMs don't loop
    env = runner.run("x = atlassian.add_numbers(a=2, b=3).unwrap()")
    assert env.ok
    payload = env.to_llm_dict()
    assert "hint" in payload
    assert "ctx.return_result" in payload["hint"]

    # Non-empty envelope must NOT include the empty-output hint
    non_empty = ExecutionEnvelope(ok=True, llm_content={"x": 5}).to_llm_dict()
    assert "hint" not in non_empty


def test_standalone_renderer_and_deepagents_virtual_api(
    registry: MCPRegistry, tmp_path: Path
) -> None:
    standalone_api = render_registry_api(registry, standalone=True)
    assert "from mcp_code import connect" in standalone_api
    assert "atlassian: Atlassian = connect('atlassian')" in standalone_api
    assert "DO NOT import" not in standalone_api

    class _DummyShell:
        def __init__(self) -> None:
            self.last_cmd: str = ""

        def execute(self, command: str) -> dict[str, Any]:
            self.last_cmd = command
            return {"exit_code": 0, "stdout": "", "stderr": ""}

        def read(self, file_path: str) -> str:
            return ""

    with MCPCodeDeepAgent(registry, scratch_dir=tmp_path / "scratch") as mcp_da:
        shell = _DummyShell()
        wrapped = mcp_da.wrap_backend(shell)

        virtual_api = wrapped.read("/mcp/API.py")
        assert isinstance(virtual_api, str)
        assert "connect('atlassian')" in virtual_api
        assert "DO NOT import" not in virtual_api

        prompt = mcp_da.system_prompt("Audit tickets.")
        assert "do NOT search for them with `ls` or `glob`" in prompt
        assert "connect('atlassian')" in prompt
        assert "DO NOT import" not in prompt

        wrapped.execute("python script.py")
        assert "PATH=" in shell.last_cmd
