"""Live Python class renderer for LLM context (zero static stub files).

Subclass :class:`PythonClassRenderer` to customize formatting, add domain-specific
helpers to the footer, or target another language.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from mcp_code.types import ToolSpec, to_snake

if TYPE_CHECKING:
    from mcp_code.registry import MCPRegistry

__all__ = ["PythonClassRenderer", "render_connector_class", "render_registry_api"]

_RUNTIME_HELPERS_DOC = """\
# Pre-bound runtime globals (already in scope — DO NOT import):
#   scratch_dir: Path  # pre-bound directory, e.g. scratch_dir / "report.json"
#   ToolCaller         # batch/parallel/save wrapper for connectors
#   ctx                # AgentContext for returning results, artifacts, and state
#
# Composable helpers available on every connector and via ToolCaller / ctx:
#   <connector>.dry_run().<method>(...)  # preview mutation before calling
#   <connector>.retry(attempts=3).transform(fn).<method>(...)
#   <connector>.save_to_file(path, format="json"|"jsonl"|"text", append=False)
#   ToolCaller(<connector>, [(tool, args), ...]).parallel(max_concurrency=5)
#   <connector>.paginate(tool, args, cursor_param="cursor", cursor_path="next_cursor")
#   ctx.return_result(value)                          # return concise data from this script -> LLM
#   ctx.register_artifact(name, path, summary="...")  # off-context file pointer -> LLM
#   ctx.set_state(key, value)                         # cross-turn session/graph state
"""


_STANDALONE_HELPERS_DOC = """\
# Standalone script usage (import & connect inside your .py file):
#   from mcp_code import connect, ToolCaller
#   <connector> = connect("<server_name>")
#
# Composable helpers available on every connector and via ToolCaller:
#   <connector>.dry_run().<method>(...)  # preview mutation before calling
#   <connector>.retry(attempts=3).transform(fn).<method>(...)
#   <connector>.save_to_file(path, format="json"|"jsonl"|"text", append=False)
#   ToolCaller(<connector>, [(tool, args), ...]).parallel(max_concurrency=5)
#   <connector>.paginate(tool, args, cursor_param="cursor", cursor_path="next_cursor")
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


def _format_default(value: Any) -> str:
    if value is None or isinstance(value, (bool, int, float, str)):
        return repr(value)
    try:
        return json.dumps(value)
    except TypeError:
        return "..."


