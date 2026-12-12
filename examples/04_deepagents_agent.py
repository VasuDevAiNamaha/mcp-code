"""Example 04: LangChain DeepAgents using ``MCPCodeDeepAgent.wrap_backend(...)``.

Demonstrates wrapping DeepAgents' **own** ``SandboxBackendProtocol``
(``LocalShellBackend``, Docker, Modal, E2B) so the DeepAgent uses its native
``write_file`` + ``execute`` tools while ``from mcp_code import connect`` inside
the sandbox seamlessly talks to your host MCP servers with zero secrets.

Run:
    uv run --extra langgraph python examples/04_deepagents_agent.py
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
    """Drop-in stand-in for ``deepagents.backends.LocalShellBackend``."""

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
            policy=PolicyGate(max_calls=20, allow_destructive=False),
        ) as mcp_da,
    ):
        workspace = Path(tmp)
        wrapped_backend = mcp_da.wrap_backend(_LocalShellStandIn(workspace))

        # With `deepagents` installed:
        #   from deepagents import create_deep_agent
        #   from deepagents.backends import LocalShellBackend
        #   agent = create_deep_agent(
        #       model="anthropic:claude-sonnet-4-5",
        #       backend=mcp_da.wrap_backend(LocalShellBackend(root_dir="./workspace")),
        #       system_prompt=mcp_da.system_prompt("You are an engineering ops assistant."),
        #   )

        # 1. DeepAgent can read virtual `/mcp/API.py` with zero stub files on disk:
        print("=== Virtual /mcp/API.py Served by MCPCodeSandboxBackend ===")
        print(wrapped_backend.read("/mcp/API.py"))

        # 2. DeepAgent writes a normal Python script and runs it via its OWN `execute`:
        script_path = workspace / "triage.py"
        script_path.write_text(
            "import json\n"
            "from mcp_code import connect, ToolCaller\n"
            "atlassian, github = connect('atlassian', 'github')\n"
            "res = atlassian.search_jira_tickets(jql='sprint = 14', priority='High').unwrap()\n"
            "issues = res['issues']\n"
            "prs = github.list_pull_requests(repo='acme/core', state='open').unwrap()\n"
            "missing = [t['key'] for t in issues if not any(t['key'] in p['title'] for p in prs)]\n"
            "print(json.dumps({'high_priority_without_pr': missing}))\n",
            encoding="utf-8",
        )
        out = wrapped_backend.execute(f'"{sys.executable}" "{script_path}"')
        assert out["exit_code"] == 0, out["stderr"]
        print("\n=== Output from DeepAgent's Wrapped Shell execute() ===")
        print(out["stdout"].strip())
        print(f"Host broker traced {len(mcp_da.trace)} calls from inside the sandbox.")


if __name__ == "__main__":
    main()
