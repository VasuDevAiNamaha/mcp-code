<div align="center">

# `mcp-code`

### A composable Python interface for calling MCP servers from code and AI agents.

[![PyPI](https://img.shields.io/pypi/v/mcp-code.svg?color=blue)](https://pypi.org/project/mcp-code/)
[![Python](https://img.shields.io/pypi/pyversions/mcp-code.svg)](https://pypi.org/project/mcp-code/)
[![CI](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/ci.yml/badge.svg)](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/ci.yml)
[![Docs](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/docs.yml/badge.svg)](https://vasudevainamaha.github.io/mcp-code/)
[![CodeQL](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/codeql.yml/badge.svg)](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/LICENSE)

[**Documentation**](https://vasudevainamaha.github.io/mcp-code/) · [**Quickstart**](#quickstart) · [**Agent Frameworks**](#agent-framework-integrations) · [**Examples**](https://github.com/VasuDevAiNamaha/mcp-code/tree/main/examples) · [**Changelog**](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/CHANGELOG.md)

</div>

---

## Overview

**`mcp-code`** is a Python library built directly on the official [Model Context Protocol (MCP) Python SDK](https://github.com/modelcontextprotocol/python-sdk) (`mcp>=2.3`). It turns any connected MCP server (local stdio or remote Streamable HTTP) into an idiomatic Python interface that both developers and code-writing AI agents can use directly.

Instead of passing large tool outputs back and forth through turn-by-turn JSON tool calls, your application or agent can write standard Python—loops, filtering, file I/O, parallel batching, and data transformations—while `mcp-code` handles MCP transport, retries, policy enforcement, sandboxing, and LLM context budgeting behind the scenes.

### Key Features

- **Standard Python Execution** — Use normal Python (`open()`, `json`, `pandas`, loops, comprehensions, async) with connected MCP tools exposed as typed Python methods.
- **Live API Discovery** — Connected MCP servers are introspected at runtime and presented to LLMs as clean, typed Python class definitions with parameter types, defaults, and safety annotations (`[read-only]` / `[DESTRUCTIVE]`).
- **Composable Tool Pipelines** — Chain `.retry()`, `.save_to_file()`, `.parallel()`, `.paginate()`, `.transform()`, `.dry_run()`, `.with_policy()`, and `.with_trace()` on single calls or batch loops.
- **Host-Side Security & Sandboxing** — MCP credentials, policy limits (`PolicyGate`), and audit logs (`Trace`) remain in your trusted host process. Sandboxed agent code (`SubprocessSandbox`, `DockerSandbox`) communicates over a scoped, ephemeral bearer-token bridge.
- **LLM Context Management** — `AgentContext` and `ContextBudgetGuard` keep large responses on disk as artifacts while returning compact summaries and structured results to the model.
- **Native Agent Framework Integrations** — First-class integrations for **LangGraph / LangChain**, **LangChain DeepAgents**, **Google ADK**, and **CrewAI**.

---

## Installation

### Requirements

- **Core package:** Python `3.10+` (`mcp>=2.3`, `typing-extensions>=4.12`)
- **Optional agent framework extras:** Python `3.11+`

### Install Core Package

```bash
pip install mcp-code
```

Or with [`uv`](https://docs.astral.sh/uv/):

```bash
uv add mcp-code
```

### Optional Framework Extras

| Framework | Install Command | What It Provides |
| :--- | :--- | :--- |
| **LangGraph & LangChain** | `pip install "mcp-code[langgraph]"` | `MCPCodeLangGraph` tools (`ToolMessage` artifacts or `Command` routing) & system prompts |
| **LangChain DeepAgents** | `pip install "mcp-code[deepagents]"` | `MCPCodeDeepAgent` native `SandboxBackendProtocol` wrapper (`LocalShellBackend`, containers) |
| **Google ADK** | `pip install "mcp-code[google-adk]"` | `MCPCodeADK` native `BaseCodeExecutor` & function tools with session state/artifact sync |
| **CrewAI** | `pip install "mcp-code[crewai]"` | `MCPCodeCrewAI` `BaseTool` integration & pluggable sandbox support |

---

## Quickstart

### 1. Configure Your MCP Servers (`mcp.json`)

`mcp-code` uses the standard `mcp.json` configuration format (supporting both remote Streamable HTTP servers and local stdio subprocesses) with `${VAR}` and `${VAR:-default}` environment variable expansion:

```json
{
  "mcpServers": {
    "deepwiki": {
      "url": "https://mcp.deepwiki.com/mcp"
    },
    "github": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-github"],
      "env": {
        "GITHUB_PERSONAL_ACCESS_TOKEN": "${GITHUB_TOKEN}"
      }
    }
  }
}
```

### 2. Call MCP Tools in Python

```python
import json
from mcp_code import MCPRegistry, PolicyGate, ToolCaller

with MCPRegistry.from_config("mcp.json") as registry:
    # Access any configured MCP server as a typed Python connector
    deepwiki = registry.connector("deepwiki")

    # snake_case methods and keyword arguments automatically map to the server's tool schema
    toc = deepwiki.read_wiki_structure(repo_name="modelcontextprotocol/python-sdk").unwrap()

    # Stream large outputs directly to disk with automatic retries
    res = (
        ToolCaller(deepwiki)
        .retry(attempts=3)
        .save_to_file("scratch/sdk_overview.json")(
            "ask_wiki_question",
            {
                "repoName": "modelcontextprotocol/python-sdk",
                "question": "How does Streamable HTTP transport work?",
            },
        )
    )
    with open(res.meta["path"], encoding="utf-8") as f:
        answer = json.load(f)

    # Apply read-only or budget policies at any point
    safe_client = deepwiki.with_policy(PolicyGate.read_only(max_calls=25))
```

### 3. Batching, Parallelism & Pagination

```python
from mcp_code import ToolCaller

# Execute multiple calls with bounded concurrency as a standard Python iterable
batch = ToolCaller(
    atlassian,
    [
        ("getJiraTicket", {"issueKey": "ENG-101"}),
        ("getJiraTicket", {"issueKey": "ENG-102"}),
        ("getJiraTicket", {"issueKey": "ENG-103"}),
    ],
).save_to_file("scratch/tickets.jsonl", format="jsonl", append=True)

for result in batch.parallel(max_concurrency=4):
    if result.ok:
        print(result.data["summary"])

# Auto-paginate cursor-based endpoints
all_issues = [
    issue
    for page in atlassian.paginate("searchJiraTickets", {"jql": "project = ENG"})
    for issue in page.unwrap()["issues"]
]

# Preview a mutating call without executing it
preview = atlassian.dry_run().delete_jira_ticket(issue_key="ENG-42").unwrap()
```

---

## Agent Framework Integrations

Every framework adapter enables `PolicyGate.safe_default()` (bounded calls/writes and destructive tools blocked) and `SubprocessSandbox()` out of the box. You can use `with` for short-lived scripts, or initialize an adapter once in a web service and call `.close()` on shutdown.

### LangGraph & LangChain

```python
from langchain.agents import create_agent
from mcp_code.adapters import MCPCodeLangGraph

mcp_lg = MCPCodeLangGraph.from_config("mcp.json")
agent = create_agent(
    model="openai:gpt-4o",
    tools=mcp_lg.tools(inline_api=True),  # Embeds live Python API in run_mcp_code tool
    system_prompt="You are an engineering ops assistant.",
)
```

> **Tip:** Pass `tools=mcp_lg.tools(inline_api=True)` with your regular `system_prompt` (so the API is sent once, not duplicated in both the system prompt and tool description). For progressive 3-tool discovery (`list` -> `inspect` -> `run`), use `tools=mcp_lg.tools(inline_api=False)`.

### LangChain DeepAgents

Wraps DeepAgents' own sandbox (`LocalShellBackend`, Docker, Modal, E2B) so its built-in `write_file` and `execute` tools automatically gain live MCP access, along with a virtual read-only `/mcp/API.py` reference:

```python
from deepagents import create_deep_agent
from deepagents.backends import LocalShellBackend
from mcp_code.adapters import MCPCodeDeepAgent

mcp_da = MCPCodeDeepAgent.from_config("mcp.json")
agent = create_deep_agent(
    model="anthropic:claude-sonnet-4-5",
    backend=mcp_da.wrap_backend(LocalShellBackend(root_dir="./workspace")),
    system_prompt=mcp_da.system_prompt("Triage Sprint 14 blockers."),
)
```

### Google ADK

```python
from google.adk.agents import LlmAgent
from mcp_code.adapters import MCPCodeADK

mcp_adk = MCPCodeADK.from_config("mcp.json")
agent = LlmAgent(
    name="ops_agent",
    model="gemini-2.5-flash",
    instruction=mcp_adk.instruction("Triage Sprint 14 blockers and correlate GitHub PRs."),
    code_executor=mcp_adk.code_executor(),
)
```

### CrewAI

```python
from crewai import Agent
from mcp_code import DockerSandbox
from mcp_code.adapters import MCPCodeCrewAI

mcp_crew = MCPCodeCrewAI.from_config("mcp.json", sandbox=DockerSandbox())
analyst = Agent(
    role="Engineering Ops Analyst",
    goal="Correlate Jira tickets and GitHub PRs using Python.",
    backstory=mcp_crew.backstory("Senior Python automation engineer."),
    tools=mcp_crew.tools(inline_api=True),
)
```

---

## Architecture & Security

```mermaid
flowchart LR
    subgraph Host["Host Process (Your Application)"]
        Reg["MCPRegistry\n(Official MCP SDK + Credentials)"]
        Gate["PolicyGate & Trace\n(Call Budgets • Safety Rules • Audit Log)"]
        Broker["MCPHostBroker\n(Loopback HTTP • Ephemeral Bearer Token)"]
        Reg --- Gate --- Broker
    end

    Broker <-->|"MCP_CODE_BRIDGE_URL\nMCP_CODE_BRIDGE_TOKEN\n(no MCP secrets)"| Sandbox

    subgraph Sandbox["Isolated Sandbox Runtime"]
        Code["Agent Python Script\nfrom mcp_code import connect, ToolCaller"]
        Ctx["AgentContext & ContextBudgetGuard\n(Compact result to LLM • Large files to disk)"]
        Code --> Ctx
    end

    Broker -->|"stdio / Streamable HTTP"| MCPs["Any MCP Server\nDeepWiki · Atlassian · GitHub · Local Tools"]
```

### Keeping Secrets Out of Sandboxes

MCP credentials, OAuth tokens, and `mcp.json` never enter the execution sandbox. All tool calls route through `MCPHostBroker` using a per-session random bearer token and pass through your host-side `PolicyGate` and `Trace` middleware before reaching an MCP server.

Switch between `SubprocessSandbox` (default) and `DockerSandbox` with a single argument:

```python
from mcp_code import DockerSandbox, PolicyGate
from mcp_code.adapters import MCPCodeLangGraph

mcp_lg = MCPCodeLangGraph.from_config(
    "mcp.json",
    sandbox=DockerSandbox(image="python:3.12-slim"),
    policy=PolicyGate.read_only(max_calls=30),
)
```

### Managing LLM Context with `AgentContext`

Inside sandboxed agent scripts, `AgentContext` lets code store large outputs on disk while returning concise, structured results to the LLM:

```python
from mcp_code import AgentContext, connect

ctx = AgentContext.current()
deepwiki, workspace = connect("deepwiki", "workspace")

toc = str(deepwiki.read_wiki_structure(repo_name="modelcontextprotocol/python-sdk").unwrap())
out = scratch_dir / "python_sdk_toc.txt"
out.write_text(toc, encoding="utf-8")

ctx.register_artifact("python_sdk_toc", out, summary="DeepWiki table of contents for python-sdk")
ctx.set_state("toc_words", workspace.word_stats(text=toc).unwrap()["words"])
ctx.return_result({"saved": True, "path": str(out)})
```

If an agent script prints an oversized payload directly to `stdout`, `ContextBudgetGuard` automatically writes the full output to disk and returns a bounded preview with the file path so the model's context window stays clean.

---

## Benchmarks: Direct MCP vs. `mcp-code`

Evaluated across **8 realistic engineering tasks × 2 trials (32 runs)** spanning **4 MCP servers (21 tools: Jira, GitHub, Ops + live DeepWiki MCP)** using `langchain.agents.create_agent`, zero prompt bias, and published `mcp-code==0.1.2` (`meta/muse-ember-1.1:free`, 1M context):

| Workload (Mean of 2 Trials) | Direct MCP (Pass · Tokens · Turns · Time) | **`mcp-code`** (Pass · Tokens · Turns · Time) | Token Delta |
| :--- | :--- | :--- | ---: |
| **T1: Single-issue lookup** *(control)* | 2/2 · `5,412` tok · 2.0t · 42.0s | 2/2 · `5,570` tok · 2.0t · **21.1s** | +2.9% |
| **T2: Cross-server 2-hop PR + CI** | 2/2 · `26,224` tok · 4.0t · 34.6s | 2/2 · **`12,174` tok** · **3.0t** · **22.8s** | **-53.6%** |
| **T3: Paginated sprint triage** (90 issues) | 2/2 · `57,920` tok · 5.5t · 135.0s | 2/2 · **`11,320` tok** · **3.0t** · **19.5s** | **-80.5%** |
| **T4: 3-server join** (320 issues × 140 PRs × 30 incidents) | 2/2 · `108,606` tok · 10.0t · 45.9s | 2/2 · **`33,078` tok** · **4.0t** · **31.1s** | **-69.5%** |
| **T5: 119 KB production log analysis** | 1/2 · `106,910` tok · 2.5t · 49.1s | **2/2** · **`13,914` tok** · 3.5t · **26.4s** | **-87.0%** |
| **T6: Guarded batch mutation** (3 writes, 0 deletes) | 2/2 · **`14,168` tok** · 4.0t · **18.7s** | 2/2 · `15,724` tok · **3.5t** · 27.4s | +11.0% |
| **T7: Transient 503 fault resilience** | 2/2 · `14,588` tok · 4.5t · **17.8s** | 2/2 · **`7,202` tok** · **2.0t** · 18.7s | **-50.6%** |
| **T8: Live remote DeepWiki MCP** (2 TOCs + Q&A) | 2/2 · **`11,638` tok** · **2.0t** · **31.3s** | 2/2 · `15,470` tok · 3.0t · 34.0s | +32.9% |
| **Aggregate (16 runs per arm)** | `15/16` (`93.8%`) · `690,929` tok · `35.47s` med | **`16/16` (`100%`)** · **`228,902` tok** · **`24.48s` med** | **-66.9% (3.02×)** |

- **66.9% fewer total tokens (3.02× reduction)**, **31.0% lower median latency**, and **100% pass rate (`16/16`)** with **100% first-try Python script success**.
- Full methodology, AST code audit, DeepAgents evaluation, and raw JSON data: [**Benchmarks & Evaluation Guide**](https://vasudevainamaha.github.io/mcp-code/guides/benchmarks/) · [`examples/agents_poc/`](https://github.com/VasuDevAiNamaha/mcp-code/tree/main/examples/agents_poc).

---

## Documentation

Full guides, configuration references, and extension tutorials are published at **[https://vasudevainamaha.github.io/mcp-code/](https://vasudevainamaha.github.io/mcp-code/)**:

| Guide | Description |
| :--- | :--- |
| [**Getting Started**](https://vasudevainamaha.github.io/mcp-code/getting-started/) | Installation, `mcp.json` configuration, and lifecycle management |
| [**ToolCaller, Connector & Middleware**](https://vasudevainamaha.github.io/mcp-code/guides/tool-caller/) | Fluent pipelines, retries, file sinks, batching, pagination, and policies |
| [**Host Broker, Sandboxes & Context**](https://vasudevainamaha.github.io/mcp-code/guides/context-and-sandboxes/) | Zero-secret bridging, `SubprocessSandbox`, `DockerSandbox`, and `AgentContext` |
| [**Agent SDK Integrations**](https://vasudevainamaha.github.io/mcp-code/guides/sdk-integrations/) | Deep-dive setup for LangGraph, DeepAgents, Google ADK, CrewAI, and custom loops |
| [**Benchmarks & Evaluation**](https://vasudevainamaha.github.io/mcp-code/guides/benchmarks/) | Live A/B latency, token, and accuracy benchmarks (Direct MCP vs. `mcp-code`) |
| [**Extensibility**](https://vasudevainamaha.github.io/mcp-code/guides/extensibility/) | Custom backends, middleware, policy checks, sandboxes, and renderers |
| [**Releases**](https://vasudevainamaha.github.io/mcp-code/releases/) | Release summaries and upgrade notes |

---

## Examples

Runnable scripts are available in the [`examples/`](https://github.com/VasuDevAiNamaha/mcp-code/tree/main/examples) directory:

| Example | Description |
| :--- | :--- |
| [`01_standalone_python.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/01_standalone_python.py) | Direct Python usage with `Connector`, `ToolCaller`, file sinks, parallelism, pagination, and policies |
| [`02_langgraph_agent.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/02_langgraph_agent.py) | LangChain `create_agent` & LangGraph `StateGraph` integration |
| [`03_google_adk_agent.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/03_google_adk_agent.py) | Google ADK `LlmAgent` with native `BaseCodeExecutor` |
| [`04_deepagents_agent.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/04_deepagents_agent.py) | DeepAgents `LocalShellBackend` wrapped with `MCPCodeDeepAgent` |
| [`05_crewai_agent.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/05_crewai_agent.py) | CrewAI `Agent` integration |
| [`06_live_deepwiki_and_stdio.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/06_live_deepwiki_and_stdio.py) | Live cross-server orchestration with public DeepWiki HTTP MCP and a local stdio MCP server |
| [`07_real_llm_openrouter.py`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/07_real_llm_openrouter.py) | End-to-end live LLM agent using OpenRouter + DeepWiki + local stdio MCP |
| [`agents_poc/`](https://github.com/VasuDevAiNamaha/mcp-code/tree/main/examples/agents_poc) | Standalone reproducible A/B benchmark (Direct MCP vs. `mcp-code` + DeepAgents) using PyPI `mcp-code` |

---

## Contributing & Development

Contributions are welcome! See [CONTRIBUTING.md](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/CONTRIBUTING.md) for guidelines.

```bash
git clone https://github.com/VasuDevAiNamaha/mcp-code.git
cd mcp-code
uv sync --all-groups
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest
uv run --group docs mkdocs serve   # Preview documentation site locally
```

## Security

Please report security vulnerabilities privately following [SECURITY.md](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/SECURITY.md).

## License

`mcp-code` is released under the [MIT License](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/LICENSE).
