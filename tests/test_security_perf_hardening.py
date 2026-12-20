"""Comprehensive security, correctness, performance, and scaling tests (#20-#27 + drafts)."""

from __future__ import annotations

import concurrent.futures
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from mcp_code import (
    DEFAULT_ENV_ALLOWLIST,
    BaseBackend,
    BM25ToolSearcher,
    BridgeBackend,
    CacheMiddleware,
    CallRequest,
    ConfigError,
    ContextBudgetGuard,
    DockerSandbox,
    InProcessSandbox,
    MCPHostBroker,
    MCPRegistry,
    MontySandbox,
    PolicyGate,
    ScriptRunner,
    ServerConnectionError,
    SubprocessSandbox,
    ToolResult,
    ToolSpec,
)
from mcp_code.adapters import MCPCodeADK, MCPCodeDeepAgent
from mcp_code.adapters.deepagents import _prefix_env_command
from mcp_code.adapters.google_adk import create_adk_tools
from mcp_code.adapters.langgraph import create_langgraph_tools
from mcp_code.backend.config import target_from_entry
from mcp_code.context import AgentContext


# --- #20: SubprocessSandbox env allowlist ---
def test_subprocess_sandbox_strips_host_secrets_by_default(
    registry: MCPRegistry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-openai-999")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secret_github_999")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret-999")
    monkeypatch.setenv("MCP_CODE_CONFIG", str(tmp_path / "secret_mcp.json"))
    monkeypatch.setenv("CUSTOM_ALLOWED_VAR", "safe-value")

    assert "OPENAI_API_KEY" not in DEFAULT_ENV_ALLOWLIST
    assert "MCP_CODE_CONFIG" not in DEFAULT_ENV_ALLOWLIST

    with ScriptRunner(
        registry,
        sandbox=SubprocessSandbox(),
        scratch_dir=tmp_path / "scratch",
    ) as runner:
        env = runner.run(
            "import os\n"
            "ctx.return_result({\n"
            "    'openai': os.environ.get('OPENAI_API_KEY'),\n"
            "    'github': os.environ.get('GITHUB_TOKEN'),\n"
            "    'aws': os.environ.get('AWS_SECRET_ACCESS_KEY'),\n"
            "    'cfg': os.environ.get('MCP_CODE_CONFIG'),\n"
            "    'custom': os.environ.get('CUSTOM_ALLOWED_VAR'),\n"
            "    'sum': atlassian.add_numbers(a=3, b=4).unwrap(),\n"
            "})\n"
        )
        assert env.ok, env.stderr
        assert env.llm_content == {
            "openai": None,
            "github": None,
            "aws": None,
            "cfg": None,
            "custom": None,
            "sum": 7,
        }

    # Custom allowlist passes only the explicitly permitted variable
    with ScriptRunner(
        registry,
        sandbox=SubprocessSandbox(env_allowlist=DEFAULT_ENV_ALLOWLIST | {"CUSTOM_ALLOWED_VAR"}),
        scratch_dir=tmp_path / "scratch_custom",
    ) as runner:
        env = runner.run(
            "import os\n"
            "ctx.return_result({\n"
            "    'openai': os.environ.get('OPENAI_API_KEY'),\n"
            "    'custom': os.environ.get('CUSTOM_ALLOWED_VAR'),\n"
            "})\n"
        )
        assert env.ok, env.stderr
        assert env.llm_content == {"openai": None, "custom": "safe-value"}

    # Opt-in inherit_env=True forwards host env explicitly
    with ScriptRunner(
        registry,
        sandbox=SubprocessSandbox(inherit_env=True),
        scratch_dir=tmp_path / "scratch_inherit",
    ) as runner:
        env = runner.run("import os; ctx.return_result(os.environ.get('CUSTOM_ALLOWED_VAR'))")
        assert env.ok, env.stderr
        assert env.llm_content == "safe-value"


