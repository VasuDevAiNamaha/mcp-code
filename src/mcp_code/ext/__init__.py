"""Optional official :class:`~mcp_code.extensions.RuntimeExtension` modules.

All extensions are lazily imported so ``mcp-code`` core stays free of heavy
optional dependencies (``duckdb``, ``pyarrow``, ``pyspark-client``, ``grpcio``).
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mcp_code.ext.duckdb import DuckDBExtension, ParquetSpillStore

_EXPORTS: dict[str, tuple[str, str]] = {
    "DuckDBExtension": ("mcp_code.ext.duckdb", "DuckDBExtension"),
    "ParquetSpillStore": ("mcp_code.ext.duckdb", "ParquetSpillStore"),
}

__all__ = ["DuckDBExtension", "ParquetSpillStore"]


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    value = getattr(importlib.import_module(mod_name), attr_name)
    globals()[name] = value
    return value
