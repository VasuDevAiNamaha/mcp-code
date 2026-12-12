"""Live Python class renderer for LLM context (zero static stub files).

Instead of writing `.pyi` files to disk that go stale whenever a server's tools
or user permissions change, :func:`render_connector_class` and
:func:`render_registry_api` render live connected MCP servers directly into
idiomatic Python ``class`` definitions that LLMs read natively to write code.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from mcp_code.types import ToolSpec, to_snake

if TYPE_CHECKING:
    from mcp_code.registry import MCPRegistry

__all__ = ["render_connector_class", "render_registry_api"]

_MAX_ENUM_VALUES = 8
_MAX_RETURN_FIELDS = 16

_RUNTIME_HELPERS_DOC = """\
# Composable helpers available on every connector and via ToolCaller / ctx:
#   <connector>.save_to_file(path, format="json"|"jsonl"|"text", append=False)
#   <connector>.retry(attempts=3).transform(fn).dry_run()
#   ToolCaller(<connector>, [(tool, args), ...]).parallel(max_concurrency=5)
#   <connector>.paginate(tool, args, cursor_param="cursor", cursor_path="next_cursor")
#   ctx.return_result(value)                          # concise final answer -> LLM
#   ctx.register_artifact(name, path, summary="...")  # off-context file pointer -> LLM
#   ctx.set_state(key, value)                         # cross-turn session/graph state
"""


def _pascal_case(name: str) -> str:
    parts = [p for p in to_snake(name).split("_") if p]
    return "".join(p.title() for p in parts) or "Connector"


def _resolve_ref(schema: Any, defs: Mapping[str, Any]) -> Any:
    if isinstance(schema, Mapping) and isinstance(schema.get("$ref"), str):
        ref = schema["$ref"]
        for prefix in ("#/$defs/", "#/definitions/"):
            if ref.startswith(prefix):
                return defs.get(ref[len(prefix) :], schema)
    return schema


def _json_type_to_python(schema: Any, defs: Mapping[str, Any]) -> str:
    schema = _resolve_ref(schema, defs)
    if not isinstance(schema, Mapping):
        return "Any"

    if "const" in schema:
        return f"Literal[{schema['const']!r}]"

    enum = schema.get("enum")
    if isinstance(enum, list) and enum:
        shown = enum[:_MAX_ENUM_VALUES]
        vals = ", ".join(repr(v) for v in shown)
        return f"Literal[{vals}]"

    for union_key in ("anyOf", "oneOf"):
        branches = schema.get(union_key)
        if isinstance(branches, list) and branches:
            rendered = list(dict.fromkeys(_json_type_to_python(b, defs) for b in branches))
            non_none = [t for t in rendered if t != "None"]
            has_none = "None" in rendered
            if not non_none:
                return "None"
            base = " | ".join(non_none)
            return f"{base} | None" if has_none else base

    t = schema.get("type")
    if isinstance(t, list):
        rendered = list(dict.fromkeys(_json_type_to_python({"type": item}, defs) for item in t))
        return " | ".join(rendered) if rendered else "Any"
    if t == "string":
        return "str"
    if t == "integer":
        return "int"
    if t == "number":
        return "float"
    if t == "boolean":
        return "bool"
    if t == "null":
        return "None"
    if t == "array":
        item_type = _json_type_to_python(schema.get("items"), defs)
        return f"list[{item_type}]"
    if t == "object" or "properties" in schema:
        return "dict[str, Any]"
    return "Any"


def _object_fields(schema: Any, defs: Mapping[str, Any]) -> list[str]:
    schema = _resolve_ref(schema, defs)
    if not isinstance(schema, Mapping):
        return []
    if schema.get("type") == "array":
        return _object_fields(schema.get("items"), defs)
    props = schema.get("properties")
    if isinstance(props, Mapping):
        # Unwrap scalar {"result": ...} wrapper schemas transparently
        if set(props) == {"result"}:
            inner = _object_fields(props["result"], defs)
            return inner if inner else []
        return list(props.keys())[:_MAX_RETURN_FIELDS]
    return []


def _format_default(value: Any) -> str:
    if value is None or isinstance(value, (bool, int, float, str)):
        return repr(value)
    try:
        return json.dumps(value)
    except TypeError:
        return "..."


def _render_method(spec: ToolSpec) -> list[str]:
    defs_raw = spec.input_schema.get("$defs") or spec.input_schema.get("definitions") or {}
    defs: Mapping[str, Any] = defs_raw if isinstance(defs_raw, Mapping) else {}
    required = set(spec.required)

    req_params: list[str] = []
    opt_params: list[str] = []
    for raw_name, pinfo in spec.parameters.items():
        py_name = to_snake(raw_name)
        py_type = _json_type_to_python(pinfo, defs)
        if raw_name in required:
            req_params.append(f"{py_name}: {py_type}")
        else:
            has_default = isinstance(pinfo, Mapping) and "default" in pinfo
            default_repr = _format_default(pinfo["default"]) if has_default else "None"
            if default_repr == "None" and not py_type.endswith("| None") and py_type != "None":
                py_type = f"{py_type} | None"
            opt_params.append(f"{py_name}: {py_type} = {default_repr}")

    all_params = req_params + opt_params
    sig_params = f"self, *, {', '.join(all_params)}" if all_params else "self"

    flags: list[str] = []
    if spec.read_only:
        flags.append("read-only")
    if spec.destructive:
        flags.append("DESTRUCTIVE")
    flag_prefix = f"[{', '.join(flags)}] " if flags else ""

    doc_lines: list[str] = []
    first_desc = spec.description.strip().splitlines()[0] if spec.description.strip() else ""
    if flag_prefix or first_desc:
        doc_lines.append(f"{flag_prefix}{first_desc}".strip())

    if spec.output_schema:
        out_defs_raw = (
            spec.output_schema.get("$defs") or spec.output_schema.get("definitions") or {}
        )
        out_defs: Mapping[str, Any] = out_defs_raw if isinstance(out_defs_raw, Mapping) else {}
        out_fields = _object_fields(spec.output_schema, out_defs)
        if out_fields:
            doc_lines.append(f"result.data keys: {', '.join(out_fields)}")

    lines = [f"    def {spec.method_name}({sig_params}) -> ToolResult:"]
    if len(doc_lines) == 1:
        lines.append(f'        """{doc_lines[0]}"""')
    elif len(doc_lines) > 1:
        lines.append(f'        """{doc_lines[0]}')
        for extra in doc_lines[1:]:
            lines.append(f"        {extra}")
        lines.append('        """')
    lines.append("        ...")
    return lines


