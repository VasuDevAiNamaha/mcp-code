"""Pluggable :class:`RuntimeExtension` lifecycle, sandbox hooks, and safe config discovery.

Extensions allow optional official modules (e.g. ``mcp_code.ext.duckdb``,
``mcp_code.ext.spark``) and third-party enterprise packages to plug into
:class:`~mcp_code.runner.ScriptRunner` without adding dependencies to core.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping, Sequence
from importlib.metadata import entry_points
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from mcp_code.backend.config import expand_env
from mcp_code.errors import ConfigError

if TYPE_CHECKING:
    from typing_extensions import Self

    from mcp_code.backend.base import MCPBackend
    from mcp_code.context import ArtifactInspector
    from mcp_code.middleware import FileWriter, Middleware
    from mcp_code.sandbox import Sandbox
    from mcp_code.types import ToolCallRecord

__all__ = [
    "ENTRY_POINT_GROUP",
    "BaseRuntimeExtension",
    "RuntimeExtension",
    "discover_extension_factories",
    "load_extension",
    "load_extensions_from_config",
]

ENTRY_POINT_GROUP = "mcp_code.extensions"


@runtime_checkable
class RuntimeExtension(Protocol):
    """Full-lifecycle plug-in contract for :class:`~mcp_code.runner.ScriptRunner`."""

    name: str

    def validate_sandbox(self, sandbox: Sandbox) -> None:
        """Fail fast at startup if this extension is incompatible with ``sandbox``."""

    def start(self, *, scratch_dir: Path) -> None:
        """Start host-side resources (proxies, engines, stores) for this extension."""

    def stop(self) -> None:
        """Tear down host-side resources cleanly."""

    def middlewares(self) -> Sequence[Middleware]:
        """Host-side MCP middlewares contributed to :class:`~mcp_code.broker.MCPHostBroker`."""

    def backends(self) -> Sequence[MCPBackend]:
        """Optional virtual/catalog :class:`~mcp_code.backend.base.MCPBackend`s to register."""

    def unix_sockets(self) -> Mapping[Path, str]:
        """Host-to-container Unix socket mounts (``{host_sock: container_sock_path}``)."""

    def sandbox_env(
        self,
        *,
        run_id: str,
        host_override: str | None = None,
        unix_socket_overrides: Mapping[Path, str] | None = None,
    ) -> Mapping[str, str]:
        """Non-secret environment variables injected into the sandbox for ``run_id``."""

    def prelude_lines(self, scratch_dir: Path) -> Sequence[str]:
        """Python prelude lines executed before agent code in Python-import sandboxes."""

    def in_process_globals(self, *, run_id: str, scratch_dir: Path) -> Mapping[str, Any]:
        """Pre-bound Python objects injected into :class:`~mcp_code.sandbox.InProcessSandbox`."""

    def monty_functions(
        self,
        *,
        run_id: str,
        scratch_dir: Path,
    ) -> Mapping[str, Callable[..., Any]]:
        """Host callback functions exposed to :class:`~mcp_code.sandbox.MontySandbox`."""

    def allowed_handle_schemes(self) -> Sequence[str]:
        """URI schemes allowed in ``ctx.register_handle()`` (e.g. ``'s3'``, ``'uc'``)."""

    def artifact_inspectors(self) -> Mapping[str, ArtifactInspector]:
        """Custom artifact inspectors keyed by suffix (``'.parquet'``) or MIME type."""

    def file_writers(self) -> Mapping[str, FileWriter]:
        """Custom :class:`~mcp_code.middleware.FileSink` writers keyed by format name."""

    def prompt_docs(self) -> str:
        """Concise usage & policy instructions appended to agent system prompts."""

    def on_run_end(self, *, run_id: str, timed_out: bool) -> Sequence[ToolCallRecord]:
        """Post-run cleanup (e.g. cancel timed-out jobs) and extra audit trace records."""


class BaseRuntimeExtension:
    """Ergonomic base class with safe no-op defaults for custom :class:`RuntimeExtension`s."""

    name: str = "custom"

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> Self:
        """Instantiate this extension from a host-expanded configuration mapping."""
        return cls(**dict(config))

    def validate_sandbox(self, sandbox: Sandbox) -> None:
        return None

    def start(self, *, scratch_dir: Path) -> None:
        return None

    def stop(self) -> None:
        return None

    def middlewares(self) -> Sequence[Middleware]:
        return ()

    def backends(self) -> Sequence[MCPBackend]:
        return ()

    def unix_sockets(self) -> Mapping[Path, str]:
        return {}

    def sandbox_env(
        self,
        *,
        run_id: str,
        host_override: str | None = None,
        unix_socket_overrides: Mapping[Path, str] | None = None,
    ) -> Mapping[str, str]:
        return {}

    def prelude_lines(self, scratch_dir: Path) -> Sequence[str]:
        return ()

    def in_process_globals(self, *, run_id: str, scratch_dir: Path) -> Mapping[str, Any]:
        return {}

    def monty_functions(
        self,
        *,
        run_id: str,
        scratch_dir: Path,
    ) -> Mapping[str, Callable[..., Any]]:
        return {}

    def allowed_handle_schemes(self) -> Sequence[str]:
        return ()

    def artifact_inspectors(self) -> Mapping[str, ArtifactInspector]:
        return {}

    def file_writers(self) -> Mapping[str, FileWriter]:
        return {}

    def prompt_docs(self) -> str:
        return ""

    def on_run_end(self, *, run_id: str, timed_out: bool) -> Sequence[ToolCallRecord]:
        return ()


def discover_extension_factories() -> dict[str, Any]:
    """Discover installed extension factories registered under ``mcp_code.extensions``."""
    found: dict[str, Any] = {}
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        found[ep.name] = ep
    return found


def load_extension(
    name: str,
    config: Mapping[str, Any] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    factories: Mapping[str, Any] | None = None,
) -> RuntimeExtension:
    """Instantiate a registered extension by entry-point ``name`` with host-side env expansion.

    Security: only resolves names registered in Python ``entry_points(group='mcp_code.extensions')``
    (or an explicit in-memory ``factories`` mapping), never arbitrary module import paths from JSON.
    """
    resolved_factories = (
        dict(factories) if factories is not None else discover_extension_factories()
    )
    if name not in resolved_factories:
        available = ", ".join(sorted(resolved_factories)) or "(none installed)"
        raise ConfigError(
            f"Unknown runtime extension {name!r}. "
            f"Registered '{ENTRY_POINT_GROUP}' entry points: {available}."
        )
    raw_factory = resolved_factories[name]
    factory = raw_factory.load() if hasattr(raw_factory, "load") else raw_factory
    expanded_cfg: dict[str, Any] = expand_env(dict(config), env=env) if config else {}
    expanded_cfg.pop("disabled", None)

    if hasattr(factory, "from_config") and callable(factory.from_config):
        ext = factory.from_config(expanded_cfg)
    else:
        ext = factory(**expanded_cfg)
    if not isinstance(ext, RuntimeExtension):
        raise ConfigError(
            f"Extension factory {name!r} returned {type(ext).__name__}, "
            "which does not satisfy RuntimeExtension"
        )
    return ext


def load_extensions_from_config(
    source: str | os.PathLike[str] | Mapping[str, Any],
    *,
    env: Mapping[str, str] | None = None,
    factories: Mapping[str, Any] | None = None,
) -> list[RuntimeExtension]:
    """Load optional ``"extensions"`` entries from an ``mcp.json`` file or dict."""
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

    raw_exts = data.get("extensions") if isinstance(data, dict) else None
    if raw_exts is None:
        return []
    if not isinstance(raw_exts, Mapping):
        raise ConfigError("Config 'extensions' must be a JSON object mapping name -> options")

    loaded: list[RuntimeExtension] = []
    for ext_name, ext_cfg in raw_exts.items():
        if not isinstance(ext_cfg, Mapping):
            raise ConfigError(f"Extension {ext_name!r}: configuration must be a JSON object")
        if ext_cfg.get("disabled"):
            continue
        loaded.append(load_extension(str(ext_name), ext_cfg, env=env, factories=factories))
    return loaded
