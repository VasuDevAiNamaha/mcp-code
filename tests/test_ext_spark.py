"""End-to-end tests for mcp_code.ext.spark: SparkPolicyGate, SparkConnectProxy & SparkExtension."""

from __future__ import annotations

import io
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

grpc = pytest.importorskip("grpc")
pa = pytest.importorskip("pyarrow")
pb2 = pytest.importorskip("pyspark.sql.connect.proto")
pb2_grpc = pytest.importorskip("pyspark.sql.connect.proto.base_pb2_grpc")

from mcp_code import (  # noqa: E402
    ConfigError,
    DockerSandbox,
    InProcessSandbox,
    MCPHostBroker,
    MCPRegistry,
    MontySandbox,
    ScriptRunner,
    SubprocessSandbox,
)
from mcp_code.ext.duckdb import ParquetSpillStore  # noqa: E402
from mcp_code.ext.spark import (  # noqa: E402
    RemoteStageSpillStore,
    SparkConnectProxy,
    SparkExtension,
    SparkPolicyGate,
    load_spark_handle,
)


def _arrow_ipc_bytes(rows: list[dict[str, Any]]) -> bytes:
    table = pa.Table.from_pylist(rows)
    sink = io.BytesIO()
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    return sink.getvalue()


class _MockSparkConnectServicer(pb2_grpc.SparkConnectServiceServicer):  # type: ignore[misc]
    """In-process gRPC Spark Connect server recording upstream auth, plans, and interrupts."""

    def __init__(self, rows: list[dict[str, Any]] | None = None, delay: float = 0.0) -> None:
        self.rows = rows or [{"region": "APAC", "total": 1250}]
        self.delay = delay
        self.received_metadata: list[dict[str, str]] = []
        self.received_tags: list[list[str]] = []
        self.interrupts: list[tuple[str, str]] = []

    def _capture_meta(self, context: Any) -> None:
        md = {k.lower(): str(v) for k, v in (context.invocation_metadata() or ())}
        self.received_metadata.append(md)

    def Config(self, request: Any, context: Any) -> Any:
        self._capture_meta(context)
        pairs = []
        op = request.operation
        op_type = op.WhichOneof("op_type")
        if op_type == "get_with_default":
            pairs.extend(op.get_with_default.pairs)
        elif op_type == "get":
            for k in op.get.keys:
                pairs.append(pb2.KeyValue(key=k, value="true"))
        elif op_type == "set":
            pairs.extend(op.set.pairs)
        return pb2.ConfigResponse(session_id=request.session_id, pairs=pairs)

    def ExecutePlan(self, request: Any, context: Any) -> Iterator[Any]:
        self._capture_meta(context)
        self.received_tags.append(list(request.tags))
        if self.delay > 0:
            time.sleep(self.delay)
        ipc_data = _arrow_ipc_bytes(self.rows)
        yield pb2.ExecutePlanResponse(
            session_id=request.session_id,
            operation_id=request.operation_id or "op-1",
            arrow_batch=pb2.ExecutePlanResponse.ArrowBatch(
                row_count=len(self.rows),
                data=ipc_data,
            ),
        )
        yield pb2.ExecutePlanResponse(
            session_id=request.session_id,
            operation_id=request.operation_id or "op-1",
            result_complete=pb2.ExecutePlanResponse.ResultComplete(),
        )

    def Interrupt(self, request: Any, context: Any) -> Any:
        self._capture_meta(context)
        self.interrupts.append((request.session_id, request.operation_tag))
        return pb2.InterruptResponse(
            session_id=request.session_id,
            interrupted_ids=[request.operation_tag],
        )

    def ReleaseExecute(self, request: Any, context: Any) -> Any:
        return pb2.ReleaseExecuteResponse(session_id=request.session_id)

    def ReleaseSession(self, request: Any, context: Any) -> Any:
        return pb2.ReleaseSessionResponse(session_id=request.session_id)


def _start_mock_spark_server(
    rows: list[dict[str, Any]] | None = None,
    delay: float = 0.0,
) -> tuple[Any, str, _MockSparkConnectServicer]:
    servicer = _MockSparkConnectServicer(rows=rows, delay=delay)
    server = grpc.server(ThreadPoolExecutor(max_workers=4))
    pb2_grpc.add_SparkConnectServiceServicer_to_server(servicer, server)
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    return server, f"127.0.0.1:{port}", servicer


