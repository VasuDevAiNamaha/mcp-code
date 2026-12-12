"""Optional framework adapters (LangGraph, Google ADK, LangChain DeepAgents, CrewAI)."""

from mcp_code.adapters.crewai import create_crewai_tools
from mcp_code.adapters.deepagents import create_deepagents_tools
from mcp_code.adapters.google_adk import create_adk_tools
from mcp_code.adapters.langgraph import create_langgraph_tools

__all__ = [
    "create_adk_tools",
    "create_crewai_tools",
    "create_deepagents_tools",
    "create_langgraph_tools",
]
