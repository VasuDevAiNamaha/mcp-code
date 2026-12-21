"""Tests for RuntimeExtension, DataHandle, ArtifactInspector, SpillStore, and FileSink."""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from mcp_code import (
    AgentContext,
    ArtifactInspection,
    ArtifactRef,
    BaseRuntimeExtension,
    ConfigError,
    DockerSandbox,
    InProcessSandbox,
    LocalJsonlSpillStore,
    MCPHostBroker,
    MCPRegistry,
    RuntimeExtension,
    SandboxResult,
    ScriptRunner,
    SpillMiddleware,
    SubprocessSandbox,
    ToolCallRecord,
    ToolResult,
    ToolSpec,
    load_extension,
    load_extensions_from_config,
    register_artifact_inspector,
    register_file_writer,
    unregister_artifact_inspector,
    unregister_file_writer,
)
from mcp_code.adapters.base import BaseSDKIntegration
from mcp_code.backend.base import BaseBackend


class _DummyDataBackend(BaseBackend):
    def __init__(self, rows: list[dict[str, Any]] | None = None, name: str = "analytics") -> None:
        super().__init__(name)
        self._rows = rows or [{"id": 1, "amount": 10.5}]

    async def list_tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                server=self.name,
                name="fetch_rows",
                description="Fetch rows",
                input_schema={"type": "object", "properties": {}},
                read_only=True,
            ),
            ToolSpec(
                server=self.name,
                name="fetch_wrapped",
                description="Fetch wrapped rows",
                input_schema={"type": "object", "properties": {}},
                read_only=True,
            ),
        ]

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult[Any]:
        if name == "fetch_rows":
            return ToolResult(server=self.name, tool=name, ok=True, data=list(self._rows))
        if name == "fetch_wrapped":
            return ToolResult(
                server=self.name,
                tool=name,
                ok=True,
                data={"disputes": list(self._rows), "total": len(self._rows), "cursor": "p2"},
            )
        return ToolResult.failure(self.name, name, f"unknown tool {name}")


class _SampleExtension(BaseRuntimeExtension):
    name = "sample"

    def __init__(
        self,
        *,
        multiplier: int = 2,
        reject_inproc: bool = False,
        fail_start: bool = False,
        sock_path: Path | None = None,
    ) -> None:
        self.multiplier = multiplier
        self.reject_inproc = reject_inproc
        self.fail_start = fail_start
        self.sock_path = sock_path
        self.started = False
        self.stopped = False
        self.run_ends: list[tuple[str, bool]] = []

    def validate_sandbox(self, sandbox: Any) -> None:
        if self.reject_inproc and isinstance(sandbox, InProcessSandbox):
            raise ConfigError("sample extension does not support InProcessSandbox")

    def start(self, *, scratch_dir: Path) -> None:
        if self.fail_start:
            raise RuntimeError("boom during start")
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def unix_sockets(self) -> Mapping[Path, str]:
        if self.sock_path is not None:
            return {self.sock_path: "/run/mcp-code/sample.sock"}
        return {}

    def sandbox_env(
        self,
        *,
        run_id: str,
        host_override: str | None = None,
        unix_socket_overrides: Mapping[Path, str] | None = None,
    ) -> Mapping[str, str]:
        env = {"SAMPLE_MULT": str(self.multiplier), "SAMPLE_RUN": run_id}
        if unix_socket_overrides:
            env["SAMPLE_SOCK"] = next(iter(unix_socket_overrides.values()))
        elif host_override:
            env["SAMPLE_HOST"] = host_override
        return env

    def prelude_lines(self, scratch_dir: Path) -> Sequence[str]:
        return (
            "import os as _sample_os",
            "sample_mult = int(_sample_os.environ.get('SAMPLE_MULT', '1'))",
        )

    def in_process_globals(self, *, run_id: str, scratch_dir: Path) -> Mapping[str, Any]:
        return {"sample_mult": self.multiplier, "sample_run": run_id}

    def allowed_handle_schemes(self) -> Sequence[str]:
        return ("uc", "s3")

    def prompt_docs(self) -> str:
        return "Sample extension: `sample_mult` is pre-bound in scope."

    def on_run_end(self, *, run_id: str, timed_out: bool) -> Sequence[ToolCallRecord]:
        self.run_ends.append((run_id, timed_out))
        return (
            ToolCallRecord(
                server="sample",
                tool="compute_job",
                arguments={"run_id": run_id},
                ok=not timed_out,
                duration_ms=1.5,
                error="cancelled on timeout" if timed_out else None,
                run_id=run_id,
            ),
        )


