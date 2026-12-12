"""Tests for composable Middleware: FileSink, Transform, Retry, DryRun, PolicyGate, Trace."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mcp_code import (
    CallRequest,
    MCPRegistry,
    PolicyGate,
    PolicyViolation,
    ToolCaller,
    ToolResult,
    Trace,
)
from mcp_code.middleware import CallNext


def test_file_sink_json_and_jsonl(registry: MCPRegistry, tmp_path: Path) -> None:
    atlassian = registry.connector("atlassian")
    out_json = tmp_path / "ticket.json"

    res = ToolCaller(atlassian).save_to_file(out_json)("getJiraTicket", {"issueKey": "ENG-1"})
    assert res.ok
    assert res.meta["path"] == str(out_json)
    assert json.loads(out_json.read_text(encoding="utf-8"))["key"] == "ENG-1"

    # JSONL append across a batch loop
    out_jsonl = tmp_path / "batch.jsonl"
    batch = ToolCaller(
        atlassian,
        [
            ("getJiraTicket", {"issueKey": "ENG-1"}),
            ("getJiraTicket", {"issueKey": "ENG-2"}),
        ],
    ).save_to_file(out_jsonl, format="jsonl", append=True)
    list(batch)
    lines = [json.loads(line) for line in out_jsonl.read_text(encoding="utf-8").splitlines()]
    assert [row["key"] for row in lines] == ["ENG-1", "ENG-2"]


def test_transform_and_custom_middleware(registry: MCPRegistry) -> None:
    atlassian = registry.connector("atlassian")

    class StampMiddleware:
        async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult:
            res = await call_next(request)
            return res.with_meta(stamped=True)

    res = (
        atlassian.use(StampMiddleware())
        .transform(lambda data: data["summary"].upper())
        .get_jira_ticket(issue_key="ENG-1")
    )
    assert res.ok
    assert res.data == "FIX AUTH RACE"
    assert res.meta["stamped"] is True


def test_retry_recovers_transient_failure(registry: MCPRegistry) -> None:
    atlassian = registry.connector("atlassian")
    res = atlassian.retry(attempts=3, backoff=0.01).flaky_ping(fail_times=2)
    assert res.ok
    assert res.data == {"ok": True, "attempt": 3}


def test_dry_run_previews_mutations_but_allows_reads(registry: MCPRegistry) -> None:
    atlassian = registry.connector("atlassian").dry_run(mutating_only=True)

    # Read-only tool executes for real
    read_res = atlassian.get_jira_ticket(issue_key="ENG-1")
    assert read_res.ok
    assert read_res.data["key"] == "ENG-1"
    assert not read_res.meta.get("dry_run")

    # Mutating tool is intercepted and previewed
    del_res = atlassian.delete_jira_ticket(issue_key="ENG-1")
    assert del_res.ok
    assert del_res.meta["dry_run"] is True
    assert del_res.data["tool"] == "delete_jira_ticket"


def test_policy_gate_budgets_and_destructive_block(registry: MCPRegistry) -> None:
    atlassian = registry.connector("atlassian")

    # Block destructive tools
    no_delete = atlassian.with_policy(PolicyGate(allow_destructive=False))
    assert no_delete.get_jira_ticket(issue_key="ENG-1").ok
    with pytest.raises(PolicyViolation, match="destructive"):
        no_delete.delete_jira_ticket(issue_key="ENG-1")

    # Enforce call budget
    capped = atlassian.with_policy(PolicyGate(max_calls=2))
    assert capped.get_jira_ticket(issue_key="ENG-1").ok
    assert capped.get_jira_ticket(issue_key="ENG-2").ok
    with pytest.raises(PolicyViolation, match="budget"):
        capped.get_jira_ticket(issue_key="ENG-3")


def test_trace_records_calls(registry: MCPRegistry) -> None:
    trace = Trace()
    atlassian = registry.connector("atlassian").with_trace(trace)

    atlassian.get_jira_ticket(issue_key="ENG-1")
    atlassian.get_jira_ticket(issue_key="ENG-999")

    assert len(trace.records) == 2
    assert trace.records[0].ok is True
    assert trace.records[1].ok is False
    assert trace.records[0].tool == "getJiraTicket"


def test_trace_records_policy_violations_and_reraises(registry: MCPRegistry) -> None:
    trace = Trace()
    atlassian = (
        registry.connector("atlassian")
        .with_trace(trace)
        .with_policy(PolicyGate(max_calls=1, allow_destructive=False))
    )

    # Blocked destructive call is recorded and still raises PolicyViolation
    with pytest.raises(PolicyViolation, match="destructive"):
        atlassian.delete_jira_ticket(issue_key="ENG-1")

    assert len(trace.records) == 1
    blocked = trace.records[0]
    assert blocked.server == "atlassian"
    assert blocked.tool == "delete_jira_ticket"
    assert blocked.arguments == {"issueKey": "ENG-1"}
    assert blocked.ok is False
    assert blocked.dry_run is False
    assert blocked.duration_ms >= 0.0
    assert blocked.error is not None
    assert "PolicyViolation" in blocked.error
    assert "destructive" in blocked.error

    # Allowed read call succeeds and consumes the 1-call budget
    res = atlassian.get_jira_ticket(issue_key="ENG-1")
    assert res.ok
    assert len(trace.records) == 2
    assert trace.records[1].ok is True

    # Budget-exhausted call is also recorded and still raises PolicyViolation
    with pytest.raises(PolicyViolation, match="budget"):
        atlassian.get_jira_ticket(issue_key="ENG-2")

    assert len(trace.records) == 3
    budget_rec = trace.records[2]
    assert budget_rec.tool == "getJiraTicket"
    assert budget_rec.arguments == {"issueKey": "ENG-2"}
    assert budget_rec.ok is False
    assert budget_rec.dry_run is False
    assert budget_rec.error is not None
    assert "PolicyViolation" in budget_rec.error
    assert "budget" in budget_rec.error


def test_trace_records_inner_middleware_exception_and_reraises(registry: MCPRegistry) -> None:
    class BoomMiddleware:
        async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult:
            raise RuntimeError("boom")

    trace = Trace()
    atlassian = registry.connector("atlassian").with_trace(trace).use(BoomMiddleware())

    with pytest.raises(RuntimeError, match="boom"):
        atlassian.get_jira_ticket(issue_key="ENG-1")

    assert len(trace.records) == 1
    rec = trace.records[0]
    assert rec.ok is False
    assert rec.dry_run is False
    assert rec.error == "RuntimeError: boom"
