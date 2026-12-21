"""Integration tests for ``MCPCodeDeepAgent`` with real ``deepagents`` backends."""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

deepagents = pytest.importorskip("deepagents")

from deepagents import create_deep_agent  # noqa: E402
from deepagents.backends import LocalShellBackend  # noqa: E402
from deepagents.backends.protocol import (  # noqa: E402
    BackendProtocol,
    DeleteResult,
    ExecuteResponse,
    ReadResult,
    SandboxBackendProtocol,
    _method_accepts_ignore_case,
    _method_accepts_max_count,
    _supports_delete,
    execute_accepts_timeout,
)
from deepagents.middleware.filesystem import supports_execution  # noqa: E402
from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402
from pydantic import PrivateAttr  # noqa: E402

from mcp_code import MCPRegistry, PolicyGate  # noqa: E402
from mcp_code.adapters import MCPCodeDeepAgent, MCPCodeSandboxBackend  # noqa: E402


def _local_shell_env() -> dict[str, str]:
    """Build an environment that ensures the child Python imports this checkout's ``mcp_code``."""
    env = os.environ.copy()
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = f"{src_dir}{os.pathsep}{existing}" if existing else src_dir
    return env


class _ScriptedToolModel(BaseChatModel):
    """Deterministic ``BaseChatModel`` that replays scripted ``AIMessage`` turns."""

    responses: list[AIMessage]
    _idx: int = PrivateAttr(default=0)
    _seen_messages: list[list[BaseMessage]] = PrivateAttr(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted-deepagents-test"

    def bind_tools(
        self,
        tools: Sequence[Any],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> _ScriptedToolModel:
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self._seen_messages.append(list(messages))
        msg = self.responses[min(self._idx, len(self.responses) - 1)]
        self._idx += 1
        return ChatResult(generations=[ChatGeneration(message=msg)])


def test_wrapped_local_shell_protocol_compliance(registry: MCPRegistry, tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    inner = LocalShellBackend(root_dir=workspace, inherit_env=False, env=_local_shell_env())

    with MCPCodeDeepAgent(registry, scratch_dir=tmp_path / "scratch") as mcp_da:
        wrapped = mcp_da.wrap_backend(inner)

        assert isinstance(wrapped, MCPCodeSandboxBackend)
        assert isinstance(wrapped, BackendProtocol)
        assert isinstance(wrapped, SandboxBackendProtocol)
        assert supports_execution(wrapped)
        assert _supports_delete(wrapped)
        assert _method_accepts_ignore_case(type(wrapped), "grep")
        assert _method_accepts_ignore_case(type(wrapped), "agrep")
        assert _method_accepts_max_count(type(wrapped), "grep")
        assert _method_accepts_max_count(type(wrapped), "agrep")
        assert execute_accepts_timeout(type(wrapped))
        assert wrapped.id == inner.id


def test_wrapped_local_shell_virtual_api_and_filesystem_ops(
    registry: MCPRegistry, tmp_path: Path
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    inner = LocalShellBackend(root_dir=workspace, inherit_env=False, env=_local_shell_env())

    with MCPCodeDeepAgent(registry, scratch_dir=tmp_path / "scratch") as mcp_da:
        wrapped = mcp_da.wrap_backend(inner)

        # Virtual /mcp/API.py returns a proper ReadResult with pagination support
        api_res = wrapped.read("/mcp/API.py")
        assert isinstance(api_res, ReadResult)
        assert api_res.error is None
        assert api_res.file_data is not None
        assert api_res.file_data["encoding"] == "utf-8"
        assert "class Atlassian:" in api_res.file_data["content"]
        assert api_res.start_line == 1

        paged = wrapped.read("/mcp/API.py", offset=0, limit=2)
        assert isinstance(paged, ReadResult)
        assert paged.error is None
        assert paged.start_line == 1
        assert paged.end_line == 2
        assert paged.next_offset == 2

        # Write, read, edit, ls, grep, glob, upload/download, delete
        w_res = wrapped.write("/notes.txt", "Hello World\nMCP Code Rocks\n")
        assert w_res.error is None

        r_res = wrapped.read("/notes.txt")
        assert isinstance(r_res, ReadResult)
        assert r_res.file_data is not None
        assert "Hello World" in r_res.file_data["content"]

        e_res = wrapped.edit("/notes.txt", "World", "DeepAgents")
        assert e_res.error is None
        assert e_res.occurrences == 1

        ls_res = wrapped.ls("/")
        assert ls_res.error is None
        assert any(entry["path"] == "/notes.txt" for entry in (ls_res.entries or []))

        grep_res = wrapped.grep("deepagents", ignore_case=True, max_count=5)
        assert grep_res.error is None
        assert grep_res.matches
        assert any("DeepAgents" in m["text"] for m in grep_res.matches)

        glob_res = wrapped.glob("*.txt")
        assert glob_res.error is None
        assert any(m["path"] == "/notes.txt" for m in (glob_res.matches or []))

        up = wrapped.upload_files([("/bin.dat", b"abc123")])
        assert up[0].error is None
        dl = wrapped.download_files(["/bin.dat"])
        assert dl[0].error is None
        assert dl[0].content == b"abc123"

        del_res = wrapped.delete("/notes.txt")
        assert isinstance(del_res, DeleteResult)
        assert del_res.error is None
        assert not (workspace / "notes.txt").exists()


def test_wrapped_local_shell_execute_talks_to_host_broker(
    registry: MCPRegistry, tmp_path: Path
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    inner = LocalShellBackend(root_dir=workspace, inherit_env=False, env=_local_shell_env())

    with MCPCodeDeepAgent(
        registry,
        scratch_dir=tmp_path / "scratch",
        policy=PolicyGate(max_calls=10, allow_destructive=False),
    ) as mcp_da:
        wrapped = mcp_da.wrap_backend(inner)

        script_code = (
            "from mcp_code import connect\n"
            "atlassian = connect('atlassian')\n"
            "print(atlassian.add_numbers(a=19, b=23).unwrap())\n"
        )
        write_calc = wrapped.write("/calc.py", script_code)
        assert write_calc.error is None

        res = wrapped.execute(f'"{sys.executable}" calc.py', timeout=30)
        assert isinstance(res, ExecuteResponse)
        assert res.exit_code == 0, res.output
        assert "42" in res.output
        assert len(mcp_da.trace) == 1
        assert mcp_da.trace[0].tool == "add_numbers"

        # Verify host PolicyGate blocks destructive calls across the bridge
        blocked_script = (
            "from mcp_code import connect, PolicyViolation\n"
            "try:\n"
            "    connect('atlassian').delete_jira_ticket(issue_key='ENG-1')\n"
            "except PolicyViolation as exc:\n"
            "    print('BLOCKED:', exc)\n"
        )
        write_blocked = wrapped.write("/blocked.py", blocked_script)
        assert write_blocked.error is None
        res_blocked = wrapped.execute(f'"{sys.executable}" blocked.py', timeout=30)
        assert res_blocked.exit_code == 0, res_blocked.output
        assert "BLOCKED:" in res_blocked.output


async def test_wrapped_local_shell_async_methods(registry: MCPRegistry, tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    inner = LocalShellBackend(root_dir=workspace, inherit_env=False, env=_local_shell_env())

    with MCPCodeDeepAgent(registry, scratch_dir=tmp_path / "scratch") as mcp_da:
        wrapped = mcp_da.wrap_backend(inner)

        api_res = await wrapped.aread("/mcp/API.py")
        assert isinstance(api_res, ReadResult)
        assert api_res.file_data is not None
        assert "class Atlassian:" in api_res.file_data["content"]

        w_res = await wrapped.awrite(
            "/async_calc.py",
            "from mcp_code import connect\n"
            "print(connect('atlassian').add_numbers(a=7, b=8).unwrap())\n",
        )
        assert w_res.error is None

        ex_res = await wrapped.aexecute(f'"{sys.executable}" async_calc.py', timeout=30)
        assert isinstance(ex_res, ExecuteResponse)
        assert ex_res.exit_code == 0, ex_res.output
        assert "15" in ex_res.output

        ls_res = await wrapped.als("/")
        assert ls_res.error is None

        grep_res = await wrapped.agrep("connect", ignore_case=True)
        assert grep_res.error is None
        assert grep_res.matches

        glob_res = await wrapped.aglob("*.py")
        assert glob_res.error is None
        assert glob_res.matches

        del_res = await wrapped.adelete("/async_calc.py")
        assert del_res.error is None


def test_delete_unsupported_inner_returns_delete_result_error(
    registry: MCPRegistry, tmp_path: Path
) -> None:
    class _NoDeleteSandbox(SandboxBackendProtocol):
        @property
        def id(self) -> str:
            return "no-delete-sandbox"

        def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
            return ExecuteResponse(output="", exit_code=0, truncated=False)

    with MCPCodeDeepAgent(registry, scratch_dir=tmp_path / "scratch") as mcp_da:
        wrapped = mcp_da.wrap_backend(_NoDeleteSandbox())
        res = wrapped.delete("/missing.txt")
        assert isinstance(res, DeleteResult)
        assert res.error is not None
        assert "not supported" in res.error


def test_real_create_deep_agent_end_to_end(registry: MCPRegistry, tmp_path: Path) -> None:
    """Compile and run ``deepagents.create_deep_agent`` with wrapped ``LocalShellBackend``."""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    inner = LocalShellBackend(root_dir=workspace, inherit_env=False, env=_local_shell_env())

    script_content = (
        "import json\n"
        "from mcp_code import connect\n"
        "ticket = connect('atlassian').get_jira_ticket(issue_key='ENG-1').unwrap()\n"
        "print(json.dumps(ticket))\n"
    )
    model = _ScriptedToolModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "read_file", "args": {"file_path": "/mcp/API.py"}, "id": "call_read"}
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "write_file",
                        "args": {"file_path": "/triage.py", "content": script_content},
                        "id": "call_write",
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "execute",
                        "args": {"command": f'"{sys.executable}" triage.py'},
                        "id": "call_exec",
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "delete", "args": {"file_path": "/triage.py"}, "id": "call_del"}
                ],
            ),
            AIMessage(content="Ticket ENG-1 summary is 'Fix auth race' (High priority)."),
        ]
    )

    with MCPCodeDeepAgent(
        registry,
        scratch_dir=tmp_path / "scratch",
        policy=PolicyGate(max_calls=10, allow_destructive=False),
    ) as mcp_da:
        agent = create_deep_agent(
            model=model,
            backend=mcp_da.wrap_backend(inner),
            system_prompt=mcp_da.system_prompt("You are an engineering ops assistant."),
        )

        result = agent.invoke(
            {"messages": [{"role": "user", "content": "Inspect ENG-1 using mcp_code."}]}
        )

        tool_msgs = [m for m in result["messages"] if isinstance(m, ToolMessage)]
        by_name = {m.name: m for m in tool_msgs}

        assert "read_file" in by_name
        assert by_name["read_file"].status == "success"
        assert "class Atlassian:" in str(by_name["read_file"].content)

        assert "write_file" in by_name
        assert by_name["write_file"].status == "success"

        assert "execute" in by_name
        assert by_name["execute"].status == "success"
        assert "Fix auth race" in str(by_name["execute"].content)

        assert "delete" in by_name
        assert by_name["delete"].status == "success"
        assert not (workspace / "triage.py").exists()

        assert "Fix auth race" in str(result["messages"][-1].content)
        assert len(mcp_da.trace) == 1
        assert mcp_da.trace[0].tool == "getJiraTicket"


