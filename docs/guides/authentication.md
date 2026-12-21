# Authentication & Zero-Secret Security Architecture

One of the most important questions when running code-writing AI agents against authenticated MCP servers (Atlassian, GitHub, Stripe, internal OAuth APIs, databases) is:

> **How are auth tokens attached to each MCP tool call under the hood — and can generated agent code ever read or leak those credentials?**

`mcp-code` solves this with a **Two-Hop Host-Broker Architecture** built directly on top of the official [`mcp>=2.3`](https://github.com/modelcontextprotocol/python-sdk) Python SDK.

---

## How Auth Works Under the Hood (Two-Hop Trust Boundary)

`mcp-code` **never re-implements MCP transport authentication** and **never copies MCP credentials into the execution sandbox**. Instead, authentication is split cleanly into two hops:

```mermaid
sequenceDiagram
    autonumber
    participant Agent as Sandboxed Python Script
    participant Broker as MCPHostBroker (Host)
    participant SDK as Official mcp.Client (Host)
    participant Server as MCP Server

    Note over Agent: Stripped env: MCP_CODE_BRIDGE_URL + ephemeral token only
    Agent->>Broker: POST /v1/servers/payments/call (Bearer ephemeral_token)
    Broker->>Broker: Constant-time token check, PolicyGate, CacheMiddleware, Trace
    Broker->>SDK: client.call_tool("listDisputes", args)
    Note over SDK: Official mcp 2.3 SDK attaches real auth per request
    SDK->>Server: JSON-RPC POST or stdio (Authorization Bearer REAL_OAUTH_TOKEN)
    Server-->>SDK: CallToolResult
    SDK-->>Broker: ToolResult
    Broker-->>Agent: JSON ToolResult (no auth headers)
```

### What Happens on Every Tool Call

1. **Inside the Sandbox (Hop 1):** Your agent script calls `payments_api.list_disputes(status="open").unwrap()`. Inside `SubprocessSandbox` or `DockerSandbox`, `BridgeBackend` sends an authenticated HTTP/1.1 keep-alive (or `AF_UNIX` Unix-domain socket on POSIX) JSON request to `MCPHostBroker` using only the **ephemeral per-session bridge token** (`MCP_CODE_BRIDGE_TOKEN`). On `MontySandbox`, calls cross directly into the host via bounded external callbacks with zero filesystem or network access.
   - `SubprocessSandbox` strips the child process environment down to a strict allowlist (`DEFAULT_ENV_ALLOWLIST`: `PATH`, `LANG`, `HOME`, `TEMP`, etc.). `DockerSandbox` runs with `--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, `--read-only`, `--pids-limit`, non-root `--user`, mode-`0600` `--env-file`, and `--network=none` over `AF_UNIX` on POSIX. Even if an agent runs `print(os.environ)` or tries to read `mcp.json`, **no MCP API keys, OAuth tokens, or cloud credentials exist in the sandbox**.
2. **Inside Your Host Process (Hop 2):** `MCPHostBroker` validates the bridge token using `hmac.compare_digest`, enforces `PolicyGate`, `CacheMiddleware`, and `SpillMiddleware`, logs the call in `Trace`, and delegates execution to your host-side `ClientBackend` wrapping the official `mcp.Client`.
   - **Per-request token attachment is handled natively by the official `mcp>=2.3` SDK client you configured on the host** — whether that is a static HTTP `Authorization` header, an `OAuthClientProvider` with automatic token refresh, a custom `httpx2.Auth` hook, or isolated `stdio` subprocess environment variables.
   - **Data extensions (`SparkExtension`) follow the exact same boundary:** real Databricks, EMR, or Spark Connect cluster tokens stay inside host-side `SparkConnectProxy` and are injected on the upstream gRPC channel after `SparkPolicyGate` validates every Protobuf plan.

---

## Supported Authentication Patterns (All Standard `mcp>=2.3` SDK)

Because `MCPRegistry.add(name, target)` accepts **anything `mcp.Client` accepts** (URL string, `StdioServerParameters`, any `Transport` such as `streamable_http_client(...)`, or an in-process `MCPServer`), every official MCP SDK authentication pattern works out of the box.

### 1. Remote Streamable HTTP with Static Bearer Token / API Key (`mcp.json`)

For MCP servers authenticated by a static Bearer token or API key header, declare `"headers"` in `mcp.json` using `${ENV_VAR}` placeholders:

```json
{
  "mcpServers": {
    "atlassian": {
      "url": "https://mcp.example.com/mcp",
      "headers": {
        "Authorization": "Bearer ${ATLASSIAN_API_TOKEN}",
        "X-Workspace-Id": "${ATLASSIAN_WORKSPACE:-default}"
      }
    }
  }
}
```

**Under the hood:** `target_from_entry()` in `mcp_code.backend.config` expands `${ATLASSIAN_API_TOKEN}` strictly on the host, builds `create_mcp_http_client(headers=...)`, and returns `streamable_http_client(url, http_client=http_client)`. The official `mcp` SDK attaches those headers to **every** outgoing HTTP request automatically.

### 2. Remote Streamable HTTP with OAuth 2.1 + PKCE + Automatic Token Refresh

For servers implementing the **MCP OAuth 2.1 Authorization specification** (dynamic client registration, PKCE, short-lived access tokens + refresh tokens), pass the official SDK's `OAuthClientProvider` into `create_mcp_http_client(auth=...)` and register the transport on `MCPRegistry`:

```python
from mcp.client.auth import OAuthClientProvider, TokenStorage
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
from mcp.shared.auth import OAuthClientMetadata
from pydantic import AnyUrl

from mcp_code import MCPRegistry
from mcp_code.adapters import MCPCodeLangGraph

oauth = OAuthClientProvider(
    server_url="https://mcp.payments.example.com/mcp",
    client_metadata=OAuthClientMetadata(
        client_name="acme-ops-agent",
        redirect_uris=[AnyUrl("http://localhost:3000/callback")],
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
    ),
    storage=my_token_storage,  # implements mcp.client.auth.TokenStorage
    redirect_handler=my_redirect_fn,  # opens browser / returns auth URL to user
    callback_handler=my_callback_fn,  # receives authorization code
)

http_client = create_mcp_http_client(auth=oauth)
transport = streamable_http_client(
    "https://mcp.payments.example.com/mcp",
    http_client=http_client,
)

# Register on the host — works identically with LangGraph, DeepAgents, ADK, and CrewAI!
registry = MCPRegistry().add("payments", transport)
mcp_lg = MCPCodeLangGraph(registry)
```

**How per-request tokens work here:** `OAuthClientProvider` is an `httpx2.Auth` implementation provided by the official `mcp>=2.3` SDK. On every `call_tool` HTTP request, it reads the current access token from your `TokenStorage`, injects `Authorization: Bearer <access_token>`, and if the server returns `401 Unauthorized`, transparently runs the refresh flow and retries the request — completely invisible to the sandboxed Python script.

### 3. Dynamic / Per-Request Token Injection (`httpx2.Auth`)

If your organization issues short-lived tokens from AWS STS, GCP IAM, Vault, or an internal identity service (outside MCP's interactive OAuth flow), subclass `httpx2.Auth` so every outgoing MCP HTTP request fetches a fresh token dynamically:

```python
from collections.abc import AsyncGenerator
import httpx2
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
from mcp_code import MCPRegistry


class DynamicBearerAuth(httpx2.Auth):
    def __init__(self, get_token) -> None:
        self._get_token = get_token

    async def async_auth_flow(
        self, request: httpx2.Request
    ) -> AsyncGenerator[httpx2.Request, httpx2.Response]:
        token = await self._get_token()  # e.g. cached JWT / STS token with auto-refresh
        request.headers["Authorization"] = f"Bearer {token}"
        yield request


http_client = create_mcp_http_client(auth=DynamicBearerAuth(fetch_fresh_jwt))
transport = streamable_http_client("https://internal-mcp.corp/mcp", http_client=http_client)

registry = MCPRegistry().add("internal_crm", transport)
```

### 4. Local `stdio` MCP Servers with Host-Isolated Secrets

Many MCP servers run locally over `stdio` (e.g. GitHub, Slack, Postgres, or custom internal servers) and read credentials from environment variables:

```json
{
  "mcpServers": {
    "github": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-github"],
      "env": {
        "GITHUB_PERSONAL_ACCESS_TOKEN": "${GITHUB_TOKEN}"
      }
    }
  }
}
```

Or programmatically via `StdioServerParameters`:

```python
from mcp import StdioServerParameters
from mcp_code import MCPRegistry