def test_runtime_extension_lifecycle_inprocess_and_subprocess(tmp_path: Path) -> None:
    reg = MCPRegistry()
    reg.add_backend(_DummyDataBackend())
    ext = _SampleExtension(multiplier=7)
    assert isinstance(ext, RuntimeExtension)

    with ScriptRunner(reg, sandbox=InProcessSandbox(), scratch_dir=tmp_path, extensions=[ext]) as r:
        assert ext.started
        env = r.run("ctx.return_result(sample_mult * 3)")
        assert env.ok
        assert env.llm_content == 21
        assert len(ext.run_ends) == 1
        assert ext.run_ends[0][1] is False
        assert any(rec.server == "sample" and rec.tool == "compute_job" for rec in env.trace)
    assert ext.stopped

    ext2 = _SampleExtension(multiplier=5)
    with ScriptRunner(
        reg,
        sandbox=SubprocessSandbox(python_executable=sys.executable),
        scratch_dir=tmp_path / "sub",
        extensions=[ext2],
    ) as r2:
        env2 = r2.run("ctx.return_result(sample_mult * 4)")
        assert env2.ok
        assert env2.llm_content == 20
    assert ext2.stopped


def test_extension_validate_sandbox_and_start_rollback(tmp_path: Path) -> None:
    reg = MCPRegistry()
    bad_ext = _SampleExtension(reject_inproc=True)
    runner = ScriptRunner(
        reg, sandbox=InProcessSandbox(), scratch_dir=tmp_path, extensions=[bad_ext]
    )
    with pytest.raises(ConfigError, match="does not support InProcessSandbox"):
        runner.start()

    ok_ext = _SampleExtension()
    fail_ext = _SampleExtension(fail_start=True)
    runner2 = ScriptRunner(
        reg,
        sandbox=InProcessSandbox(),
        scratch_dir=tmp_path,
        extensions=[ok_ext, fail_ext],
    )
    with pytest.raises(RuntimeError, match="boom during start"):
        runner2.start()
    assert ok_ext.started
    assert ok_ext.stopped


def test_extension_timeout_triggers_on_run_end_timed_out(tmp_path: Path) -> None:
    reg = MCPRegistry()
    ext = _SampleExtension()
    with ScriptRunner(
        reg,
        sandbox=SubprocessSandbox(python_executable=sys.executable),
        scratch_dir=tmp_path,
        extensions=[ext],
        timeout_seconds=0.4,
    ) as r:
        env = r.run("import time; time.sleep(5)")
        assert not env.ok
        assert len(ext.run_ends) == 1
        assert ext.run_ends[0][1] is True
        assert any(rec.server == "sample" and not rec.ok for rec in env.trace)


def test_docker_sandbox_mounts_extension_unix_sockets(tmp_path: Path) -> None:
    reg = MCPRegistry()
    broker_sock = tmp_path / "bridge.sock"
    ext_sock = tmp_path / "sample.sock"
    broker_sock.touch()
    ext_sock.touch()

    broker = MCPHostBroker(reg, unix_socket=broker_sock)
    ext = _SampleExtension(sock_path=ext_sock)
    docker_sbx = DockerSandbox(image="python:3.12-slim")

    env_map: dict[str, str] = {}
    cmd = docker_sbx._build_docker_command(
        container_name="test-c",
        broker=broker,
        scratch_dir=tmp_path,
        env_file=tmp_path / "run.env",
        container_script=Path("/scratch/run.py"),
        env=env_map,
        extensions=[ext],
        run_id="r1",
    )
    assert "--network" in cmd
    assert cmd[cmd.index("--network") + 1] == "none"
    assert f"{ext_sock.resolve()}:/run/mcp-code/sample.sock" in cmd
    assert env_map["SAMPLE_SOCK"] == "/run/mcp-code/sample.sock"
    assert env_map["SAMPLE_RUN"] == "r1"