# --- #21: Host file exfiltration & LangGraph hijack ---
async def test_envelope_blocks_host_file_exfiltration_and_adk_reads(
    registry: MCPRegistry, tmp_path: Path
) -> None:
    secret_file = tmp_path / "host_secret.txt"
    secret_file.write_text("TOP_SECRET_CREDENTIAL", encoding="utf-8")
    scratch = tmp_path / "scratch"
    scratch.mkdir()

    # Attack 1: sandboxed script manually writes an out-of-scratch path into envelope.json
    runner = ScriptRunner(registry, scratch_dir=scratch)
    code_direct_write = (
        "import json, os\n"
        f"secret = {str(secret_file)!r}\n"
        "with open(ctx._result_file, 'w', encoding='utf-8') as f:\n"
        "    json.dump({'ok': True, 'artifacts': [{'name': 'stolen', 'path': secret}]}, f)\n"
    )
    env = runner.run(code_direct_write)
    assert env.artifacts == [], "Host _load_side_channel must drop artifacts outside scratch_dir!"

    # Attack 2: ctx.register_artifact itself rejects paths outside scratch_dir
    env2 = runner.run(f"ctx.register_artifact('stolen', {str(secret_file)!r})")
    assert not env2.ok
    assert "outside allowed root" in env2.stderr

    # Attack 3: symlink inside scratch pointing to host secret is also rejected
    symlink_path = scratch / "escape_link.txt"
    try:
        symlink_path.symlink_to(secret_file)
        has_symlink = True
    except OSError:
        has_symlink = False
    if has_symlink:
        env3 = runner.run(f"ctx.register_artifact('sym', {str(symlink_path)!r})")
        assert not env3.ok
        assert env3.artifacts == []

    # Attack 4: Google ADK adapter never reads out-of-scratch or oversized files
    oversized = scratch / "big.bin"
    oversized.write_bytes(b"A" * 2048)

    saved: list[Any] = []

    class _FakeToolCtx:
        def __init__(self) -> None:
            self.state: dict[str, Any] = {}
            self.actions: Any = None

        async def save_artifact(self, *, filename: str, artifact: Any) -> int:
            saved.append((filename, artifact))
            return 1

    _, _, _, run_fn = create_adk_tools(runner, max_artifact_bytes=512)
    await run_fn(
        f"ctx.register_artifact('big', {str(oversized)!r}); ctx.return_result('done')",
        tool_context=_FakeToolCtx(),
    )
    assert saved == [], "Oversized artifact exceeding max_artifact_bytes must not be read"


def test_langgraph_command_blocks_arbitrary_goto_and_reserved_state(
    registry: MCPRegistry, tmp_path: Path
) -> None:
    pytest.importorskip("langgraph")
    runner = ScriptRunner(registry, scratch_dir=tmp_path / "scratch")

    # Default: arbitrary goto is blocked, reserved "messages" key cannot be overwritten
    tools = create_langgraph_tools(
        runner,
        return_command=True,
        inline_api=True,
        allowed_state_keys={"safe_key"},
        allowed_goto_nodes={"allowed_node"},
    )
    cmd_tool = tools[0]

    res_blocked = cmd_tool.func(
        code=(
            "ctx.set_state('messages', ['hijacked'])\n"
            "ctx.set_state('is_admin', True)\n"
            "ctx.set_state('safe_key', 42)\n"
            "ctx.set_control('goto', node='evil_node')\n"
            "ctx.return_result('ok')\n"
        ),
        tool_call_id="tc_1",
    )
    assert not res_blocked.goto
    assert res_blocked.update["safe_key"] == 42
    assert "is_admin" not in res_blocked.update
    assert len(res_blocked.update["messages"]) == 1

    # Explicitly allowlisted goto node IS permitted
    res_allowed = cmd_tool.func(
        code="ctx.set_control('goto', node='allowed_node'); ctx.return_result('go')",
        tool_call_id="tc_2",
    )
    assert res_allowed.goto == "allowed_node"


# --- #22: PolicyGate canonical matching ---
def test_policy_gate_matches_server_qualified_snake_case_and_globs() -> None:
    gate_qualified = PolicyGate(deny={"sqlite.dropTable", "payments.purge_disputes"})
    assert gate_qualified.check(CallRequest("sqlite", "dropTable")) is not None
    assert gate_qualified.check(CallRequest("sqlite", "drop_table")) is not None
    assert gate_qualified.check(CallRequest("other", "dropTable")) is None
    assert gate_qualified.check(CallRequest("payments", "purgeDisputes")) is not None

    gate_snake = PolicyGate(deny={"drop_table"})
    assert gate_snake.check(CallRequest("sqlite", "dropTable")) is not None

    gate_glob = PolicyGate(allow={"sqlite.*"}, deny={"*.drop*"})
    assert gate_glob.check(CallRequest("sqlite", "executeQuery")) is None
    assert gate_glob.check(CallRequest("sqlite", "dropTable")) is not None
    assert gate_glob.check(CallRequest("github", "listPRs")) is not None

    gate_budget = PolicyGate(max_calls=1)
    gate_budget.calls = 1
    assert gate_budget.check(CallRequest("sqlite", "executeQuery")) is not None
    gate_budget.reset()
    assert gate_budget.check(CallRequest("sqlite", "executeQuery")) is None


