"""Example 01: Standalone Python usage of ``mcp-code`` (no agent framework required).

Run:
    uv run python examples/01_standalone_python.py
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from _demo_server import demo_registry

from mcp_code import (
    CacheMiddleware,
    PolicyGate,
    PolicyViolation,
    ToolCaller,
    Trace,
    render_registry_api,
)


def main() -> None:
    with demo_registry() as registry, tempfile.TemporaryDirectory() as tmp:
        scratch = Path(tmp)

        # 1. Live Python class rendering — zero static stub files on disk!
        print("=== Live Python Classes Rendered for LLM Context ===")
        print(render_registry_api(registry))
        print()

        trace = Trace()
        cache = CacheMiddleware(ttl_seconds=60.0)
        atlassian = registry.connector("atlassian").with_trace(trace).use(cache)
        github = registry.connector("github").with_trace(trace).use(cache)

        # 2. Direct Pythonic calls (snake_case auto-maps to camelCase schema args)
        ticket = atlassian.get_jira_ticket(issue_key="ENG-101").unwrap()
        cached_res = atlassian.get_jira_ticket(issue_key="ENG-101")
        print(f"Single ticket: {ticket} (2nd call cached={cached_res.meta.get('cached')})")

        # 3. Iterable + parallel batch with file sink (JSONL)
        batch_file = scratch / "tickets.jsonl"
        batch = ToolCaller(
            atlassian,
            [
                ("getJiraTicket", {"issueKey": "ENG-101"}),
                ("getJiraTicket", {"issueKey": "ENG-102"}),
            ],
        ).save_to_file(batch_file, format="jsonl", append=True)

        fetched = [r.unwrap() for r in batch.parallel(max_concurrency=2)]
        print(f"Parallel batch fetched {len(fetched)} tickets -> saved to {batch_file}")

        # 4. Auto-pagination across all Jira pages + cross-reference GitHub PRs locally
        all_issues = [
            issue
            for page in atlassian.paginate("searchJiraTickets", {"jql": "sprint = 14"})
            for issue in page.unwrap()["issues"]
        ]
        open_prs = github.list_pull_requests(repo="acme/core", state="open").unwrap()
        report = [
            {
                "key": issue["key"],
                "summary": issue["summary"],
                "pr": next(
                    (pr["url"] for pr in open_prs if issue["key"] in pr["title"]),
                    None,
                ),
            }
            for issue in all_issues
        ]
        print("Cross-MCP report:", json.dumps(report, indent=2))

        # 5. Dry-run preview + PolicyGate safety rails
        preview = atlassian.dry_run().delete_jira_ticket(issue_key="ENG-101").unwrap()
        print("Dry-run preview:", preview)

        safe = atlassian.with_policy(PolicyGate(max_calls=10, allow_destructive=False))
        try:
            safe.delete_jira_ticket(issue_key="ENG-101")
        except PolicyViolation as exc:
            print("PolicyGate blocked destructive call:", exc)
        print(f"Total MCP calls traced: {len(trace.records)}")


if __name__ == "__main__":
    main()
