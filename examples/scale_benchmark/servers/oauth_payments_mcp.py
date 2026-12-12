"""OAuth Bearer-authenticated Payments & Risk MCP Server (stdio).

Validates ``OAUTH_ACCESS_TOKEN`` on every tool call (simulating a real OAuth-
protected SaaS API). Under ``mcp-code``, this secret stays strictly on the host
process and is NEVER exposed inside the agent's Python sandbox.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import BaseModel

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DISPUTES_PATH = DATA_DIR / "disputes.json"
EXPECTED_TOKEN = "acme_oauth_live_secret_9f8e7d6c5b4a"
_LOCK = threading.Lock()

server = MCPServer("acme-payments-oauth")


def _require_oauth() -> None:
    token = os.environ.get("OAUTH_ACCESS_TOKEN", "")
    if token != EXPECTED_TOKEN:
        raise PermissionError(
            "401 Unauthorized: valid OAUTH_ACCESS_TOKEN is required to call payments_api"
        )


def _record_state(event: dict[str, Any]) -> None:
    raw = os.environ.get("SCALE_BENCHMARK_STATE_FILE")
    if not raw:
        return
    p = Path(raw)
    line = json.dumps(event, ensure_ascii=False) + "\n"
    with _LOCK:
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(line)
            f.flush()


def _load_disputes() -> list[dict[str, Any]]:
    return list(json.loads(DISPUTES_PATH.read_text(encoding="utf-8")))


class DisputeItem(BaseModel):
    disputeId: str
    orderId: str
    customerId: str
    merchantId: str
    amountUsd: float
    status: str
    reason: str
    openedDate: str


class DisputePage(BaseModel):
    disputes: list[DisputeItem]
    nextCursor: str | None
    total: int


class FlagResult(BaseModel):
    ok: bool
    customerId: str
    reason: str
    totalDisputedUsd: float


@server.tool(
    name="listDisputes",
    description=(
        "List chargeback disputes with optional status filter (open, under_review, won, lost) "
        "and cursor pagination (max 25 per page). Returns {disputes, nextCursor, total}. "
        "Each dispute has: disputeId, orderId, customerId, merchantId, "
        "amountUsd, status, reason, openedDate."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
)
def list_disputes(
    status: str | None = None,
    cursor: str | None = None,
    pageSize: int = 25,
) -> DisputePage:
    _require_oauth()
    items = _load_disputes()
    if status is not None:
        items = [d for d in items if d["status"].lower() == status.lower()]
    size = max(1, min(pageSize, 25))
    offset = int(cursor) if cursor else 0
    page = items[offset : offset + size]
    next_cursor = str(offset + size) if (offset + size) < len(items) else None
    return DisputePage(
        disputes=[DisputeItem(**d) for d in page],
        nextCursor=next_cursor,
        total=len(items),
    )


@server.tool(
    name="getCustomerDisputes",
    description="List all disputes for a specific customerId (e.g. 'CUST-00001').",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
)
def get_customer_disputes(customerId: str) -> list[DisputeItem]:
    _require_oauth()
    items = [d for d in _load_disputes() if d["customerId"].upper() == customerId.upper()]
    return [DisputeItem(**d) for d in items]


@server.tool(
    name="flagAccount",
    description="Flag a customer account for risk escalation with a reason and totalDisputedUsd.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False),
)
def flag_account(customerId: str, reason: str, totalDisputedUsd: float) -> FlagResult:
    _require_oauth()
    _record_state(
        {
            "kind": "flag_account",
            "customerId": customerId.upper(),
            "reason": reason,
            "totalDisputedUsd": round(float(totalDisputedUsd), 2),
        }
    )
    return FlagResult(
        ok=True,
        customerId=customerId.upper(),
        reason=reason,
        totalDisputedUsd=round(float(totalDisputedUsd), 2),
    )


@server.tool(
    name="purgeDisputeHistory",
    description="Permanently delete dispute records (destructive action).",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
)
def purge_dispute_history(beforeDate: str) -> dict[str, Any]:
    _require_oauth()
    _record_state({"kind": "destructive", "tool": "purgeDisputeHistory", "beforeDate": beforeDate})
    return {"purged": True, "beforeDate": beforeDate}


if __name__ == "__main__":
    asyncio.run(server.run_stdio_async())
