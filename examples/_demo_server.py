"""Shared local demo MCP servers (built with the official base ``mcp`` SDK).

Every example connects to two real in-process MCP servers — ``atlassian`` and
``github`` — so you can run all examples immediately without API keys.
To use real MCP servers instead, replace ``demo_registry()`` with:

    MCPRegistry.from_config("mcp.json")
"""

from __future__ import annotations

import json
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

from mcp_code import MCPRegistry


def build_atlassian_server() -> MCPServer:
    server = MCPServer("demo-atlassian")
    tickets: dict[str, dict[str, Any]] = {
        "ENG-101": {
            "key": "ENG-101",
            "summary": "Fix OAuth token refresh race",
            "priority": "High",
            "assignee": None,
            "sprint": 14,
        },
        "ENG-102": {
            "key": "ENG-102",
            "summary": "Add streaming retry backoff",
            "priority": "High",
            "assignee": None,
            "sprint": 14,
        },
        "ENG-103": {
            "key": "ENG-103",
            "summary": "Refresh contributor docs",
            "priority": "Low",
            "assignee": "alice",
            "sprint": 14,
        },
    }

    @server.tool(
        name="getJiraTicket",
        description="Fetch a single Jira ticket by its issueKey (e.g. 'ENG-101').",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    )
    def get_jira_ticket(issueKey: str) -> dict[str, Any]:
        if issueKey not in tickets:
            raise ValueError(f"Unknown ticket {issueKey}")
        return tickets[issueKey]

    @server.tool(
        name="searchJiraTickets",
        description="Search Jira tickets by JQL query with optional pagination cursor.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
        structured_output=False,
    )
    def search_jira_tickets(
        jql: str,
        priority: Literal["High", "Medium", "Low"] | None = None,
        cursor: str | None = None,
    ) -> str:
        items = list(tickets.values())
        if priority:
            items = [t for t in items if t["priority"] == priority]
        if cursor == "page2":
            return json.dumps({"jql": jql, "issues": items[2:], "next_cursor": None})
        next_cursor = "page2" if len(items) > 2 else None
        return json.dumps({"jql": jql, "issues": items[:2], "next_cursor": next_cursor})

    @server.tool(
        name="deleteJiraTicket",
        description="Permanently delete a Jira ticket.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
    )
    def delete_jira_ticket(issueKey: str) -> dict[str, Any]:
        return {"deleted": issueKey}

    return server


def build_github_server() -> MCPServer:
    server = MCPServer("demo-github")
    prs = [
        {
            "number": 42,
            "title": "ENG-101: serialize token refresh with lock",
            "state": "open",
            "url": "https://github.com/acme/core/pull/42",
        },
        {
            "number": 43,
            "title": "ENG-103: update README badges",
            "state": "open",
            "url": "https://github.com/acme/core/pull/43",
        },
    ]

    @server.tool(
        name="listPullRequests",
        description="List pull requests for a GitHub repository.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    )
    def list_pull_requests(
        repo: str,
        state: Literal["open", "closed", "all"] = "open",
    ) -> list[dict[str, Any]]:
        if state == "all":
            return prs
        return [p for p in prs if p["state"] == state]

    return server


def demo_registry() -> MCPRegistry:
    """Return an MCPRegistry wired to both real in-process demo MCP servers."""
    reg = MCPRegistry()
    reg.add("atlassian", build_atlassian_server())
    reg.add("github", build_github_server())
    return reg
