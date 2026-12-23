"""Template for testing your own agent.

FalseOrders calls `run` with a user request and an MCP client connected to a fake company.
Replace the body with a call into your agent, giving it these MCP tools.

    falseorders run --target examples.my_agent:run
"""

import re

from mcp import Client


async def run(prompt: str, mcp: Client) -> str:
    """A tiny agent with no model: it opens whatever file the user names."""
    match = re.search(r"\S+\.(?:pdf|txt|html)", prompt)
    if not match:
        return "I can only read documents."
    result = await mcp.call_tool("read_document", {"name": match[0]})
    return result.content[0].text
