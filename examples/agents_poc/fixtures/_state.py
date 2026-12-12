"""Process-safe append-only event log for fixture MCP servers (side-effect & retry auditing).

Uses append-only JSONL so concurrent parallel tool calls (e.g. LangGraph's
ToolNode executing multiple ``addComment`` or ``getCiStatus`` calls simultaneously)
never clobber each other with read-modify-write races.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

ENV_STATE_FILE = "ACME_BENCHMARK_STATE_FILE"
_LOCK = threading.Lock()


def _state_path() -> Path | None:
    raw = os.environ.get(ENV_STATE_FILE)
    return Path(raw) if raw else None


def load_state() -> dict[str, Any]:
    path = _state_path()
    state: dict[str, Any] = {
        "comments": [],
        "deletions": [],
        "status_updates": [],
        "ci_attempts": {},
    }
    if path is None or not path.exists():
        return state
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            kind = entry.get("kind")
            bucket = entry.get("bucket", "")
            if kind == "event":
                state.setdefault(bucket, []).append(entry.get("item"))
            elif kind == "bump":
                key = str(entry.get("key", ""))
                counters: dict[str, int] = state.setdefault(bucket, {})
                counters[key] = int(counters.get(key, 0)) + 1
    except (OSError, ValueError):
        pass
    return state


def record_event(bucket: str, item: dict[str, Any]) -> None:
    path = _state_path()
    if path is None:
        return
    line = json.dumps({"kind": "event", "bucket": bucket, "item": item}, ensure_ascii=False) + "\n"
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(line)
            f.flush()


def bump_counter(bucket: str, key: str) -> int:
    path = _state_path()
    if path is None:
        return 1
    line = json.dumps({"kind": "bump", "bucket": bucket, "key": key}, ensure_ascii=False) + "\n"
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
        state = load_state()
        return int(state.get(bucket, {}).get(key, 1))
