"""Load MCP server definitions from ``mcp.json``-style configuration.

Supported shape (the de-facto format used by Claude Desktop, Cursor, VS Code,
Antigravity, ...)::

    {
      "mcpServers": {
        "github": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"],
                   "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "${GITHUB_TOKEN}"}},
        "atlassian": {"url": "https://mcp.example.com/mcp",
                      "headers": {"Authorization": "Bearer ${ATLASSIAN_TOKEN}"}}
      }
    }

``${VAR}`` and ``${VAR:-default}`` placeholders are expanded from the environment.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from mcp_code._env import build_clean_env
from mcp_code.errors import ConfigError

_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def expand_env(value: Any, env: Mapping[str, str] | None = None) -> Any:
    """Recursively expand ``${VAR}`` / ``${VAR:-default}`` in strings."""
    env = os.environ if env is None else env
    if isinstance(value, str):

        def _sub(match: re.Match[str]) -> str:
            name, default = match.group(1), match.group(2)
            if name in env:
                return env[name]
            if default is not None:
                return default
            raise ConfigError(f"Environment variable {name!r} is not set")

        return _VAR.sub(_sub, value)
    if isinstance(value, list):
        return [expand_env(v, env) for v in value]
    if isinstance(value, dict):
        return {k: expand_env(v, env) for k, v in value.items()}
    return value


def load_config(source: str | os.PathLike[str] | Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Return ``{server_name: server_entry}`` from a path or an already-parsed dict."""
    if isinstance(source, Mapping):
        data: Any = dict(source)
    else:
        path = Path(source)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ConfigError(f"Config file not found: {path}") from exc
        except json.JSONDecodeError as exc:
            raise ConfigError(f"Invalid JSON in {path}: {exc}") from exc

    servers = data.get("mcpServers", data.get("servers")) if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        raise ConfigError("Config must contain an object under 'mcpServers' (or 'servers')")
    out: dict[str, dict[str, Any]] = {}
    for name, entry in servers.items():
        if not isinstance(entry, dict):
            raise ConfigError(f"Server {name!r}: entry must be an object")
        if entry.get("disabled"):
            continue
        out[name] = entry
    return out


def target_from_entry(name: str, entry: Mapping[str, Any]) -> Any:
    """Build an ``mcp.Client`` target (URL transport or stdio params) for one entry."""
    entry = expand_env(dict(entry))
    if "command" in entry:
        from mcp import StdioServerParameters

        args = entry.get("args", [])
        if not isinstance(args, list):
            raise ConfigError(f"Server {name!r}: 'args' must be a list")
        env = entry.get("env")
        inherit_env = bool(entry.get("inherit_env", False))
        extra_env = {str(k): str(v) for k, v in env.items()} if isinstance(env, dict) else None
        merged_env = build_clean_env(extra=extra_env, inherit_env=inherit_env)
        return StdioServerParameters(
            command=str(entry["command"]),
            args=[str(a) for a in args],
            env=merged_env,
            cwd=entry.get("cwd"),
        )
    if "url" in entry:
        url = str(entry["url"])
        transport = entry.get("transport", entry.get("type", "streamable-http"))
        if transport in ("sse",):
            raise ConfigError(
                f"Server {name!r}: legacy SSE transport is not supported yet; "
                "use a Streamable HTTP endpoint"
            )
        headers = entry.get("headers")
        if not headers:
            return url
        from mcp.client.streamable_http import (  # type: ignore[attr-defined]
            create_mcp_http_client,
            streamable_http_client,
        )

        http_client = create_mcp_http_client(headers={str(k): str(v) for k, v in headers.items()})
        return streamable_http_client(url, http_client=http_client)
    raise ConfigError(f"Server {name!r}: entry needs either 'command' (stdio) or 'url' (HTTP)")
