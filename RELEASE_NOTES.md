## `mcp-code` v0.1.3

At-scale agent DX, MCP 2.3 typed `ToolResult[T]` schema rendering, host-side read caching, zero-secret authentication architecture docs, and the reproducible `S1`–`S5` scale benchmark suite ([Issue #16](https://github.com/VasuDevAiNamaha/mcp-code/issues/16)).

### Headline Benchmark Impact (`S1`–`S5` At-Scale Suite)

- **-99.13% fewer total tokens (114.9× reduction)** and **2.02× faster** than raw MCP + a standalone `run_python` sandbox (`91,758` vs. `10,538,711` tokens across 17 MB SQLite + 12-page OAuth API + 2.30 MB JSONL, `5/5` pass rate, `100%` first-try script success).
- **-10.4% fewer tokens and -3 LLM turns** vs. `mcp-code v0.1.2` (up to **-33.3%** on `S4` 2.30 MB JSONL) thanks to typed `ToolResult[T]` rendering.

### Highlights

- **Spec-Compliant MCP 2.3 `ToolResult[T]` & `outputSchema` Rendering:** Generic `ToolResult[T]` (PEP 696 `default=Any`), full preservation of MCP 2.3 `ResourceLink` (`meta["resources"]`) and binary attachments (`ImageContent`, `AudioContent`, `BlobResourceContents` in `meta["attachments"]`), and unwrapped `outputSchema` return annotations (`ToolResult[str]`, `ToolResult[list[dict[str, Any]]]`, nested field shapes) in `PythonClassRenderer`.
- **Host-Side `CacheMiddleware`:** Session-scoped LRU + TTL read-only tool cache (`cache=True` by default on SDK adapters) with automatic per-server invalidation on writes.
- **Automatic API Prompt Deduplication:** Calling `tools()` and `system_prompt()` / `backstory()` / `instruction()` in either order never duplicates the rendered API block across LangGraph, CrewAI, and Google ADK.
- **Windows Virtual-Path Normalization (`MCPCodeDeepAgent`):** Automatically rewrites existing workspace virtual paths (`/script.py` → `script.py`) on Windows local shells while keeping CLI flags (`/c`, `/s`) and URLs intact.
- **Expanded Docs, Auth Architecture & Examples:** New [Authentication & Zero-Secret Security](https://vasudevainamaha.github.io/mcp-code/guides/authentication/) and [Best Practices & Lessons Learned](https://vasudevainamaha.github.io/mcp-code/guides/best-practices/) guides, runnable `examples/08_authenticated_mcp_oauth.py`, and reproducible `examples/scale_benchmark/` replacing legacy `examples/agents_poc/`.

### Upgrade

```bash
pip install -U mcp-code
# or with uv
uv add "mcp-code>=0.1.3"
```

### Links

- **PyPI:** https://pypi.org/project/mcp-code/0.1.3/
- **Documentation:** https://vasudevainamaha.github.io/mcp-code/
- **Full Changelog:** https://github.com/VasuDevAiNamaha/mcp-code/compare/v0.1.2...v0.1.3
