"""Zero-JVM, zero-secret Spark Connect extension package for ``mcp-code``."""

from __future__ import annotations

from mcp_code.ext.spark.extension import SparkExtension, build_proxy_spark_session
from mcp_code.ext.spark.policy import SparkPolicyGate
from mcp_code.ext.spark.proxy import (
    ENV_SPARK_PROXY_TARGET,
    ENV_SPARK_PROXY_TOKEN,
    SparkConnectProxy,
)
from mcp_code.ext.spark.staging import (
    DEFAULT_LOCAL_FALLBACK_MAX_BYTES,
    RemoteStageSpillStore,
    load_spark_handle,
)

__all__ = [
    "DEFAULT_LOCAL_FALLBACK_MAX_BYTES",
    "ENV_SPARK_PROXY_TARGET",
    "ENV_SPARK_PROXY_TOKEN",
    "RemoteStageSpillStore",
    "SparkConnectProxy",
    "SparkExtension",
    "SparkPolicyGate",
    "build_proxy_spark_session",
    "load_spark_handle",
]