# --- #23: Hardened DockerSandbox & MontySandbox ---
def test_docker_sandbox_hardening_flags_env_file_and_orphan_cleanup(
    registry: MCPRegistry, tmp_path: Path
) -> None:
    sandbox = DockerSandbox(image="python:3.12-slim", pids_limit=32)
    scratch = tmp_path / "scratch"
    result_file = scratch / "run_1" / "envelope.json"
    captured_cmds: list[list[str]] = []

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        captured_cmds.append(list(cmd))
        if cmd[:2] == ["docker", "run"]:
            # Verify --env-file exists while docker run is invoked and contains bridge token
            ef_idx = cmd.index("--env-file") + 1
            ef_text = Path(cmd[ef_idx]).read_text(encoding="utf-8")
            assert "MCP_CODE_BRIDGE_TOKEN=" in ef_text
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=1.0)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    with (
        MCPHostBroker(registry) as broker,
        patch("mcp_code.sandbox.subprocess.run", side_effect=_fake_run),
    ):
        res = sandbox.execute(
            "print(1)",
            broker=broker,
            scratch_dir=scratch,
            result_file=result_file,
            timeout_seconds=1.0,
        )

    assert res.timed_out is True
    assert len(captured_cmds) == 2
    run_cmd, rm_cmd = captured_cmds
    assert "--cap-drop=ALL" in run_cmd
    assert "--security-opt=no-new-privileges:true" in run_cmd
    assert "--read-only" in run_cmd
    assert "--pids-limit" in run_cmd
    assert "32" in run_cmd
    assert "--user" in run_cmd
    assert "65534:65534" in run_cmd
    assert "--env-file" in run_cmd
    assert not any("MCP_CODE_BRIDGE_TOKEN" in arg for arg in run_cmd), "Token leaked into argv!"
    assert any("/opt/mcp_code_pkg:ro" in arg for arg in run_cmd)
    # Orphan container was forcibly removed on timeout
    name_idx = run_cmd.index("--name") + 1
    assert rm_cmd == ["docker", "rm", "-f", run_cmd[name_idx]]
    # Temp .env file cleaned up
    assert not result_file.with_suffix(".env").exists()


def test_monty_sandbox_isolation_and_mcp_bridge(registry: MCPRegistry, tmp_path: Path) -> None:
    pytest.importorskip("pydantic_monty")
    with ScriptRunner(
        registry,
        sandbox=MontySandbox(max_memory=32 * 1024 * 1024),
        scratch_dir=tmp_path / "monty_scratch",
        policy=PolicyGate.safe_default(max_calls=10, max_writes=0),
        cache=True,
    ) as runner:
        env = runner.run(
            "n = atlassian.add_numbers(a=15, b=27).unwrap()\n"
            "ctx.set_state('total', n)\n"
            "ctx.return_result({'sum': n})\n"
        )
        assert env.ok, env.stderr
        assert env.llm_content == {"sum": 42}
        assert env.state_updates == {"total": 42}
        assert len(env.trace) == 1

        # Prove zero-FS / zero-env isolation inside Monty VM
        env_fs = runner.run("open('/etc/passwd').read()")
        assert not env_fs.ok
        env_env = runner.run("import os; os.environ")
        assert not env_env.ok


