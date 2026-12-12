"""Example 04: LangChain DeepAgents using ``MCPCodeDeepAgent.wrap_backend(...)``.

Uses **real** ``deepagents.backends.LocalShellBackend`` (falling back to a
minimal stand-in only when ``deepagents`` is not installed) so the DeepAgent's
native ``read_file``, ``write_file``, ``execute``, and ``delete`` tools work
seamlessly with your host MCP servers over :class:`~mcp_code.MCPHostBroker`.

Run:
    uv run --extra deepagents python examples/04_deepagents_agent.py
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from _demo_server import demo_registry

from mcp_code import PolicyGate
from mcp_code.adapters import MCPCodeDeepAgent


class _LocalShellStandIn:
    """Fallback stand-in when ``deepagents`` is not installed."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir

    def execute(self, command: str) -> dict[str, Any]:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=str(self.root_dir),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        return {"exit_code": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}

    def read(self, file_path: str) -> str:
        return (self.root_dir / file_path.lstrip("/")).read_text(encoding="utf-8")


def main() -> None:
    with (
        demo_registry() as registry,
        tempfile.TemporaryDirectory() as tmp,
        MCPCodeDeepAgent(
            registry,
            scratch_dir=Path(tmp) / "scratch",
            policy=PolicyGate.safe_default(),
        ) as mcp_da,
    ):
        workspace = Path(tmp)
        script_body = (
            "import json\n"
            "from mcp_code import connect\n"
            "atlassian, github = connect('atlassian', 'github')\n"
            "res = atlassian.search_jira_tickets(jql='sprint = 14', priority='High').unwrap()\n"
            "issues = res['issues']\n"
            "prs = github.list_pull_requests(repo='acme/core', state='open').unwrap()\n"
            "missing = [t['key'] for t in issues if not any(t['key'] in p['title'] for p in prs)]\n"
            "print(json.dumps({'high_priority_without_pr': missing}))\n"
        )

        try:
            from deepagents.backends import LocalShellBackend  # type: ignore[import-not-found]
            from deepagents.backends.protocol import (  # type: ignore[import-not-found]
                SandboxBackendProtocol,
            )

            inner = LocalShellBackend(root_dir=workspace, inherit_env=True)
            wrapped = mcp_da.wrap_backend(inner)
            assert isinstance(wrapped, SandboxBackendProtocol)

            # 1. Read virtual /mcp/API.py — returns a real deepagents ReadResult!
            api_res = wrapped.read("/mcp/API.py")
            print("=== Virtual /mcp/API.py (Real deepagents ReadResult) ===")
            print(api_res.file_data["content"])

            # 2. Write & run script through LocalShellBackend.write + execute!
            write_res = wrapped.write("/triage.py", script_body)
            assert write_res.error is None, write_res.error
            exec_res = wrapped.execute(f'"{sys.executable}" triage.py', timeout=30)
            assert exec_res.exit_code == 0, exec_res.output
            print("\n=== Output from Real deepagents LocalShellBackend.execute() ===")
            print(exec_res.output.strip())
        except ImportError:
            wrapped = mcp_da.wrap_backend(_LocalShellStandIn(workspace))
            print("=== Virtual /mcp/API.py (Stand-in Backend) ===")
            print(wrapped.read("/mcp/API.py"))

            script_path = workspace / "triage.py"
            script_path.write_text(script_body, encoding="utf-8")
            out = wrapped.execute(f'"{sys.executable}" "{script_path}"')
            assert out["exit_code"] == 0, out["stderr"]
            print("\n=== Output from Wrapped Shell execute() ===")
            print(out["stdout"].strip())

        print(f"Host broker traced {len(mcp_da.trace)} calls from inside the sandbox.")


if __name__ == "__main__":
    main()
