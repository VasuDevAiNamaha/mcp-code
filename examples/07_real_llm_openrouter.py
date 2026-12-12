"""Example 07: Live Real-LLM Agent with OpenRouter + Public DeepWiki + Local Stdio MCP.

Demonstrates a **real LLM** (defaulting to OpenRouter's free
``nvidia/nemotron-3.5-super-vl:free``) orchestrating BOTH:
1. Public remote Streamable HTTP MCP (``https://mcp.deepwiki.com/mcp``)
2. Local stdio MCP subprocess (``examples/local_stdio_server.py``)

using ``langchain.agents.create_agent`` + ``MCPCodeLangGraph.from_config(...)``
(and optionally ``deepagents.create_deep_agent`` + ``MCPCodeDeepAgent``).

Setup:
    pip install "mcp-code[langgraph]" langchain-openai
    export OR_API="sk-or-v1-..."   # free OpenRouter API key

Run:
    python examples/07_real_llm_openrouter.py
    # Override model if desired:
    EVAL_MODEL="google/gemma-4-31b-it:free" python examples/07_real_llm_openrouter.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from mcp_code.adapters import MCPCodeLangGraph


def main() -> None:
    api_key = os.environ.get("OR_API") or os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        print(
            "Set OR_API (or OPENROUTER_API_KEY) to run this live LLM example.\n"
            "Example (PowerShell): $env:OR_API = 'sk-or-v1-...'"
        )
        return

    try:
        from langchain.agents import create_agent
        from langchain_openai import ChatOpenAI
    except ImportError as exc:
        raise SystemExit(
            'Install dependencies: pip install "mcp-code[langgraph]" langchain-openai'
        ) from exc

    model_id = os.environ.get("EVAL_MODEL", "nvidia/nemotron-3.5-super-vl:free")
    llm = ChatOpenAI(
        model=model_id,
        api_key=api_key,  # type: ignore[arg-type]
        base_url="https://openrouter.ai/api/v1",
        temperature=0,
        max_tokens=4096,
    )

    repo_root = Path(__file__).resolve().parent.parent
    stdio_script = Path(__file__).resolve().parent / "local_stdio_server.py"
    cfg: dict[str, Any] = {
        "mcpServers": {
            "deepwiki": {"url": "https://mcp.deepwiki.com/mcp"},
            "workspace": {"command": sys.executable, "args": [str(stdio_script)]},
        }
    }

    with (
        tempfile.TemporaryDirectory() as tmp,
        MCPCodeLangGraph.from_config(
            cfg,
            scratch_dir=Path(tmp),
            timeout_seconds=60.0,
        ) as mcp_lg,
    ):
        agent = create_agent(
            model=llm,
            tools=mcp_lg.tools(inline_api=True),
            system_prompt=mcp_lg.system_prompt("You are a concise engineering assistant."),
        )
        src_dir = str(repo_root / "src" / "mcp_code").replace("\\", "/")
        prompt = (
            "In one Python script via run_mcp_code: "
            "1) Call deepwiki to read the wiki structure of 'modelcontextprotocol/python-sdk'. "
            "2) Save the wiki text to scratch_dir / 'wiki.txt' and register it as an artifact. "
            "3) Call workspace.word_stats on the wiki text. "
            f"4) Call workspace.list_directory on '{src_dir}' and count how many .py files exist. "
            "Return ONLY a concise dict with wiki_words, wiki_lines, and py_file_count."
        )
        print(f"Running live LangGraph agent with model `{model_id}`...")
        res = agent.invoke({"messages": [{"role": "user", "content": prompt}]})
        print("\n=== Final Agent Response ===")
        print(res["messages"][-1].content)
        print(f"\n=== Host Broker Audit Trace ({len(mcp_lg.trace)} MCP calls) ===")
        for rec in mcp_lg.trace:
            print(f"  - {rec.server}.{rec.tool} ok={rec.ok} ({rec.duration_ms:.0f}ms)")


if __name__ == "__main__":
    main()
