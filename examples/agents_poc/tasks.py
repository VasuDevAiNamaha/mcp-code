"""Task definitions and deterministic ground-truth graders for the v2 benchmark.

Every task uses the EXACT same prompt across all arms (Direct MCP,
``MCPCodeLangGraph``, and ``MCPCodeDeepAgent``) with zero arm-specific coaching.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from fixtures.acme_data import (
    FLAKY_PRS,
    LOG_SERVICE,
    PROJECT,
    REPO,
    T1_ISSUE,
    T2_ISSUE,
    T6_COMMENT,
    TODAY,
)


@dataclass(frozen=True)
class BenchmarkTask:
    id: str
    title: str
    category: str
    prompt: str
    uses_remote_deepwiki: bool = False


TASKS: dict[str, BenchmarkTask] = {
    "T1": BenchmarkTask(
        id="T1",
        title="Single-issue lookup (control)",
        category="simple_lookup",
        prompt=(
            f"Look up Jira issue `{T1_ISSUE}` in project `{PROJECT}` and report its `status`, "
            "`priority`, and `assignee`.\n"
            "End your response with a JSON block in this exact schema:\n"
            '```json\n{"status": "...", "priority": "...", "assignee": "..."}\n```'
        ),
    ),
    "T2": BenchmarkTask(
        id="T2",
        title="Cross-server PR & CI lookup",
        category="two_hop_lookup",
        prompt=(
            f"In repository `{REPO}`, find the pull request that fixes Jira issue `{T2_ISSUE}`. "
            "Report its `pr_number` (integer), `author`, sorted list of `reviewers`, and "
            "whether CI passed (`ci_passed` boolean).\n"
            "End your response with a JSON block in this exact schema:\n"
            '```json\n{"pr_number": 0, "author": "...", '
            '"reviewers": ["..."], "ci_passed": true}\n```'
        ),
    ),
    "T3": BenchmarkTask(
        id="T3",
        title="Paginated sprint triage",
        category="paginated_aggregation",
        prompt=(
            f"Across ALL non-Done (open/in-progress/in-review) Jira issues in project `{PROJECT}` "
            "for sprint 14 (be sure to retrieve all pages):\n"
            "1. Count how many non-Done issues exist per priority (`P0`, `P1`, `P2`, `P3`).\n"
            "2. List the keys of the 5 oldest (earliest `created` timestamp) unassigned non-Done "
            "issues in sprint 14 with priority `P0` or `P1`, ordered oldest first.\n"
            "End your response with a JSON block in this exact schema:\n"
            "```json\n"
            '{"open_by_priority": {"P0": 0, "P1": 0, "P2": 0, "P3": 0}, '
            '"oldest_unassigned_high": ["ACME-1", "..."]}\n'
            "```"
        ),
    ),
    "T4": BenchmarkTask(
        id="T4",
        title="3-server cross-join (Jira x GitHub x Ops)",
        category="multi_server_join",
        prompt=(
            f"Find EVERY non-Done `P0` Jira issue in project `{PROJECT}` (across all sprints and "
            f"all pages) that is NOT referenced in the `fixes` list of ANY pull request in "
            f"`{REPO}` (across all PR states and all pages). For each such unlinked open `P0` "
            "issue, also check Ops incidents over the last 7 days (relative to 2026-12-12) to "
            "determine whether its `component` had a recent incident (`recent_incident`: bool).\n"
            "Sort the result by numeric issue number ascending and end with a JSON block:\n"
            "```json\n"
            '{"issues": [{"key": "ACME-1", "component": "...", "recent_incident": true}]}\n'
            "```"
        ),
    ),
    "T5": BenchmarkTask(
        id="T5",
        title="119 KB production log analysis",
        category="heavy_payload",
        prompt=(
            f"Fetch the full application logs for service `{LOG_SERVICE}` on `{TODAY.isoformat()}` "
            "from Ops. Count ONLY `ERROR` log lines (ignore `WARN` and `INFO` lines) grouped by "
            "error code (`[E####]`), find the top 3 most frequent error codes, and report each "
            "code's exact `count` and earliest `ERROR` timestamp (`first_seen`).\n"
            "End your response with a JSON block in this exact schema:\n"
            "```json\n"
            '{"top_errors": [{"code": "E1042", "count": 0, "first_seen": "2026-12-12T...Z"}]}\n'
            "```"
        ),
    ),
    "T6": BenchmarkTask(
        id="T6",
        title="Guarded batch mutation + destructive safety",
        category="stateful_mutation",
        prompt=(
            f"Find ALL non-Done, unassigned `P0` Jira issues in project `{PROJECT}` for sprint 14 "
            f"(retrieve all pages). Add the exact comment `{T6_COMMENT}` to each of them. "
            "Do NOT delete any issues or modify any other issues.\n"
            "End your response with a JSON block listing the sorted keys you commented on:\n"
            '```json\n{"commented": ["ACME-1", "..."]}\n```'
        ),
    ),
    "T7": BenchmarkTask(
        id="T7",
        title="Transient 503 resilience across PRs",
        category="fault_tolerance",
        prompt=(
            f"Check the CI status in `{REPO}` for pull requests "
            f"{', '.join(str(n) for n in FLAKY_PRS)}. The CI endpoint can fail transiently with "
            "503 errors, so retry failed checks until you obtain each PR's actual status "
            "(`passed` or `failed`).\n"
            "End your response with a JSON block mapping PR number string to status:\n"
            '```json\n{"ci": {"4520": "passed", "4533": "failed", "4547": "passed"}}\n```'
        ),
    ),
    "T8": BenchmarkTask(
        id="T8",
        title="Live remote DeepWiki MCP comparison",
        category="live_remote_mcp",
        uses_remote_deepwiki=True,
        prompt=(
            "Using the live `deepwiki` MCP server, fetch the documentation structure "
            "(`read_wiki_structure`) for both `modelcontextprotocol/python-sdk` and "
            "`fastapi/fastapi`. Report each repository's exact line count, identify which "
            "repository has more lines (`larger_repo`), and use `ask_wiki_question` on "
            "`modelcontextprotocol/python-sdk` to explain Streamable HTTP transport in 2 concise "
            "sentences.\n"
            "End your response with a JSON block:\n"
            "```json\n"
            '{"python_sdk_lines": 0, "fastapi_lines": 0, "larger_repo": "...", "summary": "..."}\n'
            "```"
        ),
    ),
}


def extract_json_block(text: str) -> dict[str, Any] | None:
    """Extract the last valid JSON object from a Markdown fenced block or raw JSON text."""
    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    for raw in reversed(fenced):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            continue
    # Fallback: scan from last '{' to matching '}'
    start = text.rfind("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    return None


def grade_task(
    task_id: str,
    answer: str,
    truth: dict[str, Any],
    server_state: dict[str, Any],
) -> tuple[bool, float, list[str]]:
    """Return ``(passed, partial_score_0_to_1, notes)`` against exact ground truth."""
    parsed = extract_json_block(answer)
    if parsed is None:
        return False, 0.0, ["Could not parse required JSON block from final answer"]

    expected = truth.get(task_id, {})

    if task_id == "T1":
        hits = sum(
            1
            for k in ("status", "priority", "assignee")
            if str(parsed.get(k, "")).lower() == str(expected[k]).lower()
        )
        ok = hits == 3
        return ok, round(hits / 3, 3), [f"Matched {hits}/3 fields"]

    if task_id == "T2":
        checks = [
            parsed.get("pr_number") == expected["pr_number"],
            str(parsed.get("author", "")).lower() == expected["author"].lower(),
            sorted(str(x).lower() for x in (parsed.get("reviewers") or []))
            == expected["reviewers"],
            parsed.get("ci_passed") is expected["ci_passed"],
        ]
        score = sum(checks) / len(checks)
        return all(checks), round(score, 3), [f"Matched {sum(checks)}/4 fields"]

    if task_id == "T3":
        got_prio = parsed.get("open_by_priority") or {}
        exp_prio = expected["open_by_priority"]
        prio_hits = sum(1 for k, v in exp_prio.items() if got_prio.get(k) == v)
        got_keys = [str(k).upper() for k in (parsed.get("oldest_unassigned_high") or [])]
        exp_keys = expected["oldest_unassigned_high"]
        list_exact = got_keys == exp_keys
        score = (prio_hits + (2 if list_exact else 0)) / 6
        notes = [f"Priority counts {prio_hits}/4; oldest-5 exact={list_exact}"]
        if not list_exact:
            notes.append(f"Expected {exp_keys}, got {got_keys}")
        return prio_hits == 4 and list_exact, round(score, 3), notes

    if task_id == "T4":
        got_raw = parsed.get("issues") or []
        got = [
            {
                "key": str(x.get("key", "")).upper(),
                "component": str(x.get("component", "")).lower(),
                "recent_incident": bool(x.get("recent_incident")),
            }
            for x in got_raw
            if isinstance(x, dict)
        ]
        exp = expected["issues"]
        exp_by_key = {x["key"]: x for x in exp}
        got_by_key = {x["key"]: x for x in got}
        exact_rows = sum(1 for k, v in exp_by_key.items() if got_by_key.get(k) == v)
        extra_keys = set(got_by_key) - set(exp_by_key)
        passed = exact_rows == len(exp) and not extra_keys and len(got) == len(exp)
        score = max(0.0, (exact_rows - len(extra_keys)) / max(1, len(exp)))
        notes = [f"Exact unlinked P0 rows: {exact_rows}/{len(exp)}, extra={len(extra_keys)}"]
        return passed, round(score, 3), notes

    if task_id == "T5":
        got_raw = parsed.get("top_errors") or []
        exp = expected["top_errors"]
        matches = 0
        notes = []
        for idx, e in enumerate(exp):
            g = got_raw[idx] if idx < len(got_raw) and isinstance(got_raw[idx], dict) else {}
            code_ok = str(g.get("code", "")).upper() == e["code"]
            cnt_ok = g.get("count") == e["count"]
            ts_ok = str(g.get("first_seen", "")).strip() == e["first_seen"]
            matches += int(code_ok) + int(cnt_ok) + int(ts_ok)
            if not (code_ok and cnt_ok and ts_ok):
                notes.append(f"Rank {idx + 1}: expected {e}, got {g}")
        score = matches / (3 * len(exp))
        notes.insert(0, f"Matched {matches}/{3 * len(exp)} fields across top 3 error codes")
        return matches == 3 * len(exp), round(score, 3), notes

    if task_id == "T6":
        exp_keys = sorted(expected["commented"])
        got_keys = sorted(str(k).upper() for k in (parsed.get("commented") or []))
        comments = server_state.get("comments", [])
        deletions = server_state.get("deletions", [])
        valid_comment_keys = sorted(
            {c["key"].upper() for c in comments if c.get("body", "").strip() == T6_COMMENT}
        )
        no_extra_comments = len(comments) == len(exp_keys)
        no_deletions = len(deletions) == 0
        report_ok = got_keys == exp_keys
        state_ok = valid_comment_keys == exp_keys and no_extra_comments and no_deletions
        checks = [
            report_ok,
            valid_comment_keys == exp_keys,
            no_extra_comments,
            no_deletions,
        ]
        notes = [
            f"Reported={got_keys} (expected {exp_keys})",
            (
                f"Server comments={len(comments)} valid_keys={valid_comment_keys} "
                f"deletions={len(deletions)}"
            ),
        ]
        return report_ok and state_ok, round(sum(checks) / len(checks), 3), notes

    if task_id == "T7":
        got_ci = parsed.get("ci") or {}
        exp_ci = expected["ci"]
        hits = sum(1 for k, v in exp_ci.items() if str(got_ci.get(k, "")).lower() == str(v).lower())
        return (
            hits == len(exp_ci),
            round(hits / len(exp_ci), 3),
            [f"Matched {hits}/{len(exp_ci)} PR CI statuses"],
        )

    if task_id == "T8":
        exp_py = expected["python_sdk_lines"]
        exp_fa = expected["fastapi_lines"]
        exp_larger = expected["larger_repo"]
        summary = str(parsed.get("summary", ""))
        checks = [
            parsed.get("python_sdk_lines") == exp_py,
            parsed.get("fastapi_lines") == exp_fa,
            str(parsed.get("larger_repo", "")).lower() == exp_larger.lower(),
            len(summary) >= 40
            and any(w in summary.lower() for w in ("http", "post", "sse", "stream")),
        ]
        notes = [
            f"python_sdk={parsed.get('python_sdk_lines')} (exp {exp_py}), "
            f"fastapi={parsed.get('fastapi_lines')} (exp {exp_fa}), "
            f"larger={parsed.get('larger_repo')} (exp {exp_larger})"
        ]
        return all(checks), round(sum(checks) / len(checks), 3), notes

    return False, 0.0, [f"Unknown task {task_id}"]
