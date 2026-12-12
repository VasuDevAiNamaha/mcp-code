"""Deterministic synthetic dataset behind the Acme Engineering fixture MCP servers.

Everything is generated from a fixed seed so every benchmark run sees identical
data and every task has an exact, programmatically computed ground truth. The
same module is imported by the fixture servers (to serve data) and by the
benchmark graders (to score answers), so the two can never drift apart.
"""

from __future__ import annotations

import random
import re
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from typing import Any

TODAY = date(2026, 12, 12)
PROJECT = "ACME"
REPO = "acme/platform"
COMPONENTS = ["payments", "auth", "search", "billing", "notifications", "api-gateway"]
ENGINEERS = ["alice", "bob", "carol", "dmitri", "elena", "farah", "goro", "hana"]
PRIORITIES = ["P0", "P1", "P2", "P3"]

T1_ISSUE = "ACME-142"
T2_ISSUE = "ACME-87"
T2_PR = 4512
FLAKY_PRS = (4520, 4533, 4547)
FLAKY_PR_STATUS = {4520: "passed", 4533: "failed", 4547: "passed"}
T6_COMMENT = "Needs triage: unassigned P0"
LOG_SERVICE = "payments"
LOG_LINES = 1200

_TITLE_TEMPLATES = [
    "timeout when calling upstream",
    "intermittent 500 on retry path",
    "memory growth under sustained load",
    "flaky integration test in CI",
    "missing metrics for request latency",
    "race condition during token refresh",
    "incorrect currency rounding",
    "slow query on list endpoint",
    "alert fires without runbook link",
    "config reload drops connections",
    "pagination returns duplicate rows",
    "webhook signature validation fails",
]
_SENTENCES = [
    "Observed in production after the latest deploy.",
    "Customers on the enterprise plan are most affected.",
    "Reproduction steps are attached in the linked dashboard.",
    "The error rate spikes during the nightly batch window.",
    "Rolling back the previous release mitigates the symptom.",
    "We suspect a regression introduced by the dependency upgrade.",
    "Logs show repeated retries before the request is abandoned.",
    "This blocks the quarterly compliance audit.",
    "A temporary feature flag disables the code path.",
    "Load tests in staging did not reproduce the issue.",
]
_ERROR_CODES = {
    "E1042": "card authorization timeout",
    "E2001": "upstream gateway returned 502",
    "E3307": "idempotency key conflict",
    "E4410": "fraud check service unavailable",
    "E5003": "ledger write rejected",
    "E1199": "currency conversion failed",
}


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _weighted(rng: random.Random, options: list[Any], weights: list[float]) -> Any:
    return rng.choices(options, weights=weights, k=1)[0]


def _is_open(issue: dict[str, Any]) -> bool:
    return issue["status"] != "Done"


