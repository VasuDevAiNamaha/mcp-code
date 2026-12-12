## `mcp-code` v0.1.2

Agent ergonomics release informed by live A/B benchmarking with `openai/gpt-4o-mini` across `langchain.agents.create_agent` and `deepagents.create_deep_agent`.

### Highlights

- **REPL-Style Last-Expression Capture:** Scripts ending with a bare expression (such as `deepwiki.ask_wiki_question(...)`) now automatically capture and unwrap `ToolResult` values when neither `ctx.return_result(...)` nor `print(...)` was called, eliminating silent retry loops on fast/compact LLMs.
- **Actionable Empty-Output Hint:** `ExecutionEnvelope` now returns a clear `hint` whenever a script succeeds without producing output, artifacts, or state updates.
- **Standalone API Rendering for DeepAgents:** `MCPCodeDeepAgent` now renders `/mcp/API.py` and `system_prompt()` with `standalone=True` (`from mcp_code import connect`), clarifies that remote MCP servers are not local filesystem paths, and automatically prepends the active Python environment to `PATH` during local shell execution.

### Upgrade

```bash
pip install -U mcp-code
# or with uv
uv add "mcp-code>=0.1.2"
```

### Links

- **PyPI:** https://pypi.org/project/mcp-code/0.1.2/
- **Documentation:** https://vasudevainamaha.github.io/mcp-code/
- **Full Changelog:** https://github.com/VasuDevAiNamaha/mcp-code/compare/v0.1.1...v0.1.2
