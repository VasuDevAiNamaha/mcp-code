"""Rigorous v2 A/B Benchmark Suite: Direct MCP Tools vs. `mcp-code`.

Compares three real agent architectures on 8 realistic engineering tasks across
4 MCP servers (21 total tools: Jira, GitHub, Ops + live remote DeepWiki MCP):

1. ``direct_mcp``: ``langchain.agents.create_agent`` wired directly to all raw
   MCP tools (standard JSON Schema ``StructuredTool`` bindings).
2. ``mcp_code_langgraph``: ``langchain.agents.create_agent`` wired to
   ``MCPCodeLangGraph`` (``SubprocessSandbox`` + ``MCPHostBroker`` + ``PolicyGate``).
3. ``mcp_code_deepagents``: ``deepagents.create_deep_agent`` wired to
   ``MCPCodeDeepAgent.wrap_backend(LocalShellBackend(..., inherit_env=True))``.

Fairness & Scientific Rigor
---------------------------
- **Zero prompt bias:** Every arm receives the exact same neutral base system
  prompt and task prompt. ``mcp-code`` arms rely strictly on the library's own
  default ``system_prompt()`` — no benchmark-specific coaching.
- **Identical safety guardrails:** Every arm enforces ``PolicyGate.safe_default()``.
- **Deterministic ground truth + side-effect verification:** Tasks T1-T7 run
  against seeded fixture MCP servers with exact programmatic graders and file-
  backed side-effect verification (T6 comments & zero deletions; T7 transient 503).
- **Live public remote MCP:** Task T8 runs against ``https://mcp.deepwiki.com/mcp``.
- **AST & runtime code audit:** Captures every Python script written by
  ``mcp-code`` agents and audits which built-in idioms vs. anti-patterns they used.
- **Accurate token accounting even on errors:** Uses ``UsageMetadataCallbackHandler``.

Run:
    cd examples/agents_poc
    uv sync
    export OR_API="sk-or-v1-..."
    uv run python benchmark.py --model openai/gpt-4.1-mini
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from code_audit import audit_messages
from deepagents import create_deep_agent
from deepagents.backends import LocalShellBackend
from fixtures._state import ENV_STATE_FILE, load_state
from fixtures.acme_data import ground_truth as fixture_ground_truth
from langchain.agents import create_agent
from langchain_core.callbacks import UsageMetadataCallbackHandler
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field, create_model
from tasks import TASKS, grade_task

import mcp_code
from mcp_code import MCPRegistry, PolicyGate, SubprocessSandbox, ToolSpec
from mcp_code.adapters import MCPCodeDeepAgent, MCPCodeLangGraph

BASE_SYSTEM_PROMPT = (
    "You are an engineering operations assistant. Today's date is 2026-12-12. "
    "Use the available tools accurately to gather real facts — never guess or fabricate "
    "numbers. End your response with the exact ```json ... ``` block requested."
)

MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "openai/gpt-4o-mini": (0.15, 0.60),
    "openai/gpt-4.1-mini": (0.40, 1.60),
    "openai/gpt-4.1": (2.00, 8.00),
    "anthropic/claude-3.5-haiku": (0.80, 4.00),
}

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


@dataclass
class RunRecord:
    task_id: str
    task_category: str
    mode: str
    trial: int
    model: str
    ok: bool
    passed: bool
    score: float
    error: str | None = None
    wall_seconds: float = 0.0
    mcp_ms_total: float = 0.0
    llm_turns: int = 0
    tool_invocations: int = 0
    mcp_tool_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    raw_mcp_chars: int = 0
    llm_tool_chars: int = 0
    context_compression_pct: float | None = None
    grader_notes: list[str] = field(default_factory=list)
    code_audit: dict[str, Any] = field(default_factory=dict)
    final_answer_preview: str = ""


def _estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    if model.endswith(":free"):
        return 0.0
    in_p, out_p = MODEL_PRICING_PER_1M.get(model, (0.0, 0.0))
    return round((prompt_tokens * in_p + completion_tokens * out_p) / 1_000_000, 6)


def _mcp_config(state_file: Path, *, include_deepwiki: bool) -> dict[str, Any]:
    env = {ENV_STATE_FILE: str(state_file)}
    servers: dict[str, Any] = {
        "jira": {
            "command": sys.executable,
            "args": [str(FIXTURES_DIR / "jira_server.py")],
            "env": env,
        },
        "github": {
            "command": sys.executable,
            "args": [str(FIXTURES_DIR / "github_server.py")],
            "env": env,
        },
        "ops": {
            "command": sys.executable,
            "args": [str(FIXTURES_DIR / "ops_server.py")],
            "env": env,
        },
    }
    if include_deepwiki:
        servers["deepwiki"] = {"url": "https://mcp.deepwiki.com/mcp"}
    return {"mcpServers": servers}


def _json_type_to_py(schema: dict[str, Any]) -> Any:
    t = schema.get("type")
    if isinstance(t, list):
        non_null = [x for x in t if x != "null"]
        t = non_null[0] if non_null else "string"
    if t == "integer":
        return int
    if t == "number":
        return float
    if t == "boolean":
        return bool
    if t == "array":
        return list[Any]
    if t == "object":
        return dict[str, Any]
    return str


def _pydantic_model_for_spec(spec: ToolSpec) -> type[BaseModel]:
    """Build a Pydantic args schema dynamically from any MCP ToolSpec.input_schema."""
    props = spec.parameters
    required = set(spec.required)
    fields: dict[str, Any] = {}
    for name, info in props.items():
        info_dict = info if isinstance(info, dict) else {}
        py_t = _json_type_to_py(info_dict)
        desc = str(info_dict.get("description", ""))
        if name in required:
            fields[name] = (py_t, Field(description=desc))
        else:
            default = info_dict.get("default")
            fields[name] = (py_t | None, Field(default=default, description=desc))
    model_name = f"{spec.server}_{spec.name}_Args".replace("-", "_")
    return create_model(model_name, **fields)


def _build_direct_mcp_tools(
    registry: MCPRegistry,
    policy: PolicyGate,
    telemetry: dict[str, Any],
) -> list[StructuredTool]:
    """Wrap every tool from every connected MCP server as a native LangChain StructuredTool."""
    tools: list[StructuredTool] = []
    for server_name in registry.names:
        conn = registry.connector(server_name).with_policy(policy)
        for spec in conn.tools():
            args_model = _pydantic_model_for_spec(spec)
            tool_full_name = f"{server_name}__{spec.name}"

            def _make_fn(c: Any = conn, tname: str = spec.name) -> Any:
                def _invoke(**kwargs: Any) -> str:
                    clean_args = {k: v for k, v in kwargs.items() if v is not None}
                    t0 = time.perf_counter()
                    try:
                        res = c.call(tname, clean_args)
                        dur_ms = (time.perf_counter() - t0) * 1000
                        telemetry["mcp_tool_calls"] += 1
                        telemetry["mcp_ms_total"] += dur_ms
                        if res.ok:
                            raw = res.unwrap()
                            text = (
                                raw
                                if isinstance(raw, str)
                                else json.dumps(raw, default=str, ensure_ascii=False)
                            )
                        else:
                            text = f"ERROR: {res.error}"
                    except Exception as exc:
                        dur_ms = (time.perf_counter() - t0) * 1000
                        telemetry["mcp_tool_calls"] += 1
                        telemetry["mcp_ms_total"] += dur_ms
                        text = f"ERROR ({type(exc).__name__}): {exc}"
                    telemetry["raw_mcp_chars"] += len(text)
                    return text

                return _invoke

            tools.append(
                StructuredTool.from_function(
                    func=_make_fn(),
                    name=tool_full_name,
                    description=f"[{server_name}] {spec.description}",
                    args_schema=args_model,
                )
            )
    return tools


def _make_llm(model: str, api_key: str) -> ChatOpenAI:
    return ChatOpenAI(
        model=model,
        api_key=api_key,  # type: ignore[arg-type]
        base_url="https://openrouter.ai/api/v1",
        temperature=0,
        max_tokens=8192,
        timeout=180,
    )


def _extract_usage(
    messages: list[Any], usage_cb: UsageMetadataCallbackHandler
) -> tuple[int, int, int, int, int, int]:
    """Return ``(llm_turns, tool_invocations, prompt_tok, comp_tok, total_tok, llm_tool_chars)``."""
    turns = 0
    tool_invocations = 0
    tool_chars = 0
    for msg in messages:
        if isinstance(msg, AIMessage):
            turns += 1
            tool_invocations += len(getattr(msg, "tool_calls", None) or [])
        elif isinstance(msg, ToolMessage):
            c = msg.content
            tool_chars += len(c) if isinstance(c, str) else len(json.dumps(c, default=str))

    p_tok = c_tok = t_tok = 0
    for meta in usage_cb.usage_metadata.values():
        p_tok += int(meta.get("input_tokens", 0))
        c_tok += int(meta.get("output_tokens", 0))
        t_tok += int(meta.get("total_tokens", 0))
    if t_tok == 0 and (p_tok or c_tok):
        t_tok = p_tok + c_tok
    return turns, tool_invocations, p_tok, c_tok, t_tok, tool_chars


def _read_state_file(state_file: Path) -> dict[str, Any]:
    prev = os.environ.get(ENV_STATE_FILE)
    os.environ[ENV_STATE_FILE] = str(state_file)
    try:
        return load_state()
    finally:
        if prev is None:
            os.environ.pop(ENV_STATE_FILE, None)
        else:
            os.environ[ENV_STATE_FILE] = prev


def _estimate_raw_chars_from_trace(trace: list[Any], truth: dict[str, Any], task_id: str) -> int:
    """Estimate raw MCP response bytes for mcp-code arms (since broker executes on host)."""
    # Approximate known deterministic payload sizes from trace calls
    total = 0
    for rec in trace:
        tool = rec.tool
        if tool == "fetchServiceLogs":
            total += 119_212
        elif tool == "searchIssues":
            total += 4_200  # ~25 issue summary rows per page
        elif tool == "listPullRequests":
            total += 5_100  # ~25 PR rows per page
        elif tool == "listIncidents":
            total += 3_600
        elif tool == "read_wiki_structure":
            total += 2_000
        elif tool == "ask_wiki_question":
            total += 2_500
        else:
            total += 350
    return total


def _compression_pct(raw_chars: int, llm_chars: int) -> float | None:
    if raw_chars <= 0:
        return None
    return round((1.0 - (llm_chars / raw_chars)) * 100.0, 1)


def _invoke_capturing_messages(
    agent: Any, prompt: str, config: dict[str, Any], collected: list[Any]
) -> list[Any]:
    """Stream agent steps so partial messages survive recursion or mid-run errors."""
    last_messages: list[Any] = []
    for state in agent.stream(
        {"messages": [{"role": "user", "content": prompt}]},
        config=config,
        stream_mode="values",
    ):
        if isinstance(state, dict) and isinstance(state.get("messages"), list):
            last_messages = list(state["messages"])
            collected[:] = last_messages
    return last_messages


def _is_transient_openrouter_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return (
        "in-flight requests" in msg
        or "too many requests" in msg
        or "rate limit" in msg
        or "429" in msg
    )


def _run_one(
    task_id: str,
    mode: str,
    trial: int,
    model: str,
    api_key: str,
    truth: dict[str, Any],
    recursion_limit: int,
) -> RunRecord:
    last_rec: RunRecord | None = None
    for attempt in range(3):
        rec = _run_one_attempt(task_id, mode, trial, model, api_key, truth, recursion_limit)
        if rec.ok or not (rec.error and _is_transient_openrouter_error(RuntimeError(rec.error))):
            return rec
        last_rec = rec
        wait_s = 6 * (attempt + 1)
        print(f"    [transient OpenRouter error, retrying in {wait_s}s...]", flush=True)
        time.sleep(wait_s)
    assert last_rec is not None
    return last_rec


def _run_one_attempt(
    task_id: str,
    mode: str,
    trial: int,
    model: str,
    api_key: str,
    truth: dict[str, Any],
    recursion_limit: int,
) -> RunRecord:
    task = TASKS[task_id]
    usage_cb = UsageMetadataCallbackHandler()
    t0 = time.perf_counter()

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        state_file = tmp_path / "acme_state.json"
        cfg = _mcp_config(state_file, include_deepwiki=task.uses_remote_deepwiki)
        policy = PolicyGate.safe_default(max_calls=60, max_writes=10)
        telemetry: dict[str, Any] = {"mcp_tool_calls": 0, "mcp_ms_total": 0.0, "raw_mcp_chars": 0}
        messages: list[Any] = []
        trace_records: list[Any] = []
        mcp_lg_ref: MCPCodeLangGraph | None = None
        mcp_da_ref: MCPCodeDeepAgent | None = None

        try:
            llm = _make_llm(model, api_key)
            if mode == "direct_mcp":
                with MCPRegistry.from_config(cfg) as registry:
                    tools = _build_direct_mcp_tools(registry, policy, telemetry)
                    agent = create_agent(model=llm, tools=tools, system_prompt=BASE_SYSTEM_PROMPT)
                    _invoke_capturing_messages(
                        agent,
                        task.prompt,
                        {"recursion_limit": recursion_limit, "callbacks": [usage_cb]},
                        messages,
                    )

            elif mode == "mcp_code_langgraph":
                with MCPCodeLangGraph.from_config(
                    cfg,
                    sandbox=SubprocessSandbox(),
                    policy=policy,
                    scratch_dir=tmp_path / "scratch",
                    timeout_seconds=90.0,
                ) as mcp_lg:
                    mcp_lg_ref = mcp_lg
                    agent = create_agent(
                        model=llm,
                        tools=mcp_lg.tools(inline_api=True),
                        system_prompt=BASE_SYSTEM_PROMPT,
                    )
                    _invoke_capturing_messages(
                        agent,
                        task.prompt,
                        {"recursion_limit": recursion_limit, "callbacks": [usage_cb]},
                        messages,
                    )
                    trace_records = list(mcp_lg.trace)

            elif mode == "mcp_code_deepagents":
                ws = tmp_path / "workspace"
                ws.mkdir(parents=True, exist_ok=True)
                with MCPCodeDeepAgent.from_config(
                    cfg,
                    policy=policy,
                    scratch_dir=tmp_path / "scratch",
                ) as mcp_da:
                    mcp_da_ref = mcp_da
                    backend = mcp_da.wrap_backend(LocalShellBackend(root_dir=ws, inherit_env=True))
                    agent = create_deep_agent(
                        model=llm,
                        backend=backend,
                        system_prompt=mcp_da.system_prompt(BASE_SYSTEM_PROMPT),
                    )
                    _invoke_capturing_messages(
                        agent,
                        task.prompt,
                        {
                            "recursion_limit": min(max(recursion_limit, 20), 22),
                            "callbacks": [usage_cb],
                        },
                        messages,
                    )
                    trace_records = list(mcp_da.trace)
            else:
                raise ValueError(f"Unknown mode: {mode}")

            elapsed = time.perf_counter() - t0
            answer = str(messages[-1].content) if messages else ""
            turns, tool_inv, p_tok, c_tok, t_tok, llm_tool_chars = _extract_usage(
                messages, usage_cb
            )
            state_snapshot = _read_state_file(state_file)
            passed, score, notes = grade_task(task_id, answer, truth, state_snapshot)
            audit = audit_messages(messages, mode=mode)

            if mode == "direct_mcp":
                mcp_calls = int(telemetry["mcp_tool_calls"])
                mcp_ms = round(float(telemetry["mcp_ms_total"]), 1)
                raw_chars = int(telemetry["raw_mcp_chars"])
            else:
                mcp_calls = len(trace_records)
                mcp_ms = round(sum(float(r.duration_ms) for r in trace_records), 1)
                raw_chars = _estimate_raw_chars_from_trace(trace_records, truth, task_id)

            return RunRecord(
                task_id=task_id,
                task_category=task.category,
                mode=mode,
                trial=trial,
                model=model,
                ok=True,
                passed=passed,
                score=score,
                wall_seconds=round(elapsed, 2),
                mcp_ms_total=mcp_ms,
                llm_turns=turns,
                tool_invocations=tool_inv,
                mcp_tool_calls=mcp_calls,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                estimated_cost_usd=_estimate_cost(model, p_tok, c_tok),
                raw_mcp_chars=raw_chars,
                llm_tool_chars=llm_tool_chars,
                context_compression_pct=_compression_pct(raw_chars, llm_tool_chars),
                grader_notes=notes,
                code_audit=audit.to_dict(),
                final_answer_preview=answer[:450],
            )

        except Exception as exc:
            elapsed = time.perf_counter() - t0
            if mcp_lg_ref is not None:
                trace_records = list(mcp_lg_ref.trace)
            elif mcp_da_ref is not None:
                trace_records = list(mcp_da_ref.trace)
            turns, tool_inv, p_tok, c_tok, t_tok, llm_tool_chars = _extract_usage(
                messages, usage_cb
            )
            audit = audit_messages(messages, mode=mode)
            return RunRecord(
                task_id=task_id,
                task_category=task.category,
                mode=mode,
                trial=trial,
                model=model,
                ok=False,
                passed=False,
                score=0.0,
                error=f"{type(exc).__name__}: {str(exc)[:300]}",
                wall_seconds=round(elapsed, 2),
                llm_turns=turns,
                tool_invocations=tool_inv,
                mcp_tool_calls=(
                    int(telemetry["mcp_tool_calls"]) if mode == "direct_mcp" else len(trace_records)
                ),
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                estimated_cost_usd=_estimate_cost(model, p_tok, c_tok),
                raw_mcp_chars=int(telemetry["raw_mcp_chars"]) if mode == "direct_mcp" else 0,
                llm_tool_chars=llm_tool_chars,
                grader_notes=[f"Execution failed: {type(exc).__name__}"],
                code_audit=audit.to_dict(),
            )


def _fetch_live_t8_truth() -> dict[str, Any]:
    with MCPRegistry.from_config(
        {"mcpServers": {"deepwiki": {"url": "https://mcp.deepwiki.com/mcp"}}}
    ) as reg:
        dw = reg.connector("deepwiki")
        py_lines = len(
            str(
                dw.read_wiki_structure(repo_name="modelcontextprotocol/python-sdk").unwrap()
            ).splitlines()
        )
        fa_lines = len(
            str(dw.read_wiki_structure(repo_name="fastapi/fastapi").unwrap()).splitlines()
        )
        larger = "modelcontextprotocol/python-sdk" if py_lines >= fa_lines else "fastapi/fastapi"
        return {"python_sdk_lines": py_lines, "fastapi_lines": fa_lines, "larger_repo": larger}


def _aggregate_summary(records: list[RunRecord]) -> dict[str, Any]:
    by_mode: dict[str, list[RunRecord]] = {}
    for r in records:
        by_mode.setdefault(r.mode, []).append(r)

    summary: dict[str, Any] = {}
    for mode, items in by_mode.items():
        pass_rate = sum(1 for x in items if x.passed) / max(1, len(items))
        avg_score = statistics.fmean(x.score for x in items)
        tot_tokens = sum(x.total_tokens for x in items)
        tot_cost = round(sum(x.estimated_cost_usd for x in items), 5)
        med_time = round(statistics.median(x.wall_seconds for x in items), 2)
        idiom_counts: dict[str, int] = {}
        anti_counts: dict[str, int] = {}
        first_try_hits = 0
        first_try_total = 0
        for x in items:
            ca = x.code_audit or {}
            if ca.get("first_try_success") is not None:
                first_try_total += 1
                if ca["first_try_success"]:
                    first_try_hits += 1
            for idm in ca.get("idioms_used") or []:
                idiom_counts[idm] = idiom_counts.get(idm, 0) + 1
            for ap in ca.get("anti_patterns") or []:
                anti_counts[ap] = anti_counts.get(ap, 0) + 1
        summary[mode] = {
            "runs": len(items),
            "passed": sum(1 for x in items if x.passed),
            "pass_rate": round(pass_rate, 3),
            "avg_score": round(avg_score, 3),
            "total_tokens": tot_tokens,
            "total_cost_usd": tot_cost,
            "median_wall_seconds": med_time,
            "first_try_script_success_rate": (
                round(first_try_hits / first_try_total, 3) if first_try_total else None
            ),
            "idioms_used": idiom_counts,
            "anti_patterns": anti_counts,
        }
    return summary


def _print_table(records: list[RunRecord], agg: dict[str, Any]) -> None:
    print("\n" + "=" * 118)
    print(
        f"{'Task':<5} {'Mode':<20} {'Tr':>2} {'Pass':<5} {'Score':>5} {'Time(s)':>7} "
        f"{'Turns':>5} {'PromptTok':>9} {'TotalTok':>9} {'MCP':>4} {'Comp%':>6}  Code / Notes"
    )
    print("-" * 118)
    for r in records:
        comp = (
            f"{r.context_compression_pct:>5.1f}%"
            if r.context_compression_pct is not None
            else "   N/A"
        )
        idioms = ",".join((r.code_audit or {}).get("idioms_used") or [])
        anti = ",".join((r.code_audit or {}).get("anti_patterns") or [])
        detail = f"idioms=[{idioms}]" if idioms else ""
        if anti:
            detail += f" anti=[{anti}]"
        if r.error:
            detail = f"ERR: {r.error[:55]}"
        elif not detail and r.grader_notes:
            detail = r.grader_notes[0][:55]
        print(
            f"{r.task_id:<5} {r.mode:<20} {r.trial:>2} {('PASS' if r.passed else 'FAIL'):<5} "
            f"{r.score:>5.2f} {r.wall_seconds:>7.2f} {r.llm_turns:>5} {r.prompt_tokens:>9,} "
            f"{r.total_tokens:>9,} {r.mcp_tool_calls:>4} {comp}  {detail}"
        )
    print("=" * 118)
    print("\n=== Aggregate Summary by Arm ===")
    for mode, stats in agg.items():
        pct = stats["pass_rate"] * 100
        print(
            f"  {mode:<20} pass={stats['passed']}/{stats['runs']} ({pct:.1f}%) "
            f"avg_score={stats['avg_score']:.2f} total_tokens={stats['total_tokens']:,} "
            f"cost=${stats['total_cost_usd']:.4f} med_time={stats['median_wall_seconds']}s "
            f"1st_try_ok={stats['first_try_script_success_rate']}"
        )
        if stats["idioms_used"]:
            print(f"    idioms_used   : {stats['idioms_used']}")
        if stats["anti_patterns"]:
            print(f"    anti_patterns : {stats['anti_patterns']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="v2 Benchmark: Direct MCP vs mcp-code.")
    parser.add_argument(
        "--model",
        default=os.environ.get("OPENROUTER_MODEL", "meta/muse-ember-1.1:free"),
        help="OpenRouter model ID (default: meta/muse-ember-1.1:free)",
    )
    parser.add_argument(
        "--tasks",
        nargs="+",
        choices=list(TASKS.keys()),
        default=list(TASKS.keys()),
        help="Task IDs to run (default: T1..T8)",
    )
    parser.add_argument(
        "--modes",
        nargs="+",
        choices=["direct_mcp", "mcp_code_langgraph", "mcp_code_deepagents"],
        default=["direct_mcp", "mcp_code_langgraph", "mcp_code_deepagents"],
        help="Agent architectures to compare",
    )
    parser.add_argument("--repeats", type=int, default=1, help="Trials per (task, mode)")
    parser.add_argument(
        "--recursion-limit", type=int, default=22, help="LangGraph recursion limit per run"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parent / "results" / "v2_benchmark.json",
        help="Path to write full JSON benchmark results",
    )
    args = parser.parse_args()

    api_key = os.environ.get("OR_API") or os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        raise SystemExit(
            "Set OR_API (or OPENROUTER_API_KEY) before running.\n"
            "Example (PowerShell): $env:OR_API = 'sk-or-v1-...'"
        )

    print(f"mcp-code version : {mcp_code.__version__}", flush=True)
    print(f"Model            : {args.model}", flush=True)
    print(f"Tasks            : {', '.join(args.tasks)}", flush=True)
    print(f"Modes            : {', '.join(args.modes)}", flush=True)
    print(f"Repeats          : {args.repeats}", flush=True)

    truth = fixture_ground_truth()
    if "T8" in args.tasks:
        print("Fetching live ground truth for T8 (DeepWiki)...", flush=True)
        truth["T8"] = _fetch_live_t8_truth()

    records: list[RunRecord] = []
    for task_id in args.tasks:
        for mode in args.modes:
            for trial in range(1, args.repeats + 1):
                print(
                    f"\n[{task_id} | {mode} | trial {trial}/{args.repeats}] running...",
                    flush=True,
                )
                rec = _run_one(
                    task_id,
                    mode,
                    trial,
                    args.model,
                    api_key,
                    truth,
                    args.recursion_limit,
                )
                records.append(rec)
                status = "PASS" if rec.passed else "FAIL"
                print(
                    f"  -> {status} (score={rec.score}) time={rec.wall_seconds}s "
                    f"turns={rec.llm_turns} tokens={rec.total_tokens:,} "
                    f"mcp_calls={rec.mcp_tool_calls} notes={rec.grader_notes[:2]}",
                    flush=True,
                )
                if rec.error:
                    print(f"     error={rec.error}", flush=True)
                time.sleep(1.5)

    agg = _aggregate_summary(records)
    _print_table(records, agg)

    payload = {
        "benchmark_version": "v2",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "mcp_code_version": mcp_code.__version__,
        "model": args.model,
        "tasks": args.tasks,
        "modes": args.modes,
        "repeats": args.repeats,
        "ground_truth": truth,
        "aggregate": agg,
        "runs": [asdict(r) for r in records],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\nSaved full v2 benchmark results to: {args.output}", flush=True)


if __name__ == "__main__":
    main()