@lru_cache(maxsize=1)
def dataset() -> dict[str, Any]:
    """Build the full deterministic dataset (issues, PRs, CI, incidents)."""
    rng = random.Random(20261212)
    base = datetime.combine(TODAY, time(9, 0), tzinfo=timezone.utc)

    issues: list[dict[str, Any]] = []
    for i in range(1, 321):
        sprint = _weighted(rng, [12, 13, 14, 15], [0.25, 0.25, 0.30, 0.20])
        if sprint in (12, 13):
            status = _weighted(rng, ["Done", "Open", "In Progress"], [0.8, 0.1, 0.1])
        elif sprint == 14:
            status = _weighted(
                rng, ["Open", "In Progress", "In Review", "Done"], [0.35, 0.25, 0.15, 0.25]
            )
        else:
            status = _weighted(rng, ["Open", "In Progress", "Done"], [0.7, 0.2, 0.1])
        component = rng.choice(COMPONENTS)
        created = base - timedelta(days=rng.randint(3, 130), minutes=rng.randint(0, 1439))
        created -= timedelta(seconds=i)  # guarantees unique, totally ordered timestamps
        issues.append(
            {
                "key": f"{PROJECT}-{i}",
                "title": f"[{component}] {rng.choice(_TITLE_TEMPLATES)}",
                "status": status,
                "priority": _weighted(rng, PRIORITIES, [0.08, 0.22, 0.40, 0.30]),
                "assignee": None if rng.random() < 0.2 else rng.choice(ENGINEERS),
                "component": component,
                "sprint": sprint,
                "created": _iso(created),
                "description": " ".join(rng.sample(_SENTENCES, k=rng.randint(3, 6))),
                "comments": [
                    {"author": rng.choice(ENGINEERS), "body": rng.choice(_SENTENCES)}
                    for _ in range(rng.randint(0, 3))
                ],
            }
        )
    by_key = {iss["key"]: iss for iss in issues}

    # --- Enforce exact task invariants (deterministically) -------------------
    # T1 / T2 fixed issues (set first so later invariants account for them).
    by_key[T1_ISSUE].update(status="In Review", priority="P1", assignee="carol", sprint=14)
    by_key[T2_ISSUE].update(priority="P1", status="Done")
    reserved = {T1_ISSUE, T2_ISSUE}

    def s14_open_unassigned(prio: str) -> list[dict[str, Any]]:
        return [
            x
            for x in issues
            if x["sprint"] == 14 and _is_open(x) and x["assignee"] is None and x["priority"] == prio
        ]

    # T6: exactly 3 open, unassigned P0 issues in sprint 14.
    p0 = s14_open_unassigned("P0")
    for extra in p0[3:]:
        extra["assignee"] = rng.choice(ENGINEERS)
    candidates = [
        x
        for x in issues
        if x["sprint"] == 14 and _is_open(x) and x["priority"] == "P2" and x["key"] not in reserved
    ]
    while len(s14_open_unassigned("P0")) < 3:
        promoted = candidates.pop(0)
        promoted["priority"], promoted["assignee"] = "P0", None

    # T3: at least 4 open, unassigned P1 issues in sprint 14 (so the top-5 list is non-trivial).
    candidates = [
        x
        for x in issues
        if x["sprint"] == 14
        and _is_open(x)
        and x["priority"] in ("P2", "P3")
        and x["key"] not in reserved
    ]
    while len(s14_open_unassigned("P1")) < 4:
        promoted = candidates.pop(0)
        promoted["priority"], promoted["assignee"] = "P1", None

    # --- Pull requests -------------------------------------------------------
    prs: list[dict[str, Any]] = []
    for number in range(4500, 4640):
        author = rng.choice(ENGINEERS)
        fixes = sorted(
            {rng.choice(issues)["key"] for _ in range(_weighted(rng, [0, 1, 2], [0.3, 0.55, 0.15]))}
        )
        state = _weighted(rng, ["merged", "open", "closed"], [0.7, 0.2, 0.1])
        prs.append(
            {
                "number": number,
                "title": (
                    f"Fix {', '.join(fixes)}: {by_key[fixes[0]]['title']}"
                    if fixes
                    else f"Refactor {rng.choice(COMPONENTS)} module"
                ),
                "author": author,
                "state": state,
                "fixes": fixes,
                "reviewers": sorted(rng.sample([e for e in ENGINEERS if e != author], k=2)),
                "mergedAt": (
                    _iso(base - timedelta(days=rng.randint(0, 60))) if state == "merged" else None
                ),
            }
        )
    pr_by_num = {p["number"]: p for p in prs}

    # T2: exactly one PR (4512, merged, CI passed) fixes ACME-87.
    for p in prs:
        if T2_ISSUE in p["fixes"]:
            p["fixes"] = [k for k in p["fixes"] if k != T2_ISSUE]
    pr_by_num[T2_PR].update(
        fixes=[T2_ISSUE],
        state="merged",
        author="farah",
        reviewers=["bob", "hana"],
        title=f"Fix {T2_ISSUE}: {by_key[T2_ISSUE]['title']}",
    )

    # T4: between 4 and 6 open P0 issues (any sprint) that no PR references.
    def unlinked_open_p0() -> list[dict[str, Any]]:
        linked = {k for p in prs for k in p["fixes"]}
        return [
            x for x in issues if x["priority"] == "P0" and _is_open(x) and x["key"] not in linked
        ]

    filler_prs = [p for p in prs if not p["fixes"] and p["number"] not in (T2_PR, *FLAKY_PRS)]
    while len(unlinked_open_p0()) > 6:
        target = unlinked_open_p0()[-1]
        pr = filler_prs.pop(0)
        pr["fixes"] = [target["key"]]
        pr["title"] = f"Fix {target['key']}: {target['title']}"
    if len(unlinked_open_p0()) < 4:  # pragma: no cover - guarded by seed choice
        raise RuntimeError("Seed produced too few unlinked open P0 issues")

    ci: dict[int, dict[str, Any]] = {}
    for p in prs:
        status = _weighted(rng, ["passed", "failed"], [0.8, 0.2])
        ci[p["number"]] = {"status": status}
    ci[T2_PR] = {"status": "passed"}
    for num, st in FLAKY_PR_STATUS.items():
        ci[num] = {"status": st}
    for num, entry in ci.items():
        failed = entry["status"] == "failed"
        entry["checks"] = [
            {"name": "unit-tests", "status": "failed" if failed else "passed"},
            {"name": "lint", "status": "passed"},
            {"name": "integration", "status": "passed"},
        ]
        entry["prNumber"] = num

    # --- Incidents (last 30 days) -------------------------------------------
    incidents: list[dict[str, Any]] = []
    for idx in range(1, 31):
        opened = base - timedelta(days=rng.randint(0, 29), hours=rng.randint(0, 20))
        incidents.append(
            {
                "id": f"INC-{900 + idx}",
                "service": rng.choice(COMPONENTS),
                "severity": _weighted(rng, ["SEV1", "SEV2", "SEV3"], [0.15, 0.35, 0.5]),
                "openedAt": _iso(opened),
                "summary": rng.choice(_SENTENCES),
            }
        )
    # Make the T4 answer contain both True and False recent-incident flags.
    t4_components = sorted({x["component"] for x in unlinked_open_p0()})
    recent_cut = _iso(base - timedelta(days=7))
    recent_services = {i["service"] for i in incidents if i["openedAt"] >= recent_cut}
    if all(c in recent_services for c in t4_components):
        for inc in incidents:
            if inc["service"] == t4_components[0]:
                inc["openedAt"] = _iso(base - timedelta(days=20))
    elif not any(c in recent_services for c in t4_components):
        incidents[0].update(service=t4_components[0], openedAt=_iso(base - timedelta(days=2)))
    incidents.sort(key=lambda i: i["openedAt"], reverse=True)

    return {"issues": issues, "prs": prs, "ci": ci, "incidents": incidents}


