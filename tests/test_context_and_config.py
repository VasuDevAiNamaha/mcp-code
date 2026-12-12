"""Tests for AgentContext, ExecutionEnvelope, ContextBudgetGuard, and config loading."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mcp_code import (
    AgentContext,
    ConfigError,
    ContextBudgetGuard,
    ExecutionEnvelope,
    MCPRegistry,
    ToolSpec,
    expand_env,
    load_config,
    render_connector_class,
    render_registry_api,
)
from mcp_code.adapters import BaseSDKIntegration


def test_agent_context_side_channel_and_artifact_inspection(tmp_path: Path) -> None:
    data_file = tmp_path / "issues.json"
    data_file.write_text(
        json.dumps([{"key": "ENG-1", "priority": "High"}]),
        encoding="utf-8",
    )
    result_file = tmp_path / "envelope.json"

    ctx = AgentContext(result_file=result_file)
    ref = ctx.register_artifact("issues", data_file, summary="Sprint 14 issues")
    ctx.set_state("last_sprint", 14)
    ctx.set_control("skip_summarization")
    ctx.return_result({"count": 1})

    assert ref.schema == ["key", "priority"]
    assert ref.size_bytes > 0
    persisted = json.loads(result_file.read_text(encoding="utf-8"))
    assert persisted["llm_content"] == {"count": 1}
    assert persisted["state_updates"] == {"last_sprint": 14}
    assert persisted["control"]["type"] == "skip_summarization"
    assert persisted["artifacts"][0]["name"] == "issues"


def test_context_budget_guard_evicts_oversized_content(tmp_path: Path) -> None:
    huge = [{"id": i, "payload": "x" * 200} for i in range(50)]
    env = ExecutionEnvelope(llm_content=huge, stdout="y" * 5000)

    guard = ContextBudgetGuard(scratch_dir=tmp_path / "scratch", max_chars=500, preview_chars=120)
    guarded = guard.apply(env, run_id="run1")

    assert isinstance(guarded.llm_content, dict)
    assert guarded.llm_content["evicted"] is True
    assert Path(guarded.llm_content["path"]).exists()
    assert len(guarded.artifacts) == 2
    assert "[evicted" in guarded.stdout
    assert "run1_result.json" in guarded.to_llm_text()


def test_config_load_and_env_expansion(tmp_path: Path) -> None:
    expanded = expand_env(
        {"token": "${MY_TOK}", "region": "${MISSING_REGION:-us-east-1}"},
        env={"MY_TOK": "secret-123"},
    )
    assert expanded == {"token": "secret-123", "region": "us-east-1"}

    with pytest.raises(ConfigError, match="NOT_SET"):
        expand_env("${NOT_SET}", env={})

    cfg_path = tmp_path / "mcp.json"
    cfg_path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "active": {"command": "python", "args": ["-m", "server"]},
                    "off": {"command": "python", "disabled": True},
                }
            }
        ),
        encoding="utf-8",
    )
    servers = load_config(cfg_path)
    assert list(servers) == ["active"]


@pytest.mark.parametrize(
    ("filename", "expected_mime"),
    [
        ("wiki.txt", "text/plain"),
        ("issues.json", "application/json"),
        ("events.jsonl", "application/x-ndjson"),
        ("stream.ndjson", "application/x-ndjson"),
        ("notes.md", "text/markdown"),
        ("metrics.csv", "text/csv"),
        ("blob.unknownext999", "application/octet-stream"),
    ],
)
def test_register_artifact_auto_detects_mime_type(
    tmp_path: Path, filename: str, expected_mime: str
) -> None:
    artifact_file = tmp_path / filename
    artifact_file.write_text("sample content", encoding="utf-8")

    ctx = AgentContext()
    ref = ctx.register_artifact("item", artifact_file)
    assert ref.mime_type == expected_mime


def test_register_artifact_explicit_mime_override(tmp_path: Path) -> None:
    artifact_file = tmp_path / "wiki.txt"
    artifact_file.write_text("plain text", encoding="utf-8")

    ctx = AgentContext()
    ref = ctx.register_artifact("wiki", artifact_file, mime_type="text/x-custom")
    assert ref.mime_type == "text/x-custom"


def test_register_artifact_resolves_relative_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nested = tmp_path / "sub"
    nested.mkdir()
    target = nested / "report.txt"
    target.write_text("hello", encoding="utf-8")

    monkeypatch.chdir(tmp_path)
    ctx = AgentContext()
    ref = ctx.register_artifact("report", Path("sub/report.txt"))

    assert Path(ref.path).is_absolute()
    assert Path(ref.path) == target.resolve()
    assert ref.mime_type == "text/plain"
    assert ref.size_bytes == 5


def test_rendered_api_and_base_prompt_clarity(registry: MCPRegistry, tmp_path: Path) -> None:
    spec = ToolSpec(
        server="atlassian",
        name="getJiraTicket",
        description="Fetch a Jira ticket.",
        input_schema={
            "type": "object",
            "properties": {"issueKey": {"type": "string"}},
            "required": ["issueKey"],
        },
        read_only=True,
    )
    single = render_connector_class("atlassian", [spec])
    assert "class Atlassian:" in single
    assert "def get_jira_ticket(self, *, issue_key: str) -> ToolResult[Any]:" in single
    assert "atlassian: Atlassian" in single
    assert "DO NOT import" in single
    assert "scratch_dir: Path" in single
    assert "<connector>.dry_run().<method>(...)" in single

    reg_api = render_registry_api(registry)
    assert "DO NOT import" in reg_api
    assert "scratch_dir: Path" in reg_api
    assert "<connector>.dry_run().<method>(...)" in reg_api
    assert "atlassian: Atlassian" in reg_api

    with BaseSDKIntegration(registry, scratch_dir=tmp_path) as integration:
        prompt = integration.build_prompt("Base instructions.", "Available MCP API:")
    assert "DO NOT `import`" in prompt
    assert "`scratch_dir`" in prompt
    assert "`ToolCaller`" in prompt
    assert "`ctx`" in prompt
    assert "class Atlassian:" in prompt
