# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Initial package scaffolding, GitHub CI/CD workflows (lint, strict mypy, cross-OS test matrix, PyPI Trusted Publishing release, CodeQL, Dependabot).
- Core SDK built directly on the official `mcp>=2.3` Python SDK:
  - `MCPRegistry`, `ClientBackend`, and `mcp.json` config loader with `${VAR}` / `${VAR:-default}` expansion.
  - `Connector` dynamic attribute proxy with `snake_case` ↔ `camelCase` parameter mapping and smart JSON unwrapping.
  - `ToolCaller` with sync/async single calls, lazy & parallel batch iteration, and auto-pagination.
  - Composable `Middleware` pipeline: `FileSink`, `Retry`, `Transform`, `Trace`, `DryRun`, and `PolicyGate`.
  - `AgentContext`, `ExecutionEnvelope`, and `ContextBudgetGuard` for multi-channel agent loop callbacks and auto-eviction.