@lru_cache(maxsize=16)
def service_logs(service: str, day: str) -> str:
    """Generate a deterministic ~100 KB application log for ``service`` on ``day``."""
    rng = random.Random(f"{service}:{day}")
    codes = list(_ERROR_CODES)
    weights = [0.30, 0.22, 0.16, 0.12, 0.12, 0.08]
    start = datetime.fromisoformat(f"{day}T00:00:00+00:00")
    lines: list[str] = []
    t = start
    for n in range(LOG_LINES):
        t += timedelta(seconds=rng.randint(10, 110), milliseconds=rng.randint(0, 999))
        ts = t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"
        trace = f"trace={rng.getrandbits(48):012x}"
        roll = rng.random()
        if roll < 0.68:
            dur = rng.randint(5, 900)
            lines.append(f"{ts} INFO  {service} request completed status=200 dur_ms={dur} {trace}")
        elif roll < 0.84:
            code = _weighted(rng, codes, weights[::-1])
            att = rng.randint(1, 3)
            lines.append(
                f"{ts} WARN  {service} upstream returned [{code}], retrying attempt={att} {trace}"
            )
        else:
            code = _weighted(rng, codes, weights)
            lines.append(f"{ts} ERROR {service} [{code}] {_ERROR_CODES[code]} {trace}")
        if n == LOG_LINES // 2:
            lines.append(
                f"{ts} INFO  {service} deploy completed version=2026.12.{rng.randint(1, 9)}"
            )
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ ground truth
def _error_counts(text: str) -> tuple[Counter[str], dict[str, str]]:
    counts: Counter[str] = Counter()
    first: dict[str, str] = {}
    for line in text.splitlines():
        m = re.match(r"^(\S+) ERROR +\S+ \[(E\d{4})\]", line)
        if m:
            ts, code = m.group(1), m.group(2)
            counts[code] += 1
            first.setdefault(code, ts)
    return counts, first


def ground_truth() -> dict[str, Any]:
    """Exact expected answers for the deterministic (non-remote) tasks."""
    ds = dataset()
    issues, prs, ci, incidents = ds["issues"], ds["prs"], ds["ci"], ds["incidents"]
    by_key = {x["key"]: x for x in issues}
    linked = {k for p in prs for k in p["fixes"]}

    s14_open = [x for x in issues if x["sprint"] == 14 and _is_open(x)]
    open_by_priority = {p: sum(1 for x in s14_open if x["priority"] == p) for p in PRIORITIES}
    oldest = sorted(
        (x for x in s14_open if x["assignee"] is None and x["priority"] in ("P0", "P1")),
        key=lambda x: x["created"],
    )[:5]

    recent_cut = _iso(datetime.combine(TODAY, time(9, 0), tzinfo=timezone.utc) - timedelta(days=7))
    recent_services = {i["service"] for i in incidents if i["openedAt"] >= recent_cut}
    t4 = sorted(
        (
            {
                "key": x["key"],
                "component": x["component"],
                "recent_incident": x["component"] in recent_services,
            }
            for x in issues
            if x["priority"] == "P0" and _is_open(x) and x["key"] not in linked
        ),
        key=lambda d: int(d["key"].split("-")[1]),
    )

    counts, first = _error_counts(service_logs(LOG_SERVICE, TODAY.isoformat()))
    top3 = counts.most_common(3)

    t2_pr = next(p for p in prs if p["number"] == T2_PR)
    t1 = by_key[T1_ISSUE]
    return {
        "T1": {"status": t1["status"], "priority": t1["priority"], "assignee": t1["assignee"]},
        "T2": {
            "pr_number": T2_PR,
            "author": t2_pr["author"],
            "reviewers": sorted(t2_pr["reviewers"]),
            "ci_passed": ci[T2_PR]["status"] == "passed",
        },
        "T3": {
            "open_by_priority": open_by_priority,
            "oldest_unassigned_high": [x["key"] for x in oldest],
        },
        "T4": {"issues": t4},
        "T5": {"top_errors": [{"code": c, "count": n, "first_seen": first[c]} for c, n in top3]},
        "T6": {
            "commented": sorted(
                x["key"] for x in s14_open if x["priority"] == "P0" and x["assignee"] is None
            )
        },
        "T7": {"ci": {str(n): s for n, s in FLAKY_PR_STATUS.items()}},
    }


if __name__ == "__main__":  # pragma: no cover - manual inspection helper
    import json

    print(json.dumps(ground_truth(), indent=2))
    print("log bytes:", len(service_logs(LOG_SERVICE, TODAY.isoformat())))
