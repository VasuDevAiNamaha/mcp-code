"""Reproducible A/B Benchmark: Direct MCP Tools vs. `mcp-code`.

Evaluates two real LangChain/LangGraph agents backed by the exact same LLM
(via OpenRouter) and the exact same public remote MCP server
(DeepWiki: ``https://mcp.deepwiki.com/mcp``):

1. **Direct MCP (Baseline):** Exposes DeepWiki's raw MCP tools directly to
   ``langchain.agents.create_agent``. Every tool response flows directly into
   the LLM conversation history.
2. **mcp-code (Treatment):** Exposes ``MCPCodeLangGraph.from_config("mcp.json")``
   so the agent writes normal Python inside a sandboxed subprocess bridged to
   the host's MCP broker, computing metrics in Python and keeping large payloads
   off-context in ``scratch_dir``.

Scenarios
---------
- **Scenario A (Single-Call Q&A):** One simple question to DeepWiki. Measures
  baseline overhead when code execution is unnecessary.
- **Scenario B (4-Repo Parallel Audit + Conditional Follow-Up):** Fetches the
  wiki TOC of 4 OSS repos, computes exact line/char/keyword metrics, picks the
  largest repo, and asks a follow-up architectural question on that winner.
- **Scenario C (Heavy Payload Analysis — ~482 KB):** Fetches the full wiki
  contents of ``modelcontextprotocol/python-sdk`` and extracts exact line/word/
  keyword counts and matching section headings.

Setup (installs published ``mcp-code`` from PyPI):
    cd examples/agents_poc
    uv sync
    export OR_API="sk-or-v1-..."      # OpenRouter API key

Run:
    uv run python benchmark.py
    # Optional overrides:
    uv run python benchmark.py --model openai/gpt-4o-mini --scenarios A B C
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import mcp_code
from deepagents import create_deep_agent
from deepagents.backends import LocalShellBackend
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langchain_openai import ChatOpenAI
from mcp_code import MCPRegistry, PolicyGate, SubprocessSandbox
from mcp_code.adapters import MCPCodeDeepAgent, MCPCodeLangGraph
from pydantic import BaseModel, Field

REPOS = [
    "modelcontextprotocol/python-sdk",
    "langchain-ai/langgraph",
    "pydantic/pydantic-ai",
    "fastapi/fastapi",
]

# Approximate published pricing (USD per 1M tokens) for cost estimation.
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "openai/gpt-4o-mini": (0.15, 0.60),
    "openai/gpt-4.1-mini": (0.40, 1.60),
    "anthropic/claude-3.5-haiku": (0.80, 4.00),
}


@dataclass
class RunMetrics:
    scenario: str
    mode: str  # "direct_mcp" | "mcp_code"
    model: str
    ok: bool
    error: str | None = None
    wall_seconds: float = 0.0
    llm_turns: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    mcp_tool_calls: int = 0
    raw_mcp_chars: int = 0
    llm_tool_chars: int = 0
    accuracy_passed: bool | None = None
    accuracy_notes: list[str] = field(default_factory=list)
    final_answer_preview: str = ""


def _estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    if model.endswith(":free"):
        return 0.0
    in_price, out_price = MODEL_PRICING_PER_1M.get(model, (0.0, 0.0))
    return round((prompt_tokens * in_price + completion_tokens * out_price) / 1_000_000, 6)


def _extract_usage(messages: list[Any]) -> tuple[int, int, int, int, int]:
    """Return (llm_turns, prompt_tokens, completion_tokens, total_tokens, llm_tool_chars)."""
    turns = 0
    prompt_toks = 0
    comp_toks = 0
    total_toks = 0
    tool_chars = 0

    for msg in messages:
        if isinstance(msg, AIMessage):
            turns += 1
            usage = getattr(msg, "usage_metadata", None) or {}
            if not usage:
                meta = getattr(msg, "response_metadata", None) or {}
                usage = meta.get("token_usage") or {}
            p = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
            c = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
            t = int(usage.get("total_tokens") or (p + c))
            prompt_toks += p
            comp_toks += c
            total_toks += t
        elif isinstance(msg, ToolMessage):
            content = msg.content
            if isinstance(content, str):
                tool_chars += len(content)
            else:
                tool_chars += len(json.dumps(content, default=str))

    return turns, prompt_toks, comp_toks, total_toks, tool_chars


def _make_llm(model: str, api_key: str) -> ChatOpenAI:
    return ChatOpenAI(
        model=model,
        api_key=api_key,  # type: ignore[arg-type]
        base_url="https://openrouter.ai/api/v1",
        temperature=0,
        max_tokens=2048,
        timeout=120,
    )


def _build_direct_mcp_tools(
    registry: MCPRegistry, stats: dict[str, int]
) -> list[StructuredTool]:
    """Wrap DeepWiki's raw MCP tools directly for LangChain `create_agent`."""
    dw = registry.connector("deepwiki")

    class _RepoInput(BaseModel):
        repoName: str = Field(
            description="GitHub repository in 'owner/repo' format, e.g. 'fastapi/fastapi'."
        )

    class _AskInput(BaseModel):
        repoName: str = Field(description="GitHub repository in 'owner/repo' format.")
        question: str = Field(description="Question to ask about the repository.")

    def _call(tool_name: str, args: dict[str, Any]) -> str:
        res = dw.call(tool_name, args)
        text = str(res.unwrap()) if res.ok else f"ERROR: {res.error}"
        stats["mcp_tool_calls"] += 1
        stats["raw_mcp_chars"] += len(text)
        return text

    return [
        StructuredTool.from_function(
            func=lambda repoName: _call("read_wiki_structure", {"repoName": repoName}),
            name="read_wiki_structure",
            description="Get a list of documentation topics for a GitHub repository.",
            args_schema=_RepoInput,
        ),
        StructuredTool.from_function(
            func=lambda repoName: _call("read_wiki_contents", {"repoName": repoName}),
            name="read_wiki_contents",
            description="View full documentation contents about a GitHub repository.",
            args_schema=_RepoInput,
        ),
        StructuredTool.from_function(
            func=lambda repoName, question: _call(
                "ask_wiki_question", {"repoName": repoName, "question": question}
            ),
            name="ask_wiki_question",
            description="Ask any question about a GitHub repository and get an AI-powered answer.",
            args_schema=_AskInput,
        ),
    ]


