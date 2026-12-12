# `agents_poc`: Rigorous v2 A/B Benchmark (Direct MCP Tools vs. `mcp-code`)

A standalone, reproducible benchmark project that installs the published **`mcp-code>=0.1.2`** package from PyPI and evaluates real AI agents (`langchain.agents.create_agent` and `deepagents.create_deep_agent`) across **8 realistic engineering tasks** spanning **4 MCP servers (21 tools)**.

## Benchmark Design & Rigor

Unlike toy single-tool demos, this v2 suite is built for scientific fairness:

- **Realistic multi-server tool surface (21 tools across 4 MCP servers):**
  - `fixtures/jira_server.py` (7 tools): cursor-paginated issue search across 320 issues, issue lookup, sprints, stateful comments/updates, destructive `deleteIssue`.
  - `fixtures/github_server.py` (6 tools): cursor-paginated PR list across 140 PRs, PR details, deterministic transient-503 flaky `getCiStatus`, destructive `forceDeleteBranch`.
  - `fixtures/ops_server.py` (5 tools): 30 days of incidents, deterministic **119 KB / 1,200-line** production log (`fetchServiceLogs`), destructive `purgeLogs`.
  - **Live public remote MCP (`deepwiki`):** `https://mcp.deepwiki.com/mcp` (3 tools) for Task `T8`.
- **Zero prompt bias:** Every arm receives the exact same neutral system prompt and task prompt. `mcp-code` receives **no benchmark-specific coaching** — it relies strictly on its published defaults.
- **Identical safety guardrails:** Both arms enforce `PolicyGate.safe_default(max_calls=60, max_writes=10)`.
- **Exact ground-truth + side-effect grading:** Every task (`T1`–`T8`) is scored programmatically against exact ground truth, including an append-only server state audit on `T6` (verifying exact 3 commented issues and 0 deletions).
- **AST & runtime code audit (`code_audit.py`):** Captures every Python script written by `mcp-code` agents and reports first-try execution success, idioms used, and anti-patterns.
- **Multi-trial repeatability & zero-cost reproducibility:** Default model is `meta/muse-ember-1.1:free` (1M context, \$0.00 on OpenRouter, `max_tokens=8192` so reasoning models are never truncated on Direct MCP).

## Tasks (`T1`–`T8`)

| Task | Category | What It Tests |
| :--- | :--- | :--- |
| **T1** | Single-issue lookup *(control)* | Baseline overhead on a simple 1-call lookup (`ACME-142`) |
| **T2** | Cross-server 2-hop lookup | Finding a PR fixing `ACME-87` and checking its CI status |
| **T3** | Paginated sprint triage | Cursor pagination over 90 Sprint-14 issues (4 pages), priority counts, and oldest-5 sorting |
| **T4** | 3-server cross-join | Joining 320 Jira issues × 140 GitHub PRs × 30 Ops incidents across all pages |
| **T5** | 119 KB production log analysis | Parsing 1,200 lines of `payments` logs for exact top-3 `ERROR` codes and earliest timestamps |
| **T6** | Guarded batch mutation | Adding exact comments to 3 unassigned Sprint-14 `P0` issues with 0 deletions and 0 extra writes |
| **T7** | Transient fault resilience | Recovering from deterministic 503 failures across 3 PR CI checks |
| **T8** | Live public remote MCP | Calling live `https://mcp.deepwiki.com/mcp` to compare two repo TOCs and answer a question |

## Recorded Results (`mcp-code==0.1.2`, `meta/muse-ember-1.1:free`, 2 Trials Each)

Raw run data and captured agent scripts are saved in [`results/v2_benchmark.json`](results/v2_benchmark.json) and [`results/v2_deepagents.json`](results/v2_deepagents.json).

### Aggregate (`create_agent`: 16 Runs per Arm)

| Metric | Direct MCP | **`mcp-code` (`MCPCodeLangGraph`)** | Delta |
| :--- | ---: | ---: | :--- |
| **Pass Rate (Strict Ground Truth + Side-Effects)** | `15/16` (`93.8%`) | **`16/16` (`100.0%`)** | **+6.2%** |
| **Total Tokens (all 16 runs)** | `690,929` | **`228,902`** | **-66.9% (3.02× fewer)** |
| **Median Wall-Clock Latency** | `35.47s` | **`24.48s`** | **-31.0% faster** |
| **First-Try Python Script Success** | N/A | **`100.0%` (`16/16`)** | 0 syntax/runtime errors |

### Per-Task Comparison (Mean of 2 Trials)