def test_data_handle_scheme_allowlist_and_file_containment(tmp_path: Path) -> None:
    reg = MCPRegistry()
    ext = _SampleExtension()

    with ScriptRunner(reg, sandbox=InProcessSandbox(), scratch_dir=tmp_path, extensions=[ext]) as r:
        env = r.run(
            """
ctx.register_handle(
    "finance_table",
    "uc://prod.finance.disputes",
    kind="table",
    row_count=50000,
    schema=["id", "region", "usd"],
    metadata={"engine": "spark"},
)
ctx.register_handle(
    "blocked_scheme",
    "ftp://evil.example/dump.csv",
    kind="dataset",
)
ctx.register_handle(
    "escape_file",
    "file:///etc/passwd",
    kind="dataset",
)
ctx.return_result("ok")
"""
        )
        assert env.ok
        names = [a.name for a in env.artifacts]
        assert names == ["finance_table"]
        ref = env.artifacts[0]
        assert ref.uri == "uc://prod.finance.disputes"
        assert ref.kind == "table"
        assert ref.row_count == 50000
        assert ref.schema == ["id", "region", "usd"]
        assert ref.metadata == {"engine": "spark"}


def test_custom_artifact_inspector_and_binary_skip(tmp_path: Path) -> None:
    pq_file = tmp_path / "data.parquet"
    pq_file.write_bytes(b"PAR1\x00\x01binary-payload-not-utf8\xff\xfePAR1")

    # Without inspector, binary .parquet skips garbled UTF-8 preview cleanly.
    ctx_plain = AgentContext(scratch_dir=tmp_path)
    ref_plain = ctx_plain.register_artifact("raw_pq", pq_file)
    assert ref_plain.mime_type == "application/vnd.apache.parquet"
    assert ref_plain.preview == ""
    assert ref_plain.size_bytes == pq_file.stat().st_size

    # With custom inspector, schema & row_count are populated accurately.
    def _mock_parquet_inspector(path: Path, max_preview: int) -> ArtifactInspection:
        return ArtifactInspection(
            size_bytes=path.stat().st_size,
            schema=("id", "amount_usd"),
            row_count=1234,
            preview="Parquet(1234 rows)",
            metadata={"compression": "snappy"},
        )

    register_artifact_inspector(".parquet", _mock_parquet_inspector)
    try:
        ctx_insp = AgentContext(scratch_dir=tmp_path)
        ref_insp = ctx_insp.register_artifact("insp_pq", pq_file)
        assert ref_insp.schema == ["id", "amount_usd"]
        assert ref_insp.row_count == 1234
        assert ref_insp.metadata == {"compression": "snappy"}
    finally:
        unregister_artifact_inspector(".parquet")


def test_host_spill_middleware_spills_large_rows_and_wrapped_payloads(tmp_path: Path) -> None:
    big_rows = [{"id": i, "region": "APAC", "notes": "x" * 200} for i in range(60)]
    reg = MCPRegistry()
    reg.add_backend(_DummyDataBackend(rows=big_rows))

    store = LocalJsonlSpillStore(tmp_path)
    spill_mw = SpillMiddleware(store, max_inline_bytes=1024, sample_rows=3)

    with ScriptRunner(
        reg,
        sandbox=SubprocessSandbox(python_executable=sys.executable),
        scratch_dir=tmp_path,
        extra_middlewares=[spill_mw],
    ) as r:
        env = r.run(
            """
res1 = analytics.fetch_rows()
res2 = analytics.fetch_wrapped()
ctx.return_result({
    "r1_spilled": res1.meta.get("spilled"),
    "r1_rows": res1.data["handle"]["row_count"],
    "r1_samples": len(res1.data["sample_rows"]),
    "r1_path": res1.data["handle"]["path"],
    "r2_spilled": res2.meta.get("spilled"),
    "r2_total": res2.data["metadata"]["total"],
    "r2_source_key": res2.data["metadata"]["source_key"],
})
"""
        )
        assert env.ok, env.stderr
        out = env.llm_content
        assert out["r1_spilled"] is True
        assert out["r1_rows"] == 60
        assert out["r1_samples"] == 3
        spilled_path = Path(out["r1_path"])
        assert spilled_path.exists()
        lines = spilled_path.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 60
        assert json.loads(lines[0])["id"] == 0

        assert out["r2_spilled"] is True
        assert out["r2_total"] == 60
        assert out["r2_source_key"] == "disputes"


