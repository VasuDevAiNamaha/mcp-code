# `mcp-code` v0.1.1 Release Notes

`v0.1.1` hardens `mcp-code` based on real-world live LLM evaluation (`nvidia/nemotron-3.5-super-vl:free` across LangChain `create_agent`, LangChain DeepAgents `0.7`, public DeepWiki HTTP MCP, and local stdio MCP).

## What's Fixed & Improved

- **Full `deepagents>=0.7` `SandboxBackendProtocol` Compliance ([#10](https://github.com/VasuDevAiNamaha/mcp-code/pull/10), closes [#3](https://github.com/VasuDevAiNamaha/mcp-code/issues/3)):**
  - `MCPCodeSandboxBackend` now dynamically subclasses `SandboxBackendProtocol` (with zero hard dependency when `deepagents` is not installed) and explicitly implements all sync + async protocol methods (`ls`, `read`, `write`, `edit`, `delete`, `grep`, `glob`, `execute`, `upload_files`, `download_files`, `id`).
  - Virtual `/mcp/API.py` reads return proper paginated `deepagents` `ReadResult` objects when wrapping real `LocalShellBackend` instances.
- **Complete Security Audit Logging in `Trace` ([#9](https://github.com/VasuDevAiNamaha/mcp-code/pull/9), closes [#4](https://github.com/VasuDevAiNamaha/mcp-code/issues/4)):**
  - Blocked `PolicyViolation` attempts (destructive tools, call/write budgets) and inner middleware errors are now recorded in `trace.records` (`ok=False`) before re-raising, both locally and across `MCPHostBroker`.
- **Better LLM Coding Ergonomics & Artifact Auto-Detection ([#8](https://github.com/VasuDevAiNamaha/mcp-code/pull/8), closes [#5](https://github.com/VasuDevAiNamaha/mcp-code/issues/5), [#6](https://github.com/VasuDevAiNamaha/mcp-code/issues/6)):**
  - Live rendered Python classes explicitly clarify that connectors, `scratch_dir: Path`, `ToolCaller`, and `ctx` are pre-bound in scope (`DO NOT import`) and show modifier-before-call syntax (`<connector>.dry_run().<method>(...)`).
  - `AgentContext.register_artifact()` automatically resolves relative paths to absolute paths and infers `mime_type` (`.txt`, `.json`, `.jsonl`, `.md`, `.csv`, etc.).
- **Upgraded Examples & Docs ([#7](https://github.com/VasuDevAiNamaha/mcp-code/issues/7)):**
  - Real `LocalShellBackend` in `examples/04_deepagents_agent.py` + new live OpenRouter LLM example `examples/07_real_llm_openrouter.py`.

## Upgrade

```bash
pip install -U mcp-code
```
