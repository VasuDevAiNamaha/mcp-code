"""Optional official :class:`~mcp_code.extensions.RuntimeExtension` modules.

All extensions are lazily imported so ``mcp-code`` core stays free of heavy
optional dependencies (``duckdb``, ``pyarrow``, ``pyspark-client``, ``grpcio``).
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mcp_code.ext.duckdb import DuckDBExtension, ParquetSpillStore
    from mcp_code.ext.spark import (
        RemoteStageSpillStore,
        SparkConnectProxy,
        SparkExtension,
        SparkPolicyGate,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "DuckDBExtension": ("mcp_code.ext.duckdb", "DuckDBExtension"),
    "ParquetSpillStore": ("mcp_code.ext.duckdb", "ParquetSpillStore"),
    "SparkExtension": ("mcp_code.ext.spark", "SparkExtension"),
    "SparkPolicyGate": ("mcp_code.ext.spark", "SparkPolicyGate"),
    "SparkConnectProxy": ("mcp_code.ext.spark", "SparkConnectProxy"),
    "RemoteStageSpillStore": ("mcp_code.ext.spark", "RemoteStageSpillStore"),
}

__all__ = [
    "DuckDBExtension",
    "ParquetSpillStore",
    "RemoteStageSpillStore",
    "SparkConnectProxy",
    "SparkExtension",
    "SparkPolicyGate",
]


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    value = getattr(importlib.import_module(mod_name), attr_name)
    globals()[name] = value
    return value
