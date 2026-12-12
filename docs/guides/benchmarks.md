# Benchmarks & Evaluation

To evaluate where **`mcp-code`** genuinely helps AI agents — and where direct MCP tool-calling is simpler — we maintain a reproducible A/B benchmark suite in [`examples/agents_poc/`](https://github.com/VasuDevAiNamaha/mcp-code/tree/main/examples/agents_poc).

Every benchmark run installs the **published PyPI release** (`mcp-code==0.1.2`), uses real framework agent classes (`langchain.agents.create_agent` and `deepagents.create_deep_agent`), and calls a live public remote MCP server (**[DeepWiki MCP](https://mcp.deepwiki.com/mcp)**) with the exact same LLM (`openai/gpt-4.1-mini`, `temperature=0`) and prompts.

---

## Experimental Setup

| Parameter | Value |
| :--- | :--- |
| **Package Tested** | `mcp-code==0.1.2` (installed from PyPI) |
| **LLM** | `openai/gpt-4.1-mini` via OpenRouter (`temperature=0`, `max_tokens=2048`) |
| **Remote MCP Server** | `https://mcp.deepwiki.com/mcp` (`read_wiki_structure`, `read_wiki_contents`, `ask_wiki_question`) |
| **Agent Architectures** | 1. Direct MCP (`langchain.agents.create_agent`)<br>2. `mcp-code` + LangGraph (`create_agent` + `MCPCodeLangGraph` + `SubprocessSandbox`)<br>3. `mcp-code` + DeepAgents (`create_deep_agent` + `MCPCodeDeepAgent` + `LocalShellBackend`) |
| **Accuracy Verification** | Automated comparison against live ground-truth metrics fetched directly from DeepWiki in the same run |

### Three Workload Scenarios

1. **Scenario A — Single-Call Q&A (~2.8 KB):** Ask one question about Streamable HTTP transport in `modelcontextprotocol/python-sdk`. Measures fixed overhead on trivial single-call tasks.
2. **Scenario B — 4-Repo Parallel Audit + Conditional Follow-Up (~9.0 KB, 5 calls):** Fetch `read_wiki_structure` for 4 repositories (`modelcontextprotocol/python-sdk`, `langchain-ai/langgraph`, `pydantic/pydantic-ai`, `fastapi/fastapi`), compute exact line/character/keyword counts for each, identify the largest repository, and call `ask_wiki_question` on that winner.
3. **Scenario C — Heavy Payload Analysis (482,117 chars / 9,858 lines / 43,005 words):** Fetch full wiki documentation (`read_wiki_contents`) for `modelcontextprotocol/python-sdk`, compute exact line/word counts and case-insensitive occurrence counts (`Streamable`, `stdio`, `ClientSession`, `FastMCP`), extract the first 5 transport/session Markdown headings, and summarize.

---

## Live Benchmark Results

Recorded on `2026-12-12` ([raw JSON results](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/agents_poc/results/latest_benchmark.json)):

| Scenario | Agent Architecture | Outcome | Wall Time | LLM Turns | Prompt Tokens | Completion Tokens | Total Tokens | Est. Cost | MCP Calls | Raw MCP -> LLM Chars | Accuracy |
| :--- | :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| **A (1-Call Q&A)** | Direct MCP (`create_agent`) | PASS | 16.13s | 2 | 1,109 | 171 | **1,280** | \$0.0007 | 1 | 2,838 -> 2,838 | **PASS** |
| **A (1-Call Q&A)** | **`mcp-code` (`MCPCodeLangGraph`)** | **PASS** | **15.88s** | **2** | 2,666 | 208 | 2,874 | \$0.0014 | 1 | -> 744 | **PASS** |
| **A (1-Call Q&A)** | `mcp-code` (`MCPCodeDeepAgent`) | PASS | 22.04s | 5 | 15,405 | 415 | 15,820 | \$0.0068 | 1 | -> 1,071 | **PASS** |
| **B (4-Repo Audit)** | Direct MCP (`create_agent`) | Completed | 16.41s | 2 | 3,783 | 1,087 | 4,870 | \$0.0033 | 4 *(missed Q&A)* | 9,039 -> 9,039 | **FAIL (0/8)** |
| **B (4-Repo Audit)** | **`mcp-code` (`MCPCodeLangGraph`)** | **PASS** | **23.03s** | **2** | **3,541** | **768** | **4,309** | **\$0.0026** | **5** | **9,039 -> 954 (-89.4%)** | **PASS (8/8)** |
| **B (4-Repo Audit)** | **`mcp-code` (`MCPCodeDeepAgent`)** | **PASS** | 37.10s | 7 | 27,327 | 1,489 | 28,816 | \$0.0133 | **5** | 9,039 -> 1,589 (-82.4%) | **PASS (8/8)** |
| **C (482 KB Wiki)** | Direct MCP (`create_agent`) | **CRASH** | 4.26s | — | **123,478** *(overflow)* | — | **123,478+** | — | 1 | 482,117 -> overflow | **FAIL** |
| **C (482 KB Wiki)** | **`mcp-code` (`MCPCodeLangGraph`)** | **PASS** | **21.34s** | **2** | **3,552** | **757** | **4,309** | **\$0.0026** | **1** | **482,117 -> 1,518 (-99.7%)** | **PASS (6/6)** |
| **C (482 KB Wiki)** | `mcp-code` (`MCPCodeDeepAgent`) | Limit (16) | 24.39s | — | — | — | — | — | 0 | — | **FAIL** |

!!! note "Additional `gpt-4o-mini` observation on Scenario C"
    On 128K-context models such as `openai/gpt-4o-mini`, Direct MCP also failed Scenario C with HTTP `400` (`maximum context length is 128000 tokens; requested 249110 tokens`), while `MCPCodeLangGraph` completed the task with **6/6 exact accuracy** in **9,650 total tokens**.

---

## Visual Comparison: Prompt Tokens by Workload

```mermaid
xychart-beta
    title "Prompt Tokens: Direct MCP vs. mcp-code (Lower Is Better)"
    x-axis ["Scenario A (1-Call Q&A)", "Scenario B (4-Repo Audit)", "Scenario C (482 KB Wiki)"]
    y-axis "Prompt Tokens" 0 --> 130000
    bar "Direct MCP" [1109, 3783, 123478]
    bar "mcp-code (LangGraph)" [2666, 3541, 3552]
```

---

## Engineering Analysis: When Does `mcp-code` Help?

### Where `mcp-code` Wins Decisively

1. **Large MCP Payloads (Scenario C — 97.1% fewer prompt tokens, 99.7% smaller tool payloads):**
   Real-world MCP tools (documentation readers, database dumps, Jira search pages, log queries) frequently return 50 KB–500 KB+ payloads. Dumping 482 KB directly into the LLM message history triggers context-length crashes or massive token bills (`123,478` prompt tokens). With `mcp-code`, the sandboxed Python script processes all 482 KB locally and returns only `1,518` characters to the model (**3,552 prompt tokens total — 34.8× fewer input tokens**).
2. **Deterministic Counting, Filtering & Aggregation (Scenario B — 0/8 vs. 8/8 accuracy):**
   LLMs are notoriously unreliable at counting exact lines, characters, and substring occurrences across raw tool outputs. In Scenario B, Direct MCP missed **all 8** exact line/character counts and even skipped the conditional follow-up question. With `mcp-code`, both `MCPCodeLangGraph` and `MCPCodeDeepAgent` ran Python over the live MCP outputs and achieved **100% exact accuracy (8/8)** while chaining all 5 MCP calls cleanly.
3. **Multi-Step Fan-Out & Cost Efficiency (Scenario B — 11.5% fewer tokens, 18.7% lower cost):**
   Because `MCPCodeLangGraph` ran all 4 repository fetches in parallel and executed the conditional winner follow-up inside a **single** sandbox script (2 LLM turns total), it used **fewer tokens** (`4,309` vs. `4,870`) and **lower cost** (`$0.0026` vs. `$0.0033`) than Direct MCP while doing more work (5 MCP calls vs. 4).

### Honest Trade-Offs & Recommendations

| Workload Type | Recommended Mode | Why |
| :--- | :--- | :--- |
| **Simple 1-call Q&A (< 3 KB output)** | Direct MCP Tools | Avoids ~1.5K fixed prompt tokens for typed Python class definitions (Scenario A: `1,280` vs. `2,874` tokens). |
| **Multi-call pipelines, filtering, exact math, or payloads > 10 KB** | **`mcp-code` (`MCPCodeLangGraph` / `MCPCodeADK` / `MCPCodeCrewAI`)** | Eliminates context blowups (up to **97%+ prompt token savings**), runs parallel batches in one turn, and guarantees deterministic Python accuracy. |
| **Long-horizon coding / workspace agents** | **`mcp-code` (`MCPCodeDeepAgent`)** | Integrates MCP directly into DeepAgents' native `write_file` + `execute` workspace; note DeepAgents carries higher multi-turn harness token overhead (~15K–29K tokens) and benefits from `recursion_limit >= 25` on complex tasks. |

---

## Reproduce Locally

```bash
git clone https://github.com/VasuDevAiNamaha/mcp-code.git
cd mcp-code/examples/agents_poc
uv sync

export OR_API="sk-or-v1-..."   # Your OpenRouter API key
uv run python benchmark.py
```

The script automatically fetches live ground truth from DeepWiki, runs all scenarios, prints the summary table, and writes full metrics to `examples/agents_poc/results/latest_benchmark.json`.