def _compute_ground_truth(registry: MCPRegistry, scenarios: list[str]) -> dict[str, Any]:
    """Fetch ground-truth metrics directly from DeepWiki for objective accuracy scoring."""
    dw = registry.connector("deepwiki")
    truth: dict[str, Any] = {}

    if "B" in scenarios:
        repo_stats: dict[str, dict[str, int]] = {}
        for repo in REPOS:
            text = str(dw.read_wiki_structure(repo_name=repo).unwrap())
            repo_stats[repo] = {
                "total_lines": len(text.splitlines()),
                "total_chars": len(text),
                "mentions_mcp": len(re.findall(r"mcp", text, flags=re.IGNORECASE)),
                "mentions_async": len(re.findall(r"async", text, flags=re.IGNORECASE)),
            }
        largest_repo = max(repo_stats, key=lambda r: repo_stats[r]["total_lines"])
        truth["B"] = {"repos": repo_stats, "largest_repo": largest_repo}

    if "C" in scenarios:
        text = str(dw.read_wiki_contents(repo_name="modelcontextprotocol/python-sdk").unwrap())
        headings = [
            line.strip()
            for line in text.splitlines()
            if line.lstrip().startswith("#")
            and re.search(r"transport|session", line, flags=re.IGNORECASE)
        ][:5]
        truth["C"] = {
            "total_lines": len(text.splitlines()),
            "total_words": len(text.split()),
            "total_chars": len(text),
            "counts": {
                "Streamable": len(re.findall(r"streamable", text, flags=re.IGNORECASE)),
                "stdio": len(re.findall(r"stdio", text, flags=re.IGNORECASE)),
                "ClientSession": len(re.findall(r"clientsession", text, flags=re.IGNORECASE)),
                "FastMCP": len(re.findall(r"fastmcp", text, flags=re.IGNORECASE)),
            },
            "sample_headings": headings,
        }

    return truth