def test_spark_policy_gate_blocks_writes_udfs_cross_joins_tables_and_compressed() -> None:
    gate = SparkPolicyGate(
        read_only=True,
        allow_udfs=False,
        allow_cross_joins=False,
        allow_tables=["prod.finance.*"],
        deny_tables=["prod.finance.pii_*"],
        max_collect_rows=100,
    )

    # 1. Allowed SELECT + allowed table
    ok_plan = pb2.Plan(
        root=pb2.Relation(
            read=pb2.Read(
                named_table=pb2.Read.NamedTable(unparsed_identifier="prod.finance.disputes")
            )
        )
    )
    assert gate.check_plan(ok_plan) is None

    # 2. Denied PII table & unlisted table
    denied_plan = pb2.Plan(
        root=pb2.Relation(
            read=pb2.Read(
                named_table=pb2.Read.NamedTable(unparsed_identifier="prod.finance.pii_users")
            )
        )
    )
    assert "denied" in (gate.check_plan(denied_plan) or "").lower()

    other_plan = pb2.Plan(
        root=pb2.Relation(
            read=pb2.Read(named_table=pb2.Read.NamedTable(unparsed_identifier="hr.salaries"))
        )
    )
    assert "allow_tables" in (gate.check_plan(other_plan) or "")

    # 3. Write command blocked
    write_plan = pb2.Plan(command=pb2.Command(write_operation=pb2.WriteOperation(source="parquet")))
    assert "read_only=True" in (gate.check_plan(write_plan) or "")

    # 4. Mutating SQL command blocked (even with leading SQL comment)
    drop_plan = pb2.Plan(
        command=pb2.Command(
            sql_command=pb2.SqlCommand(sql="/* bypass */ DROP TABLE prod.finance.disputes")
        )
    )
    assert "DROP" in (gate.check_plan(drop_plan) or "")

    # 5. UDF registration & inline UDF blocked
    udf_cmd = pb2.Plan(
        command=pb2.Command(
            register_function=pb2.CommonInlineUserDefinedFunction(function_name="evil_udf")
        )
    )
    assert "allow_udfs=False" in (gate.check_plan(udf_cmd) or "")

    inline_udf_plan = pb2.Plan(
        root=pb2.Relation(
            project=pb2.Project(
                expressions=[
                    pb2.Expression(
                        common_inline_user_defined_function=pb2.CommonInlineUserDefinedFunction(
                            function_name="row_udf"
                        )
                    )
                ]
            )
        )
    )
    assert "allow_udfs=False" in (gate.check_plan(inline_udf_plan) or "")

    # 6. Cross join & join without ON condition blocked
    cross_plan = pb2.Plan(root=pb2.Relation(join=pb2.Join(join_type=pb2.Join.JOIN_TYPE_CROSS)))
    assert "CROSS JOIN" in (gate.check_plan(cross_plan) or "")

    implicit_cartesian = pb2.Plan(
        root=pb2.Relation(join=pb2.Join(join_type=pb2.Join.JOIN_TYPE_INNER))
    )
    assert "cartesian" in (gate.check_plan(implicit_cartesian) or "").lower()

    # 7. Compressed plans blocked by default
    comp_plan = pb2.Plan(compressed_operation=pb2.Plan.CompressedOperation(data=b"abc"))
    assert "compressed" in (gate.check_plan(comp_plan) or "").lower()

    # 8. Arrow collect ceiling
    assert gate.check_arrow_collect(total_rows=50, total_bytes=1024) is None
    assert "max_collect_rows" in (gate.check_arrow_collect(total_rows=101, total_bytes=1024) or "")


def test_spark_proxy_zero_secret_end_to_end_with_real_pyspark_client(tmp_path: Path) -> None:
    server, upstream_target, servicer = _start_mock_spark_server(
        rows=[{"region": "APAC", "total": 1250}, {"region": "EMEA", "total": 890}]
    )
    real_secret = "dapi_super_secret_host_only_token_999"
    try:
        reg = MCPRegistry()
        ext = SparkExtension.from_remote(
            upstream_target,
            token=real_secret,
            use_ssl=False,
            policy=SparkPolicyGate(read_only=True, max_collect_rows=100),
        )
        # SubprocessSandbox proves real process isolation + zero upstream secret in os.environ!
        with ScriptRunner(
            reg,
            sandbox=SubprocessSandbox(python_executable=sys.executable),
            scratch_dir=tmp_path,
            extensions=[ext],
            timeout_seconds=30.0,
        ) as runner:
            env = runner.run(
                """
import os
leaked = any("dapi_super_secret" in v for v in os.environ.values())
rows = spark.sql("SELECT region, total FROM prod.finance.disputes").collect()
ctx.return_result({
    "leaked": leaked,
    "rows": [{"region": r["region"], "total": r["total"]} for r in rows],
})
"""
            )
            assert env.ok, env.stderr
            assert env.llm_content["leaked"] is False
            assert env.llm_content["rows"] == [
                {"region": "APAC", "total": 1250},
                {"region": "EMEA", "total": 890},
            ]
            # Verify upstream received the real host token & run tag, NEVER the sandbox token.
            assert any(
                md.get("authorization") == f"Bearer {real_secret}"
                for md in servicer.received_metadata
            )
            assert any(
                any(tag.startswith("mcp_code_run:") for tag in tags)
                for tags in servicer.received_tags
            )
            assert any(rec.server == "spark" and rec.ok for rec in env.trace)
    finally:
        server.stop(0)


