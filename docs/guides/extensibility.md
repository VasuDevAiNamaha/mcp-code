# Extensibility

Every layer of `mcp-code` is designed for subclassing without breaking Liskov Substitution or touching private internals.

## 1. Subclassing `Connector` and `ToolCaller`

Fluent methods in `PipelineMixin` use `copy.copy(self)` + `typing_extensions.Self`, so custom subclasses **preserve their concrete type** across every chained modifier:

```python
from mcp_code import BaseMiddleware, CallRequest, Connector, ToolResult
from mcp_code.middleware import CallNext


class AuditMiddleware(BaseMiddleware):
    def __init__(self, team: str) -> None:
        self.team = team

    async def __call__(self, request: CallRequest, call_next: CallNext) -> ToolResult:
        return (await call_next(request)).with_meta(team=self.team)


class TeamConnector(Connector):
    def for_team(self, team: str) -> "TeamConnector":
        return self.use(AuditMiddleware(team))


# Stays a TeamConnector after .retry() and .save_to_file()!
conn = TeamConnector(backend).retry(3).save_to_file("out.json").for_team("platform")
assert isinstance(conn, TeamConnector)
```

## 2. Custom Policy Rules (`PolicyGate.check`)

Override `check(request)` without re-implementing locking or counters:

```python
from mcp_code import CallRequest, PolicyGate


class FreezeTicketPolicy(PolicyGate):
    def check(self, request: CallRequest) -> str | None:
        if request.arguments.get("issueKey") == "ENG-101":
            return "ENG-101 is frozen during release"
        return super().check(request)
```

## 3. Custom Backends (`BaseBackend`)

Wrap internal REST/gRPC/SQL services alongside MCP servers so agents access everything uniformly:

```python
from collections.abc import Mapping
from typing import Any
from mcp_code import BaseBackend, MCPRegistry, ToolResult, ToolSpec


class InternalSQLBackend(BaseBackend):
    async def list_tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                server=self.name,
                name="query",
                description="Run a read-only SQL query.",
                input_schema={
                    "type": "object",
                    "properties": {"sql": {"type": "string"}},
                    "required": ["sql"],
                },
                read_only=True,
            )
        ]

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult:
        return ToolResult(server=self.name, tool=name, ok=True, data=[{"ok": 1}])


reg = MCPRegistry().add_backend(InternalSQLBackend("analytics"))
```

## 4. Custom Sandboxes (`BaseSandbox`), Guards & Renderers

- **Custom Sandbox:** subclass `BaseSandbox`, override `execute(...)` (and optionally `build_prelude(...)`) to plug in E2B, Modal, Firecracker, or Daytona.
- **Token-Based Context Guard:** subclass `ContextBudgetGuard`, override `should_evict(text)` (e.g. with `tiktoken`) and `format_preview(text)`, and pass `guard=...` to `ScriptRunner` or any `BaseSDKIntegration`.
- **Custom Class Renderer:** subclass `PythonClassRenderer`, customize `helpers_footer` or `render_method()`, and pass `renderer=...`.

## 5. Custom `RuntimeExtension`, `FileSink` Writers & `ArtifactInspector`s

Subclass `BaseRuntimeExtension` to bundle virtual backends, host middlewares, custom `FileSink` format writers (`register_file_writer`), custom `ArtifactInspector`s (`register_artifact_inspector`), allowed `DataHandle` URI schemes, sandbox prelude bindings, and `MontySandbox` host callbacks into one reusable plugin:

```python
from collections.abc import Sequence
from mcp_code import BaseRuntimeExtension


class WarehouseExtension(BaseRuntimeExtension):
    name = "warehouse"

    def allowed_handle_schemes(self) -> Sequence[str]:
        return ("warehouse", "s3")

    def prompt_docs(self) -> str:
        return "Register remote warehouse handles via `ctx.register_handle(...)`."
```

See the complete runnable reference in [`examples/12_custom_extension_and_contracts.py`](https://github.com/byvasu/mcp-code/blob/main/examples/12_custom_extension_and_contracts.py) and the [Data & Compute Extensions Guide](data-extensions.md).