def _verify_accuracy(
    scenario: str, answer: str, truth: dict[str, Any]
) -> tuple[bool | None, list[str]]:
    if scenario == "A":
        has_content = len(answer.strip()) >= 80 and any(
            k in answer.lower() for k in ("http", "sse", "stream", "post", "session")
        )
        return has_content, ["Answered Streamable HTTP summary" if has_content else "Too short"]

    if scenario == "B" and "B" in truth:
        notes: list[str] = []
        expected_largest = truth["B"]["largest_repo"]
        all_ok = True
        if expected_largest.lower() not in answer.lower():
            all_ok = False
            notes.append(f"Missed largest repo: expected {expected_largest}")
        exact_matches = 0
        total_checks = 0
        for repo, metrics in truth["B"]["repos"].items():
            for key in ("total_lines", "total_chars"):
                total_checks += 1
                val = str(metrics[key])
                val_comma = f"{metrics[key]:,}"
                if val in answer or val_comma in answer:
                    exact_matches += 1
                else:
                    all_ok = False
                    notes.append(f"{repo} {key}: expected {val}")
        notes.insert(
            0, f"Exact line/char matches: {exact_matches}/{total_checks}; largest={expected_largest}"
        )
        return all_ok, notes

    if scenario == "C" and "C" in truth:
        notes = []
        checks = {
            "total_lines": truth["C"]["total_lines"],
            "total_words": truth["C"]["total_words"],
            **truth["C"]["counts"],
        }
        matched = 0
        for label, expected in checks.items():
            val = str(expected)
            val_comma = f"{expected:,}"
            if val in answer or val_comma in answer:
                matched += 1
            else:
                notes.append(f"{label}: expected {val}")
        notes.insert(0, f"Exact numeric matches: {matched}/{len(checks)}")
        return matched == len(checks), notes

    return None, []


SCENARIO_PROMPTS: dict[str, str] = {
    "A": (
        "Use DeepWiki to explain how Streamable HTTP transport works in "
        "'modelcontextprotocol/python-sdk'. Reply in exactly 3 concise bullet points."
    ),
    "B": (
        "Audit the DeepWiki documentation structure (`read_wiki_structure`) for these 4 GitHub "
        "repositories: 'modelcontextprotocol/python-sdk', 'langchain-ai/langgraph', "
        "'pydantic/pydantic-ai', and 'fastapi/fastapi'.\n"
        "1. For each repo, report EXACT integer values for:\n"
        "   - total_lines (number of lines in the returned wiki structure text)\n"
        "   - total_chars (exact character count of the returned text)\n"
        "   - mentions_mcp (case-insensitive count of substring 'mcp')\n"
        "   - mentions_async (case-insensitive count of substring 'async')\n"
        "2. Identify the repository with the highest total_lines, and call `ask_wiki_question` "
        "on ONLY that winner asking: 'What are the 3 core architectural components of this "
        "repository? Answer in 3 concise bullet points.'\n"
        "3. Present a clean Markdown table with all 4 repos' exact metrics, explicitly name the "
        "largest repo, and include the 3-bullet architectural summary."
    ),
    "C": (
        "Fetch the full DeepWiki documentation contents (`read_wiki_contents`) for "
        "'modelcontextprotocol/python-sdk' and report:\n"
        "1. Exact total_lines and total_words (whitespace-split word count).\n"
        "2. Exact case-insensitive occurrence counts for each term: "
        "'Streamable', 'stdio', 'ClientSession', and 'FastMCP'.\n"
        "3. The first 5 Markdown headings (lines starting with '#') that contain "
        "'transport' or 'session' (case-insensitive).\n"
        "4. A concise 2-sentence takeaway on how transport sessions are structured."
    ),
}