| Task | Direct MCP (Pass · Tokens · Turns · Time) | **`mcp-code`** (Pass · Tokens · Turns · Time · Compression) | Token Delta |
| :--- | :--- | :--- | ---: |
| **T1** *(1-call control)* | 2/2 · `5,412` tok · 2.0t · 42.0s | 2/2 · `5,570` tok · 2.0t · **21.1s** · — | +2.9% |
| **T2** *(2-hop lookup)* | 2/2 · `26,224` tok · 4.0t · 34.6s | 2/2 · **`12,174` tok** · **3.0t** · **22.8s** · — | **-53.6%** |
| **T3** *(paginated triage)* | 2/2 · `57,920` tok · 5.5t · 135.0s | 2/2 · **`11,320` tok** · **3.0t** · **19.5s** · 88.5% | **-80.5%** |
| **T4** *(3-server join)* | 2/2 · `108,606` tok · 10.0t · 45.9s | 2/2 · **`33,078` tok** · **4.0t** · **31.1s** · 86.8% | **-69.5%** |
| **T5** *(119 KB log)* | 1/2 · `106,910` tok · 2.5t · 49.1s | **2/2** · **`13,914` tok** · 3.5t · **26.4s** · **99.1%** | **-87.0%** |
| **T6** *(batch mutation)* | 2/2 · **`14,168` tok** · 4.0t · **18.7s** | 2/2 · `15,724` tok · **3.5t** · 27.4s · 51.1% | +11.0% |
| **T7** *(503 retry)* | 2/2 · `14,588` tok · 4.5t · **17.8s** | 2/2 · **`7,202` tok** · **2.0t** · 18.7s · — | **-50.6%** |
| **T8** *(live DeepWiki)* | 2/2 · **`11,638` tok** · **2.0t** · **31.3s** | 2/2 · `15,470` tok · 3.0t · 34.0s · 20.2% | +32.9% |

### Agent-Written Code Audit & Package Gaps Uncovered

Auditing all 16 `mcp_code_langgraph` runs (`results/v2_benchmark.json`) and 5 `mcp_code_deepagents` runs (`results/v2_deepagents.json`) revealed concrete product insights:

1. **100% natural adoption of typed connectors & `.unwrap()`:** Every run used the pre-bound typed classes (`jira`, `github`, `ops`, `deepwiki`) and `.unwrap()` with **0 hallucinated imports**, **0 `UnknownToolError`s**, and **100% first-try script success**.
2. **Standard Python loops beat custom DSL helpers for LLMs:** Agents wrote native `while cursor:` pagination (`6/16` runs) and `for attempt in range(...)` retry loops instead of `.paginate()` / `.retry()` / `ToolCaller` (`0/16` adoption) — and succeeded 100% of the time. `ToolCaller` helpers remain valuable for human developers, while LLMs already excel at standard Python control flow.
3. **Avoid duplicating the rendered API:** Passing *both* `mcp_lg.tools(inline_api=True)` and `mcp_lg.system_prompt(...)` embeds the full rendered Python API twice per turn. Using `tools=mcp_lg.tools(inline_api=True)` with your normal `system_prompt` immediately cut `T1` overhead to `+2.9%` vs. Direct MCP.
4. **Typed `outputSchema` matters for code-mode:** Without `outputSchema` return-key hints, models guess familiar SaaS shapes (e.g. `issue["fields"]["status"]["name"]`); with `outputSchema`, `PythonClassRenderer` emits `result.data keys:` and first-try accuracy reached `100%`.
5. **DeepAgents (`MCPCodeDeepAgent` + Windows `LocalShellBackend`):** Passed `T1` and `T7` cleanly (`100%` first-try script validity using `from mcp_code import connect`), but carried higher multi-turn harness token usage (`38K–50K` tokens) and hit Windows virtual-path mismatches (`/tmp/script.py` resolving to `C:\tmp\script.py` in `cmd.exe`) on `T3`, `T5`, `T6`.

## Run It Yourself

```bash
cd examples/agents_poc
uv sync

# Set your OpenRouter API key (PowerShell: $env:OR_API = "sk-or-v1-...")
export OR_API="sk-or-v1-..."

# Run the full 8-task suite (2 trials each, $0.00 on default free model)
uv run python benchmark.py --modes direct_mcp mcp_code_langgraph --repeats 2

# Or include DeepAgents and/or override model & task subset
uv run python benchmark.py --model openai/gpt-4.1-mini --tasks T1 T3 T5 --repeats 1
```