class PythonClassRenderer:
    """Renders live connected MCP servers as idiomatic Python ``class`` definitions."""

    max_enum_values: int = 8
    max_return_fields: int = 16
    helpers_footer: str = _RUNTIME_HELPERS_DOC
    standalone_helpers_footer: str = _STANDALONE_HELPERS_DOC

    def render_type(self, schema: Any, defs: Mapping[str, Any]) -> str:
        """Convert one JSON Schema node into a compact Python type annotation."""
        schema = _resolve_ref(schema, defs)
        if not isinstance(schema, Mapping):
            return "Any"
        if "const" in schema:
            return f"Literal[{schema['const']!r}]"
        enum = schema.get("enum")
        if isinstance(enum, list) and enum:
            vals = ", ".join(repr(v) for v in enum[: self.max_enum_values])
            return f"Literal[{vals}]"
        for union_key in ("anyOf", "oneOf"):
            branches = schema.get(union_key)
            if isinstance(branches, list) and branches:
                rendered = list(dict.fromkeys(self.render_type(b, defs) for b in branches))
                non_none = [t for t in rendered if t != "None"]
                if not non_none:
                    return "None"
                base = " | ".join(non_none)
                return f"{base} | None" if "None" in rendered else base
        t = schema.get("type")
        if isinstance(t, list):
            rendered = list(dict.fromkeys(self.render_type({"type": item}, defs) for item in t))
            return " | ".join(rendered) if rendered else "Any"
        mapping = {
            "string": "str",
            "integer": "int",
            "number": "float",
            "boolean": "bool",
            "null": "None",
        }
        if isinstance(t, str) and t in mapping:
            return mapping[t]
        if t == "array":
            return f"list[{self.render_type(schema.get('items'), defs)}]"
        if t == "object" or "properties" in schema or "additionalProperties" in schema:
            addl = schema.get("additionalProperties")
            if isinstance(addl, Mapping) and "properties" not in schema:
                return f"dict[str, {self.render_type(addl, defs)}]"
            return "dict[str, Any]"
        return "Any"

    def _compact_field_type(self, schema: Any, defs: Mapping[str, Any]) -> str:
        """Render a concise field type, expanding 1-level item keys for ``list[Model]``."""
        resolved = _resolve_ref(schema, defs)
        if isinstance(resolved, Mapping) and resolved.get("type") == "array":
            item = _resolve_ref(resolved.get("items"), defs)
            if isinstance(item, Mapping) and isinstance(item.get("properties"), Mapping):
                item_keys = list(item["properties"].keys())[: self.max_return_fields]
                return f"list[{{{', '.join(item_keys)}}}]"
        return self.render_type(resolved, defs)

    def render_object_fields(self, schema: Any, defs: Mapping[str, Any]) -> list[str]:
        """Render typed object fields, e.g. ``['id: int', 'items: list[{key, title}]']``."""
        resolved = _resolve_ref(schema, defs)
        if not isinstance(resolved, Mapping):
            return []
        props = resolved.get("properties")
        if not isinstance(props, Mapping):
            return []
        out: list[str] = []
        for key in list(props.keys())[: self.max_return_fields]:
            ft = self._compact_field_type(props[key], defs)
            out.append(f"{key}: {ft}")
        return out

    def render_return_info(self, spec: ToolSpec) -> tuple[str, list[str]]:
        """Return ``(return_type_annotation, docstring_lines)`` from MCP ``outputSchema``."""
        if not spec.output_schema:
            return (
                "ToolResult[Any]",
                ["returns: untyped (inspect type(res.unwrap()) before indexing)"],
            )

        out_defs_raw = (
            spec.output_schema.get("$defs") or spec.output_schema.get("definitions") or {}
        )
        defs: Mapping[str, Any] = out_defs_raw if isinstance(out_defs_raw, Mapping) else {}
        root = _resolve_ref(spec.output_schema, defs)

        # Unwrap MCP 2.3's {"type": "object", "properties": {"result": <inner>}} envelope
        unwrapped = root
        if isinstance(root, Mapping):
            props = root.get("properties")
            if isinstance(props, Mapping) and set(props) == {"result"}:
                unwrapped = _resolve_ref(props["result"], defs)

        py_type = self.render_type(unwrapped, defs)
        ret_annot = f"ToolResult[{py_type}]"
        doc_lines: list[str] = []

        if isinstance(unwrapped, Mapping):
            if unwrapped.get("type") == "array":
                item = _resolve_ref(unwrapped.get("items"), defs)
                item_fields = self.render_object_fields(item, defs)
                if item_fields:
                    doc_lines.append(f"returns list items with keys: {', '.join(item_fields)}")
            elif isinstance(unwrapped.get("properties"), Mapping):
                fields = self.render_object_fields(unwrapped, defs)
                if fields:
                    doc_lines.append(f"result.data keys: {', '.join(fields)}")

        return ret_annot, doc_lines

    def return_fields(self, schema: Any, defs: Mapping[str, Any]) -> list[str]:
        """Extract 1-level-deep return object field names from an output schema."""
        schema = _resolve_ref(schema, defs)
        if not isinstance(schema, Mapping):
            return []
        if schema.get("type") == "array":
            return self.return_fields(schema.get("items"), defs)
        props = schema.get("properties")
        if isinstance(props, Mapping):
            if set(props) == {"result"}:
                return self.return_fields(props["result"], defs)
            return list(props.keys())[: self.max_return_fields]
        return []

    def render_method(self, spec: ToolSpec) -> list[str]:
        """Render a single :class:`ToolSpec` as an indented Python ``def`` block."""
        defs_raw = spec.input_schema.get("$defs") or spec.input_schema.get("definitions") or {}
        defs: Mapping[str, Any] = defs_raw if isinstance(defs_raw, Mapping) else {}
        required = set(spec.required)

        req_params: list[str] = []
        opt_params: list[str] = []
        for raw_name, pinfo in spec.parameters.items():
            py_name = to_snake(raw_name)
            py_type = self.render_type(pinfo, defs)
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

        ret_annot, ret_docs = self.render_return_info(spec)
        doc_lines.extend(ret_docs)

        lines = [f"    def {spec.method_name}({sig_params}) -> {ret_annot}:"]
        if len(doc_lines) == 1:
            lines.append(f'        """{doc_lines[0]}"""')
        elif len(doc_lines) > 1:
            lines.append(f'        """{doc_lines[0]}')
            for extra in doc_lines[1:]:
                lines.append(f"        {extra}")
            lines.append('        """')
        lines.append("        ...")
        return lines

    def render_connector(
        self,
        name: str,
        tools: Sequence[ToolSpec],
        *,
        include_helpers: bool = True,
        standalone: bool = False,
    ) -> str:
        """Render one connected MCP server's tools as a live Python class definition."""
        cls_name = _pascal_case(name)
        if standalone:
            cls_doc = (
                f'    """Connected MCP server {name!r} — instantiate via '
                f'`{name} = connect({name!r})`."""'
            )
            binding_line = (
                f"{name}: {cls_name} = connect({name!r})  # Call .unwrap() on ToolResult for data"
            )
        else:
            cls_doc = (
                f'    """Connected MCP server {name!r} — already pre-bound in scope '
                f'as `{name}` (DO NOT import)."""'
            )
            binding_line = (
                f"{name}: {cls_name}  "
                "# Already pre-bound in scope — DO NOT import! "
                "Call .unwrap() on ToolResult for data"
            )

        lines = [f"class {cls_name}:", cls_doc, ""]
        if not tools:
            lines.append("    pass")
        else:
            for idx, spec in enumerate(tools):
                if idx > 0:
                    lines.append("")
                lines.extend(self.render_method(spec))

        lines.append("")
        lines.append(binding_line)
        footer = self.standalone_helpers_footer if standalone else self.helpers_footer
        if include_helpers and footer:
            lines.append("")
            lines.append(footer.rstrip())
        return "\n".join(lines)

    def render_registry(
        self,
        registry: MCPRegistry,
        *,
        connectors: Sequence[str] | None = None,
        include_helpers: bool = True,
        standalone: bool = False,
    ) -> str:
        """Render all (or selected) connected MCP servers as Python class definitions."""
        names = list(connectors) if connectors is not None else registry.names
        blocks = [
            self.render_connector(
                name,
                registry.connector(name).tools(),
                include_helpers=False,
                standalone=standalone,
            )
            for name in names
        ]
        if not blocks:
            return "# No MCP connectors registered."
        if standalone:
            header = (
                "# Reference signatures for connected MCP servers "
                "(import with `from mcp_code import connect, ToolCaller`):"
            )
        else:
            header = (
                "# Reference signatures for pre-bound MCP connectors "
                "(already in scope — DO NOT import):"
            )
        body = f"{header}\n\n" + "\n\n".join(blocks)
        footer = self.standalone_helpers_footer if standalone else self.helpers_footer
        if include_helpers and footer:
            body = f"{body}\n\n{footer.rstrip()}"
        return body

    def render_tool_subset(
        self,
        grouped_tools: Mapping[str, Sequence[ToolSpec]],
        *,
        include_helpers: bool = False,
        standalone: bool = False,
    ) -> str:
        """Render a filtered subset of tools (e.g. search matches) grouped by server."""
        blocks = [
            self.render_connector(
                name,
                specs,
                include_helpers=False,
                standalone=standalone,
            )
            for name, specs in grouped_tools.items()
            if specs
        ]
        if not blocks:
            return "# No matching MCP tools found."
        body = "\n\n".join(blocks)
        footer = self.standalone_helpers_footer if standalone else self.helpers_footer
        if include_helpers and footer:
            body = f"{body}\n\n{footer.rstrip()}"
        return body


_DEFAULT_RENDERER = PythonClassRenderer()


def render_connector_class(
    name: str,
    tools: Sequence[ToolSpec],
    *,
    include_helpers: bool = True,
    standalone: bool = False,
) -> str:
    """Convenience wrapper using :class:`PythonClassRenderer`."""
    return _DEFAULT_RENDERER.render_connector(
        name, tools, include_helpers=include_helpers, standalone=standalone
    )


def render_registry_api(
    registry: MCPRegistry,
    *,
    connectors: Sequence[str] | None = None,
    include_helpers: bool = True,
    standalone: bool = False,
) -> str:
    """Convenience wrapper using :class:`PythonClassRenderer`."""
    return _DEFAULT_RENDERER.render_registry(
        registry,
        connectors=connectors,
        include_helpers=include_helpers,
        standalone=standalone,
    )
