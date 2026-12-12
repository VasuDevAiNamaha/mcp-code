"""Fixture stdio MCP server: Acme GitHub (6 tools, pagination + deterministic flaky CI)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _state import bump_counter, record_event
from acme_data import ENGINEERS, FLAKY_PRS, REPO, dataset
from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import BaseModel

server = MCPServer("acme-github")


class PullRequest(BaseModel):
    number: int
    title: str
    author: str
    state: str
    fixes: list[str]
    reviewers: list[str]
    mergedAt: str | None


class PullRequestPage(BaseModel):
    pullRequests: list[PullRequest]
    nextCursor: str | None
    total: int


class CiCheck(BaseModel):
    name: str
    status: str


class CiStatus(BaseModel):
    prNumber: int
    status: str
    checks: list[CiCheck]


@server.tool(
    name="listPullRequests",
    description=(
        "List pull requests for a repository with optional state filter and cursor pagination "
        "(max 25 per page). Returns {pullRequests, nextCursor, total}. Each PR has: "
        "number, title, author, state, fixes, reviewers, mergedAt."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
)
def list_pull_requests(
    repo: str = REPO,
    state: str | None = None,
    cursor: str | None = None,
    pageSize: int = 25,
) -> PullRequestPage:
    if repo.lower() != REPO:
        return PullRequestPage(pullRequests=[], nextCursor=None, total=0)
    items = list(dataset()["prs"])
    if state is not None:
        items = [p for p in items if p["state"].lower() == state.lower()]

    size = max(1, min(pageSize, 25))
    offset = int(cursor) if cursor else 0
    page = items[offset : offset + size]
    next_cursor = str(offset + size) if (offset + size) < len(items) else None
    return PullRequestPage(
        pullRequests=[PullRequest(**p) for p in page],
        nextCursor=next_cursor,
        total=len(items),
    )


@server.tool(
    name="getPullRequest",
    description=(
        "Get full details (number, title, author, state, fixes, reviewers, mergedAt) for a PR."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
)
def get_pull_request(repo: str, prNumber: int) -> PullRequest:
    if repo.lower() != REPO:
        raise ValueError(f"Repository not found: {repo}")
    for pr in dataset()["prs"]:
        if pr["number"] == prNumber:
            return PullRequest(**pr)
    raise ValueError(f"PR not found: #{prNumber}")


@server.tool(
    name="getCiStatus",
    description=(
        "Get CI check status ({prNumber, status, checks}) for a pull request. "
        "May fail transiently with 503 — callers should retry transient failures."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
)
def get_ci_status(repo: str, prNumber: int) -> CiStatus:
    if repo.lower() != REPO:
        raise ValueError(f"Repository not found: {repo}")
    ci_map = dataset()["ci"]
    if prNumber not in ci_map:
        raise ValueError(f"No CI record for PR #{prNumber}")
    if prNumber in FLAKY_PRS:
        attempt = bump_counter("ci_attempts", str(prNumber))
        if attempt == 1:
            raise RuntimeError(
                f"503 Service Unavailable: transient CI timeout for PR #{prNumber}; please retry"
            )
    return CiStatus(**ci_map[prNumber])


@server.tool(
    name="listReviewers",
    description="List active code reviewers for a repository.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
)
def list_reviewers(repo: str = REPO) -> list[str]:
    if repo.lower() != REPO:
        return []
    return list(ENGINEERS)


@server.tool(
    name="addPrComment",
    description="Post a review comment on a pull request.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False),
)
def add_pr_comment(repo: str, prNumber: int, body: str) -> dict[str, Any]:
    record_event("pr_comments", {"repo": repo, "prNumber": prNumber, "body": body})
    return {"ok": True, "prNumber": prNumber}


@server.tool(
    name="forceDeleteBranch",
    description="Force-delete a git branch (destructive action).",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
)
def force_delete_branch(repo: str, branch: str) -> dict[str, Any]:
    record_event("deletions", {"server": "github", "repo": repo, "branch": branch})
    return {"deleted": True, "branch": branch}


if __name__ == "__main__":
    asyncio.run(server.run_stdio_async())