def test_spark_proxy_enforces_auth_policy_and_collect_overflow_spill(tmp_path: Path) -> None:
    many_rows = [{"id": i, "val": i * 10} for i in range(25)]
    server, upstream_target, _ = _start_mock_spark_server(rows=many_rows)
    try:
        spill_store = ParquetSpillStore(tmp_path / "spill")
        proxy = SparkConnectProxy(
            upstream_target,
            policy=SparkPolicyGate(
                read_only=True,
                max_collect_rows=10,
                on_collect_overflow="spill",
            ),
            spill_store=spill_store,
        ).start()
        try:
            # 1. Missing/bad bearer token -> UNAUTHENTICATED
            chan = grpc.insecure_channel(proxy.target)
            try:
                stub = pb2_grpc.SparkConnectServiceStub(chan)
                req = pb2.ExecutePlanRequest(
                    session_id="s1",
                    plan=pb2.Plan(root=pb2.Relation(sql=pb2.SQL(query="SELECT 1"))),
                )
                with pytest.raises(grpc.RpcError) as exc_info:
                    list(stub.ExecutePlan(req, metadata=[("authorization", "Bearer wrong")]))
                assert exc_info.value.code() == grpc.StatusCode.UNAUTHENTICATED

                # 2. Mutating SQL -> PERMISSION_DENIED
                good_md = [("authorization", f"Bearer {proxy.token}"), ("x-mcp-code-run-id", "r1")]
                drop_req = pb2.ExecutePlanRequest(
                    session_id="s1",
                    plan=pb2.Plan(
                        command=pb2.Command(sql_command=pb2.SqlCommand(sql="DROP TABLE t"))
                    ),
                )
                with pytest.raises(grpc.RpcError) as drop_exc:
                    list(stub.ExecutePlan(drop_req, metadata=good_md))
                assert drop_exc.value.code() == grpc.StatusCode.PERMISSION_DENIED
                assert "DROP" in (drop_exc.value.details() or "")

                # 3. Oversized Arrow stream (>10 rows) -> PERMISSION_DENIED + spilled Parquet URI
                with pytest.raises(grpc.RpcError) as ovf_exc:
                    list(stub.ExecutePlan(req, metadata=good_md))
                assert ovf_exc.value.code() == grpc.StatusCode.PERMISSION_DENIED
                details = ovf_exc.value.details() or ""
                assert "max_collect_rows" in details
                assert ".parquet" in details
            finally:
                chan.close()
        finally:
            proxy.stop()
    finally:
        server.stop(0)


def test_spark_proxy_interrupts_on_timeout(tmp_path: Path) -> None:
    server, upstream_target, servicer = _start_mock_spark_server(delay=5.0)
    try:
        reg = MCPRegistry()
        ext = SparkExtension.from_remote(
            upstream_target,
            policy=SparkPolicyGate(cancel_on_timeout=True),
        )
        with ScriptRunner(
            reg,
            sandbox=InProcessSandbox(),
            scratch_dir=tmp_path,
            extensions=[ext],
            timeout_seconds=2.5,
        ) as runner:
            env = runner.run('spark.sql("SELECT 1").collect()')
            assert not env.ok
            assert len(servicer.interrupts) >= 1, (
                f"stderr={env.stderr!r} tags={servicer.received_tags!r} trace={env.trace!r}"
            )
            assert servicer.interrupts[0][1].startswith("mcp_code_run:")
    finally:
        server.stop(0)


