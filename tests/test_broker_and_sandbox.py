"""Tests for MCPHostBroker, BridgeBackend, connect(), SubprocessSandbox, and per-SDK classes."""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from mcp_code import (
    MCPHostBroker,
    MCPRegistry,
    PolicyGate,
    PolicyViolation,
    ScriptRunner,
    SubprocessSandbox,
)
from mcp_code.adapters import (
    MCPCodeADK,
    MCPCodeCrewAI,
    MCPCodeDeepAgent,
    MCPCodeLangGraph,
)


def test_host_broker_bridge_backend_and_policy_enforcement(registry: MCPRegistry) -> None:
    policy = PolicyGate(max_calls=1, allow_destructive=False)
    with MCPHostBroker(registry, policy=policy) as broker:
        with MCPRegistry.from_bridge(broker.url, broker.token) as remote:
            assert remote.names == ["atlassian"]
            atlassian = remote.connector("atlassian")

            res = atlassian.get_jira_ticket(issue_key="ENG-1")
            assert res.ok
            assert res.unwrap()["summary"] == "Fix auth race"

            # Host-side PolicyGate blocks destructive call across the HTTP bridge (HTTP 403)
            with pytest.raises(PolicyViolation, match="destructive"):
                atlassian.delete_jira_ticket(issue_key="ENG-1")

            # Host-side PolicyGate blocks call-budget exhaustion across the HTTP bridge (HTTP 403)
            with pytest.raises(PolicyViolation, match="budget"):
                atlassian.get_jira_ticket(issue_key="ENG-2")

        # Audit trail captured on the host includes allowed AND blocked calls
        assert len(broker.trace.records) == 3

        ok_rec, destructive_rec, budget_rec = broker.trace.records
        assert ok_rec.tool == "getJiraTicket"
        assert ok_rec.ok is True
        assert ok_rec.error is None

        assert destructive_rec.server == "atlassian"
        assert destructive_rec.tool == "delete_jira_ticket"
        assert destructive_rec.arguments == {"issueKey": "ENG-1"}
        assert destructive_rec.ok is False
        assert destructive_rec.dry_run is False
        assert destructive_rec.error is not None
        assert "PolicyViolation" in destructive_rec.error
        assert "destructive" in destructive_rec.error

        assert budget_rec.server == "atlassian"
        assert budget_rec.tool == "getJiraTicket"
        assert budget_rec.arguments == {"issueKey": "ENG-2"}
        assert budget_rec.ok is False
        assert budget_rec.dry_run is False
        assert budget_rec.error is not None
        assert "PolicyViolation" in budget_rec.error
        assert "budget" in budget_rec.error


def test_subprocess_sandbox_connect_and_host_broker(registry: MCPRegistry, tmp_path: Path) -> None:
    with ScriptRunner(
        registry,
        sandbox=SubprocessSandbox(),
        scratch_dir=tmp_path / "scratch",
        policy=PolicyGate(max_calls=10, allow_destructive=False),
    ) as runner:
        code = """
from mcp_code import connect
t = connect("atlassian").get_jira_ticket(issue_key="ENG-2").unwrap()
ctx.set_state("fetched_key", t["key"])
ctx.return_result({"key": t["key"], "summary": t["summary"]})
"""
        env = runner.run(code)
        assert env.ok, env.stderr
        assert env.llm_content == {"key": "ENG-2", "summary": "Add retry backoff"}
        assert env.state_updates == {"fetched_key": "ENG-2"}
        assert len(env.trace) == 1
        assert env.trace[0].tool == "getJiraTicket"


def test_mcp_code_deepagent_wrap_backend(registry: MCPRegistry, tmp_path: Path) -> None:
    class _ShellBackend:
        def execute(self, command: str) -> dict[str, Any]:
            proc = subprocess.run(
                command,
                shell=True,
                cwd=str(tmp_path),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return {"exit_code": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}

        def read(self, file_path: str) -> str:
            return (tmp_path / file_path.lstrip("/")).read_text(encoding="utf-8")

    with MCPCodeDeepAgent(registry, scratch_dir=tmp_path / "scratch") as mcp_da:
        wrapped = mcp_da.wrap_backend(_ShellBackend())
        assert "class Atlassian:" in wrapped.read("/mcp/API.py")
        assert "class Atlassian:" in mcp_da.system_prompt("Ops prompt")

        script = tmp_path / "run_it.py"
        script.write_text(
            "from mcp_code import connect\n"
            "print(connect('atlassian').add_numbers(a=11, b=31).unwrap())\n",
            encoding="utf-8",
        )
        out = wrapped.execute(f'"{sys.executable}" "{script}"')
        assert out["exit_code"] == 0, out["stderr"]
        assert out["stdout"].strip() == "42"
        assert len(mcp_da.trace) == 1


def test_mcp_code_adk_code_executor_with_subprocess_sandbox(
    registry: MCPRegistry, tmp_path: Path
) -> None:
    @dataclass
    class _CodeIn:
        code: str

    @dataclass
    class _Session:
        state: dict[str, Any] = field(default_factory=dict)

    @dataclass
    class _InvCtx:
        session: _Session = field(default_factory=_Session)

    with MCPCodeADK(
        registry,
        sandbox=SubprocessSandbox(),
        scratch_dir=tmp_path / "scratch",
    ) as mcp_adk:
        assert "class Atlassian:" in mcp_adk.instruction("Help triage.")
        executor = mcp_adk.code_executor()
        inv = _InvCtx()
        res = executor.execute_code(
            inv,
            _CodeIn(
                code=(
                    "n = atlassian.add_numbers(a=5, b=7).unwrap()\n"
                    "ctx.set_state('sum', n)\n"
                    "ctx.return_result({'sum': n})\n"
                )
            ),
        )
        assert not res.stderr, res.stderr
        assert '"sum": 12' in res.stdout
        assert inv.session.state == {"sum": 12}
        assert len(mcp_adk.trace) == 1


def test_mcp_code_langgraph_and_crewai_classes(registry: MCPRegistry, tmp_path: Path) -> None:
    pytest.importorskip("langchain_core")
    with MCPCodeLangGraph(
        registry,
        sandbox=SubprocessSandbox(),
        scratch_dir=tmp_path / "lg_scratch",
    ) as mcp_lg:
        assert "class Atlassian:" in mcp_lg.system_prompt("Ops")
        assert "MCP_CODE_BRIDGE_URL" in mcp_lg.broker_env()
        tools = mcp_lg.tools(inline_api=True)
        content, artifact = tools[0].func(
            "ctx.return_result({'val': atlassian.add_numbers(a=2, b=3).unwrap()})"
        )
        assert '"val": 5' in content
        assert len(artifact["trace"]) == 1
        assert len(mcp_lg.trace) == 1

    with MCPCodeCrewAI(
        registry,
        sandbox=SubprocessSandbox(),
        scratch_dir=tmp_path / "crew_scratch",
    ) as mcp_crew:
        assert "class Atlassian:" in mcp_crew.backstory("Automation engineer.")
        env = mcp_crew.runner.run(
            "ctx.return_result({'val': atlassian.add_numbers(a=4, b=6).unwrap()})"
        )
        assert env.ok, env.stderr
        assert env.llm_content == {"val": 10}
        assert len(mcp_crew.trace) == 1
