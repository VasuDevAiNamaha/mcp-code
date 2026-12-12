"""Tests for Issue #16: MCP 2.3 typed schemas, CacheMiddleware, API dedup, and Windows paths."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from mcp_types import AudioContent, CallToolResult, ImageContent, ResourceLink, TextContent

from mcp_code import (
    BaseBackend,
    CacheMiddleware,
    MCPRegistry,
    ScriptRunner,
    ToolResult,
    ToolSpec,
    render_connector_class,
)
from mcp_code.adapters import MCPCodeADK, MCPCodeLangGraph
from mcp_code.adapters.deepagents import _normalize_windows_virtual_paths


def test_render_mcp_23_wrapped_and_nested_output_schemas() -> None:
    specs = [
        ToolSpec(
            server="demo",
            name="fetchLogs",
            description="Return raw logs.",
            output_schema={
                "type": "object",
                "properties": {"result": {"type": "string"}},
                "required": ["result"],
            },
            read_only=True,
        ),
        ToolSpec(
            server="demo",
            name="listDays",
            description="Return available day strings.",
            output_schema={
                "type": "object",
                "properties": {"result": {"type": "array", "items": {"type": "string"}}},
                "required": ["result"],
            },
            read_only=True,
        ),
        ToolSpec(
            server="demo",
            name="getCatalog",
            description="Return table catalog.",
            output_schema={
                "$defs": {
                    "Table": {
                        "type": "object",
                        "properties": {
                            "table": {"type": "string"},
                            "rowCount": {"type": "integer"},
                        },
                    }
                },
                "type": "object",
                "properties": {
                    "result": {"type": "array", "items": {"$ref": "#/$defs/Table"}},
                },
                "required": ["result"],
            },
            read_only=True,
        ),
        ToolSpec(
            server="demo",
            name="listDisputes",
            description="Return paginated disputes.",
            output_schema={
                "$defs": {
                    "Dispute": {
                        "type": "object",
                        "properties": {
                            "disputeId": {"type": "string"},
                            "amountUsd": {"type": "number"},
                        },
                    }
                },
                "type": "object",
                "properties": {
                    "disputes": {"type": "array", "items": {"$ref": "#/$defs/Dispute"}},
                    "nextCursor": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                    "total": {"type": "integer"},
                },
            },
            read_only=True,
        ),
        ToolSpec(
            server="demo",
            name="countsByRegion",
            description="Return counts map.",
            output_schema={"type": "object", "additionalProperties": {"type": "integer"}},
            read_only=True,
        ),
        ToolSpec(
            server="demo",
            name="legacyUntyped",
            description="No outputSchema declared.",
            output_schema=None,
            read_only=True,
        ),
    ]

    rendered = render_connector_class("demo", specs, include_helpers=False)
    assert "def fetch_logs(self) -> ToolResult[str]:" in rendered
    assert "def list_days(self) -> ToolResult[list[str]]:" in rendered
    assert "def get_catalog(self) -> ToolResult[list[dict[str, Any]]]:" in rendered
    assert "returns list items with keys: table: str, rowCount: int" in rendered
    assert "def list_disputes(self) -> ToolResult[dict[str, Any]]:" in rendered
    assert (
        "result.data keys: disputes: list[{disputeId, amountUsd}], "
        "nextCursor: str | None, total: int"
    ) in rendered
    assert "def counts_by_region(self) -> ToolResult[dict[str, int]]:" in rendered
    assert "def legacy_untyped(self) -> ToolResult[Any]:" in rendered
    assert "returns: untyped (inspect type(res.unwrap()) before indexing)" in rendered


def test_tool_result_from_mcp_preserves_resource_links_and_attachments() -> None:
    raw = CallToolResult(
        content=[
            TextContent(type="text", text="summary text"),
            ResourceLink(
                type="resource_link",
                uri="file:///reports/q4.csv",
                name="q4.csv",
                mime_type="text/csv",
                description="Q4 report",
            ),
            ImageContent(type="image", data="iVBORw0KGgo=", mime_type="image/png"),
            AudioContent(type="audio", data="UklGRg==", mime_type="audio/wav"),
        ],
        is_error=False,
    )
    res = ToolResult.from_mcp("ops", "export", raw)
    assert res.ok
    assert res.unwrap() == "summary text"
    assert res.meta["resources"][0]["name"] == "q4.csv"
    assert len(res.meta["attachments"]) == 2
    assert {a["type"] for a in res.meta["attachments"]} == {"image", "audio"}

    # Resource-link-only response surfaces links as .data
    link_only = CallToolResult(
        content=[
            ResourceLink(
                type="resource_link",
                uri="https://example.com/data.json",
                name="data.json",
            )
        ],
        is_error=False,
    )
    res_links = ToolResult.from_mcp("ops", "links", link_only)
    assert isinstance(res_links.unwrap(), list)
    assert res_links.unwrap()[0]["name"] == "data.json"


def test_cache_middleware_caches_reads_and_invalidates_on_write(tmp_path: Path) -> None:
    calls = {"read": 0, "flaky": 0, "write": 0}

    class _CountingBackend(BaseBackend):
        async def list_tools(self) -> list[ToolSpec]:
            return [
                ToolSpec(server=self.name, name="getData", read_only=True),
                ToolSpec(server=self.name, name="flakyRead", read_only=True),
                ToolSpec(server=self.name, name="mutateData", read_only=False),
            ]

        async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult[Any]:
            if name == "getData":
                calls["read"] += 1
                return ToolResult(server=self.name, tool=name, ok=True, data={"v": calls["read"]})
            if name == "flakyRead":
                calls["flaky"] += 1
                if calls["flaky"] == 1:
                    return ToolResult.failure(self.name, name, "503 transient")
                return ToolResult(server=self.name, tool=name, ok=True, data="recovered")
            calls["write"] += 1
            return ToolResult(server=self.name, tool=name, ok=True, data={"written": True})

    reg = MCPRegistry().add_backend(_CountingBackend("svc"))
    cache = CacheMiddleware(ttl_seconds=60.0)
    with ScriptRunner(reg, scratch_dir=tmp_path / "scratch", cache=cache) as runner:
        env1 = runner.run("svc.get_data(id=1)")
        env2 = runner.run("svc.get_data(id=1)")
        assert env1.llm_content == {"v": 1}
        assert env2.llm_content == {"v": 1}
        assert calls["read"] == 1
        assert cache.hits == 1
        assert cache.misses == 1

        # Failed read-only call is NEVER cached
        env_fail = runner.run("svc.flaky_read()")
        env_ok = runner.run("svc.flaky_read()")
        assert env_fail.llm_content == {"ok": False, "error": "503 transient"}
        assert env_ok.llm_content == "recovered"
        assert calls["flaky"] == 2

        # Write invalidates cached reads for the same server
        runner.run("svc.mutate_data(id=1)")
        env3 = runner.run("svc.get_data(id=1)")
        assert env3.llm_content == {"v": 2}
        assert calls["read"] == 2


def test_adk_deduplicates_api_in_both_call_orders(registry: MCPRegistry, tmp_path: Path) -> None:
    # Order A: instruction() first, then tools() -> API only in instruction
    with MCPCodeADK(registry, scratch_dir=tmp_path / "adk1") as adk_a:
        inst_a = adk_a.instruction("Ops.")
        tools_a = adk_a.tools()
        assert len(tools_a) == 1
        assert "class Atlassian:" in inst_a
        assert "class Atlassian:" not in (tools_a[0].__doc__ or "")

    # Order B: tools() first, then instruction() -> API only in tools
    with MCPCodeADK(registry, scratch_dir=tmp_path / "adk2") as adk_b:
        tools_b = adk_b.tools()
        inst_b = adk_b.instruction("Ops.")
        assert len(tools_b) == 1
        assert "class Atlassian:" in (tools_b[0].__doc__ or "")
        assert "class Atlassian:" not in inst_b


def test_sdk_integration_deduplicates_api_in_both_call_orders(
    registry: MCPRegistry, tmp_path: Path
) -> None:
    pytest.importorskip("langchain_core")
    # Order A: tools() first, then system_prompt() -> API only in tools description
    with MCPCodeLangGraph(registry, scratch_dir=tmp_path / "s1") as lg_a:
        tools_a = lg_a.tools()
        prompt_a = lg_a.system_prompt("Ops assistant.")
        assert len(tools_a) == 1
        assert "class Atlassian:" in tools_a[0].description
        assert "class Atlassian:" not in prompt_a

    # Order B: system_prompt() first, then tools() -> API only in system_prompt
    with MCPCodeLangGraph(registry, scratch_dir=tmp_path / "s2") as lg_b:
        prompt_b = lg_b.system_prompt("Ops assistant.")
        tools_b = lg_b.tools()
        assert len(tools_b) == 1
        assert "class Atlassian:" in prompt_b
        assert "class Atlassian:" not in tools_b[0].description


def test_normalize_windows_virtual_paths(tmp_path: Path) -> None:
    (tmp_path / "analyze.py").write_text("print(1)\n", encoding="utf-8")
    (tmp_path / "tmp").mkdir()
    (tmp_path / "tmp" / "run.py").write_text("print(2)\n", encoding="utf-8")

    # Existing virtual files under workspace root are rewritten to relative paths
    assert _normalize_windows_virtual_paths("python /analyze.py", tmp_path) == "python analyze.py"
    assert (
        _normalize_windows_virtual_paths('python "/tmp/run.py" --flag', tmp_path)
        == 'python "tmp/run.py" --flag'
    )
    # Windows cmd flags, URLs, and non-existent paths are left untouched
    assert _normalize_windows_virtual_paths("cmd /c echo ok", tmp_path) == "cmd /c echo ok"
    assert (
        _normalize_windows_virtual_paths("python /does_not_exist.py", tmp_path)
        == "python /does_not_exist.py"
    )
