# Contributing to `mcp-code`

Thanks for your interest in contributing!

## Local Setup

We use [`uv`](https://docs.astral.sh/uv/) for environment and dependency management:

```bash
git clone https://github.com/VasuDevAiNamaha/mcp-code.git
cd mcp-code
uv sync --all-groups
uv run pre-commit install
```

## Running Checks

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest --cov
```

## Guidelines

- Keep core dependencies minimal — optional integrations (LangGraph, Google ADK, Docker, etc.) belong behind optional extras.
- Test against a real in-process `mcp.server.mcpserver.MCPServer` whenever possible instead of mocking MCP internals.
- Keep `src/mcp_code` clean under `mypy --strict`.
- Update `CHANGELOG.md` under **Unreleased** for user-facing changes.
