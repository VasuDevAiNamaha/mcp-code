## `mcp-code` v0.1.4

Documentation, pure icon-only brand mark, and verified middleware & caching guide release (refreshing the PyPI project page with absolute SVG asset URLs).

### Highlights

- **Pure Icon-Only Brand Mark:** New custom geometric SVG emblem (`mcp-code-icon.svg`, zero embedded text) configured across GitHub, PyPI, and MkDocs (`logo` & `favicon`).
- **Comprehensive Middleware & Caching Guide + Example 09:** Added runnable `examples/09_middleware_and_caching.py` and `docs/guides/middleware.md` covering `CacheMiddleware` (LRU+TTL, write invalidation, error bypass), `Retry`, `Transform`, `FileSink`, `DryRun`, custom `PolicyGate.check()`, `Trace`, custom `BaseMiddleware`, and onion composition order.
- **Diátaxis-Aligned Public Documentation:** Reorganized the documentation site into *Tutorials*, *How-To Guides*, *Explanation*, and *Releases*, and replaced internal benchmark shorthand with clear, public workload descriptions across `README.md` and docs.

### Upgrade

```bash
pip install -U mcp-code
# or with uv
uv add "mcp-code>=0.1.4"
```

### Links

- **PyPI:** https://pypi.org/project/mcp-code/0.1.4/
- **Documentation:** https://vasudevainamaha.github.io/mcp-code/
- **Full Changelog:** https://github.com/VasuDevAiNamaha/mcp-code/compare/v0.1.3...v0.1.4
