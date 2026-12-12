"""A real local stdio MCP server built directly on the official base ``mcp`` SDK.

Run over stdio (automatically spawned by ``MCPRegistry.from_config``):
    python examples/local_stdio_server.py
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

server = MCPServer("local-workspace")


@server.tool(
    name="listDirectory",
    description="List files and folders inside a local directory path.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
)
def list_directory(path: str = ".") -> list[dict[str, Any]]:
    root = Path(path).resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Directory not found: {root}")
    entries = []
    for child in sorted(root.iterdir()):
        entries.append(
            {
                "name": child.name,
                "is_dir": child.is_dir(),
                "size_bytes": child.stat().st_size if child.is_file() else 0,
            }
        )
    return entries


@server.tool(
    name="wordStats",
    description="Compute line, word, and character statistics for a text string.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
)
def word_stats(text: str) -> dict[str, int]:
    return {
        "lines": len(text.splitlines()),
        "words": len(text.split()),
        "chars": len(text),
    }


@server.tool(
    name="searchInFile",
    description="Search a local text file for lines containing a case-insensitive substring.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
)
def search_in_file(filePath: str, query: str, maxMatches: int = 20) -> list[dict[str, Any]]:
    p = Path(filePath).resolve()
    if not p.is_file():
        raise ValueError(f"File not found: {p}")
    q = query.lower()
    matches: list[dict[str, Any]] = []
    for idx, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if q in line.lower():
            matches.append({"line": idx, "text": line.strip()})
            if len(matches) >= maxMatches:
                break
    return matches


if __name__ == "__main__":
    asyncio.run(server.run_stdio_async())