def _run_direct_mcp(
    scenario: str,
    model: str,
    api_key: str,
    config_path: Path,
    truth: dict[str, Any],
) -> RunMetrics:
    stats = {"mcp_tool_calls": 0, "raw_mcp_chars": 0}
    t0 = time.perf_counter()
    try:
        with MCPRegistry.from_config(config_path) as registry:
            tools = _build_direct_mcp_tools(registry, stats)
            llm = _make_llm(model, api_key)
            agent = create_agent(
                model=llm,
                tools=tools,
                system_prompt=(
                    "You are a precise engineering analyst. Use the provided DeepWiki MCP tools "
                    "to answer accurately."
                ),
            )
            result = agent.invoke(
                {"messages": [{"role": "user", "content": SCENARIO_PROMPTS[scenario]}]},
                config={"recursion_limit": 14},
            )
            elapsed = time.perf_counter() - t0
            messages = result["messages"]
            answer = str(messages[-1].content)
            turns, p_tok, c_tok, t_tok, tool_chars = _extract_usage(messages)
            acc_ok, acc_notes = _verify_accuracy(scenario, answer, truth)
            return RunMetrics(
                scenario=scenario,
                mode="direct_mcp",
                model=model,
                ok=True,
                wall_seconds=round(elapsed, 2),
                llm_turns=turns,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                estimated_cost_usd=_estimate_cost(model, p_tok, c_tok),
                mcp_tool_calls=stats["mcp_tool_calls"],
                raw_mcp_chars=stats["raw_mcp_chars"],
                llm_tool_chars=tool_chars,
                accuracy_passed=acc_ok,
                accuracy_notes=acc_notes,
                final_answer_preview=answer[:400],
            )
    except Exception as exc:
        elapsed = time.perf_counter() - t0
        return RunMetrics(
            scenario=scenario,
            mode="direct_mcp",
            model=model,
            ok=False,
            error=f"{type(exc).__name__}: {str(exc)[:300]}",
            wall_seconds=round(elapsed, 2),
            mcp_tool_calls=stats["mcp_tool_calls"],
            raw_mcp_chars=stats["raw_mcp_chars"],
            accuracy_passed=False,
            accuracy_notes=["Failed during execution"],
        )


def _run_mcp_code(
    scenario: str,
    model: str,
    api_key: str,
    config_path: Path,
    truth: dict[str, Any],
) -> RunMetrics:
    t0 = time.perf_counter()
    try:
        with (
            tempfile.TemporaryDirectory() as tmp,
            MCPCodeLangGraph.from_config(
                config_path,
                sandbox=SubprocessSandbox(),
                policy=PolicyGate.safe_default(max_calls=25, max_writes=10),
                scratch_dir=Path(tmp),
                timeout_seconds=90.0,
            ) as mcp_lg,
        ):
            llm = _make_llm(model, api_key)
            agent = create_agent(
                model=llm,
                tools=mcp_lg.tools(inline_api=True),
                system_prompt=mcp_lg.system_prompt(
                    "You are a precise engineering analyst. Solve the task in ONE concise Python "
                    "script via `run_mcp_code`: use `ToolCaller(deepwiki, ...).parallel(max_concurrency=4)` "
                    "for multi-repo fetches, compute all counts/filtering in Python, save large "
                    "raw outputs to `scratch_dir`, and ALWAYS call `ctx.return_result(value)` at "
                    "the end of the script (bare expressions produce no output)."
                ),
            )
            result = agent.invoke(
                {"messages": [{"role": "user", "content": SCENARIO_PROMPTS[scenario]}]},
                config={"recursion_limit": 14},
            )
            elapsed = time.perf_counter() - t0
            messages = result["messages"]
            answer = str(messages[-1].content)
            turns, p_tok, c_tok, t_tok, tool_chars = _extract_usage(messages)
            acc_ok, acc_notes = _verify_accuracy(scenario, answer, truth)

            # Estimate raw MCP bytes fetched from ground truth / call trace
            raw_chars = 0
            if scenario == "B" and "B" in truth:
                raw_chars = sum(v["total_chars"] for v in truth["B"]["repos"].values())
            elif scenario == "C" and "C" in truth:
                raw_chars = truth["C"]["total_chars"]

            return RunMetrics(
                scenario=scenario,
                mode="mcp_code",
                model=model,
                ok=True,
                wall_seconds=round(elapsed, 2),
                llm_turns=turns,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                estimated_cost_usd=_estimate_cost(model, p_tok, c_tok),
                mcp_tool_calls=len(mcp_lg.trace),
                raw_mcp_chars=raw_chars,
                llm_tool_chars=tool_chars,
                accuracy_passed=acc_ok,
                accuracy_notes=acc_notes,
                final_answer_preview=answer[:400],
            )
    except Exception as exc:
        elapsed = time.perf_counter() - t0
        return RunMetrics(
            scenario=scenario,
            mode="mcp_code",
            model=model,
            ok=False,
            error=f"{type(exc).__name__}: {str(exc)[:300]}",
            wall_seconds=round(elapsed, 2),
            accuracy_passed=False,
            accuracy_notes=["Failed during execution"],
        )


