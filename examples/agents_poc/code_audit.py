"""AST & runtime auditor for Python code written by `mcp-code` agents.

Inspects every script emitted via ``run_mcp_code`` (LangGraph) or written via
``write_file`` (DeepAgents) so we can measure whether agents naturally use
``mcp-code``'s built-in classes and idioms — or fall into anti-patterns.
"""

from __future__ import annotations

import ast
import json
from dataclasses import asdict, dataclass, field
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage

KNOWN_CONNECTORS = {"jira", "github", "ops", "deepwiki"}


@dataclass
class CodeAuditSummary:
    scripts_executed: int = 0
    syntax_valid_scripts: int = 0
    runtime_error_scripts: int = 0
    first_try_success: bool | None = None
    connectors_used: list[str] = field(default_factory=list)
    idioms_used: list[str] = field(default_factory=list)
    anti_patterns: list[str] = field(default_factory=list)
    total_code_lines: int = 0
    scripts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _audit_single_script(code: str) -> tuple[bool, set[str], set[str], set[str]]:
    """Return ``(syntax_ok, connectors, idioms, anti_patterns)`` for one Python script."""
    connectors: set[str] = set()
    idioms: set[str] = set()
    anti: set[str] = set()

    try:
        tree = ast.parse(code)
    except SyntaxError:
        anti.add("syntax_error")
        return False, connectors, idioms, anti

    if tree.body and isinstance(tree.body[-1], ast.Expr):
        last_val = tree.body[-1].value
        if not (
            isinstance(last_val, ast.Call)
            and isinstance(last_val.func, ast.Name)
            and last_val.func.id == "print"
        ):
            # Bare expression relying on REPL capture or ctx.return_result call
            if (
                isinstance(last_val, ast.Call)
                and isinstance(last_val.func, ast.Attribute)
                and last_val.func.attr == "return_result"
            ):
                pass
            else:
                anti.add("bare_trailing_expr")

    for node in ast.walk(tree):
        # Detect mistaken `import jira` / `from jira import ...`
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in KNOWN_CONNECTORS:
                    anti.add(f"imported_connector:{alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").split(".")[0]
            if mod in KNOWN_CONNECTORS:
                anti.add(f"imported_connector:{mod}")
            if node.module == "mcp_code":
                for alias in node.names:
                    if alias.name == "connect":
                        idioms.add("connect")
                    elif alias.name == "ToolCaller":
                        idioms.add("ToolCaller")

        # Detect connector usage and idioms
        if isinstance(node, ast.Name) and node.id in KNOWN_CONNECTORS:
            connectors.add(node.id)
        if isinstance(node, ast.Name) and node.id == "ToolCaller":
            idioms.add("ToolCaller")
        if isinstance(node, ast.Name) and node.id == "scratch_dir":
            idioms.add("scratch_dir")

        if isinstance(node, ast.Attribute):
            attr = node.attr
            if attr in {
                "unwrap",
                "parallel",
                "paginate",
                "retry",
                "save_to_file",
                "dry_run",
                "transform",
            }:
                idioms.add(attr)
            if (
                isinstance(node.value, ast.Name)
                and node.value.id == "ctx"
                and attr in {"return_result", "register_artifact", "set_state", "set_control"}
            ):
                idioms.add(f"ctx.{attr}")
            if isinstance(node.value, ast.Name) and node.value.id in KNOWN_CONNECTORS:
                connectors.add(node.value.id)

        # Detect manual cursor pagination loop when `.paginate()` wasn't used
        if isinstance(node, ast.While):
            src = ast.unparse(node) if hasattr(ast, "unparse") else ""
            if "cursor" in src.lower() or "nextcursor" in src.lower():
                anti.add("manual_pagination_loop")

    if "paginate" in idioms:
        anti.discard("manual_pagination_loop")

    return True, connectors, idioms, anti


def audit_messages(messages: list[Any], *, mode: str) -> CodeAuditSummary:
    """Extract and audit all Python scripts written by an agent from LangGraph messages."""
    summary = CodeAuditSummary()
    if mode == "direct_mcp":
        return summary

    # Map tool_call_id -> ToolMessage content for checking runtime errors
    tool_outputs: dict[str, str] = {}
    for msg in messages:
        if isinstance(msg, ToolMessage):
            tc_id = getattr(msg, "tool_call_id", None)
            if tc_id:
                tool_outputs[tc_id] = (
                    msg.content
                    if isinstance(msg.content, str)
                    else json.dumps(msg.content, default=str)
                )

    all_connectors: set[str] = set()
    all_idioms: set[str] = set()
    all_anti: set[str] = set()
    script_outcomes: list[bool] = []

    for msg in messages:
        if not isinstance(msg, AIMessage):
            continue
        for tc in getattr(msg, "tool_calls", None) or []:
            name = tc.get("name", "")
            args = tc.get("args") or {}
            tc_id = tc.get("id", "")

            code: str | None = None
            if name == "run_mcp_code" and isinstance(args.get("code"), str):
                code = args["code"]
            elif name == "write_file":
                fpath = str(args.get("file_path", ""))
                content = args.get("content")
                if fpath.endswith(".py") and isinstance(content, str):
                    code = content

            if code is None:
                continue

            summary.scripts.append(code)
            summary.scripts_executed += 1
            summary.total_code_lines += len(code.splitlines())

            syntax_ok, conns, idioms, anti = _audit_single_script(code)
            if syntax_ok:
                summary.syntax_valid_scripts += 1
            all_connectors |= conns
            all_idioms |= idioms
            all_anti |= anti

            if name == "run_mcp_code":
                raw_out = tool_outputs.get(tc_id, "")
                ran_ok = True
                try:
                    parsed = json.loads(raw_out)
                    if isinstance(parsed, dict) and parsed.get("ok") is False:
                        ran_ok = False
                        stderr = str(parsed.get("stderr", ""))
                        if "PolicyViolation" in stderr:
                            all_anti.add("policy_violation_hit")
                        if "UnknownToolError" in stderr:
                            all_anti.add("unknown_tool_error")
                except ValueError:
                    pass
                script_outcomes.append(ran_ok)
                if not ran_ok:
                    summary.runtime_error_scripts += 1
            elif name == "execute":
                pass

        # Also check DeepAgents `execute` tool outputs for runtime errors
        for tc in getattr(msg, "tool_calls", None) or []:
            if tc.get("name") == "execute":
                raw_out = tool_outputs.get(tc.get("id", ""), "")
                failed = (
                    "Traceback (most recent call last)" in raw_out
                    or "exit code 1" in raw_out.lower()
                )
                script_outcomes.append(not failed)
                if failed:
                    summary.runtime_error_scripts += 1

    if script_outcomes:
        summary.first_try_success = script_outcomes[0]
    summary.connectors_used = sorted(all_connectors)
    summary.idioms_used = sorted(all_idioms)
    summary.anti_patterns = sorted(all_anti)
    return summary
