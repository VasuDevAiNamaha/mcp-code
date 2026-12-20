## `mcp-code` v0.2.2

Performance, sandbox startup latency, search ranking, and cross-SDK ergonomics release.

### Highlights

- **Lazy Package Imports & Pure-Stdlib Sandbox Children:** Switched `mcp_code` and `mcp_code.backend` to PEP 562 lazy loading and decoupled `exec_script_source` into `_exec.py` so `SubprocessSandbox` and `DockerSandbox` child scripts run purely on the standard library without importing the host `mcp` SDK.
- **Auto-Progressive Discovery Default Across All SDKs:** Enabled `DEFAULT_INLINE_THRESHOLD = 30` by default on `BaseSDKIntegration` (`MCPCodeLangGraph`, `MCPCodeADK`, `MCPCodeCrewAI`, `MCPCodeDeepAgent`) with unified `_resolve_tool_mode()` logic, `inline_threshold=` on `from_config()`, concise `MontySandbox` runtime hints, and `/mcp/search` guidance for large catalogs in DeepAgents.
- **Faster Cached `BM25ToolSearcher` with Read-Only Tie-Breaking:** Added per-spec weighted token caching, `operator.itemgetter` sorting, and read-only/lookup-verb tie-breaking for stronger recall and lower latency on 100–1,000+ tool catalogs.
- **O(1) Tool Resolution, Bounded Artifact Reads & Optional `mcp-code[fast]` Extra:** Replaced linear tool scans in `Connector` and `ToolCaller` with O(1) dictionary indexes, cached `to_snake()`, bounded `AgentContext` artifact inspection to leading bytes (preventing memory spikes on large files), and added optional `orjson`/`msgspec` acceleration via `pip install "mcp-code[fast]"`.

### Upgrade

```bash
pip install -U mcp-code
# optional fast JSON codec (orjson + msgspec)
pip install "mcp-code[fast]>=0.2.2"
```

### Links

- **PyPI:** https://pypi.org/project/mcp-code/0.2.2/
- **Documentation:** https://vasudevainamaha.github.io/mcp-code/
- **Full Changelog:** https://github.com/VasuDevAiNamaha/mcp-code/compare/v0.2.1...v0.2.2