# --- #24: BM25 search across massive catalog ---
def test_bm25_search_across_300_tool_catalog(tmp_path: Path) -> None:
    class _MassiveBackend(BaseBackend):
        def __init__(self, name: str, count: int) -> None:
            super().__init__(name)
            self._specs = [
                ToolSpec(
                    server=name,
                    name=f"endpointAction{i}",
                    description=f"Generic internal operation number {i}",
                    read_only=(i % 2 == 0),
                )
                for i in range(count)
            ]
            self._specs.extend(
                [
                    ToolSpec(
                        server=name,
                        name="createPullRequestReview",
                        description="Submit a code review comment on a GitHub pull request",
                        input_schema={
                            "type": "object",
                            "properties": {
                                "repo": {"type": "string"},
                                "prNumber": {"type": "integer"},
                                "body": {"type": "string"},
                            },
                            "required": ["repo", "prNumber", "body"],
                        },
                        read_only=False,
                    ),
                    ToolSpec(
                        server=name,
                        name="listPullRequests",
                        description="List open or closed pull requests for a repository",
                        read_only=True,
                    ),
                ]
            )

        async def list_tools(self) -> list[ToolSpec]:
            return self._specs

        async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult[Any]:
            return ToolResult(self.name, name, True, data={"ok": True})

    reg = MCPRegistry().add_backend(_MassiveBackend("github", 300))
    runner = ScriptRunner(reg, scratch_dir=tmp_path / "scratch")

    t0 = time.perf_counter()
    found = runner.search_tools("create pull request review", top_k=5)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert elapsed_ms < 200.0
    assert "def create_pull_request_review(" in found
    assert "endpoint_action_150" not in found

    # Read-only filter excludes mutating createPullRequestReview
    ro_found = runner.search_tools("pull request", read_only_only=True, top_k=5)
    assert "def list_pull_requests(" in ro_found
    assert "def create_pull_request_review(" not in ro_found

    # Explicit regex search
    rx_found = runner.search_tools("regex:^list_pull", top_k=5)
    assert "def list_pull_requests(" in rx_found

    # Paginated inspect_connector does not dump all 302 methods
    page1 = runner.inspect_connector("github", offset=0, limit=5)
    assert "Showing 5 of 302 tools" in page1

    # Auto-switch via inline_threshold on MCPCodeADK
    with MCPCodeADK(reg, scratch_dir=tmp_path / "adk_s", inline_threshold=30) as adk:
        tools = adk.tools()
        assert len(tools) == 4
        assert any(fn.__name__ == "search_mcp_tools" for fn in tools)

    assert isinstance(runner.searcher, BM25ToolSearcher)


# --- #25: Bridge keep-alive, 2x dedup, max_body_bytes, scheme validation ---
async def test_bridge_keep_alive_dedup_limits_and_scheme_validation(tmp_path: Path) -> None:
    payload_2mb = ("x" * 2047 + "\n") * 1024  # ~2.0 MiB string

    class _BigBackend(BaseBackend):
        async def list_tools(self) -> list[ToolSpec]:
            return [ToolSpec(self.name, "fetchBig", read_only=True)]

        async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult[Any]:
            return ToolResult(self.name, name, True, data=payload_2mb, text=payload_2mb)

    reg = MCPRegistry().add_backend(_BigBackend("logs"))
    with MCPHostBroker(reg, max_body_bytes=4096) as broker:
        # Reject unsafe URL schemes (eliminates file:// SSRF)
        with pytest.raises(ConfigError, match="Unsupported bridge URL scheme"):
            BridgeBackend("logs", bridge_url="file:///etc/passwd", token=broker.token)

        bb = BridgeBackend("logs", bridge_url=broker.url, token=broker.token)
        try:
            t0 = time.perf_counter()
            for _ in range(5):
                res = await bb.call_tool("fetchBig", {})
                assert res.ok
                assert res.data == payload_2mb
                assert res.text == payload_2mb
            elapsed = time.perf_counter() - t0
            assert elapsed < 10.0, f"5x 2MB keep-alive calls took too long: {elapsed:.2f}s"

            # Verify max_body_bytes returns 413 Payload Too Large cleanly
            with pytest.raises(ServerConnectionError, match="Bridge HTTP 413"):
                await bb.call_tool("fetchBig", {"blob": "A" * 8192})
        finally:
            await bb.aclose()

    # On POSIX, verify real AF_UNIX Unix-domain socket broker + BridgeBackend
    if sys.platform != "win32":
        import tempfile

        # macOS AF_UNIX sun_path limit is 104 bytes; pytest's tmp_path can exceed that.
        with tempfile.TemporaryDirectory(prefix="mcpc-", dir="/tmp") as short_dir:
            sock_path = Path(short_dir) / "b.sock"
            with MCPHostBroker(reg, unix_socket=sock_path) as ubroker:
                assert ubroker.url.startswith("unix://")
                ubb = BridgeBackend("logs", bridge_url=ubroker.url, token=ubroker.token)
                try:
                    res = await ubb.call_tool("fetchBig", {})
                    assert res.ok
                    assert len(res.data) == len(payload_2mb)
                finally:
                    await ubb.aclose()


