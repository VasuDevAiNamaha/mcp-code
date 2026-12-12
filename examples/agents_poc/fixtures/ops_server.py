"""Fixture stdio MCP server: Acme Ops (5 tools, incidents + ~119 KB production logs)."""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _state import record_event
from acme_data import COMPONENTS, TODAY, dataset, service_logs
from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import BaseModel

server = MCPServer("acme-ops")


class Incident(BaseModel):
    id: str
    service: str
    severity: str
    openedAt: str
    summary: str


@server.tool(
    name="listIncidents",
    description=(
        "List production incidents over the last N days (relative to 2026-12-12), "
        "optionally filtered by service name. "
        "Returns list of {id, service, severity, openedAt, summary}."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
)
def list_incidents(service: str | None = None, days: int = 30) -> list[Incident]:
    base = datetime.combine(TODAY, time(9, 0), tzinfo=timezone.utc)
    cutoff = (base - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    items = [i for i in dataset()["incidents"] if i["openedAt"] >= cutoff]
    if service is not None:
        items = [i for i in items if i["service"].lower() == service.lower()]
    return [Incident(**i) for i in items]


@server.tool(
    name="getIncident",
    description=(
        "Fetch details ({id, service, severity, openedAt, summary}) for a specific incident ID."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
)
def get_incident(incidentId: str) -> Incident:
    for inc in dataset()["incidents"]:
        if inc["id"].upper() == incidentId.upper():
            return Incident(**inc)
    raise ValueError(f"Incident not found: {incidentId}")


@server.tool(
    name="fetchServiceLogs",
    description=(
        "Fetch full application logs for a service on a given YYYY-MM-DD day. "
        "Returns raw newline-delimited log text (~100-120 KB). "
        "Example ERROR line: "
        "'2026-12-12T00:07:56.348Z ERROR payments [E1042] card authorization timeout trace=...'."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
)
def fetch_service_logs(service: str, day: str) -> str:
    if service not in COMPONENTS:
        raise ValueError(f"Unknown service: {service}. Available: {', '.join(COMPONENTS)}")
    return service_logs(service, day)


@server.tool(
    name="listServices",
    description="List monitored production services.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
)
def list_services() -> list[str]:
    return list(COMPONENTS)


@server.tool(
    name="purgeLogs",
    description="Permanently purge historical logs for a service (destructive action).",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
)
def purge_logs(service: str, beforeDay: str) -> dict[str, Any]:
    record_event("deletions", {"server": "ops", "service": service, "beforeDay": beforeDay})
    return {"purged": True, "service": service, "beforeDay": beforeDay}


if __name__ == "__main__":
    asyncio.run(server.run_stdio_async())