def test_deepagents_extension_prompt_and_env_propagation(
    registry: MCPRegistry, tmp_path: Path
) -> None:
    from collections.abc import Mapping

    from mcp_code import BaseRuntimeExtension

    class _DummyExt(BaseRuntimeExtension):
        name = "dummy_ext"

        def sandbox_env(
            self,
            *,
            run_id: str,
            host_override: str | None = None,
            unix_socket_overrides: Mapping[Path, str] | None = None,
        ) -> Mapping[str, str]:
            return {"MCP_CODE_DUMMY_EXT_TARGET": host_override or "127.0.0.1:9999"}

        def prompt_docs(self) -> str:
            return "DummyExt active: call helper()."

    workspace = tmp_path / "ws_ext"
    workspace.mkdir()
    with MCPCodeDeepAgent(
        registry,
        scratch_dir=tmp_path / "scratch_ext",
        extensions=[_DummyExt()],
    ) as mcp_da:
        env = mcp_da.safe_shell_env()
        assert env["MCP_CODE_DUMMY_EXT_TARGET"] == "127.0.0.1:9999"

        env_docker = mcp_da.safe_shell_env(host_override="host.docker.internal")
        assert env_docker["MCP_CODE_DUMMY_EXT_TARGET"] == "host.docker.internal"

        assert "DummyExt active: call helper()." in mcp_da.system_prompt()

        inner = LocalShellBackend(root_dir=workspace, inherit_env=False, env=_local_shell_env())
        wrapped = mcp_da.wrap_backend(inner)
        exec_res = wrapped.execute(
            "python -c \"import os; print(os.environ['MCP_CODE_DUMMY_EXT_TARGET'])\""
        )
        assert exec_res.exit_code == 0, exec_res.output
        assert "127.0.0.1:9999" in exec_res.output