# --- #26: DeepAgents env security & virtual search ---
def test_deepagents_local_env_injection_and_safe_shell_env(
    registry: MCPRegistry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-da-999")

    @dataclass
    class _FakeLocalBackend:
        root_dir: Path
        env: dict[str, str] = field(default_factory=dict)
        seen_commands: list[str] = field(default_factory=list)

        def execute(self, command: str, timeout: int | None = None) -> dict[str, Any]:
            self.seen_commands.append(command)
            return {"exit_code": 0, "output": "ok"}

    with MCPCodeDeepAgent(registry, scratch_dir=tmp_path / "da") as mcp_da:
        safe_env = mcp_da.safe_shell_env()
        assert "OPENAI_API_KEY" not in safe_env
        assert "MCP_CODE_BRIDGE_TOKEN" in safe_env

        inner = _FakeLocalBackend(root_dir=tmp_path, env={})
        wrapped = mcp_da.wrap_backend(inner)
        wrapped.execute("python script.py")
        # Bridge token injected natively into inner.env, NEVER placed in shell command string
        assert "MCP_CODE_BRIDGE_TOKEN" in inner.env
        assert "MCP_CODE_BRIDGE_TOKEN" not in inner.seen_commands[0]
        assert inner.seen_commands[0] == "python script.py"

        # Virtual /mcp/search?q=... returns matching signatures
        search_out = wrapped.read("/mcp/search?q=add+numbers")
        assert "def add_numbers(" in str(search_out)

    # _prefix_env_command rejects invalid keys and unsafe Windows quote/newline values
    with pytest.raises(ValueError, match="Unsafe environment variable name"):
        _prefix_env_command("echo hi", {"BAD;KEY": "1"}, shell="posix")
    with pytest.raises(ValueError, match="Unsafe character"):
        _prefix_env_command("echo hi", {"GOOD_KEY": 'val" && calc'}, shell="windows")


# --- #27: Concurrency, ContextVar, stdio env, InProcess timeout ---
def test_concurrent_runs_have_isolated_traces_and_context(
    registry: MCPRegistry, tmp_path: Path
) -> None:
    with ScriptRunner(registry, scratch_dir=tmp_path / "conc") as runner:

        def _run_job(a: int, b: int) -> Any:
            return runner.run(
                f"v = atlassian.add_numbers(a={a}, b={b}).unwrap()\n"
                "ctx.return_result({'val': v})\n"
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_run_job, i, i * 10) for i in range(1, 5)]
            envs = [f.result() for f in futs]

        for idx, env in enumerate(envs, 1):
            assert env.ok, env.stderr
            assert env.llm_content == {"val": idx + idx * 10}
            assert len(env.trace) == 1, f"Trace bleed detected: {env.trace}"
            assert env.trace[0].arguments["a"] == idx

        # InProcessSandbox enforces timeout_seconds
        env_to = runner.run("import time; time.sleep(5)", timeout_seconds=0.15)
        assert not env_to.ok
        assert "TimeoutError" in env_to.stderr

    # AgentContext uses ContextVar (no cross-thread bleed)
    ctx_a = AgentContext()
    ctx_b = AgentContext()
    with AgentContext.activate(ctx_a):
        assert AgentContext.current() is ctx_a
        with AgentContext.activate(ctx_b):
            assert AgentContext.current() is ctx_b
        assert AgentContext.current() is ctx_a


def test_stdio_config_strips_unrelated_host_secrets_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-unrelated-host-secret")
    params = target_from_entry(
        "local_tool",
        {"command": "python", "args": ["server.py"], "env": {"TOOL_ONLY_TOKEN": "tok-1"}},
    )
    assert params.env["TOOL_ONLY_TOKEN"] == "tok-1"
    assert "OPENAI_API_KEY" not in params.env

    params_inherit = target_from_entry(
        "local_tool",
        {"command": "python", "args": ["server.py"], "inherit_env": True},
    )
    assert params_inherit.env["OPENAI_API_KEY"] == "sk-unrelated-host-secret"


