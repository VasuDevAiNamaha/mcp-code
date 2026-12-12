<div align="center">

# ⚡ `mcp-code`

### Turn any MCP server into a composable, idiomatic Python coding interface for AI agents & developers.

[![CI](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/ci.yml/badge.svg)](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/ci.yml)
[![Docs](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/docs.yml/badge.svg)](https://vasudevainamaha.github.io/mcp-code/)
[![CodeQL](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/codeql.yml/badge.svg)](https://github.com/VasuDevAiNamaha/mcp-code/actions/workflows/codeql.yml)
[![PyPI](https://img.shields.io/pypi/v/mcp-code.svg?color=blue)](https://pypi.org/project/mcp-code/)
[![Python](https://img.shields.io/badge/python-3.10%20|%203.11%20|%203.12%20|%203.13-blue.svg)](https://pypi.org/project/mcp-code/)
[![License: MIT](https://img.shields.io/badge/License-MIT-emerald.svg)](LICENSE)

[**📖 Documentation**](https://vasudevainamaha.github.io/mcp-code/) · [**🚀 Examples**](examples/README.md) · [**📋 Changelog**](CHANGELOG.md) · [**🐛 Issues**](https://github.com/VasuDevAiNamaha/mcp-code/issues)

</div>

---

> [!IMPORTANT]
> **Built directly on the official base `mcp>=2.3` Python SDK** — zero FastMCP lock-in, zero static stub files, and zero restricted mini-languages. Agents write **100% normal Python** inside a real sandbox bridged securely to your host MCP servers.

## Why `mcp-code`?

Traditional MCP tool loops dump hundreds of JSON schemas into the prompt and bounce huge raw payloads back and forth through the LLM on every step. Existing "code mode" wrappers often trap agents inside restricted Python subsets with stringly-typed `call_tool("name", {...})` calls.

**`mcp-code` takes a library-first approach:**

| Capability | Traditional JSON Tool Loops | Restricted `call_tool()` Sandboxes | ⚡ **`mcp-code`** |
| :--- | :---: | :---: | :---: |
| **Normal Python (`open`, `pandas`, loops, async)** | ❌ | ❌ *(subset only)* | ✅ **Full Python runtime** |
| **Typed Pythonic methods (`atlassian.get_jira_ticket(...)`)** | ❌ | ❌ *(string names)* | ✅ **Live Python classes** |
| **Zero static stub files on disk** | ✅ | ✅ | ✅ **Rendered live from `list_tools()`** |
| **Zero secrets inside sandbox** | N/A | Varies | ✅ **Host Broker + bearer token** |
| **Composable pipelines (`.save_to_file`, `.parallel`, `.paginate`)** | ❌ | ❌ | ✅ **Built-in `PipelineMixin`** |
| **Automatic context-rot eviction** | ❌ | ❌ | ✅ **`ContextBudgetGuard`** |
| **Native SDK hooks (ADK, DeepAgents, LangGraph, CrewAI)** | Partial | ❌ | ✅ **Per-SDK integration classes** |

---

## Architecture

```mermaid
flowchart LR
    subgraph Host["Trusted Host Process (Your App)"]
        Reg["MCPRegistry\n(Official base `mcp` SDK\n+ OAuth / API secrets)"]
        Gate["PolicyGate & Trace\n(Budgets • Destructive block • Audit)"]
        Broker["MCPHostBroker\n(127.0.0.1 / UDS • Bearer token)"]
        Reg --- Gate --- Broker
    end

    Broker <-->|"MCP_CODE_BRIDGE_URL\nMCP_CODE_BRIDGE_TOKEN\n(zero secrets!)"| Sandbox

    subgraph Sandbox["Any Sandbox or Agent SDK Runtime"]
        Code["Normal Python Script\nfrom mcp_code import connect, ToolCaller\natlassian = connect('atlassian')"]
        Ctx["AgentContext + ContextBudgetGuard\n(Compact result -> LLM • Heavy files -> /scratch)"]
        Code --> Ctx
    end

    Broker -->|"stdio / Streamable HTTP"| MCPs["Any MCP Server\nDeepWiki · Atlassian · GitHub · Postgres · Local stdio"]
```

---

## Installation

```bash
# Core library (only depends on `mcp>=2.3` and `typing-extensions`)
pip install mcp-code
# or with uv
uv add mcp-code
```

Optional SDK extras (Python 3.11+):

```bash
pip install "mcp-code[langgraph]"    # LangChain create_agent & LangGraph StateGraph
pip install "mcp-code[deepagents]"   # LangChain DeepAgents SandboxBackendProtocol wrapper
pip install "mcp-code[google-adk]"   # Google ADK native BaseCodeExecutor & tools
pip install "mcp-code[crewai]"       # CrewAI BaseTool & Agent integration
```

---

## 2-Line Integration With Every Agent SDK

Every integration inherits from [`BaseSDKIntegration`](src/mcp_code/adapters/base.py) with **`PolicyGate.safe_default()`** (bounded calls/writes, destructive tools blocked) and **`SubprocessSandbox()`** enabled out of the box. Use `with` for short scripts, or initialize anywhere at module/app level and call `.close()` on shutdown.

<details open>
<summary><b>🦜 LangGraph &amp; LangChain <code>create_agent</code></b></summary>

```python
from langchain.agents import create_agent
from mcp_code.adapters import MCPCodeLangGraph

mcp_lg = MCPCodeLangGraph.from_config("mcp.json")
agent = create_agent(
    model="openai:gpt-4o",
    tools=mcp_lg.tools(inline_api=True),  # ToolMessage(content, artifact) or return_command=True
    system_prompt=mcp_lg.system_prompt("You are an engineering ops assistant."),
)
```

</details>

<details>
<summary><b>🤖 LangChain DeepAgents (Native <code>SandboxBackendProtocol</code> Wrapper)</b></summary>

Wraps DeepAgents' **own** sandbox (`LocalShellBackend`, Docker, Modal, E2B) so DeepAgents' built-in `write_file` + `execute` tools automatically gain live MCP access—plus a virtual read-only `/mcp/API.py` with zero stub files on disk:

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

</details>

<details>
<summary><b>✨ Google ADK (Native <code>BaseCodeExecutor</code> on <code>LlmAgent</code>)</b></summary>

```python
from google.adk.agents import LlmAgent
from mcp_code.adapters import MCPCodeADK

mcp_adk = MCPCodeADK.from_config("mcp.json")
agent = LlmAgent(
    name="ops_agent",
    model="gemini-2.5-flash",
    instruction=mcp_adk.instruction("Triage Sprint 14 blockers and correlate GitHub PRs."),
    code_executor=mcp_adk.code_executor(),  # Real ADK BaseCodeExecutor subclass!
)
```

</details>

<details>
<summary><b>🚢 CrewAI (<code>Agent</code> + Pluggable <code>Sandbox</code>)</b></summary>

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

</details>

---

## Live Python Classes for LLM Context (Zero Stub Files)

Instead of generating static `.pyi` files that go stale, `mcp-code` renders connected MCP servers live into clean Python `class` definitions—complete with `Literal[...]` enums, optional defaults, `[read-only]` / `[DESTRUCTIVE]` tags, and return field hints:

```python
# Output rendered live from https://mcp.deepwiki.com/mcp + local stdio MCP:
class Deepwiki:
    """Connected MCP server 'deepwiki' — pre-bound in scope as `deepwiki`."""

    def ask_wiki_question(self, *, repo_name: str | list[str], question: str) -> ToolResult:
        """Ask any question about a GitHub repository's codebase and get an AI-powered answer"""
        ...

    def read_wiki_structure(self, *, repo_name: str) -> ToolResult:
        """Get a list of documentation topics for a GitHub repository."""
        ...


deepwiki: Deepwiki  # pre-bound instance; call .unwrap() on ToolResult for data
```

---

## Composable `ToolCaller`, `Connector` & `Middleware`

Inside any Python script (host or sandboxed), compose MCP calls with native Python idioms:

```python
import json
from mcp_code import MCPRegistry, PolicyGate, ToolCaller

with MCPRegistry.from_config("mcp.json") as registry:
    atlassian = registry.connector("atlassian")

    # 1. Direct Pythonic call (auto-maps snake_case <-> camelCase + auto-unwraps JSON TextContent)
    ticket = atlassian.get_jira_ticket(issue_key="ENG-42").unwrap()

    # 2. Save heavy tool output straight to disk — keep LLM context clean
    res = (
        ToolCaller(atlassian)
        .retry(attempts=3)
        .save_to_file("scratch/sprint14.json")("jira_search", {"jql": "sprint = 14"})
    )
    with open(res.meta["path"]) as f:
        issues = json.load(f)

    # 3. Iterable & bounded-parallel batches
    batch = ToolCaller(
        atlassian,
        [
            ("jira_get_issue", {"issueKey": "ENG-101"}),
            ("jira_get_issue", {"issueKey": "ENG-102"}),
        ],
    ).save_to_file("scratch/batch.jsonl", format="jsonl", append=True)

    for item in batch.parallel(max_concurrency=4):
        if item.ok:
            print(item.data["summary"])

    # 4. Auto-pagination
    all_issues = [
        issue
        for page in atlassian.paginate("jira_search", {"jql": "project = ENG"})
        for issue in page.unwrap()["issues"]
    ]

    # 5. Built-in safety presets + dry-run preview
    preview = atlassian.dry_run().delete_jira_ticket(issue_key="ENG-42").unwrap()
    safe = atlassian.with_policy(PolicyGate.read_only(max_calls=30))
```

---

## Context Engineering: `AgentContext` & Auto-Eviction

Control exactly what enters the LLM prompt vs. what stays off-context on disk or in your framework's artifact store:

```python
from mcp_code import AgentContext, connect

ctx = AgentContext.current()
deepwiki, workspace = connect("deepwiki", "workspace")

# Heavy output stays on disk; LLM receives only path + byte size + schema + preview
toc = str(deepwiki.read_wiki_structure(repo_name="modelcontextprotocol/python-sdk").unwrap())
out = scratch_dir / "python_sdk_toc.txt"
out.write_text(toc, encoding="utf-8")

ctx.register_artifact("python_sdk_toc", out, summary="DeepWiki TOC for python-sdk")
ctx.set_state("toc_words", workspace.word_stats(text=toc).unwrap()["words"])
ctx.return_result({"saved": True, "path": str(out)})
```

> [!TIP]
> Even if an agent script forgets and calls `print(huge_json)`, **`ContextBudgetGuard`** automatically evicts oversized outputs to `scratch_dir` and returns a bounded head/tail preview + file path pointer.

---

## Designed for SOLID Extensibility

Every core abstraction ships an extensible base class so you can tailor `mcp-code` to your stack without forking:

| Extension Point | Base Class / Protocol | Example Use Case |
| :--- | :--- | :--- |
| Custom Connectors | `BaseBackend` / `MCPBackend` | Wrap internal OpenAPI, gRPC, or SQL services alongside MCP |
| Custom Middleware | `BaseMiddleware` / `PolicyGate` | Parquet sinks, Redis caching, RBAC policy overrides (`check()`) |
| Custom Fluent Verbs | `Connector` / `ToolCaller` | Subclasses preserve their concrete type across `.retry().save_to_file()` |
| Custom Sandboxes | `BaseSandbox` / `Sandbox` | Plug in E2B, Modal, Firecracker, or Daytona microVMs |
| Custom Class Rendering | `PythonClassRenderer` | Customize docstrings, footer hints, or render TypeScript/Rust |
| Custom Context Guard | `ContextBudgetGuard` | Override `should_evict()` with `tiktoken` token counting |
| Custom Agent SDK | `BaseSDKIntegration` | Add PydanticAI, OpenAI Agents SDK, or AutoGen in ~15 lines |

---

## Try the Examples

Examples `01`–`06` run out-of-the-box with **no API keys**—including a **live cross-MCP run** against public DeepWiki HTTP MCP (`https://mcp.deepwiki.com/mcp`) and a real local stdio MCP subprocess—and Example `07` connects a **live OpenRouter LLM** (free models supported):

```bash
uv sync --all-groups --extra langgraph
uv run python examples/01_standalone_python.py
uv run python examples/02_langgraph_agent.py
uv run python examples/03_google_adk_agent.py
uv run --extra deepagents python examples/04_deepagents_agent.py  # Real LocalShellBackend!
uv run python examples/05_crewai_agent.py
uv run python examples/06_live_deepwiki_and_stdio.py              # Live public DeepWiki + stdio MCP!
OR_API="sk-or-..." uv run python examples/07_real_llm_openrouter.py  # Live OpenRouter LLM agent!
```

See [`examples/README.md`](examples/README.md) for details.

---

## Development & Contributing

```bash
uv sync --all-groups
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest --cov
uv run --group docs mkdocs serve   # Preview documentation site locally
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## License

MIT — see [LICENSE](LICENSE).