def _run_deepagents_mcp_code(
    scenario: str,
    model: str,
    api_key: str,
    config_path: Path,
    truth: dict[str, Any],
) -> RunMetrics:
    """Run real `deepagents.create_deep_agent` + `LocalShellBackend` wrapped by `MCPCodeDeepAgent`."""
    t0 = time.perf_counter()
    py_exe = sys.executable.replace("\\", "/")
    try:
        with (
            tempfile.TemporaryDirectory() as tmp,
            MCPCodeDeepAgent.from_config(
                config_path,
                policy=PolicyGate.safe_default(max_calls=25, max_writes=10),
                scratch_dir=Path(tmp),
            ) as mcp_da,
        ):
            backend = mcp_da.wrap_backend(LocalShellBackend(root_dir=tmp))
            llm = _make_llm(model, api_key)
            agent = create_deep_agent(
                model=llm,
                backend=backend,
                system_prompt=mcp_da.system_prompt(
                    "You are a precise engineering analyst. IMPORTANT: DeepWiki repositories are "
                    "remote MCP resources, NOT local files — do NOT call `ls` or `glob` to search "
                    "for them. Instead, use `write_file` to create `/analyze.py` using "
                    "`from mcp_code import connect, ToolCaller` (`deepwiki = connect('deepwiki')`), "
                    f'then run it with `execute(command=\'"{py_exe}" analyze.py\')`. '
                    "Use `ToolCaller(deepwiki, ...).parallel(max_concurrency=4)` for multi-repo "
                    "fetches, compute exact metrics in Python, save large payloads to files, "
                    "and print ONLY a compact JSON summary to stdout."
                ),
            )
            result = agent.invoke(
                {"messages": [{"role": "user", "content": SCENARIO_PROMPTS[scenario]}]},
                config={"recursion_limit": 14},
            )
            elapsed = time.perf_counter() - t0
            messages = result["messages"]
            answer = str(messages[-1].content)
            turns, p_tok, c_tok, t_tok, tool_chars = _extract_usage(messages)
            acc_ok, acc_notes = _verify_accuracy(scenario, answer, truth)

            raw_chars = 0
            if scenario == "B" and "B" in truth:
                raw_chars = sum(v["total_chars"] for v in truth["B"]["repos"].values())
            elif scenario == "C" and "C" in truth:
                raw_chars = truth["C"]["total_chars"]

            return RunMetrics(
                scenario=scenario,
                mode="deepagents_mcp_code",
                model=model,
                ok=True,
                wall_seconds=round(elapsed, 2),
                llm_turns=turns,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                estimated_cost_usd=_estimate_cost(model, p_tok, c_tok),
                mcp_tool_calls=len(mcp_da.trace),
                raw_mcp_chars=raw_chars,
                llm_tool_chars=tool_chars,
                accuracy_passed=acc_ok,
                accuracy_notes=acc_notes,
                final_answer_preview=answer[:400],
            )
    except Exception as exc:
        elapsed = time.perf_counter() - t0
        return RunMetrics(
            scenario=scenario,
            mode="deepagents_mcp_code",
            model=model,
            ok=False,
            error=f"{type(exc).__name__}: {str(exc)[:300]}",
            wall_seconds=round(elapsed, 2),
            accuracy_passed=False,
            accuracy_notes=["Failed during execution"],
        )


