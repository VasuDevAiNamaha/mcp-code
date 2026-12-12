# Agent SDK Integrations

Every SDK integration inherits from `BaseSDKIntegration`, giving you:

- 1-line `from_config("mcp.json")` with `SubprocessSandbox()` + `PolicyGate.safe_default()`
- Live Python class rendering (`render_api()`) for LLM prompts
- Host-side `trace` audit log and `broker_env()`
- Works both with and without `with` (lazy persistent broker + `weakref.finalize` cleanup)

---

## LangGraph & LangChain `create_agent`

```python
from langchain.agents import create_agent
from mcp_code.adapters import MCPCodeLangGraph

mcp_lg = MCPCodeLangGraph.from_config("mcp.json")
agent = create_agent(
    model="openai:gpt-4o",
    tools=mcp_lg.tools(inline_api=True),  # Embeds the rendered Python API in run_mcp_code
    system_prompt="You are an engineering ops assistant.",
)
```

- **Avoid duplicating the rendered API:** When `inline_api=True` (the default), the live Python API is already embedded inside the `run_mcp_code` tool description — pass your normal `system_prompt` instead of `mcp_lg.system_prompt(...)` to avoid sending the API block twice on every turn.
- `return_command=False` *(default)*: uses `response_format="content_and_artifact"` so `ToolMessage.content` stays tiny while `ToolMessage.artifact` holds off-context files and the execution trace.
- `return_command=True`: returns a LangGraph `Command(update=..., goto=...)`, automatically routing `ctx.set_control("approval_required", ...)` to your `human_review` node.

---

## LangChain DeepAgents

Instead of duplicating DeepAgents' shell tool, `MCPCodeDeepAgent.wrap_backend(...)` wraps DeepAgents' **own** `SandboxBackendProtocol` (`LocalShellBackend`, Docker, Modal, E2B, Daytona):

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

- `MCPCodeSandboxBackend` dynamically subclasses `deepagents.backends.protocol.SandboxBackendProtocol` (when `deepagents` is installed) and delegates all sync + async protocol methods (`ls`, `read`, `write`, `edit`, `delete`, `grep`, `glob`, `execute`, `upload_files`, `download_files`, `id`).
- DeepAgents uses its native `write_file` + `execute` tools; `from mcp_code import connect` inside the sandbox transparently calls your host MCP servers.
- Reading `/mcp/API.py` returns a paginated `ReadResult` containing the live rendered Python classes on demand.
- If you use DeepAgents with a non-shell `StateBackend`, fall back to `mcp_da.tools(inline_api=True)`.

---

## Google ADK

Plug directly into `LlmAgent`'s native `BaseCodeExecutor` **or** use ADK function tools:

=== "Native BaseCodeExecutor (Recommended)"

    ```python
    from google.adk.agents import LlmAgent
    from mcp_code.adapters import MCPCodeADK

    mcp_adk = MCPCodeADK.from_config("mcp.json")
    agent = LlmAgent(
        name="ops_agent",
        model="gemini-2.5-flash",
        instruction=mcp_adk.instruction("Triage Sprint 14 blockers."),
        code_executor=mcp_adk.code_executor(),
    )
    ```

=== "ADK Function Tools"

    ```python
    agent = LlmAgent(
        name="ops_agent",
        model="gemini-2.5-flash",
        tools=mcp_adk.tools(inline_api=True),
    )
    ```

Both modes automatically sync `ctx.set_state(...)` into ADK's `session.state` and register artifacts with ADK's artifact system.

---

## CrewAI

```python
from crewai import Agent, Crew, Process, Task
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

## Building Your Own SDK Integration (~15 Lines)

Subclass `BaseSDKIntegration` to integrate PydanticAI, OpenAI Agents SDK, AutoGen, or any custom loop:

```python
from mcp_code.adapters import BaseSDKIntegration


class MCPCodePydanticAI(BaseSDKIntegration):
    def system_prompt(self, base: str = "") -> str:
        return self.build_prompt(base, "Write Python using these connected MCP classes:")

    def run_tool(self, code: str) -> str:
        return self.run(code).to_llm_text()
```
