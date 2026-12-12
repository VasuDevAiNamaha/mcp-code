"""Example 08: Zero-secret host-side authentication with ``mcp-code``.

Demonstrates how MCP credentials (OAuth tokens, Bearer headers, ``OAuthClientProvider``,
dynamic ``httpx2.Auth``, and ``stdio`` env secrets) stay strictly on the **host** while
sandboxed agent Python code calls authenticated MCP tools transparently via
``MCPHostBroker``.

Run (no external API keys required):
    uv run python examples/08_authenticated_mcp_oauth.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from mcp import StdioServerParameters

from mcp_code import (
    CacheMiddleware,
    MCPHostBroker,
    MCPRegistry,
    PolicyGate,
    ScriptRunner,
    SubprocessSandbox,
)

SCALE_BENCH_DIR = Path(__file__).resolve().parent / "scale_benchmark"
OAUTH_SERVER = SCALE_BENCH_DIR / "servers" / "oauth_payments_mcp.py"
HOST_ONLY_SECRET = "acme_oauth_live_secret_9f8e7d6c5b4a"


def _ensure_demo_data() -> None:
    """Generate deterministic local dispute fixtures if not already built."""
    disputes_file = SCALE_BENCH_DIR / "data" / "disputes.json"
    if disputes_file.exists():
        return
    sys.path.insert(0, str(SCALE_BENCH_DIR))
    from build_data import build_all

    build_all()


def main() -> None:
    _ensure_demo_data()

    # 1. Host configures the official mcp>=2.3 StdioServerParameters with the real OAuth token.
    #    (For remote HTTP MCP servers, pass `create_mcp_http_client(headers=...)`,
    #     `create_mcp_http_client(auth=OAuthClientProvider(...))`, or custom `httpx2.Auth`
    #     into `streamable_http_client(url, http_client=...)` — see docs/guides/authentication.md.)
    payments_target = StdioServerParameters(
        command=sys.executable,
        args=[str(OAUTH_SERVER)],
        env={**os.environ, "OAUTH_ACCESS_TOKEN": HOST_ONLY_SECRET},
    )

    cache = CacheMiddleware(ttl_seconds=60.0)
    with (
        MCPRegistry().add("payments_api", payments_target) as registry,
        tempfile.TemporaryDirectory() as tmp,
        MCPHostBroker(
            registry,
            policy=PolicyGate.safe_default(max_calls=20, max_writes=5),
            cache=cache,
        ) as broker,
        ScriptRunner(
            registry,
            sandbox=SubprocessSandbox(),
            broker=broker,
            scratch_dir=Path(tmp),
            timeout_seconds=60.0,
        ) as runner,
    ):
        # Warm the host-side MCP stdio session before running sandboxed code
        registry.connector("payments_api").tools()

        # 2. Agent-written Python runs in an isolated SubprocessSandbox with a stripped env.
        #    It checks os.environ (confirming the OAuth token is NOT present), yet still
        #    paginates the authenticated payments_api MCP cleanly!
        script = """
import os

# Prove zero-secret isolation inside the sandbox:
leaked_secret = os.environ.get("OAUTH_ACCESS_TOKEN")
assert leaked_secret is None, f"Secret should NEVER exist in sandbox: {leaked_secret!r}"

# Call the OAuth-protected MCP server via the host broker (twice to show host CacheMiddleware):
page1 = payments_api.list_disputes(status="open", page_size=5).unwrap()
page1_again = payments_api.list_disputes(status="open", page_size=5)

ctx.return_result({
    "sandbox_saw_oauth_token": leaked_secret is not None,
    "open_disputes_total": page1["total"],
    "sample_ids": [d["disputeId"] for d in page1["disputes"]],
    "second_call_was_cached": bool(page1_again.meta.get("cached")),
})
"""
        envelope = runner.run(script)
        assert envelope.ok, f"Expected sandbox execution to succeed: {envelope.stderr}"
        print("=== Sandbox Execution Result ===")
        print(envelope.to_llm_text())
        print(f"\nHost CacheMiddleware stats -> hits={cache.hits}, misses={cache.misses}")
        print(f"Host Trace audit count     -> {len(broker.trace.records)} calls recorded")


if __name__ == "__main__":
    main()