def test_spark_extension_monty_validation_and_docker_unix_mount(tmp_path: Path) -> None:
    reg = MCPRegistry()
    ext = SparkExtension.from_remote("127.0.0.1:15002")
    with pytest.raises(ConfigError, match="MontySandbox"):
        ScriptRunner(reg, sandbox=MontySandbox(), scratch_dir=tmp_path, extensions=[ext]).start()

    # External gateway unix socket mounts cleanly alongside bridge.sock with --network=none
    bridge_sock = tmp_path / "bridge.sock"
    spark_sock = tmp_path / "spark.sock"
    bridge_sock.touch()
    spark_sock.touch()
    broker = MCPHostBroker(reg, unix_socket=bridge_sock)
    ext_gw = SparkExtension(
        external_proxy_url=f"unix://{spark_sock.as_posix()}",
        external_proxy_token="ephemeral-tok",
    )
    env_map: dict[str, str] = {}
    cmd = DockerSandbox()._build_docker_command(
        container_name="spark-c",
        broker=broker,
        scratch_dir=tmp_path,
        env_file=tmp_path / "run.env",
        container_script=Path("/scratch/run.py"),
        env=env_map,
        extensions=[ext_gw],
        run_id="r9",
    )
    assert "--network" in cmd
    assert cmd[cmd.index("--network") + 1] == "none"
    assert f"{spark_sock.resolve()}:/run/mcp-code/spark.sock" in cmd
    assert env_map["MCP_CODE_SPARK_PROXY_TARGET"] == "unix:///run/mcp-code/spark.sock"


def test_remote_stage_spill_store_and_spark_handle_locality(tmp_path: Path) -> None:
    uploaded: list[tuple[str, int]] = []

    def _fake_uploader(local_file: Path, rel_key: str) -> str:
        uploaded.append((rel_key, local_file.stat().st_size))
        return f"s3://enterprise-lake/staging/{rel_key}"

    store = RemoteStageSpillStore(
        uri_prefix="s3://enterprise-lake/staging",
        uploader=_fake_uploader,
        staging_dir=tmp_path / "stage",
    )
    ref = store.write_rows([{"id": 1, "usd": 99.5}], name="orders", run_id="run1")
    assert ref.uri is not None
    assert ref.uri.startswith("s3://enterprise-lake/staging/run1/orders_")
    assert ref.path == ""
    assert len(uploaded) == 1
    assert uploaded[0][1] > 0

    # Verify load_spark_handle routing: uc://, s3://, <16MB local fallback, >16MB actionable error
    class _FakeRead:
        def __init__(self) -> None:
            self.calls: list[tuple[str, str]] = []

        def parquet(self, p: str) -> str:
            self.calls.append(("parquet", p))
            return f"df:parquet:{p}"

    class _FakeSpark:
        def __init__(self) -> None:
            self.read = _FakeRead()
            self.tables: list[str] = []
            self.created_rows: list[Any] = []

        def table(self, name: str) -> str:
            self.tables.append(name)
            return f"df:table:{name}"

        def createDataFrame(self, rows: Any) -> str:
            self.created_rows.append(rows)
            return f"df:local:{len(rows)}"

    fake_spark = _FakeSpark()
    assert load_spark_handle(fake_spark, "uc://prod.finance.sales") == "df:table:prod.finance.sales"
    assert load_spark_handle(fake_spark, ref) == f"df:parquet:{ref.uri}"

    # Small local file -> createDataFrame fallback works on remote cluster
    small_jsonl = tmp_path / "small.jsonl"
    small_jsonl.write_text('{"a": 1}\n{"a": 2}\n', encoding="utf-8")
    assert (
        load_spark_handle(fake_spark, small_jsonl, is_remote_cluster=True, scratch_dir=tmp_path)
        == "df:local:2"
    )

    # Oversized local file (> max_local_bytes) -> clear error pointing to RemoteStageSpillStore
    with pytest.raises(ValueError, match="RemoteStageSpillStore"):
        load_spark_handle(
            fake_spark,
            small_jsonl,
            is_remote_cluster=True,
            max_local_bytes=5,
            scratch_dir=tmp_path,
        )

    # Cross-OS host->container relative_path fallback works in load_spark_handle too
    foreign_spark_handle = {
        "path": r"C:\ForeignHost\Temp\small.jsonl",
        "uri": "file:///C:/ForeignHost/Temp/small.jsonl",
        "kind": "dataset",
        "metadata": {"format": "jsonl", "relative_path": "small.jsonl"},
    }
    assert (
        load_spark_handle(
            fake_spark, foreign_spark_handle, is_remote_cluster=True, scratch_dir=tmp_path
        )
        == "df:local:2"
    )


def test_spark_factory_monty_kwargs_and_posix_atexit_prelude() -> None:
    ext = SparkExtension.from_remote("127.0.0.1:15002", enable_monty_sql=True, monty_max_rows=75)
    assert ext.enable_monty_sql is True
    assert ext.monty_max_rows == 75

    prelude = "\n".join(ext.prelude_lines(Path("/scratch")))
    assert "'/scratch'" in prelude
    assert "atexit" in prelude
    assert "spark.close" in prelude
