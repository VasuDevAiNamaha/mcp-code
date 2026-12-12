"""Example 06: REAL LIVE test against public DeepWiki HTTP MCP + local stdio MCP!

Connects simultaneously to:
1. Public remote Streamable HTTP MCP: ``https://mcp.deepwiki.com/mcp``
2. Real local stdio MCP subprocess: ``examples/local_stdio_server.py``

Then executes normal Python scripts inside a **real separate subprocess sandbox**
(``SubprocessSandbox`` + ``MCPHostBroker``) AND through ``MCPCodeLangGraph``,
``MCPCodeDeepAgent.wrap_backend(...)``, and ``MCPCodeADK.code_executor()``.

Run:
    uv run --extra langgraph python examples/06_live_deepwiki_and_stdio.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp_code import (
    MCPRegistry,
    PolicyGate,
    ScriptRunner,
    SubprocessSandbox,
)
from mcp_code.adapters import MCPCodeADK, MCPCodeDeepAgent, MCPCodeLangGraph


class _SimpleLocalShellBackend:
    """Minimal stand-in for DeepAgents' ``LocalShellBackend``."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir

    def execute(self, command: str) -> dict[str, Any]:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=str(self.root_dir),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        return {"exit_code": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}

    def read(self, file_path: str) -> str:
        return (self.root_dir / file_path.lstrip("/")).read_text(encoding="utf-8")


def main() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    stdio_script = Path(__file__).resolve().parent / "local_stdio_server.py"

    # Standard mcp.json config mixing a REAL public HTTP MCP + a REAL local stdio MCP!
    mcp_config: dict[str, Any] = {
        "mcpServers": {
            "deepwiki": {
                "url": "https://mcp.deepwiki.com/mcp",
            },
            "workspace": {
                "command": sys.executable,
                "args": [str(stdio_script)],
            },
        }
    }

    with MCPRegistry.from_config(mcp_config) as registry, tempfile.TemporaryDirectory() as tmp:
        scratch = Path(tmp)

        # 1. Inspect live rendered Python classes from BOTH real MCP servers!
        with ScriptRunner(
            registry,
            sandbox=SubprocessSandbox(),
            scratch_dir=scratch,
            policy=PolicyGate(max_calls=25, allow_destructive=False),
            timeout_seconds=60.0,
        ) as runner:
            print("=== 1. Live Python Classes Rendered from REAL DeepWiki + Local Stdio MCP ===")
            print(runner.render_api())
            print()

            # 2. Run a real separate Python subprocess calling BOTH MCP servers via Host Broker!
            script = f"""
import json

# Call public remote DeepWiki MCP over HTTP (via host broker)
wiki_res = deepwiki.read_wiki_structure(repo_name="modelcontextprotocol/python-sdk")
wiki_text = str(wiki_res.unwrap())

# Save full DeepWiki output straight to disk so raw pages never pollute LLM context
wiki_file = scratch_dir / "python_sdk_wiki_structure.txt"
wiki_file.write_text(wiki_text, encoding="utf-8")

# Call real local stdio MCP server to compute stats & inspect our local repo!
stats = workspace.word_stats(text=wiki_text).unwrap()
files = workspace.list_directory(path={str(repo_root / "src" / "mcp_code")!r}).unwrap()
py_files = [f["name"] for f in files if f["name"].endswith(".py")]

ctx.register_artifact("python_sdk_wiki", wiki_file, summary="DeepWiki TOC for python-sdk")
ctx.set_state("wiki_words", stats["words"])
ctx.return_result({{
    "deepwiki_ok": wiki_res.ok,
    "wiki_stats": stats,
    "local_src_py_files": py_files,
}})
"""
            print("=== 2. SubprocessSandbox + MCPHostBroker (Cross-MCP Live Run) ===")
            env = runner.run(script)
            assert env.ok, f"Subprocess failed:\n{env.stderr}"
            print(env.to_llm_text())
            print(f"Host Broker recorded {len(env.trace)} live MCP calls:")
            for rec in env.trace:
                print(f"  - {rec.server}.{rec.tool} ok={rec.ok} ({rec.duration_ms:.0f}ms)")
            print()

        # 3. Test MCPCodeDeepAgent.wrap_backend(...) — DeepAgents' own shell execute()!
        print("=== 3. MCPCodeDeepAgent.wrap_backend() Live Shell Execution ===")
        with MCPCodeDeepAgent(registry, scratch_dir=scratch) as mcp_da:
            wrapped = mcp_da.wrap_backend(_SimpleLocalShellBackend(scratch))
            # Virtual /mcp/API.py file works without stub files on disk!
            api_preview = wrapped.read("/mcp/API.py")
            assert "class Deepwiki:" in api_preview
            assert "class Workspace:" in api_preview

            # Agent writes a normal .py file and runs it with normal `python` in the wrapped shell!
            agent_file = scratch / "agent_check.py"
            agent_file.write_text(
                "import json\n"
                "from mcp_code import connect\n"
                "workspace = connect('workspace')\n"
                "msg = 'mcp-code runs inside DeepAgents sandbox!'\n"
                "res = workspace.word_stats(text=msg).unwrap()\n"
                "print(json.dumps(res))\n",
                encoding="utf-8",
            )
            shell_out = wrapped.execute(f'"{sys.executable}" "{agent_file}"')
            assert shell_out["exit_code"] == 0, shell_out["stderr"]
            print("DeepAgents wrapped shell output:", shell_out["stdout"].strip())
            print(f"Host trace calls via DeepAgents shell: {len(mcp_da.trace)}")
            print()

        # 4. Test MCPCodeADK.code_executor() — Google ADK's native BaseCodeExecutor!
        print("=== 4. MCPCodeADK.code_executor() Live Execution ===")
        with MCPCodeADK(registry, scratch_dir=scratch, sandbox=SubprocessSandbox()) as mcp_adk:
            executor = mcp_adk.code_executor()

            @dataclass
            class _CodeIn:
                code: str

            @dataclass
            class _Session:
                state: dict[str, Any]

            @dataclass
            class _InvCtx:
                session: _Session

            inv = _InvCtx(session=_Session(state={}))
            adk_res = executor.execute_code(
                inv,
                _CodeIn(
                    code=(
                        "msg = 'hello from ADK BaseCodeExecutor'\n"
                        "stats = workspace.word_stats(text=msg).unwrap()\n"
                        "ctx.set_state('adk_words', stats['words'])\n"
                        "ctx.return_result(stats)\n"
                    )
                ),
            )
            assert not adk_res.stderr, adk_res.stderr
            print("ADK CodeExecutionResult.stdout:", adk_res.stdout)
            print("ADK session.state updated:", inv.session.state)
            print()

        # 5. Test MCPCodeLangGraph with real SubprocessSandbox!
        print("=== 5. MCPCodeLangGraph Live Subprocess Tool Execution ===")
        with MCPCodeLangGraph(registry, scratch_dir=scratch, sandbox=SubprocessSandbox()) as mcp_lg:
            tools = mcp_lg.tools(inline_api=True)
            content, artifact = tools[0].func(
                "matches = workspace.search_in_file("
                f"file_path={str(repo_root / 'README.md')!r}, query='mcp-code'"
                ").unwrap()\n"
                "ctx.return_result({'readme_matches': len(matches)})\n"
            )
            print("LangGraph ToolMessage.content:", content)
            print("LangGraph ToolMessage.artifact trace:", json.dumps(artifact["trace"], indent=2))


if __name__ == "__main__":
    main()
