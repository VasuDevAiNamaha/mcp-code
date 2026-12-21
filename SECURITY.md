# Security Policy

## Supported Versions

Security fixes are released for the latest minor version of the active major release line:

| Version | Supported |
| :--- | :---: |
| `1.x` | Yes |
| `< 1.0` | No (upgrade to `1.x`) |

---

## Security Model & Trust Boundaries

`mcp-code` is designed around a **zero-secret host boundary**:

- **Host-only credentials:** MCP OAuth 2.1 tokens, Bearer headers, `httpx2.Auth` hooks, `stdio` server secrets, `${VAR}` expansions in `mcp.json`, and Databricks/EMR Spark Connect tokens remain strictly inside the trusted host process (`MCPHostBroker` / `SparkConnectProxy`).
- **Isolated sandboxes:**
  - `SubprocessSandbox` strips the child environment via `DEFAULT_ENV_ALLOWLIST` and scopes scripts to per-attempt scratch directories.
  - `DockerSandbox` drops Linux capabilities (`--cap-drop=ALL`), enforces `--security-opt=no-new-privileges:true`, `--read-only`, `--pids-limit`, non-root `--user`, mode-`0600` `--env-file`, forced timeout removal, and `--network=none` over `AF_UNIX` sockets on POSIX.
  - `MontySandbox` executes pure-Python scripts in a zero-filesystem, zero-network Rust isolate (`pydantic-monty`) with memory and recursion caps.
- **Authoritative host enforcement:** `PolicyGate`, `SparkPolicyGate`, `CacheMiddleware`, `SpillMiddleware`, `Trace`, and scratch-directory path containment (`resolve_contained_path`) run on the host and cannot be disabled by sandboxed code.

For detailed deployment guidance, see the [Authentication & Zero-Secret Security Guide](https://byvasu.github.io/mcp-code/guides/authentication/).

---

## Verifying Release Authenticity

All `mcp-code` releases are published from GitHub Actions using **PyPI Trusted Publishing (OIDC)** with automatic **PEP 740 digital attestations**, **GitHub SLSA Build Provenance**, and `SHA256SUMS.txt` checksums on GitHub Releases:

```bash
# 1. Verify PyPI PEP 740 attestation against this repository
pip install pypi-attestations
pypi-attestations verify pypi --repository https://github.com/byvasu/mcp-code pypi:mcp_code-1.0.0-py3-none-any.whl

# 2. Verify GitHub SLSA Build Provenance on a downloaded wheel or sdist
gh attestation verify mcp_code-1.0.0-py3-none-any.whl --repo byvasu/mcp-code
```

---

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities (especially sandbox escapes, credential leaks, path-traversal issues, or policy-gate bypasses).

Instead, submit a private report via GitHub Security Advisories:

- **Private Advisory:** https://github.com/byvasu/mcp-code/security/advisories/new

We aim to acknowledge reports within **48 hours** and provide a remediation timeline once reproduced.
