# `ToolCaller`, `Connector` & `Middleware`

Both `Connector` and `ToolCaller` inherit from `PipelineMixin`, giving you the exact same immutable fluent middleware chains on both single-method calls and batch loops.

## `Connector`: Dynamic Method Proxy

```python
atlassian = registry.connector("atlassian")

# snake_case method & kwargs automatically map to camelCase schema names
res = atlassian.get_jira_ticket(issue_key="ENG-42")
data = res.unwrap()  # raises ToolCallError if res.ok is False
```

- **Smart JSON unwrapping:** Even if a third-party MCP server omits `outputSchema` and returns JSON inside `TextContent`, `res.data` is automatically parsed into a Python `dict` or `list`.
- **Scalar unwrapping:** Servers wrapping primitives as `{"result": 7}` unwrap cleanly to `7`.
- **Typo suggestions:** Misspelling `atlassian.get_jira_tikcet` raises `UnknownToolError` with close-match suggestions.

## `ToolCaller`: Batches, Parallelism & Pagination

```python
from mcp_code import ToolCaller

batch = ToolCaller(
    atlassian,
    [
        ("getJiraTicket", {"issueKey": "ENG-101"}),
        ("getJiraTicket", {"issueKey": "ENG-102"}),
        ("getJiraTicket", {"issueKey": "ENG-103"}),
    ],
).save_to_file("scratch/tickets.jsonl", format="jsonl", append=True)

# Bounded concurrency — still a standard Python iterable!
for result in batch.parallel(max_concurrency=4):
    if result.ok:
        print(result.data["summary"])
```

### Auto-Pagination

```python
all_issues = [
    issue
    for page in atlassian.paginate(
        "searchJiraTickets",
        {"jql": "project = ENG"},
        cursor_param="cursor",
        cursor_path="next_cursor",
        max_pages=20,
    )
    for issue in page.unwrap()["issues"]
]
```

## Built-In Middlewares & Policy Presets

| Middleware | Fluent Method | Purpose |
| :--- | :--- | :--- |
| `FileSink` | `.save_to_file(path, format="json"\|"jsonl"\|"text", append=False)` | Streams tool output directly to disk (`res.meta["path"]`) |
| `Retry` | `.retry(attempts=3, backoff=0.5)` | Exponential backoff on failed calls |
| `Transform` | `.transform(fn)` | Post-processes `res.data` (sync or async `fn`) |
| `DryRun` | `.dry_run(mutating_only=True)` | Previews mutating calls while allowing `readOnlyHint=True` calls |
| `PolicyGate` | `.with_policy(gate)` | Enforces call/write budgets, allow/deny lists, and `destructiveHint` blocks |
| `Trace` | `.with_trace(trace)` | Records every call's arguments, outcome, latency, and blocked `PolicyViolation` attempts |

### `PolicyGate` Presets

```python
from mcp_code import PolicyGate

PolicyGate.safe_default(max_calls=50, max_writes=5)  # Default on all SDK integrations
PolicyGate.read_only(max_calls=50)  # Only readOnlyHint=True tools allowed
PolicyGate.unrestricted()  # No caps
```
