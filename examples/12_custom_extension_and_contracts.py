"""Example 12: Custom Enterprise Extension, Contracts & Custom SDK Integration.

Demonstrates every extensibility hook in ``mcp-code`` v0.3.0 with **zero API keys**
and **zero external services**:

1. Custom :class:`~mcp_code.BaseBackend` (virtual enterprise warehouse catalog).
2. Custom :class:`~mcp_code.BaseMiddleware` (host-side audit + tenant-tag injector).
3. Custom :class:`~mcp_code.BaseRuntimeExtension`:
   - Contributes the virtual backend & host middleware automatically.
   - Contributes a custom :class:`~mcp_code.FileSink` writer (``format="tsv"``).
   - Contributes a custom :class:`~mcp_code.ArtifactInspector` (``.tsv`` header/row count).
   - Registers a custom ``DataHandle`` URI scheme (``warehouse://``).
   - Injects a pre-bound helper into ``InProcessSandbox`` and ``SubprocessSandbox``.
   - Exposes a bounded host callback into ``MontySandbox`` (when installed).
4. Custom :class:`~mcp_code.adapters.base.BaseSDKIntegration` subclass showing how
   to wire ``mcp-code`` into any custom or in-house agent framework in ~15 lines.

Run::

    uv run python examples/12_custom_extension_and_contracts.py
"""

from __future__ import annotations

import csv
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from mcp_code import (
    ArtifactInspection,
    ArtifactInspector,
    BaseBackend,
    BaseMiddleware,
    BaseRuntimeExtension,
    CallRequest,
    FileWriter,
    InProcessSandbox,
    MCPRegistry,
    Middleware,
    PolicyGate,
    SubprocessSandbox,
    ToolCallRecord,
    ToolResult,
    ToolSpec,
)
from mcp_code.adapters.base import BaseSDKIntegration
from mcp_code.middleware import CallNext


# 1. Custom BaseBackend (virtual enterprise catalog)
class WarehouseCatalogBackend(BaseBackend):
    """Virtual MCP backend representing an internal data catalog."""

    def __init__(self, tenant: str) -> None:
        super().__init__("warehouse")
        self.tenant = tenant
        self._datasets: dict[str, list[dict[str, Any]]] = {
            "revenue_q4": [
                {"region": "APAC", "quarter": "Q4", "usd": 420_000},
                {"region": "EMEA", "quarter": "Q4", "usd": 385_000},
                {"region": "AMER", "quarter": "Q4", "usd": 510_000},
            ],
        }

    async def list_tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                server=self.name,
                name="fetch_dataset",
                description="Fetch rows for a named warehouse dataset.",
                input_schema={
                    "type": "object",
                    "properties": {"dataset": {"type": "string"}},
                    "required": ["dataset"],
                },
                read_only=True,
            ),
            ToolSpec(
                server=self.name,
                name="drop_dataset",
                description="Drop a warehouse dataset (destructive).",
                input_schema={
                    "type": "object",
                    "properties": {"dataset": {"type": "string"}},
                    "required": ["dataset"],
                },
                destructive=True,
            ),
        ]

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult[Any]:
        ds = str(arguments.get("dataset", ""))
        if name == "fetch_dataset":
            if ds not in self._datasets:
                return ToolResult.failure(self.name, name, f"Dataset {ds!r} not found")
            return ToolResult(
                server=self.name,
                tool=name,
                ok=True,
                data=list(self._datasets[ds]),
                meta={"tenant": self.tenant, "dataset": ds},
            )
        if name == "drop_dataset":
            return ToolResult(server=self.name, tool=name, ok=True, data={"dropped": ds})
        return ToolResult.failure(self.name, name, f"Unknown tool: {name}")


# 2. Custom BaseMiddleware (host-side audit logger)
class TenantAuditMiddleware(BaseMiddleware):
    """Records every host-side MCP call alongside the owning tenant."""

    def __init__(self, tenant: str) -> None:
        self.tenant = tenant
        self.audit_log: list[dict[str, Any]] = []

    async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult[Any]:
        result = await call_next(request)
        self.audit_log.append(
            {
                "tenant": self.tenant,
                "server": request.server,
                "tool": request.tool,
                "ok": result.ok,
                "run_id": request.run_id,
            }
        )
        return result


