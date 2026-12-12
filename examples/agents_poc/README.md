# `agents_poc`: Direct MCP Tools vs. `mcp-code` A/B Benchmark

A standalone, reproducible benchmark project that installs the published **`mcp-code>=0.1.2`** package directly from PyPI and evaluates real AI agents using the exact same LLM (via [OpenRouter](https://openrouter.ai/)) and the exact same public remote MCP server (**[DeepWiki MCP](https://mcp.deepwiki.com/mcp)** — zero MCP API keys required).

## What Is Compared

All three agent setups use real production agent classes (`langchain.agents.create_agent` and `deepagents.create_deep_agent`) on the exact same prompts and model (`openai/gpt-4.1-mini`, `temperature=0`):

1. **Direct MCP (Baseline):** `langchain.agents.create_agent` wired directly to DeepWiki's raw MCP tools (`read_wiki_structure`, `read_wiki_contents`, `ask_wiki_question`). Raw MCP tool outputs flow directly into the LLM message history.
2. **`mcp-code` + LangGraph:** `langchain.agents.create_agent` wired to `MCPCodeLangGraph.from_config("mcp.json")` with `SubprocessSandbox()`, `MCPHostBroker`, and `PolicyGate.safe_default()`.
3. **`mcp-code` + DeepAgents:** `deepagents.create_deep_agent` with `MCPCodeDeepAgent.wrap_backend(LocalShellBackend(..., inherit_env=True))`, executing standalone Python scripts via `write_file` + `execute`.

## Benchmark Scenarios

| Scenario | Description | Payload Scale |
| :--- | :--- | :--- |
| **A — Single-Call Q&A** | Ask DeepWiki how Streamable HTTP transport works in `modelcontextprotocol/python-sdk` (3 bullets). Measures baseline overhead on trivial 1-call tasks. | ~2.8 KB (1 call) |
| **B — 4-Repo Parallel Audit + Follow-Up** | Fetch `read_wiki_structure` for 4 OSS repos (`python-sdk`, `langgraph`, `pydantic-ai`, `fastapi`), compute exact `total_lines`, `total_chars`, `mentions_mcp`, and `mentions_async`, pick the largest repo, and call `ask_wiki_question` on that winner. | ~9.0 KB across 4 repos + conditional Q&A (5 calls) |
| **C — Heavy Payload Analysis** | Fetch full wiki documentation (`read_wiki_contents`) for `modelcontextprotocol/python-sdk` and compute exact line/word/term counts (`Streamable`, `stdio`, `ClientSession`, `FastMCP`) plus the first 5 transport/session headings. | **482,117 chars** (9,858 lines / 43,005 words in 1 call) |

## Recorded Results (`mcp-code==0.1.2`, `openai/gpt-4.1-mini`)

Full raw run data is saved in [`results/latest_benchmark.json`](results/latest_benchmark.json).

| Scenario | Agent Mode | Status | Wall Time | LLM Turns | Prompt Tokens | Total Tokens | Est. Cost | MCP Calls | Raw MCP -> LLM Chars | Accuracy |
| :--- | :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| **A** | Direct MCP (`create_agent`) | PASS | 16.13s | 2 | 1,109 | **1,280** | \$0.0007 | 1 | 2,838 -> 2,838 | **PASS** |
| **A** | **`mcp-code` (`MCPCodeLangGraph`)** | **PASS** | **15.88s** | **2** | 2,666 | 2,874 | \$0.0014 | 1 | -> 744 | **PASS** |
| **A** | `mcp-code` (`MCPCodeDeepAgent`) | PASS | 22.04s | 5 | 15,405 | 15,820 | \$0.0068 | 1 | -> 1,071 | **PASS** |
| **B** | Direct MCP (`create_agent`) | Completed | 16.41s | 2 | 3,783 | 4,870 | \$0.0033 | 4 *(skipped Q&A)* | 9,039 -> 9,039 | **FAIL (0/8)** |
| **B** | **`mcp-code` (`MCPCodeLangGraph`)** | **PASS** | **23.03s** | **2** | **3,541** | **4,309** | **\$0.0026** | **5** | **9,039 -> 954 (-89.4%)** | **PASS (8/8)** |
| **B** | **`mcp-code` (`MCPCodeDeepAgent`)** | **PASS** | 37.10s | 7 | 27,327 | 28,816 | \$0.0133 | **5** | 9,039 -> 1,589 (-82.4%) | **PASS (8/8)** |
| **C** | Direct MCP (`create_agent`) | **CRASH** | 4.26s | — | **123,478** *(overflow)* | **123,478+** | — | 1 | 482,117 -> overflow | **FAIL** |
| **C** | **`mcp-code` (`MCPCodeLangGraph`)** | **PASS** | **21.34s** | **2** | **3,552** | **4,309** | **\$0.0026** | **1** | **482,117 -> 1,518 (-99.7%)** | **PASS (6/6)** |
| **C** | `mcp-code` (`MCPCodeDeepAgent`) | Limit (16) | 24.39s | — | — | — | — | 0 | — | **FAIL** |

### Key Takeaways

- **97.1% prompt token reduction on heavy payloads (Scenario C):** Direct MCP attempted to push **123,478 prompt tokens** (and **249,110 tokens** on `gpt-4o-mini`, exceeding 128K context limits) in a single tool response and crashed. `MCPCodeLangGraph` processed all **482,117 characters** inside the sandbox, reduced LLM-bound tool output by **99.7%** (`482,117 -> 1,518` chars), and passed **6/6 exact numeric checks** in **2 turns** and **3,552 prompt tokens** (**34.8× fewer input tokens**).
- **100% deterministic accuracy on multi-repo analytics (Scenario B):** Direct MCP miscounted every single repository's line/character count (**0/8 exact matches**) and skipped the conditional follow-up call. Both `MCPCodeLangGraph` (**4,309 tokens**, **-11.5% fewer tokens** and **-18.7% lower cost** than Direct MCP while executing all 5 calls) and `MCPCodeDeepAgent` achieved **8/8 exact accuracy (100%)**.
- **Honest baseline trade-off (Scenario A):** For a simple 1-call Q&A returning <3 KB, Direct MCP used fewer tokens (**1,280** vs. **2,874**) because `mcp-code` includes typed Python class definitions and helper hints in the system prompt. Use Direct MCP for simple single-call Q&A; use `mcp-code` whenever tasks involve multi-call chaining, parallel fan-out, exact filtering/counting, or large payloads.

## Run It Yourself

```bash
cd examples/agents_poc
uv sync

# Set your OpenRouter API key (PowerShell: $env:OR_API = "sk-or-v1-...")
export OR_API="sk-or-v1-..."

# Run all 3 scenarios across all 3 agent architectures
uv run python benchmark.py

# Or run a specific model / subset of scenarios
uv run python benchmark.py --model openai/gpt-4.1-mini --scenarios B C --modes direct_mcp mcp_code
```
