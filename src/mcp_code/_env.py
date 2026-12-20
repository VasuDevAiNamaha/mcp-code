"""Centralized security & trust-boundary helpers for environment and path hygiene.

Single source of truth used by ``SubprocessSandbox``, ``DockerSandbox``,
``ScriptRunner``, ``AgentContext``, ``MCPCodeSandboxBackend``, ``MCPCodeADK``,
and ``target_from_entry`` so secrets never leak into sandboxes and sandbox-written
paths can never escape ``scratch_dir``.
"""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Iterable, Mapping
from pathlib import Path

__all__ = [
    "DEFAULT_ENV_ALLOWLIST",
    "ENV_RUN_ID",
    "build_clean_env",
    "resolve_contained_path",
    "validate_env_key",
    "write_env_file",
]

ENV_RUN_ID = "MCP_CODE_RUN_ID"

_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Minimal cross-platform runtime environment required for Python (DLL loading,
# sockets, TLS certs, locale, tempfile, venv/editable imports) with ZERO secrets.
# Explicitly excludes MCP_CODE_CONFIG and any API keys / OAuth / cloud tokens.
_POSIX_ALLOWLIST: frozenset[str] = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TERM",
        "TMPDIR",
        "TZ",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "PYTHONPATH",
        "VIRTUAL_ENV",
        "PYTHONUTF8",
        "PYTHONIOENCODING",
        "PYTHONNOUSERSITE",
    }
)

_WINDOWS_ALLOWLIST: frozenset[str] = frozenset(
    {
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "LOCALAPPDATA",
        "APPDATA",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
        "OS",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "COMMONPROGRAMFILES",
    }
)

DEFAULT_ENV_ALLOWLIST: frozenset[str] = _POSIX_ALLOWLIST | _WINDOWS_ALLOWLIST


def validate_env_key(key: str) -> str:
    """Validate that ``key`` is a safe POSIX/Windows environment variable name."""
    if not _ENV_KEY_RE.match(key):
        raise ValueError(f"Unsafe environment variable name: {key!r}")
    return key


def build_clean_env(
    *,
    allowlist: Iterable[str] | None = None,
    extra: Mapping[str, str] | None = None,
    inherit_env: bool = False,
    source_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Construct a sanitized child environment dictionary.

    When ``inherit_env=False`` (default), copies only keys in ``allowlist``
    (defaulting to :data:`DEFAULT_ENV_ALLOWLIST`) using case-insensitive matching
    on Windows, then layers ``extra`` on top.
    """
    src = os.environ if source_env is None else source_env
    if inherit_env:
        out = dict(src)
    else:
        allowed = DEFAULT_ENV_ALLOWLIST if allowlist is None else frozenset(allowlist)
        if os.name == "nt":
            allowed_upper = {k.upper() for k in allowed}
            out = {k: v for k, v in src.items() if k.upper() in allowed_upper}
        else:
            out = {k: v for k, v in src.items() if k in allowed}
    if extra:
        out.update(extra)
    return out


def resolve_contained_path(
    raw_path: str | Path,
    root: Path,
    *,
    container_prefix: str | None = None,
) -> Path:
    """Resolve ``raw_path`` and verify it stays strictly inside ``root``.

    * If ``container_prefix`` is set (e.g. ``"/scratch"`` for ``DockerSandbox``),
      paths starting with that POSIX prefix are remapped under ``root`` first.
    * Resolves ``..`` segments AND symlinks so symlink escapes fail closed.
    * Raises ``ValueError`` if the resolved path is outside ``root``.
    """
    root_resolved = root.resolve()
    raw_str = str(raw_path)

    candidate: Path
    if container_prefix:
        prefix = container_prefix.rstrip("/")
        norm = raw_str.replace("\\", "/")
        if norm == prefix:
            candidate = root_resolved
        elif norm.startswith(prefix + "/"):
            rel = norm[len(prefix) + 1 :]
            candidate = root_resolved / Path(rel)
        else:
            candidate = Path(raw_path)
    else:
        p = Path(raw_path)
        candidate = p if p.is_absolute() else (root_resolved / p)

    resolved = candidate.resolve(strict=False)
    try:
        resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError(
            f"Path {raw_str!r} resolves to {str(resolved)!r}, outside allowed root "
            f"{str(root_resolved)!r}"
        ) from exc
    return resolved


def write_env_file(path: Path, env: Mapping[str, str]) -> Path:
    """Write ``KEY=VALUE`` lines to ``path`` with owner-only permissions (0600 on POSIX).

    Rejects values containing newlines so a value cannot smuggle extra env entries
    into ``docker run --env-file``.
    """
    lines: list[str] = []
    for k, v in env.items():
        validate_env_key(k)
        if "\n" in v or "\r" in v:
            raise ValueError(f"Environment variable {k!r} contains disallowed newline characters")
        lines.append(f"{k}={v}")

    path.parent.mkdir(parents=True, exist_ok=True)
    content = "\n".join(lines) + ("\n" if lines else "")
    if os.name != "nt":
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
        try:
            os.write(fd, content.encode("utf-8"))
        finally:
            os.close(fd)
    else:
        path.write_text(content, encoding="utf-8")
    return path
