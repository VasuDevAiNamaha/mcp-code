"""End-to-end tests for MCPRegistry, Connector, and ToolCaller against a real MCP server."""

from __future__ import annotations

import pytest

from mcp_code import (
    ConfigError,
    MCPRegistry,
    ToolCaller,
    ToolCallError,
    UnknownToolError,
)


def test_connector_method_call_and_arg_mapping(registry: MCPRegistry) -> None:
    atlassian = registry.connector("atlassian")

    # Pythonic snake_case method & kwarg auto-maps to getJiraTicket(issueKey=...)
    res = atlassian.get_jira_ticket(issue_key="ENG-1")
    assert res.ok
    assert res.data == {"key": "ENG-1", "summary": "Fix auth race", "priority": "High"}
    assert res.unwrap()["summary"] == "Fix auth race"


def test_scalar_and_json_text_auto_unwrapping(registry: MCPRegistry) -> None:
    atlassian = registry["atlassian"]

    # Scalar structured output {"result": 7} unwraps cleanly to 7
    sum_res = atlassian.add_numbers(a=3, b=4)
    assert sum_res.ok
    assert sum_res.data == 7

    # JSON returned inside plain TextContent (no outputSchema) auto-parses to dict
    search_res = atlassian.search_tickets_text_json(jql="project = ENG")
    assert search_res.ok
    assert isinstance(search_res.data, dict)
    assert len(search_res.data["issues"]) == 2


def test_unknown_tool_raises_with_suggestions(registry: MCPRegistry) -> None:
    atlassian = registry.connector("atlassian")
    with pytest.raises(UnknownToolError) as exc_info:
        _ = atlassian.get_jira_tikcet
    assert "get_jira_ticket" in str(exc_info.value)


def test_unknown_server_raises_config_error(registry: MCPRegistry) -> None:
    with pytest.raises(ConfigError, match="Unknown MCP server"):
        registry.connector("nonexistent")


def test_tool_caller_iterable_and_parallel_batches(registry: MCPRegistry) -> None:
    atlassian = registry.connector("atlassian")
    batch = ToolCaller(
        atlassian,
        [
            ("getJiraTicket", {"issueKey": "ENG-1"}),
            ("getJiraTicket", {"issueKey": "ENG-2"}),
            ("getJiraTicket", {"issueKey": "ENG-3"}),
        ],
    )

    seq_keys = [r.unwrap()["key"] for r in batch]
    assert seq_keys == ["ENG-1", "ENG-2", "ENG-3"]

    par_keys = [r.unwrap()["key"] for r in batch.parallel(max_concurrency=3)]
    assert par_keys == ["ENG-1", "ENG-2", "ENG-3"]


async def test_tool_caller_async_iteration_and_acall(registry: MCPRegistry) -> None:
    atlassian = registry.connector("atlassian")
    res = await atlassian.acall("add_numbers", {"a": 10, "b": 20})
    assert res.unwrap() == 30

    batch = atlassian.caller(
        [
            ("getJiraTicket", {"issueKey": "ENG-1"}),
            ("getJiraTicket", {"issueKey": "ENG-2"}),
        ]
    )
    keys = [r.unwrap()["key"] async for r in batch]
    assert keys == ["ENG-1", "ENG-2"]


def test_tool_caller_paginate(registry: MCPRegistry) -> None:
    atlassian = registry.connector("atlassian")
    pages = list(
        atlassian.paginate(
            "search_tickets_text_json",
            {"jql": "project = ENG"},
            cursor_param="cursor",
            cursor_path="next_cursor",
        )
    )
    assert len(pages) == 2
    all_keys = [issue["key"] for p in pages for issue in p.unwrap()["issues"]]
    assert all_keys == ["ENG-1", "ENG-2", "ENG-3"]


def test_on_error_raise_vs_collect(registry: MCPRegistry) -> None:
    atlassian = registry.connector("atlassian")

    # Default is collect
    failed = atlassian.get_jira_ticket(issue_key="ENG-999")
    assert not failed.ok
    assert failed.error is not None

    # Raise mode throws ToolCallError
    strict = atlassian.on_error("raise")
    with pytest.raises(ToolCallError):
        strict.get_jira_ticket(issue_key="ENG-999")