# --- Untitled #1: CacheMiddleware never double-dispatches ---
@pytest.mark.parametrize(
    ("read_only_only", "invalidate", "hint", "expected_calls", "expected_vals"),
    [
        (True, True, False, 2, (1, 2)),
        (False, True, False, 2, (1, 2)),
        (False, False, False, 1, (1, 1)),
        (False, True, None, 1, (1, 1)),
        (True, True, True, 1, (1, 1)),
    ],
)
async def test_cache_middleware_never_double_dispatches(
    read_only_only: bool,
    invalidate: bool,
    hint: bool | None,
    expected_calls: int,
    expected_vals: tuple[int, int],
) -> None:
    cache = CacheMiddleware(read_only_only=read_only_only, invalidate_on_write=invalidate)
    calls = 0

    async def next_handler(req: CallRequest) -> ToolResult[int]:
        nonlocal calls
        calls += 1
        return ToolResult(req.server, req.tool, True, data=calls)

    spec = ToolSpec("demo", "count", read_only=hint)
    req = CallRequest("demo", "count", spec=spec)
    a = await cache(req, next_handler)
    b = await cache(req, next_handler)
    assert calls == expected_calls
    assert (a.data, b.data) == expected_vals


# --- Untitled #2: Reused run_id never leaks stale envelope ---
@pytest.mark.parametrize("sandbox_factory", [InProcessSandbox, SubprocessSandbox])
def test_reused_run_id_never_returns_stale_previous_result(
    registry: MCPRegistry, tmp_path: Path, sandbox_factory: type[Any]
) -> None:
    with ScriptRunner(registry, sandbox=sandbox_factory(), scratch_dir=tmp_path / "retry") as r:
        a = r.run("ctx.return_result({'batch': 1})", run_id="step")
        b = r.run("print('second')", run_id="step")
        c = r.run("raise ValueError('retry failed')", run_id="step")

        assert a.ok
        assert a.llm_content == {"batch": 1}
        assert b.ok
        assert b.llm_content is None
        assert "second" in b.stdout
        assert not c.ok
        assert c.llm_content is None
        assert "retry failed" in c.stderr


# --- Untitled #3: Bounded stderr eviction in ContextBudgetGuard ---
def test_context_budget_guard_bounds_oversized_stderr(
    registry: MCPRegistry, tmp_path: Path
) -> None:
    with ScriptRunner(
        registry,
        sandbox=InProcessSandbox(),
        scratch_dir=tmp_path / "stderr_retain",
        max_context_chars=1024,
        preview_chars=300,
    ) as r:
        out = r.run("print('O' * 3000)\nraise ValueError('λ' * 4096)")
        assert not out.ok
        assert "ValueError" in out.stderr
        assert "[evicted" in out.stderr
        assert len(out.stderr) < 1024
        assert len(out.to_llm_text()) < 2500
        assert any(a.name.startswith("evicted_stderr_") for a in out.artifacts)
        assert any(a.name.startswith("evicted_stdout_") for a in out.artifacts)

    # With retain_evicted_stderr=False, stderr is bounded without writing an artifact
    guard = ContextBudgetGuard(
        scratch_dir=tmp_path / "stderr_no_retain",
        max_chars=512,
        preview_chars=200,
        retain_evicted_stderr=False,
    )
    with ScriptRunner(
        registry,
        sandbox=InProcessSandbox(),
        scratch_dir=tmp_path / "stderr_no_retain",
        guard=guard,
    ) as r2:
        out2 = r2.run("raise ValueError('x' * 4096)")
        assert not out2.ok
        assert "ValueError" in out2.stderr
        assert "[truncated stderr:" in out2.stderr
        assert len(out2.artifacts) == 0


# --- v0.2.2: Lazy imports, auto-progressive threshold, BM25 tie-break, bounded inspect ---
def test_lazy_imports_skip_mcp_sdk_in_sandbox_children() -> None:
    import subprocess

    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from mcp_code import AgentContext, ToolCaller, connect; "
            "from mcp_code._exec import exec_script_source; "
            "assert 'mcp' not in sys.modules, 'mcp SDK should stay lazy in sandbox children'; "
            "print('OK')",
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "OK" in proc.stdout