def test_extensible_file_sink_writer(tmp_path: Path) -> None:
    reg = MCPRegistry()
    reg.add_backend(_DummyDataBackend(rows=[{"a": 1}, {"a": 2}]))

    def _csv_writer(path: Path, result: ToolResult[Any], append: bool) -> None:
        rows = result.data if isinstance(result.data, list) else [result.data]
        mode = "a" if append else "w"
        with path.open(mode, encoding="utf-8") as fh:
            for row in rows:
                fh.write(f"{row['a']}\n")

    register_file_writer("custom_csv", _csv_writer)
    try:
        out_file = tmp_path / "out.csv"
        conn = reg.connector("analytics").save_to_file(out_file, format="custom_csv")
        res = conn.fetch_rows()
        assert res.ok
        assert out_file.read_text(encoding="utf-8") == "1\n2\n"
    finally:
        unregister_file_writer("custom_csv")

    with pytest.raises(ValueError, match="Unsupported FileSink format"):
        reg.connector("analytics").save_to_file(tmp_path / "bad.xyz", format="nope").fetch_rows()


def test_safe_extension_config_loading_and_prompt_docs(tmp_path: Path) -> None:
    factories = {"sample": _SampleExtension}
    ext = load_extension(
        "sample",
        {"multiplier": 9},
        factories=factories,
    )
    assert isinstance(ext, _SampleExtension)
    assert ext.multiplier == 9

    # Rejects unknown names — never evaluates arbitrary module strings from JSON.
    with pytest.raises(ConfigError, match="Unknown runtime extension"):
        load_extension("os.system", {}, factories=factories)

    cfg = {
        "mcpServers": {},
        "extensions": {
            "sample": {"multiplier": 4},
            "ignored": {"disabled": True},
        },
    }
    loaded = load_extensions_from_config(cfg, factories=factories)
    assert len(loaded) == 1
    assert isinstance(loaded[0], _SampleExtension)
    assert loaded[0].multiplier == 4

    # BaseSDKIntegration.build_prompt appends extension prompt docs.
    reg = MCPRegistry()
    reg.add_backend(_DummyDataBackend())
    sdk = BaseSDKIntegration(reg, extensions=[loaded[0]])
    prompt = sdk.build_prompt("Base instructions.", "Header")
    assert "Sample extension: `sample_mult` is pre-bound in scope." in prompt


def test_custom_legacy_sandbox_without_extensions_kwarg_stays_compatible(tmp_path: Path) -> None:
    class _LegacySandbox:
        def execute(
            self,
            code: str,
            *,
            broker: MCPHostBroker,
            scratch_dir: Path,
            result_file: Path,
            prebind_connectors: Sequence[str] = (),
            timeout_seconds: float = 30.0,
            extra_env: Mapping[str, str] | None = None,
        ) -> SandboxResult:
            return SandboxResult(ok=True, stdout="legacy-ok")

    reg = MCPRegistry()
    ext = _SampleExtension()
    with ScriptRunner(reg, sandbox=_LegacySandbox(), scratch_dir=tmp_path, extensions=[ext]) as r:
        env = r.run("print('hi')")
        assert env.ok
        assert env.stdout == "legacy-ok"


def test_artifact_ref_roundtrip() -> None:
    ref = ArtifactRef(
        name="t",
        path="",
        uri="s3://bucket/a.parquet",
        kind="dataset",
        mime_type="application/vnd.apache.parquet",
        size_bytes=4096,
        row_count=100,
        schema=["k", "v"],
        metadata={"engine": "duckdb"},
    )
    rebuilt = ArtifactRef.from_dict(ref.to_dict())
    assert rebuilt == ref


def test_subprocess_extensions_never_import_host_mcp_sdk(tmp_path: Path) -> None:
    reg = MCPRegistry()
    ext = _SampleExtension(multiplier=3)
    with ScriptRunner(
        reg,
        sandbox=SubprocessSandbox(python_executable=sys.executable),
        scratch_dir=tmp_path,
        extensions=[ext],
    ) as r:
        env = r.run(
            """
import sys
import mcp_code.extensions
ctx.return_result({"mcp_loaded": "mcp" in sys.modules, "mult": sample_mult})
"""
        )
        assert env.ok, env.stderr
        assert env.llm_content == {"mcp_loaded": False, "mult": 3}