def render_connector_class(
    name: str,
    tools: Sequence[ToolSpec],
    *,
    include_helpers: bool = True,
) -> str:
    """Render one connected MCP server's tools as a live Python class definition."""
    cls_name = _pascal_case(name)
    lines = [
        f"class {cls_name}:",
        f'    """Connected MCP server {name!r} — pre-bound in scope as `{name}`."""',
        "",
    ]
    if not tools:
        lines.append("    pass")
    else:
        for idx, spec in enumerate(tools):
            if idx > 0:
                lines.append("")
            lines.extend(_render_method(spec))

    lines.append("")
    lines.append(f"{name}: {cls_name}  # pre-bound instance; call .unwrap() on ToolResult for data")
    if include_helpers:
        lines.append("")
        lines.append(_RUNTIME_HELPERS_DOC.rstrip())
    return "\n".join(lines)


def render_registry_api(
    registry: MCPRegistry,
    *,
    connectors: Sequence[str] | None = None,
    include_helpers: bool = True,
) -> str:
    """Render all (or selected) connected MCP servers as Python class definitions.

    Ideal for injecting directly into an LLM system prompt or tool description
    so the model immediately knows every connected class and method without
    generating static stub files on disk.
    """
    names = list(connectors) if connectors is not None else registry.names
    blocks = [
        render_connector_class(
            name,
            registry.connector(name).tools(),
            include_helpers=False,
        )
        for name in names
    ]
    if not blocks:
        return "# No MCP connectors registered."
    body = "\n\n".join(blocks)
    if include_helpers:
        body = f"{body}\n\n{_RUNTIME_HELPERS_DOC.rstrip()}"
    return body