def _print_summary(runs: list[RunMetrics]) -> None:
    print("\n" + "=" * 106)
    print(
        f"{'Scenario':<9} {'Mode':<20} {'OK':<5} {'Time(s)':>8} {'Turns':>6} "
        f"{'PromptTok':>10} {'CompTok':>8} {'TotalTok':>9} {'MCPCalls':>9} {'Accuracy':<10}"
    )
    print("-" * 106)
    for r in runs:
        acc = "PASS" if r.accuracy_passed else ("FAIL" if r.accuracy_passed is False else "N/A")
        print(
            f"{r.scenario:<9} {r.mode:<20} {str(r.ok):<5} {r.wall_seconds:>8.2f} "
            f"{r.llm_turns:>6} {r.prompt_tokens:>10,} {r.completion_tokens:>8,} "
            f"{r.total_tokens:>9,} {r.mcp_tool_calls:>9} {acc:<10}"
        )
        if r.error:
            print(f"   ERROR: {r.error}")
        elif r.accuracy_notes:
            print(f"   Notes: {'; '.join(r.accuracy_notes[:3])}")
    print("=" * 106)


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark Direct MCP vs mcp-code.")
    parser.add_argument(
        "--model",
        default=os.environ.get("OPENROUTER_MODEL", "openai/gpt-4o-mini"),
        help="OpenRouter model ID (default: openai/gpt-4o-mini)",
    )
    parser.add_argument(
        "--scenarios",
        nargs="+",
        choices=["A", "B", "C"],
        default=["A", "B", "C"],
        help="Scenarios to run (default: A B C)",
    )
    parser.add_argument(
        "--modes",
        nargs="+",
        choices=["direct_mcp", "mcp_code", "deepagents_mcp_code"],
        default=["direct_mcp", "mcp_code", "deepagents_mcp_code"],
        help="Agent modes to compare (default: direct_mcp mcp_code deepagents_mcp_code)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parent / "results" / "latest_benchmark.json",
        help="Path to write JSON benchmark results",
    )
    args = parser.parse_args()

    api_key = os.environ.get("OR_API") or os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        raise SystemExit(
            "Set OR_API (or OPENROUTER_API_KEY) before running.\n"
            "Example (PowerShell): $env:OR_API = 'sk-or-v1-...'"
        )

    config_path = Path(__file__).resolve().parent / "mcp.json"
    print(f"mcp-code version : {mcp_code.__version__}")
    print(f"Model            : {args.model}")
    print(f"MCP Server       : https://mcp.deepwiki.com/mcp")
    print(f"Scenarios        : {', '.join(args.scenarios)}")

    print("\nFetching live ground truth from DeepWiki...")
    with MCPRegistry.from_config(config_path) as reg:
        truth = _compute_ground_truth(reg, args.scenarios)

    runs: list[RunMetrics] = []
    mode_runners = {
        "direct_mcp": ("Direct MCP (create_agent baseline)", _run_direct_mcp),
        "mcp_code": ("mcp-code (create_agent + MCPCodeLangGraph)", _run_mcp_code),
        "deepagents_mcp_code": (
            "DeepAgents + mcp-code (create_deep_agent + LocalShellBackend)",
            _run_deepagents_mcp_code,
        ),
    }
    for sc in args.scenarios:
        for mode_name in args.modes:
            label, fn = mode_runners[mode_name]
            print(f"\n--- Running Scenario {sc}: {label} ---", flush=True)
            rec = fn(sc, args.model, api_key, config_path, truth)
            runs.append(rec)
            print(
                f"  ok={rec.ok} time={rec.wall_seconds}s turns={rec.llm_turns} "
                f"tokens={rec.total_tokens:,} mcp_calls={rec.mcp_tool_calls} "
                f"accuracy={rec.accuracy_passed}",
                flush=True,
            )
            if rec.error:
                print(f"  error={rec.error}", flush=True)

    _print_summary(runs)

    payload = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "mcp_code_version": mcp_code.__version__,
        "model": args.model,
        "mcp_server": "https://mcp.deepwiki.com/mcp",
        "ground_truth": truth,
        "runs": [asdict(r) for r in runs],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\nSaved full benchmark results to: {args.output}")


if __name__ == "__main__":
    main()