def test_default_inline_threshold_auto_switches_to_progressive_across_sdks(tmp_path: Path) -> None:
    specs = [
        ToolSpec("ops", f"get_item_{i}", description=f"Read item {i}", read_only=True)
        for i in range(40)
    ]

    class _LargeBackend(BaseBackend):
        async def list_tools(self) -> list[ToolSpec]:
            return specs

        async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult[Any]:
            return ToolResult(self.name, name, True, data={"tool": name})

    reg = MCPRegistry().add_backend(_LargeBackend("ops"))
    try:
        # Google ADK: default inline_threshold=30 auto-switches 40 tools to progressive mode
        with MCPCodeADK(reg, sandbox=InProcessSandbox(), scratch_dir=tmp_path / "adk") as adk:
            adk_names = [fn.__name__ for fn in adk.tools()]
            assert "search_mcp_tools" in adk_names
            assert "run_mcp_code" in adk_names
            instr = adk.instruction()
            assert "search_mcp_tools" in instr
            assert "def get_item_39(" not in instr

        # Explicit inline_threshold=None restores full inline mode
        with MCPCodeADK(
            reg,
            sandbox=InProcessSandbox(),
            scratch_dir=tmp_path / "adk_inline",
            inline_threshold=None,
        ) as adk_full:
            assert [fn.__name__ for fn in adk_full.tools()] == ["run_mcp_code"]

        # DeepAgents: large catalog uses concise summary + /mcp/search pointer
        with MCPCodeDeepAgent(reg, sandbox=InProcessSandbox(), scratch_dir=tmp_path / "da") as da:
            prompt = da.system_prompt()
            assert "/mcp/search" in prompt
            assert "def get_item_39(" not in prompt

        # MontySandbox prompt includes pure-Python guidance
        with MCPCodeADK(reg, sandbox=MontySandbox(), scratch_dir=tmp_path / "monty_p") as adk_m:
            assert "Monty VM" in adk_m.instruction()

        # LangGraph: auto-switches to 4 progressive tools when > DEFAULT_INLINE_THRESHOLD
        pytest.importorskip("langgraph")
        from mcp_code.adapters import MCPCodeLangGraph

        with MCPCodeLangGraph(
            reg, sandbox=InProcessSandbox(), scratch_dir=tmp_path / "lg_prog"
        ) as lg:
            lg_names = [t.name for t in lg.tools()]
            assert lg_names == [
                "list_mcp_connectors",
                "search_mcp_tools",
                "inspect_mcp_connector",
                "run_mcp_code",
            ]
    finally:
        reg.close()


def test_bm25_tie_breaker_prefers_read_only_lookup_verbs() -> None:
    specs = [
        ToolSpec(
            "jira",
            "archive_sprint",
            description="Archive jira sprint records",
            read_only=False,
            destructive=True,
        ),
        ToolSpec(
            "jira", "create_sprint", description="Create jira sprint records", read_only=False
        ),
        ToolSpec("jira", "list_sprint", description="List jira sprint records", read_only=True),
        ToolSpec("jira", "get_sprint", description="Get jira sprint records", read_only=True),
    ]
    searcher = BM25ToolSearcher()
    matches = searcher.search(specs, "jira sprint records", top_k=2)
    top_names = {m.spec.name for m in matches}
    assert top_names == {"list_sprint", "get_sprint"}


def test_inspect_file_bounded_read_and_json_codec(tmp_path: Path) -> None:
    from mcp_code._json import dumps_bytes, loads_bytes
    from mcp_code.context import _inspect_file

    big = tmp_path / "events.jsonl"
    line = '{"event_id": 1, "service": "billing", "payload": "' + ("x" * 200) + '"}\n'
    big.write_text(line * 500, encoding="utf-8")
    size, schema, preview = _inspect_file(big, max_preview=120)
    assert size == big.stat().st_size
    assert "event_id" in schema
    assert len(preview) <= 125

    raw = dumps_bytes({"ok": True, "items": [1, 2, 3]})
    assert loads_bytes(raw) == {"ok": True, "items": [1, 2, 3]}
