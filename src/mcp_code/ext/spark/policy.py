"""Host-side :class:`SparkPolicyGate` inspecting Spark Connect Protobuf plans & Arrow streams.

Operates strictly on the host inside :class:`~mcp_code.ext.spark.proxy.SparkConnectProxy`,
making it unbypassable from untrusted sandbox Python code.
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

__all__ = ["SparkPolicyGate"]

_WRITE_COMMANDS: frozenset[str] = frozenset(
    {
        "write_operation",
        "write_operation_v2",
        "write_stream_operation_start",
        "merge_into_table_command",
        "checkpoint_command",
        "execute_external_command",
        "pipeline_command",
        "streaming_query_command",
        "streaming_query_manager_command",
    }
)

_UDF_COMMANDS: frozenset[str] = frozenset(
    {
        "register_function",
        "register_table_function",
        "register_data_source",
    }
)

_UDF_RELATIONS: frozenset[str] = frozenset(
    {
        "map_partitions",
        "group_map",
        "co_group_map",
        "apply_in_pandas_with_state",
        "common_inline_user_defined_table_function",
        "common_inline_user_defined_data_source",
    }
)

_SQL_MUTATING_FIRST_WORDS: frozenset[str] = frozenset(
    {
        "INSERT",
        "UPDATE",
        "DELETE",
        "MERGE",
        "DROP",
        "CREATE",
        "ALTER",
        "TRUNCATE",
        "REPLACE",
        "GRANT",
        "REVOKE",
        "COPY",
        "VACUUM",
        "OPTIMIZE",
        "RESTORE",
        "CALL",
        "SET",
        "RESET",
        "ADD",
        "CLEAR",
        "REFRESH",
        "REPAIR",
        "MSCK",
        "LOAD",
        "UNLOAD",
    }
)

_SQL_COMMENT_RE = re.compile(r"^\s*(?:--[^\n]*\n|/\*.*?\*/\s*)*", re.DOTALL)
_SQL_FIRST_WORD_RE = re.compile(r"^\s*([A-Za-z_]+)")


def _extract_sql_verb(sql_text: str) -> str:
    stripped = _SQL_COMMENT_RE.sub("", sql_text or "").strip()
    match = _SQL_FIRST_WORD_RE.match(stripped)
    return match.group(1).upper() if match else ""


def _matches_any(value: str, patterns: frozenset[str]) -> bool:
    low = value.strip().lower()
    for pat in patterns:
        pat_low = pat.strip().lower()
        if low == pat_low or fnmatch.fnmatchcase(low, pat_low):
            return True
    return False


def _is_protobuf_message(obj: Any) -> bool:
    return hasattr(obj, "DESCRIPTOR") and hasattr(obj, "ListFields")


@dataclass
class SparkPolicyGate:
    """Safe-by-default host policy gate for Spark Connect plans and Arrow streams.

    Defaults:
    * ``read_only=True`` - blocks write operations, DDL/DML SQL, and merges.
    * ``allow_udfs=False`` - blocks Python/Scala UDF registration and inline UDFs
      (prevents both 10-100x serialization slowdowns and executor sandbox escape).
    * ``allow_cross_joins=False`` - blocks cartesian cross joins.
    * ``allow_compressed_plans=False`` - prevents bypassing plan inspection via
      Spark 4.x compressed plan payloads.
    * ``max_collect_rows=10_000`` / ``max_collect_bytes=10 MiB`` - stops driver OOM.
    * ``cancel_on_timeout=True`` - sends ``InterruptRequest`` on sandbox timeout.
    """

    read_only: bool = True
    allow_udfs: bool = False
    allow_cross_joins: bool = False
    allow_compressed_plans: bool = False
    allow_tables: Iterable[str] | None = None
    deny_tables: Iterable[str] = ()
    allow_paths: Iterable[str] | None = None
    deny_paths: Iterable[str] = ()
    max_collect_rows: int | None = 10_000
    max_collect_bytes: int | None = 10 * 1024 * 1024
    on_collect_overflow: Literal["raise", "spill"] = "raise"
    cancel_on_timeout: bool = True
    max_plans: int | None = 100

    def __post_init__(self) -> None:
        self._allow_tables = frozenset(self.allow_tables) if self.allow_tables is not None else None
        self._deny_tables = frozenset(self.deny_tables)
        self._allow_paths = frozenset(self.allow_paths) if self.allow_paths is not None else None
        self._deny_paths = frozenset(self.deny_paths)

    @classmethod
    def safe_read_only(
        cls,
        *,
        allow_tables: Iterable[str] | None = None,
        deny_tables: Iterable[str] = (),
        max_collect_rows: int = 10_000,
    ) -> SparkPolicyGate:
        """Enterprise read-only preset with bounded collect ceiling and UDF blocking."""
        return cls(
            read_only=True,
            allow_udfs=False,
            allow_cross_joins=False,
            allow_tables=allow_tables,
            deny_tables=deny_tables,
            max_collect_rows=max_collect_rows,
        )

    def check_sql(self, sql_text: str) -> str | None:
        """Check raw SQL string against read-only rules."""
        if not self.read_only:
            return None
        verb = _extract_sql_verb(sql_text)
        if verb in _SQL_MUTATING_FIRST_WORDS:
            return f"SQL statement starting with {verb!r} is blocked (read_only=True)"
        return None

    def check_table(self, table_name: str) -> str | None:
        """Validate a catalog table identifier against allow/deny glob patterns."""
        if self._deny_tables and _matches_any(table_name, self._deny_tables):
            return f"table {table_name!r} is denied by SparkPolicyGate"
        if self._allow_tables is not None and not _matches_any(table_name, self._allow_tables):
            return f"table {table_name!r} is not in SparkPolicyGate.allow_tables"
        return None

    def check_path(self, path_str: str) -> str | None:
        """Validate a DataSource path URI against allow/deny glob patterns."""
        if self._deny_paths and _matches_any(path_str, self._deny_paths):
            return f"path {path_str!r} is denied by SparkPolicyGate"
        if self._allow_paths is not None and not _matches_any(path_str, self._allow_paths):
            return f"path {path_str!r} is not in SparkPolicyGate.allow_paths"
        return None

    def check_plan(self, plan: Any) -> str | None:
        """Recursively inspect a Spark Connect Protobuf ``Plan``.

        Returns a human-readable denial reason, or ``None`` if the plan is allowed.
        """
        if plan is None or not _is_protobuf_message(plan):
            return None

        op_type = plan.WhichOneof("op_type")
        if op_type == "compressed_operation" and not self.allow_compressed_plans:
            return (
                "compressed Spark Connect plans are blocked by SparkPolicyGate "
                "(disable spark.connect.session.planCompression.threshold or allow explicitly)"
            )

        if op_type == "command":
            reason = self._check_command(plan.command)
            if reason is not None:
                return reason

        # Recursively inspect every nested Relation, Expression, Read, and Join.
        return self._walk_message(plan)

    def _check_command(self, cmd: Any) -> str | None:
        cmd_type = cmd.WhichOneof("command_type")
        if cmd_type is None:
            return None
        if not self.allow_udfs and cmd_type in _UDF_COMMANDS:
            return f"Spark UDF command {cmd_type!r} is blocked (allow_udfs=False)"
        if self.read_only and cmd_type in _WRITE_COMMANDS:
            return f"Spark write/mutating command {cmd_type!r} is blocked (read_only=True)"
        if cmd_type == "sql_command":
            sql_text = getattr(cmd.sql_command, "sql", "")
            reason = self.check_sql(sql_text)
            if reason is not None:
                return reason
        return None

    def _walk_message(self, msg: Any) -> str | None:
        desc_name = msg.DESCRIPTOR.name

        if desc_name == "Relation":
            rel_type = msg.WhichOneof("rel_type")
            if not self.allow_udfs and rel_type in _UDF_RELATIONS:
                return f"Spark UDF relation {rel_type!r} is blocked (allow_udfs=False)"
            if rel_type == "sql":
                sql_query = getattr(msg.sql, "query", "")
                reason = self.check_sql(sql_query)
                if reason is not None:
                    return reason
            elif rel_type == "read":
                reason = self._check_read(msg.read)
                if reason is not None:
                    return reason
            elif rel_type == "join":
                reason = self._check_join(msg.join)
                if reason is not None:
                    return reason

        elif desc_name == "CommonInlineUserDefinedFunction" and not self.allow_udfs:
            fn_name = getattr(msg, "function_name", "udf")
            return f"inline Spark UDF {fn_name!r} is blocked (allow_udfs=False)"

        for field_desc, value in msg.ListFields():
            if field_desc.type != field_desc.TYPE_MESSAGE:
                continue
            if _is_protobuf_message(value):
                reason = self._walk_message(value)
                if reason is not None:
                    return reason
            elif hasattr(value, "values"):
                for item in value.values():
                    if _is_protobuf_message(item):
                        reason = self._walk_message(item)
                        if reason is not None:
                            return reason
            else:
                for item in value:
                    if _is_protobuf_message(item):
                        reason = self._walk_message(item)
                        if reason is not None:
                            return reason
        return None

    def _check_read(self, read_msg: Any) -> str | None:
        read_type = read_msg.WhichOneof("read_type")
        if read_type == "named_table":
            table_id = getattr(read_msg.named_table, "unparsed_identifier", "")
            if table_id:
                return self.check_table(table_id)
        elif read_type == "data_source":
            for path_str in getattr(read_msg.data_source, "paths", ()):
                reason = self.check_path(str(path_str))
                if reason is not None:
                    return reason
        return None

    def _check_join(self, join_msg: Any) -> str | None:
        if self.allow_cross_joins:
            return None
        # Spark Connect JoinType enum: JOIN_TYPE_CROSS == 6
        join_type = getattr(join_msg, "join_type", 0)
        type_enum = join_msg.DESCRIPTOR.enum_types_by_name.get("JoinType")
        cross_val = 6
        if type_enum is not None and "JOIN_TYPE_CROSS" in type_enum.values_by_name:
            cross_val = type_enum.values_by_name["JOIN_TYPE_CROSS"].number
        if join_type == cross_val:
            return "Spark CROSS JOIN is blocked by SparkPolicyGate (allow_cross_joins=False)"
        has_cond = join_msg.HasField("join_condition")
        has_using = len(getattr(join_msg, "using_columns", ())) > 0
        if not has_cond and not has_using:
            return (
                "Spark join without ON condition or USING columns (implicit cartesian join) "
                "is blocked by SparkPolicyGate (allow_cross_joins=False)"
            )
        return None

    def check_arrow_collect(
        self,
        *,
        total_rows: int,
        total_bytes: int,
    ) -> str | None:
        """Validate cumulative rows & bytes collected from ``ExecutePlanResponse.arrow_batch``."""
        if self.max_collect_rows is not None and total_rows > self.max_collect_rows:
            return (
                f"Spark collect result exceeded max_collect_rows ({total_rows:,} > "
                f"{self.max_collect_rows:,}). Aggregate, filter, or call .limit() first."
            )
        if self.max_collect_bytes is not None and total_bytes > self.max_collect_bytes:
            return (
                f"Spark collect result exceeded max_collect_bytes ({total_bytes:,} > "
                f"{self.max_collect_bytes:,} bytes). Aggregate, filter, or write to storage."
            )
        return None