registry = MCPRegistry().add(
    "payments_api",
    StdioServerParameters(
        command="python",
        args=["servers/oauth_payments_mcp.py"],
        env={"OAUTH_ACCESS_TOKEN": host_oauth_token},
    ),
)
```

**Isolation guarantee:** The `stdio` MCP server process is spawned by the **host** (`MCPRegistry`), whereas agent Python scripts are spawned in a **separate sandbox process** (`SubprocessSandbox` / `DockerSandbox`) with a stripped environment. Even when `oauth_payments_mcp.py` requires `OAUTH_ACCESS_TOKEN` on every tool call, that secret never enters the agent's sandbox.

---

## Multi-Tenant & Per-User Authentication (Web Apps & SaaS)

In multi-user applications (FastAPI, Slack bots, enterprise copilots) where **User A** and **User B** hold different OAuth tokens:

1. **Create one `MCPRegistry` (and adapter instance) per user session**, wired with that user's `OAuthClientProvider` / `DynamicBearerAuth` / `TokenStorage`.
2. **Each user session gets its own `MCPHostBroker`** with a unique random 256-bit `MCP_CODE_BRIDGE_TOKEN`, its own `PolicyGate` call/write counters, and its own `CacheMiddleware` cache — preventing both cross-tenant credential leakage and cross-tenant cache pollution.
3. Call `adapter.close()` (or `await registry.aclose()`) when the user session terminates.

---

## Security Boundary Checklist

| Asset | Trusted Host Process (`MCPHostBroker` / `SparkConnectProxy`) | Agent Sandbox (`Monty` / `Docker` / `Subprocess`) |
| :--- | :---: | :---: |
| `mcp.json` & expanded `${VAR}` secrets (servers & extensions) | Present | **Never present** |
| HTTP `Authorization` headers / OAuth tokens | Present (`mcp.Client`) | **Never present** |
| `stdio` server credentials (`GITHUB_TOKEN`, etc.) | Present (MCP child only) | **Never present** (`DEFAULT_ENV_ALLOWLIST`) |
| Databricks / EMR / Spark Connect cluster tokens | Present (`SparkConnectProxy`) | **Never present** |
| `MCP_CODE_BRIDGE_URL` + ephemeral `MCP_CODE_BRIDGE_TOKEN` | Generated & verified (`hmac.compare_digest`) | Scoped to this session only |
| `PolicyGate` & `SparkPolicyGate` rules | Enforced authoritatively | Cannot be bypassed or disabled |
| `Trace` security audit log (including blocked calls) | Recorded authoritatively | Cannot be tampered with |

!!! tip "Production Isolation & Release Verification"
    - **`SubprocessSandbox`** strips environment secrets and enforces wall-clock timeouts (great for local dev and single-tenant services).
    - **`MontySandbox`** (`mcp-code[monty]`) provides zero-filesystem, zero-network pure-Python isolation with sub-millisecond startup.
    - **`DockerSandbox`** provides hardened container isolation (`--cap-drop=ALL`, `--read-only`, `--network=none` over `AF_UNIX` on POSIX) for workloads needing DuckDB, PySpark, or pandas.
    - See [`SECURITY.md`](https://github.com/byvasu/mcp-code/blob/main/SECURITY.md) for vulnerability reporting and PyPI PEP 740 / SLSA provenance verification commands.