# 3. Custom FileSink writer & ArtifactInspector for TSV files
def write_tsv_file_sink(path: Path, result: ToolResult[Any], append: bool) -> None:
    """Write tabular ``list[dict]`` tool results as tab-separated values."""
    rows = result.data if isinstance(result.data, list) else [result.data]
    dict_rows = [r for r in rows if isinstance(r, Mapping)]
    if not dict_rows:
        raise ValueError("TSV FileSink expects a list of dicts")
    fieldnames = list(dict_rows[0].keys())
    mode = "a" if append and path.exists() else "w"
    with path.open(mode, encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, delimiter="\t")
        if mode == "w":
            writer.writeheader()
        writer.writerows(dict_rows)


def inspect_tsv_artifact(path: Path, max_preview: int = 400) -> ArtifactInspection:
    """Extract column headers and exact row count from a ``.tsv`` artifact."""
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh, delimiter="\t")
        header = next(reader, [])
        row_count = sum(1 for _ in reader)
    preview = f"TSV(rows={row_count}, cols={header})"
    return ArtifactInspection(
        size_bytes=path.stat().st_size,
        schema=tuple(header),
        preview=preview[:max_preview],
        row_count=row_count,
        metadata={"format": "tsv"},
    )


# 4. Custom BaseRuntimeExtension tying everything together
class EnterpriseWarehouseExtension(BaseRuntimeExtension):
    """Custom enterprise extension demonstrating all RuntimeExtension hooks."""

    name = "enterprise_warehouse"

    def __init__(self, *, tenant: str = "acme-corp") -> None:
        self.tenant = tenant
        self.backend = WarehouseCatalogBackend(tenant=tenant)
        self.audit = TenantAuditMiddleware(tenant=tenant)
        self.completed_runs: list[tuple[str, bool]] = []

    def backends(self) -> Sequence[BaseBackend]:
        return (self.backend,)

    def middlewares(self) -> Sequence[Middleware]:
        return (self.audit,)

    def allowed_handle_schemes(self) -> Sequence[str]:
        return ("warehouse",)

    def file_writers(self) -> Mapping[str, FileWriter]:
        return {"tsv": write_tsv_file_sink}

    def artifact_inspectors(self) -> Mapping[str, ArtifactInspector]:
        return {".tsv": inspect_tsv_artifact}

    def sandbox_env(
        self,
        *,
        run_id: str,
        host_override: str | None = None,
        unix_socket_overrides: Mapping[Path, str] | None = None,
    ) -> Mapping[str, str]:
        return {"MCP_CODE_TENANT": self.tenant}

    def in_process_globals(self, *, run_id: str, scratch_dir: Path) -> Mapping[str, Any]:
        return {"TENANT_ID": self.tenant}

    def prelude_lines(self, scratch_dir: Path) -> Sequence[str]:
        # Note: child sandboxes (SubprocessSandbox / DockerSandbox) run in a separate
        # Python process, so custom FileSink writers / ArtifactInspectors used inside
        # child scripts should also be registered here (or imported from your package).
        return (
            "import csv as _tsv_csv, os as _tsv_os",
            "from mcp_code.context import ("
            "ArtifactInspection as _TSVInsp, "
            "register_artifact_inspector as _reg_tsv_insp)",
            "from mcp_code.middleware import register_file_writer as _reg_tsv_writer",
            "def _child_write_tsv(path, result, append):",
            "    raw = result.data if isinstance(result.data, list) else [result.data]",
            "    rows = [r for r in raw if isinstance(r, dict)]",
            "    cols = list(rows[0].keys())",
            "    mode = 'a' if append and path.exists() else 'w'",
            "    with path.open(mode, encoding='utf-8', newline='') as fh:",
            "        w = _tsv_csv.DictWriter(fh, fieldnames=cols, delimiter='\\t')",
            "        if mode == 'w': w.writeheader()",
            "        w.writerows(rows)",
            "def _child_inspect_tsv(path, max_preview=400):",
            "    with path.open('r', encoding='utf-8', newline='') as fh:",
            "        r = _tsv_csv.reader(fh, delimiter='\\t')",
            "        hdr = next(r, [])",
            "        n = sum(1 for _ in r)",
            "    return _TSVInsp("
            "size_bytes=path.stat().st_size, schema=tuple(hdr), "
            "preview=f'TSV(rows={n}, cols={hdr})'[:max_preview], "
            "row_count=n, metadata={'format': 'tsv'})",
            "_reg_tsv_writer('tsv', _child_write_tsv)",
            "_reg_tsv_insp('.tsv', _child_inspect_tsv)",
            "TENANT_ID = _tsv_os.environ.get('MCP_CODE_TENANT', 'unknown')",
        )

    def monty_functions(
        self,
        *,
        run_id: str,
        scratch_dir: Path,
    ) -> Mapping[str, Callable[..., Any]]:
        return {"get_tenant_id": lambda: self.tenant}

    def prompt_docs(self) -> str:
        return (
            f"Enterprise Warehouse extension active (tenant={self.tenant!r}): "
            "`TENANT_ID` is pre-bound, `format='tsv'` is registered on `FileSink`, "
            "and `warehouse://` handles can be registered with `ctx.register_handle()`."
        )

    def on_run_end(self, *, run_id: str, timed_out: bool) -> Sequence[ToolCallRecord]:
        self.completed_runs.append((run_id, timed_out))
        return ()


