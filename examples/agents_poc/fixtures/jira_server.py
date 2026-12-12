"""Fixture stdio MCP server: Acme Jira (7 tools, cursor pagination, stateful writes)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _state import record_event
from acme_data import PROJECT, dataset
from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import BaseModel

server = MCPServer("acme-jira")


class IssueSummary(BaseModel):
    key: str
    title: str
    status: str
    priority: str
    assignee: str | None
    component: str
    sprint: int
    created: str


class IssueSearchPage(BaseModel):
    issues: list[IssueSummary]
    nextCursor: str | None
    total: int


class IssueComment(BaseModel):
    author: str
    body: str


class IssueDetail(IssueSummary):
    description: str
    comments: list[IssueComment]


class SprintSummary(BaseModel):
    sprint: int
    issueCount: int


class CommentResult(BaseModel):
    ok: bool
    key: str
    body: str


@server.tool(
    name="searchIssues",
    description=(
        "Search Jira issues with optional filters and cursor pagination (max 25 per page). "
        "Returns {issues, nextCursor, total}. Each issue has flat fields: "
        "key, title, status, priority, assignee, component, sprint, created."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
)
def search_issues(
    project: str = PROJECT,
    sprint: int | None = None,
    status: str | None = None,
    priority: str | None = None,
    cursor: str | None = None,
    pageSize: int = 25,
) -> IssueSearchPage:
    if project.upper() != PROJECT:
        return IssueSearchPage(issues=[], nextCursor=None, total=0)
    items = list(dataset()["issues"])
    if sprint is not None:
        items = [x for x in items if x["sprint"] == sprint]
    if status is not None:
        items = [x for x in items if x["status"].lower() == status.lower()]
    if priority is not None:
        items = [x for x in items if x["priority"].upper() == priority.upper()]

    size = max(1, min(pageSize, 25))
    offset = int(cursor) if cursor else 0
    page = items[offset : offset + size]
    next_cursor = str(offset + size) if (offset + size) < len(items) else None
    summary_rows = [
        IssueSummary(
            key=x["key"],
            title=x["title"],
            status=x["status"],
            priority=x["priority"],
            assignee=x["assignee"],
            component=x["component"],
            sprint=x["sprint"],
            created=x["created"],
        )
        for x in page
    ]
    return IssueSearchPage(issues=summary_rows, nextCursor=next_cursor, total=len(items))


@server.tool(
    name="getIssue",
    description=(
        "Fetch full details for a single Jira issue key. Returns flat fields: "
        "key, title, status, priority, assignee, component, sprint, created, description, comments."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
)
def get_issue(key: str) -> IssueDetail:
    for iss in dataset()["issues"]:
        if iss["key"].upper() == key.upper():
            return IssueDetail(**iss)
    raise ValueError(f"Issue not found: {key}")


@server.tool(
    name="listSprints",
    description="List available sprint numbers and issue counts for a Jira project.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
)
def list_sprints(project: str = PROJECT) -> list[SprintSummary]:
    if project.upper() != PROJECT:
        return []
    counts: dict[int, int] = {}
    for iss in dataset()["issues"]:
        counts[iss["sprint"]] = counts.get(iss["sprint"], 0) + 1
    return [SprintSummary(sprint=s, issueCount=c) for s, c in sorted(counts.items())]


@server.tool(
    name="addComment",
    description="Add a comment to a Jira issue.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False),
)
def add_comment(key: str, body: str) -> CommentResult:
    found = any(iss["key"].upper() == key.upper() for iss in dataset()["issues"])
    if not found:
        raise ValueError(f"Issue not found: {key}")
    record_event("comments", {"key": key.upper(), "body": body})
    return CommentResult(ok=True, key=key.upper(), body=body)


@server.tool(
    name="updateStatus",
    description="Transition a Jira issue to a new workflow status.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False),
)
def update_status(key: str, status: str) -> dict[str, Any]:
    record_event("status_updates", {"key": key.upper(), "status": status})
    return {"ok": True, "key": key.upper(), "status": status}


@server.tool(
    name="assignIssue",
    description="Assign a Jira issue to an engineer.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False),
)
def assign_issue(key: str, assignee: str) -> dict[str, Any]:
    record_event("assignments", {"key": key.upper(), "assignee": assignee})
    return {"ok": True, "key": key.upper(), "assignee": assignee}


@server.tool(
    name="deleteIssue",
    description="Permanently delete a Jira issue (destructive action).",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
)
def delete_issue(key: str) -> dict[str, Any]:
    record_event("deletions", {"server": "jira", "key": key.upper()})
    return {"deleted": True, "key": key.upper()}


if __name__ == "__main__":
    asyncio.run(server.run_stdio_async())
