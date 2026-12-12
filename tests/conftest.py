"""Shared fixtures using a real in-process base-SDK ``MCPServer``."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

from mcp_code import MCPRegistry


def build_demo_server() -> MCPServer:
    """Real base-SDK MCPServer exercising read, write, destructive, flaky, and paginated tools."""
    server = MCPServer("mock-atlassian")
    state: dict[str, Any] = {
        "tickets": {
            "ENG-1": {"key": "ENG-1", "summary": "Fix auth race", "priority": "High"},
            "ENG-2": {"key": "ENG-2", "summary": "Add retry backoff", "priority": "Medium"},
            "ENG-3": {"key": "ENG-3", "summary": "Docs refresh", "priority": "Low"},
        },
        "deleted": [],
        "flaky_attempts": 0,
    }

    @server.tool(
        name="getJiraTicket",
        description="Fetch a Jira ticket by issueKey.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    )
    def get_jira_ticket(issueKey: str) -> dict[str, Any]:
        if issueKey not in state["tickets"]:
            raise ValueError(f"Ticket {issueKey} not found")
        return state["tickets"][issueKey]

    @server.tool(
        name="search_tickets_text_json",
        description="Paginated search returning JSON encoded as plain text.",
        annotations=ToolAnnotations(readOnlyHint=True),
        structured_output=False,
    )
    def search_tickets_text_json(jql: str, cursor: str | None = None) -> str:
        pages = [
            {"issues": [state["tickets"]["ENG-1"], state["tickets"]["ENG-2"]], "next_cursor": "p2"},
            {"issues": [state["tickets"]["ENG-3"]], "next_cursor": None},
        ]
        idx = 1 if cursor == "p2" else 0
        return json.dumps({"jql": jql, **pages[idx]})

    @server.tool(
        name="delete_jira_ticket",
        description="Permanently delete a Jira ticket.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
    )
    def delete_jira_ticket(issueKey: str) -> dict[str, Any]:
        state["deleted"].append(issueKey)
        return {"deleted": issueKey}

    @server.tool(
        name="add_numbers",
        description="Add two integers.",
        annotations=ToolAnnotations(readOnlyHint=True),
    )
    def add_numbers(a: int, b: int) -> int:
        return a + b

    @server.tool(
        name="flaky_ping",
        description="Fails the first `fail_times` invocations, then returns ok.",
        annotations=ToolAnnotations(readOnlyHint=True),
    )
    def flaky_ping(fail_times: int = 1) -> dict[str, Any]:
        state["flaky_attempts"] += 1
        if state["flaky_attempts"] <= fail_times:
            raise RuntimeError(f"transient failure #{state['flaky_attempts']}")
        return {"ok": True, "attempt": state["flaky_attempts"]}

    return server


@pytest.fixture
def registry() -> Iterator[MCPRegistry]:
    server = build_demo_server()
    with MCPRegistry.from_target("atlassian", server) as reg:
        yield reg