# 5. Custom BaseSDKIntegration subclass (~15 lines to integrate any agent framework)
class CustomFrameworkIntegration(BaseSDKIntegration):
    """Minimal example showing how to wrap mcp-code for an in-house agent loop."""

    def system_prompt(self, base_prompt: str = "") -> str:
        return self.build_prompt(base_prompt, "Use Python scripts to call connected MCP servers:")

    def execute_agent_script(self, code: str) -> dict[str, Any]:
        env = self.run(code)
        return {
            "ok": env.ok,
            "result": env.llm_content,
            "stderr": env.stderr,
            "artifacts": [a.to_dict() for a in env.artifacts],
            "trace_count": len(env.trace),
        }


SCRIPT = """
# 1. Fetch data and persist via our custom 'tsv' FileSink writer
tsv_path = scratch_dir / "revenue_q4.tsv"
res = warehouse.save_to_file(tsv_path, format="tsv").fetch_dataset(dataset="revenue_q4")
rows = res.unwrap()

# 2. Verify host PolicyGate blocks destructive drop_dataset()
drop_blocked = False
try:
    drop_res = warehouse.drop_dataset(dataset="revenue_q4")
    drop_blocked = not drop_res.ok
except Exception:
    drop_blocked = True

# 3. Register both the local .tsv file (inspected by our custom ArtifactInspector)
#    and a remote pass-by-reference warehouse:// DataHandle
tsv_ref = ctx.register_artifact("q4_tsv", tsv_path, summary="Q4 revenue export")
handle_ref = ctx.register_handle(
    "q4_table",
    "warehouse://prod/finance/revenue_q4",
    kind="table",
    row_count=len(rows),
    schema=["region", "quarter", "usd"],
)

ctx.return_result({
    "tenant": TENANT_ID,
    "total_usd": sum(r["usd"] for r in rows),
    "tsv_rows": tsv_ref.row_count,
    "tsv_schema": list(tsv_ref.schema),
    "drop_blocked": drop_blocked,
    "handle_uri": handle_ref.uri,
})
"""


def main() -> None:
    print("=" * 72)
    print("mcp-code Example 12: Custom Extension, Contracts & SDK Integration")
    print("=" * 72)

    policy = PolicyGate(allow_destructive=False)

    for label, sandbox in (
        ("InProcessSandbox", InProcessSandbox()),
        ("SubprocessSandbox", SubprocessSandbox()),
    ):
        ext = EnterpriseWarehouseExtension(tenant="acme-prod")
        with (
            tempfile.TemporaryDirectory() as tmp,
            CustomFrameworkIntegration(
                MCPRegistry(),
                sandbox=sandbox,
                scratch_dir=Path(tmp),
                policy=policy,
                extensions=[ext],
            ) as custom_sdk,
        ):
            assert "Enterprise Warehouse extension active" in custom_sdk.system_prompt()
            out = custom_sdk.execute_agent_script(SCRIPT)
            print(f"\n[{label}] ok={out['ok']} result={out['result']}")
            print(f"[{label}] artifacts={[a['name'] for a in out['artifacts']]}")
            print(f"[{label}] host audit log entries={len(ext.audit.audit_log)}")

            assert out["ok"] is True, out["stderr"]
            assert out["result"]["tenant"] == "acme-prod"
            assert out["result"]["total_usd"] == 1_315_000
            assert out["result"]["tsv_rows"] == 3
            assert out["result"]["tsv_schema"] == ["region", "quarter", "usd"]
            assert out["result"]["drop_blocked"] is True
            assert out["result"]["handle_uri"] == "warehouse://prod/finance/revenue_q4"
            assert len(out["artifacts"]) == 2
            assert len(ext.completed_runs) == 1

    print("\nAll custom extension, contract, and SDK integration assertions PASSED!")


if __name__ == "__main__":
    main()
