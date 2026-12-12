# Benchmarks & Evaluation

To measure objectively where **`mcp-code`** helps AI agents — and where direct MCP tool-calling is just as good or cheaper — we maintain a reproducible v2 A/B benchmark suite in [`examples/agents_poc/`](https://github.com/VasuDevAiNamaha/mcp-code/tree/main/examples/agents_poc).

---

## Methodology & Fairness Controls

Every run installs the **published PyPI release** (`mcp-code==0.1.2`), uses real framework agent classes (`langchain.agents.create_agent` and `deepagents.create_deep_agent`), and enforces strict controls:

| Control | Implementation |
| :--- | :--- |
| **Realistic Tool Surface** | **4 MCP servers, 21 tools:** seeded deterministic `jira` (7 tools, 320 paginated issues), `github` (6 tools, 140 paginated PRs + flaky 503 CI), `ops` (5 tools, 30 incidents + **119 KB** production log), plus live public remote **[DeepWiki MCP](https://mcp.deepwiki.com/mcp)** (3 tools). |
| **Zero Prompt Bias** | Both Direct MCP and `mcp-code` receive the **exact same neutral system prompt and task prompt**. No benchmark-specific coding hints are injected for `mcp-code`. |
| **Identical Safety Policy** | Both arms enforce `PolicyGate.safe_default(max_calls=60, max_writes=10)` (destructive tools blocked). |
| **Objective Grading** | Exact JSON schema graders + append-only server state verification on `T6` (verifies exact 3 commented issues and 0 deletions). |
| **Code Auditing** | AST + runtime auditor (`code_audit.py`) inspects every Python script emitted by `mcp-code` agents for syntax validity, first-try execution success, idioms used, and anti-patterns. |
| **Model & Budget** | `meta/muse-ember-1.1:free` via OpenRouter (1M context, `temperature=0`, `max_tokens=8192` so reasoning models are never truncated on Direct MCP), **2 trials per `(task, mode)`** = 32 primary head-to-head runs. |

---

## Head-to-Head Results (`create_agent`: Direct MCP vs. `mcp-code`)

Recorded against `mcp-code==0.1.2` ([raw JSON + captured scripts](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/agents_poc/results/v2_benchmark.json)):

### Aggregate Summary (16 Runs Each Across `T1`–`T8`)

| Metric | Direct MCP (`create_agent`) | **`mcp-code` (`MCPCodeLangGraph`)** | Delta |
| :--- | ---: | ---: | :--- |
| **Pass Rate (Strict Ground Truth + Side-Effects)** | `15/16` (`93.8%`) | **`16/16` (`100.0%`)** | **+6.2%** |
| **Total Tokens (all 16 runs)** | `690,929` | **`228,902`** | **-66.9% (3.02× fewer tokens)** |
| **Median Wall-Clock Latency** | `35.47s` | **`24.48s`** | **-31.0% faster** |
| **First-Try Script Success Rate** | N/A | **`100.0%` (`16/16`)** | 0 Turn-1 script errors |

### Per-Task Results (Mean of 2 Trials)

| Task | Workload | Direct MCP (Pass · Tokens · Turns · Time) | **`mcp-code`** (Pass · Tokens · Turns · Time · Compression) | Token Delta |
| :--- | :--- | :--- | :--- | ---: |
| **T1** | Single-issue lookup *(control)* | 2/2 · `5,412` tok · 2.0t · 42.0s | 2/2 · `5,570` tok · 2.0t · **21.1s** · — | +2.9% |
| **T2** | Cross-server 2-hop PR + CI lookup | 2/2 · `26,224` tok · 4.0t · 34.6s | 2/2 · **`12,174` tok** · **3.0t** · **22.8s** · — | **-53.6%** |
| **T3** | Paginated sprint triage (90 issues / 4 pages) | 2/2 · `57,920` tok · 5.5t · 135.0s | 2/2 · **`11,320` tok** · **3.0t** · **19.5s** · 88.5% | **-80.5%** |
| **T4** | 3-server join (320 issues × 140 PRs × 30 incidents) | 2/2 · `108,606` tok · 10.0t · 45.9s | 2/2 · **`33,078` tok** · **4.0t** · **31.1s** · 86.8% | **-69.5%** |
| **T5** | 119 KB production log analysis (1,200 lines) | 1/2 · `106,910` tok · 2.5t · 49.1s | **2/2** · **`13,914` tok** · 3.5t · **26.4s** · **99.1%** | **-87.0%** |
| **T6** | Guarded batch mutation (3 comments, 0 deletes) | 2/2 · **`14,168` tok** · 4.0t · **18.7s** | 2/2 · `15,724` tok · **3.5t** · 27.4s · 51.1% | +11.0% |
| **T7** | Transient 503 fault resilience (3 flaky PRs) | 2/2 · `14,588` tok · 4.5t · **17.8s** | 2/2 · **`7,202` tok** · **2.0t** · 18.7s · — | **-50.6%** |
| **T8** | Live public remote DeepWiki MCP (2 TOCs + Q&A) | 2/2 · **`11,638` tok** · **2.0t** · **31.3s** | 2/2 · `15,470` tok · 3.0t · 34.0s · 20.2% | +32.9% |

---

## Visual Comparison: Average Total Tokens by Task

```mermaid
xychart-beta
    title "Average Total Tokens: Direct MCP vs. mcp-code (Lower Is Better)"
    x-axis ["T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8"]
    y-axis "Total Tokens" 0 --> 115000
    bar "Direct MCP" [5412, 26224, 57920, 108606, 106910, 14168, 14588, 11638]
    bar "mcp-code" [5570, 12174, 11320, 33078, 13914, 15724, 7202, 15470]
```

---

## What Auditing the Agent-Written Code Revealed

Inspecting every Python script emitted across all 16 `mcp_code_langgraph` runs (`code_audit.py`) and 5 `mcp_code_deepagents` runs ([`results/v2_deepagents.json`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/agents_poc/results/v2_deepagents.json)) yielded four practical engineering findings:

1. **Typed pre-bound connectors worked 100% on the first try:** Across all 16 runs, agents used `jira`, `github`, `ops`, and `deepwiki` with `.unwrap()` (**16/16**) and **zero** hallucinated imports, **zero** `UnknownToolError`s, and **100% first-try script success**.
2. **LLMs naturally write standard Python loops over custom fluent helpers:** Agents wrote native `while cursor:` pagination (`6/16`) and `for attempt in range(...)` retry loops rather than calling `.paginate()`, `.retry()`, or `ToolCaller` (`0/16` unprompted adoption) — and still cut tokens by **66.9%** and achieved **100% accuracy**. `mcp-code`'s core win for agents is exposing clean typed Python connectors inside a sandbox; fluent `ToolCaller` chains are most valuable for human-authored scripts and explicitly templated pipelines.
3. **MCP `outputSchema` dramatically improves code-mode reliability:** When MCP servers declare typed return schemas (e.g. Pydantic models in `mcp>=2.3`), `PythonClassRenderer` renders `result.data keys: ...` directly in method docstrings, eliminating schema guessing (such as assuming Atlassian's nested `fields.status.name` on a flat API).
4. **Avoid duplicating the API in both `tools(inline_api=True)` and `system_prompt()`:** Embedding the rendered API in *one* place (`tools=mcp_lg.tools(inline_api=True)` with your standard `system_prompt`) avoids sending duplicate schemas on every turn and brings even simple 1-call lookups (`T1`) to token parity (`+2.9%`) with Direct MCP.

### DeepAgents Arm (`MCPCodeDeepAgent` + `LocalShellBackend`)

We also evaluated `deepagents.create_deep_agent` wrapped with `MCPCodeDeepAgent.wrap_backend(LocalShellBackend(..., inherit_env=True))` on `T1`, `T3`, `T5`, `T6`, and `T7`:

- **Passed:** `T1` (`38,482` tokens, 7 turns) and `T7` (`49,651` tokens, 7 turns), both using `from mcp_code import connect` and `.unwrap()` cleanly (`100%` first-try script validity).
- **Platform caveat observed:** On Windows `LocalShellBackend(virtual_mode=True)`, the LLM wrote scripts to virtual `/tmp/...` paths and ran `execute("python /tmp/...")`, which Windows `cmd.exe` resolved to `C:\tmp\...` (`Errno 2`), causing `T3`, `T5`, and `T6` to exhaust the 22-step recursion limit before executing MCP calls. DeepAgents' multi-turn workspace harness is best suited for long-horizon Linux/container coding workflows rather than lightweight single-shot queries.

---

## When to Use `mcp-code` vs. Direct MCP

| Workload | Recommendation | Empirical Evidence |
| :--- | :--- | :--- |
| **Paginated queries, multi-server joins, log/file analysis, flaky APIs** | **`mcp-code`** | **51%–87% fewer tokens**, **31% lower median latency**, **100% pass rate** (`T2`, `T3`, `T4`, `T5`, `T7`). |
| **Simple 1–3 call lookups/mutations with small payloads** | Either (Direct MCP is slightly lighter) | Virtual token parity on `T1` (`+2.9%`) and slight Direct MCP edge on `T6` (`+11%`) and `T8` (`+33%`). |

---

## Reproduce Locally

```bash
git clone https://github.com/VasuDevAiNamaha/mcp-code.git
cd mcp-code/examples/agents_poc
uv sync

export OR_API="sk-or-v1-..."   # Free OpenRouter API key works ($0.00 default model)
uv run python benchmark.py --modes direct_mcp mcp_code_langgraph --repeats 2
```
