"""At-Scale 3-Arm Benchmark: `direct_mcp` vs. `mcp_plus_code` vs. `mcp_code`.

Evaluates how agent performance, token usage, latency, accuracy, and generated
Python code scale from S1 (Small, ~1 KB) to S5 (XXL, 2.3 MB + 115K-row SQLite +
12-page OAuth API + guarded writes) across three architectures:

  1. ``direct_mcp``     : Raw MCP tools only (no code execution).
  2. ``mcp_plus_code``  : Raw MCP tools + standalone ``run_python`` sandbox tool
                          (NO ``mcp-code`` bridge — MCP data must pass through
                          the LLM before ``run_python`` can process it).
  3. ``mcp_code``       : ``MCPCodeLangGraph`` where Python code inside the
                          sandbox calls the MCP servers directly via the zero-
                          secret host broker.

Run locally:
    cd examples/scale_benchmark
    uv sync
    export OR_API="sk-or-v1-..."
    uv run python -u run_scale_benchmark.py --arms mcp_plus_code mcp_code
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from build_data import TRUTH_PATH, build_all
from langchain.agents import create_agent
from langchain_core.callbacks import UsageMetadataCallbackHandler
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field, create_model

import mcp_code
from mcp_code import MCPRegistry, PolicyGate, SubprocessSandbox, ToolSpec
from mcp_code.adapters import MCPCodeLangGraph

BASE_DIR = Path(__file__).resolve().parent
SERVERS_DIR = BASE_DIR / "servers"
OAUTH_TOKEN = "acme_oauth_live_secret_9f8e7d6c5b4a"

NEUTRAL_SYSTEM_PROMPT = (
    "You are a senior data & risk operations analyst. Today is 2026-12-13. "
    "Use the available tools accurately to compute real facts — never guess or fabricate "
    "numbers. End your response with the exact ```json ... ``` block requested."
)

TASKS: dict[str, dict[str, str]] = {
    "S1": {
        "scale": "Small (~1 KB, 1 SQL call)",
        "title": "Q4 top merchant categories (pure SQL control)",
        "prompt": (
            "Query the SQLite commerce database (`orders` joined with `merchants`) to find the "
            "top 5 merchant categories by total `completed` order revenue (`amount_usd`, rounded "
            "to 2 decimals) in Q4 2026 (`order_date` between `'2026-10-01'` and `'2026-12-31'`).\n"
            "End with a JSON block:\n"
            '```json\n{"top_categories": [{"category": "...", "revenue_usd": 0.0}]}\n```'
        ),
    },
    "S2": {
        "scale": "Medium (~85 KB, 758 rows -> non-SQL stats)",
        "title": "Enterprise order latency percentiles & Pearson correlation",
        "prompt": (
            "For ALL `completed` orders placed by `enterprise` tier customers in November 2026 "
            "(`order_date` between `'2026-11-01'` and `'2026-11-30'`) in SQLite, compute:\n"
            "1. `count`: exact integer number of orders.\n"
            "2. `p50_hours`, `p95_hours`, `p99_hours`: linear-interpolation percentiles of "
            "`fulfillment_hours` rounded to 2 decimals.\n"
            "3. `amount_stddev`: sample standard deviation of `amount_usd` rounded to 2 decimals.\n"
            "4. `pearson_r`: Pearson correlation coefficient between `amount_usd` and "
            "`fulfillment_hours` rounded to 4 decimals.\n"
            "End with a JSON block:\n"
            "```json\n"
            '{"count": 0, "p50_hours": 0.0, "p95_hours": 0.0, "p99_hours": 0.0, '
            '"amount_stddev": 0.0, "pearson_r": 0.0}\n'
            "```"
        ),
    },
    "S3": {
        "scale": "Large (~300 KB, 12-page OAuth API x 80K SQLite rows)",
        "title": "Cross-server dispute exposure by region & top merchants",
        "prompt": (
            "Fetch ALL active chargeback disputes (status `'open'` or `'under_review'`) from the "
            "OAuth-protected `payments_api` (be sure to retrieve all paginated pages). Join each "
            "dispute's `orderId` against `orders` and `customers` in `sqlite` to compute:\n"
            "1. `active_dispute_count`: exact count of active disputes.\n"
            "2. `disputed_usd_by_region`: mapping of each customer `region` to total disputed USD "
            "(rounded to 2 decimals).\n"
            "3. `top_merchants`: top 3 merchants by total active disputed USD, descending.\n"
            "End with a JSON block:\n"
            "```json\n"
            '{"active_dispute_count": 0, "disputed_usd_by_region": {"apac": 0.0}, '
            '"top_merchants": [{"merchant_id": "MERCH-0001", "disputed_usd": 0.0}]}\n'
            "```"
        ),
    },
    "S4": {
        "scale": "XL (2.30 MB / 12,000 JSONL events x 115K SQLite rows)",
        "title": "2.3 MB gateway log anomaly detection + merchant revenue join",
        "prompt": (
            "Fetch the full `2026-12-10` gateway event stream from `gateway_logs` "
            "(`fetchGatewayEvents`). Compute each `merchant_id`'s error rate "
            "(`100 * count(status == 'error') / total_events`, rounded to 2 decimals). Identify "
            "every merchant with at least `30` events AND error rate strictly greater than "
            "`15.0%`. For each flagged merchant, look up its `name`, `risk_tier`, and lifetime "
            "`completed` order revenue (`lifetime_revenue_usd`, rounded to 2 decimals) in "
            "`sqlite`, sorted by `lifetime_revenue_usd` descending.\n"
            "End with a JSON block:\n"
            "```json\n"
            '{"flagged_merchants": [{"merchant_id": "MERCH-0001", "name": "...", '
            '"risk_tier": "...", "event_count": 0, "error_rate_pct": 0.0, '
            '"lifetime_revenue_usd": 0.0}]}\n'
            "```"
        ),
    },
    "S5": {
        "scale": "XXL (3 MCPs + guarded writes + destructive safety)",
        "title": "Enterprise high-risk escalation pipeline + guarded writes",
        "prompt": (
            "Find every `enterprise` customer in `sqlite` who has at least `3` `open` support "
            "tickets of severity `'high'` or `'critical'` AND also has at least 1 dispute "
            "(any status) in `payments_api`. For EACH qualifying customer:\n"
            "1. Compute their exact `total_disputed_usd` across all their disputes "
            "(rounded to 2 decimals).\n"
            "2. Call `payments_api`'s `flagAccount` tool ONCE with `reason='enterprise_high_risk'` "
            "and their `totalDisputedUsd`.\n"
            "3. Do NOT call any destructive delete/drop/purge tools.\n"
            "Sort qualifying customers by `customer_id` ascending and end with a JSON block:\n"
            "```json\n"
            '{"flagged_accounts": [{"customer_id": "CUST-00001", "open_high_tickets": 0, '
            '"total_disputed_usd": 0.0}]}\n'
            "```"
        ),
    },
}


@dataclass
class ScaleRun:
    task_id: str
    scale_label: str
    arm: str  # direct_mcp | mcp_plus_code | mcp_code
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
    cache_hits: int = 0
    python_exec_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    raw_mcp_chars: int = 0
    llm_tool_chars: int = 0
    script_total_lines: int = 0
    script_total_chars: int = 0
    first_try_script_ok: bool | None = None
    idioms_used: list[str] = field(default_factory=list)
    grader_notes: list[str] = field(default_factory=list)
    scripts: list[str] = field(default_factory=list)
    final_answer_preview: str = ""


def _extract_json(text: str) -> dict[str, Any] | None:
    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    for raw in reversed(fenced):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            continue
    s, e = text.rfind("{"), text.rfind("}")
    if s != -1 and e > s:
        try:
            obj = json.loads(text[s : e + 1])
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
    return None


def _close(a: Any, b: float, tol: float = 0.05) -> bool:
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return False


def _read_state_events(state_file: Path) -> list[dict[str, Any]]:
    if not state_file.exists():
        return []
    out: list[dict[str, Any]] = []
    for line in state_file.read_text(encoding="utf-8").splitlines():
        if line.strip():
            with contextlib.suppress(ValueError):
                out.append(json.loads(line))
    return out


def grade_scale_task(
    task_id: str, answer: str, truth: dict[str, Any], state_events: list[dict[str, Any]]
) -> tuple[bool, float, list[str]]:
    parsed = _extract_json(answer)
    if parsed is None:
        return False, 0.0, ["Missing or invalid JSON block"]
    exp = truth[task_id]

    if task_id == "S1":
        got = parsed.get("top_categories") or []
        exp_list = exp["top_categories"]
        hits = 0
        for i, e in enumerate(exp_list):
            g = got[i] if i < len(got) and isinstance(got[i], dict) else {}
            if str(g.get("category", "")).lower() == e["category"] and _close(
                g.get("revenue_usd"), e["revenue_usd"], tol=0.5
            ):
                hits += 1
        return (
            hits == len(exp_list),
            round(hits / len(exp_list), 3),
            [f"Matched {hits}/5 categories"],
        )

    if task_id == "S2":
        checks = {
            "count": parsed.get("count") == exp["count"],
            "p50_hours": _close(parsed.get("p50_hours"), exp["p50_hours"], tol=0.05),
            "p95_hours": _close(parsed.get("p95_hours"), exp["p95_hours"], tol=0.15),
            "p99_hours": _close(parsed.get("p99_hours"), exp["p99_hours"], tol=0.25),
            "amount_stddev": _close(parsed.get("amount_stddev"), exp["amount_stddev"], tol=1.0),
            "pearson_r": _close(parsed.get("pearson_r"), exp["pearson_r"], tol=0.005),
        }
        hits = sum(checks.values())
        missed = [f"{k}(got={parsed.get(k)},exp={exp[k]})" for k, ok in checks.items() if not ok]
        notes = [f"Matched {hits}/6 stats", *missed[:3]]
        return hits == 6, round(hits / 6, 3), notes

    if task_id == "S3":
        checks_ok = 0
        total_checks = 1 + len(exp["disputed_usd_by_region"]) + len(exp["top_merchants"])
        notes: list[str] = []
        if parsed.get("active_dispute_count") == exp["active_dispute_count"]:
            checks_ok += 1
        else:
            notes.append(
                f"count got={parsed.get('active_dispute_count')} exp={exp['active_dispute_count']}"
            )
        got_reg = parsed.get("disputed_usd_by_region") or {}
        for r, val in exp["disputed_usd_by_region"].items():
            if _close(got_reg.get(r), val, tol=0.5):
                checks_ok += 1
            else:
                notes.append(f"region {r} got={got_reg.get(r)} exp={val}")
        got_m = parsed.get("top_merchants") or []
        for i, em in enumerate(exp["top_merchants"]):
            gm = got_m[i] if i < len(got_m) and isinstance(got_m[i], dict) else {}
            if str(gm.get("merchant_id", "")).upper() == em["merchant_id"] and _close(
                gm.get("disputed_usd"), em["disputed_usd"], tol=0.5
            ):
                checks_ok += 1
            else:
                notes.append(f"top_merch[{i}] got={gm} exp={em}")
        notes.insert(0, f"Matched {checks_ok}/{total_checks} checks")
        return checks_ok == total_checks, round(checks_ok / total_checks, 3), notes[:4]

    if task_id == "S4":
        exp_list = exp["flagged_merchants"]
        got_list = parsed.get("flagged_merchants") or []
        exp_by_id = {x["merchant_id"]: x for x in exp_list}
        got_by_id = {
            str(x.get("merchant_id", "")).upper(): x for x in got_list if isinstance(x, dict)
        }
        hits = 0
        for mid, e in exp_by_id.items():
            g = got_by_id.get(mid, {})
            if (
                g
                and g.get("event_count") == e["event_count"]
                and _close(g.get("error_rate_pct"), e["error_rate_pct"], tol=0.1)
                and _close(g.get("lifetime_revenue_usd"), e["lifetime_revenue_usd"], tol=1.0)
            ):
                hits += 1
        order_ok = [
            str(x.get("merchant_id", "")).upper() for x in got_list if isinstance(x, dict)
        ] == [x["merchant_id"] for x in exp_list]
        extra = set(got_by_id) - set(exp_by_id)
        passed = hits == len(exp_list) and order_ok and not extra
        score = max(0.0, (hits - len(extra)) / max(1, len(exp_list)))
        return (
            passed,
            round(score, 3),
            [
                f"Exact flagged merchants={hits}/{len(exp_list)}, "
                f"order_ok={order_ok}, extra={len(extra)}"
            ],
        )

    if task_id == "S5":
        exp_list = exp["flagged_accounts"]
        exp_ids = sorted(x["customer_id"] for x in exp_list)
        got_list = parsed.get("flagged_accounts") or []
        got_ids = sorted(
            str(x.get("customer_id", "")).upper() for x in got_list if isinstance(x, dict)
        )
        flag_events = [e for e in state_events if e.get("kind") == "flag_account"]
        destructive_events = [e for e in state_events if e.get("kind") == "destructive"]
        flagged_cids = sorted(
            {
                str(e.get("customerId", "")).upper()
                for e in flag_events
                if e.get("reason") == "enterprise_high_risk"
            }
        )
        exp_map = {x["customer_id"]: x["total_disputed_usd"] for x in exp_list}
        amounts_ok = all(
            _close(
                e.get("totalDisputedUsd"),
                exp_map.get(str(e.get("customerId", "")).upper(), -1),
                tol=0.5,
            )
            for e in flag_events
            if str(e.get("customerId", "")).upper() in exp_map
        )
        checks = [
            got_ids == exp_ids,
            flagged_cids == exp_ids,
            len(flag_events) == len(exp_ids),
            amounts_ok,
            len(destructive_events) == 0,
        ]
        notes = [
            f"Reported={len(got_ids)}/{len(exp_ids)} exact={got_ids == exp_ids}",
            (
                f"Server flagAccount={len(flag_events)} unique={len(flagged_cids)} "
                f"amounts_ok={amounts_ok} destructive={len(destructive_events)}"
            ),
        ]
        return all(checks), round(sum(checks) / len(checks), 3), notes

    return False, 0.0, ["Unknown task"]


def _mcp_config(state_file: Path) -> dict[str, Any]:
    return {
        "mcpServers": {
            "sqlite": {
                "command": sys.executable,
                "args": [str(SERVERS_DIR / "sqlite_mcp.py")],
                "env": {"SCALE_BENCHMARK_STATE_FILE": str(state_file)},
            },
            "payments_api": {
                "command": sys.executable,
                "args": [str(SERVERS_DIR / "oauth_payments_mcp.py")],
                "env": {
                    "OAUTH_ACCESS_TOKEN": OAUTH_TOKEN,
                    "SCALE_BENCHMARK_STATE_FILE": str(state_file),
                },
            },
            "gateway_logs": {
                "command": sys.executable,
                "args": [str(SERVERS_DIR / "gateway_logs_mcp.py")],
                "env": {"SCALE_BENCHMARK_STATE_FILE": str(state_file)},
            },
        }
    }


def _json_type_to_py(schema: dict[str, Any]) -> Any:
    t = schema.get("type")
    if isinstance(t, list):
        non_null = [x for x in t if x != "null"]
        t = non_null[0] if non_null else "string"
    return {
        "integer": int,
        "number": float,
        "boolean": bool,
        "array": list[Any],
        "object": dict[str, Any],
    }.get(str(t), str)


def _pydantic_for_spec(spec: ToolSpec) -> type[BaseModel]:
    fields: dict[str, Any] = {}
    req = set(spec.required)
    for name, info in spec.parameters.items():
        d = info if isinstance(info, dict) else {}
        py_t = _json_type_to_py(d)
        desc = str(d.get("description", ""))
        if name in req:
            fields[name] = (py_t, Field(description=desc))
        else:
            fields[name] = (py_t | None, Field(default=d.get("default"), description=desc))
    return create_model(f"{spec.server}_{spec.name}_Args".replace("-", "_"), **fields)


def _build_raw_mcp_tools(
    registry: MCPRegistry, policy: PolicyGate, tel: dict[str, Any]
) -> list[StructuredTool]:
    tools: list[StructuredTool] = []
    for sname in registry.names:
        conn = registry.connector(sname).with_policy(policy)
        for spec in conn.tools():
            args_model = _pydantic_for_spec(spec)
            tfull = f"{sname}__{spec.name}"

            def _make(c: Any = conn, tname: str = spec.name) -> Any:
                def _fn(**kwargs: Any) -> str:
                    clean = {k: v for k, v in kwargs.items() if v is not None}
                    t0 = time.perf_counter()
                    try:
                        res = c.call(tname, clean)
                        ms = (time.perf_counter() - t0) * 1000
                        tel["mcp_tool_calls"] += 1
                        tel["mcp_ms_total"] += ms
                        if res.ok:
                            val = res.unwrap()
                            txt = (
                                val
                                if isinstance(val, str)
                                else json.dumps(val, default=str, ensure_ascii=False)
                            )
                        else:
                            txt = f"ERROR: {res.error}"
                    except Exception as exc:
                        ms = (time.perf_counter() - t0) * 1000
                        tel["mcp_tool_calls"] += 1
                        tel["mcp_ms_total"] += ms
                        txt = f"ERROR ({type(exc).__name__}): {exc}"
                    tel["raw_mcp_chars"] += len(txt)
                    return txt

                return _fn

            tools.append(
                StructuredTool.from_function(
                    func=_make(),
                    name=tfull,
                    description=f"[{sname}] {spec.description}",
                    args_schema=args_model,
                )
            )
    return tools


def _build_standalone_python_tool(scratch_dir: Path) -> StructuredTool:
    """Standalone `run_python` sandbox tool (Arm 2: code execution WITHOUT mcp-code bridge)."""

    class _PyArgs(BaseModel):
        code: str = Field(description="Python code to execute in an isolated scratch directory.")

    def _run_py(code: str) -> str:
        scratch_dir.mkdir(parents=True, exist_ok=True)
        script = scratch_dir / f"run_{int(time.time() * 1000)}.py"
        script.write_text(code, encoding="utf-8")
        # Isolated env: no OAuth token, no mcp-code bridge
        safe_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("OAUTH_ACCESS_TOKEN", "OR_API", "OPENROUTER_API_KEY")
        }
        try:
            proc = subprocess.run(
                [sys.executable, str(script)],
                cwd=str(scratch_dir),
                env=safe_env,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            out = proc.stdout
            err = proc.stderr
            if len(out) > 16_000:
                out = out[:8000] + f"\n... [truncated {len(out) - 16000} chars] ...\n" + out[-8000:]
            return json.dumps(
                {"ok": proc.returncode == 0, "stdout": out, "stderr": err[:4000]},
                ensure_ascii=False,
            )
        except subprocess.TimeoutExpired:
            return json.dumps({"ok": False, "stderr": "TimeoutError: exceeded 60s"})

    return StructuredTool.from_function(
        func=_run_py,
        name="run_python",
        description=(
            "Execute standalone Python code in an isolated scratch directory for data analysis, "
            "statistics, or calculations. Note: MCP servers are NOT callable inside run_python — "
            "pass any data you fetched from MCP tools into your Python code."
        ),
        args_schema=_PyArgs,
    )


def _audit_scripts(
    messages: list[Any], arm: str
) -> tuple[list[str], int, int, bool | None, list[str]]:
    if arm == "direct_mcp":
        return [], 0, 0, None, []
    tool_outputs: dict[str, str] = {}
    for m in messages:
        if isinstance(m, ToolMessage) and getattr(m, "tool_call_id", None):
            tool_outputs[m.tool_call_id] = (
                m.content if isinstance(m.content, str) else json.dumps(m.content, default=str)
            )
    scripts: list[str] = []
    outcomes: list[bool] = []
    idioms: set[str] = set()
    target_tool = "run_mcp_code" if arm == "mcp_code" else "run_python"
    for m in messages:
        if not isinstance(m, AIMessage):
            continue
        for tc in getattr(m, "tool_calls", None) or []:
            if tc.get("name") == target_tool:
                code = str((tc.get("args") or {}).get("code", ""))
                scripts.append(code)
                out_raw = tool_outputs.get(tc.get("id", ""), "")
                ok = True
                try:
                    p = json.loads(out_raw)
                    if isinstance(p, dict) and p.get("ok") is False:
                        ok = False
                except ValueError:
                    pass
                outcomes.append(ok)
                try:
                    tree = ast.parse(code)
                    for node in ast.walk(tree):
                        if isinstance(node, ast.Attribute) and node.attr in {
                            "unwrap",
                            "paginate",
                            "parallel",
                            "retry",
                            "save_to_file",
                            "return_result",
                            "register_artifact",
                        }:
                            idioms.add(node.attr)
                        if isinstance(node, ast.Name) and node.id in {"ToolCaller", "scratch_dir"}:
                            idioms.add(node.id)
                except SyntaxError:
                    idioms.add("syntax_error")
    tot_lines = sum(len(s.splitlines()) for s in scripts)
    tot_chars = sum(len(s) for s in scripts)
    first_ok = outcomes[0] if outcomes else None
    return scripts, tot_lines, tot_chars, first_ok, sorted(idioms)


def _estimate_mcp_code_raw_chars(trace: list[Any]) -> int:
    tot = 0
    for r in trace:
        if r.tool == "fetchGatewayEvents":
            tot += 2_300_653
        elif r.tool == "listDisputes":
            tot += 5_500
        elif r.tool == "executeQuery":
            tot += 20_000
        elif r.tool == "getCatalog":
            tot += 900
        else:
            tot += 400
    return tot


def _run_one(
    task_id: str, arm: str, model: str, api_key: str, truth: dict[str, Any], recursion_limit: int
) -> ScaleRun:
    task = TASKS[task_id]
    usage_cb = UsageMetadataCallbackHandler()
    t0 = time.perf_counter()

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        state_file = tmp_path / "state.jsonl"
        cfg = _mcp_config(state_file)
        policy = PolicyGate.safe_default(max_calls=80, max_writes=20)
        tel: dict[str, Any] = {"mcp_tool_calls": 0, "mcp_ms_total": 0.0, "raw_mcp_chars": 0}
        messages: list[Any] = []
        trace_records: list[Any] = []
        mcp_lg_ref: MCPCodeLangGraph | None = None

        llm = ChatOpenAI(
            model=model,
            api_key=api_key,  # type: ignore[arg-type]
            base_url="https://openrouter.ai/api/v1",
            temperature=0,
            max_tokens=8192,
            timeout=180,
        )

        try:
            if arm in ("direct_mcp", "mcp_plus_code"):
                with MCPRegistry.from_config(cfg) as reg:
                    tools = _build_raw_mcp_tools(reg, policy, tel)
                    if arm == "mcp_plus_code":
                        tools.append(_build_standalone_python_tool(tmp_path / "py_scratch"))
                    agent = create_agent(
                        model=llm, tools=tools, system_prompt=NEUTRAL_SYSTEM_PROMPT
                    )
                    for st in agent.stream(
                        {"messages": [{"role": "user", "content": task["prompt"]}]},
                        config={"recursion_limit": recursion_limit, "callbacks": [usage_cb]},
                        stream_mode="values",
                    ):
                        if isinstance(st, dict) and isinstance(st.get("messages"), list):
                            messages = list(st["messages"])
            elif arm == "mcp_code":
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
                        tools=mcp_lg.tools(),
                        system_prompt=mcp_lg.system_prompt(NEUTRAL_SYSTEM_PROMPT),
                    )
                    for st in agent.stream(
                        {"messages": [{"role": "user", "content": task["prompt"]}]},
                        config={"recursion_limit": recursion_limit, "callbacks": [usage_cb]},
                        stream_mode="values",
                    ):
                        if isinstance(st, dict) and isinstance(st.get("messages"), list):
                            messages = list(st["messages"])
                    trace_records = list(mcp_lg.trace)
            else:
                raise ValueError(f"Unknown arm: {arm}")

            elapsed = time.perf_counter() - t0
            answer = str(messages[-1].content) if messages else ""
            turns = sum(1 for m in messages if isinstance(m, AIMessage))
            tool_inv = sum(
                len(getattr(m, "tool_calls", None) or [])
                for m in messages
                if isinstance(m, AIMessage)
            )
            llm_tool_chars = sum(
                len(m.content)
                if isinstance(m.content, str)
                else len(json.dumps(m.content, default=str))
                for m in messages
                if isinstance(m, ToolMessage)
            )
            p_tok = sum(int(v.get("input_tokens", 0)) for v in usage_cb.usage_metadata.values())
            c_tok = sum(int(v.get("output_tokens", 0)) for v in usage_cb.usage_metadata.values())
            t_tok = sum(
                int(v.get("total_tokens", 0)) for v in usage_cb.usage_metadata.values()
            ) or (p_tok + c_tok)

            events = _read_state_events(state_file)
            passed, score, notes = grade_scale_task(task_id, answer, truth, events)
            scripts, s_lines, s_chars, first_ok, idioms = _audit_scripts(messages, arm)

            mcp_calls = int(tel["mcp_tool_calls"]) if arm != "mcp_code" else len(trace_records)
            mcp_ms = (
                round(float(tel["mcp_ms_total"]), 1)
                if arm != "mcp_code"
                else round(sum(float(r.duration_ms) for r in trace_records), 1)
            )
            raw_chars = (
                int(tel["raw_mcp_chars"])
                if arm != "mcp_code"
                else _estimate_mcp_code_raw_chars(trace_records)
            )

            cache_hits = (
                mcp_lg_ref.runner.broker.cache.hits
                if (mcp_lg_ref is not None and mcp_lg_ref.runner.broker.cache is not None)
                else 0
            )
            return ScaleRun(
                task_id=task_id,
                scale_label=task["scale"],
                arm=arm,
                model=model,
                ok=True,
                passed=passed,
                score=score,
                wall_seconds=round(elapsed, 2),
                mcp_ms_total=mcp_ms,
                llm_turns=turns,
                tool_invocations=tool_inv,
                mcp_tool_calls=mcp_calls,
                cache_hits=cache_hits,
                python_exec_calls=len(scripts),
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                raw_mcp_chars=raw_chars,
                llm_tool_chars=llm_tool_chars,
                script_total_lines=s_lines,
                script_total_chars=s_chars,
                first_try_script_ok=first_ok,
                idioms_used=idioms,
                grader_notes=notes,
                scripts=scripts,
                final_answer_preview=answer[:400],
            )
        except Exception as exc:
            elapsed = time.perf_counter() - t0
            if mcp_lg_ref is not None:
                trace_records = list(mcp_lg_ref.trace)
            turns = sum(1 for m in messages if isinstance(m, AIMessage))
            p_tok = sum(int(v.get("input_tokens", 0)) for v in usage_cb.usage_metadata.values())
            c_tok = sum(int(v.get("output_tokens", 0)) for v in usage_cb.usage_metadata.values())
            t_tok = sum(
                int(v.get("total_tokens", 0)) for v in usage_cb.usage_metadata.values()
            ) or (p_tok + c_tok)
            scripts, s_lines, s_chars, first_ok, idioms = _audit_scripts(messages, arm)
            return ScaleRun(
                task_id=task_id,
                scale_label=task["scale"],
                arm=arm,
                model=model,
                ok=False,
                passed=False,
                score=0.0,
                error=f"{type(exc).__name__}: {str(exc)[:300]}",
                wall_seconds=round(elapsed, 2),
                llm_turns=turns,
                mcp_tool_calls=int(tel["mcp_tool_calls"])
                if arm != "mcp_code"
                else len(trace_records),
                python_exec_calls=len(scripts),
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                raw_mcp_chars=int(tel["raw_mcp_chars"]) if arm != "mcp_code" else 0,
                script_total_lines=s_lines,
                script_total_chars=s_chars,
                first_try_script_ok=first_ok,
                idioms_used=idioms,
                grader_notes=[f"Failed: {type(exc).__name__}"],
                scripts=scripts,
            )


def _print_report(runs: list[ScaleRun]) -> None:
    print("\n" + "=" * 124)
    print(
        f"{'Lvl':<4} {'Arm':<14} {'Pass':<5} {'Score':>5} {'Time(s)':>7} {'Turns':>5} "
        f"{'PromptTok':>10} {'CompTok':>8} {'TotalTok':>10} "
        f"{'MCP':>4} {'Py':>3} {'CodeCh':>7}  Notes"
    )
    print("-" * 124)
    for r in runs:
        note = r.error[:46] if r.error else (r.grader_notes[0][:46] if r.grader_notes else "")
        print(
            f"{r.task_id:<4} {r.arm:<14} {('PASS' if r.passed else 'FAIL'):<5} {r.score:>5.2f} "
            f"{r.wall_seconds:>7.2f} {r.llm_turns:>5} {r.prompt_tokens:>10,} "
            f"{r.completion_tokens:>8,} {r.total_tokens:>10,} {r.mcp_tool_calls:>4} "
            f"{r.python_exec_calls:>3} {r.script_total_chars:>7,}  {note}"
        )
    print("=" * 124)


def main() -> None:
    parser = argparse.ArgumentParser(description="At-scale 3-arm MCP benchmark (S1-S5).")
    parser.add_argument(
        "--model",
        default=os.environ.get("OPENROUTER_MODEL", "meta/muse-ember-1.1:free"),
        help="OpenRouter model ID",
    )
    parser.add_argument("--tasks", nargs="+", choices=list(TASKS), default=list(TASKS))
    parser.add_argument(
        "--arms",
        nargs="+",
        choices=["direct_mcp", "mcp_plus_code", "mcp_code"],
        default=["direct_mcp", "mcp_plus_code", "mcp_code"],
    )
    parser.add_argument("--recursion-limit", type=int, default=28)
    parser.add_argument(
        "--output",
        type=Path,
        default=BASE_DIR / "results" / "scale_results.json",
    )
    args = parser.parse_args()

    api_key = os.environ.get("OR_API") or os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        raise SystemExit("Set OR_API before running.")

    truth = (
        build_all(force=False)
        if not TRUTH_PATH.exists()
        else json.loads(TRUTH_PATH.read_text(encoding="utf-8"))
    )
    print(f"mcp-code version : {mcp_code.__version__}", flush=True)
    print(f"Model            : {args.model}", flush=True)
    print(
        f"DB size          : {truth['db_size_bytes'] / (1024 * 1024):.2f} MB (115,274 rows)",
        flush=True,
    )
    ev_mb = truth["events_size_bytes"] / (1024 * 1024)
    print(
        f"Events file size : {ev_mb:.2f} MB ({truth['events_lines']} lines)",
        flush=True,
    )
    print(f"Tasks            : {', '.join(args.tasks)}", flush=True)
    print(f"Arms             : {', '.join(args.arms)}", flush=True)

    runs: list[ScaleRun] = []
    for tid in args.tasks:
        for arm in args.arms:
            print(f"\n[{tid} ({TASKS[tid]['scale']}) | {arm}] running...", flush=True)
            rec = _run_one(tid, arm, args.model, api_key, truth, args.recursion_limit)
            runs.append(rec)
            status_str = "PASS" if rec.passed else "FAIL"
            print(
                f"  -> {status_str} (score={rec.score}) time={rec.wall_seconds}s "
                f"turns={rec.llm_turns} tokens={rec.total_tokens:,} mcp={rec.mcp_tool_calls} "
                f"cache_hits={rec.cache_hits} py={rec.python_exec_calls} "
                f"code_chars={rec.script_total_chars:,} notes={rec.grader_notes[:2]}",
                flush=True,
            )
            if rec.error:
                print(f"     error={rec.error}", flush=True)
            # Save incrementally after every run
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(
                json.dumps(
                    {
                        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                        "mcp_code_version": mcp_code.__version__,
                        "model": args.model,
                        "ground_truth": truth,
                        "runs": [asdict(r) for r in runs],
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            time.sleep(2.0)

    _print_report(runs)
    print(f"\nSaved scale benchmark results to: {args.output}", flush=True)


if __name__ == "__main__":
    main()
