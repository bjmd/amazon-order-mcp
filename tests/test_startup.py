"""Exercise a real stdio MCP handshake without accessing Amazon."""

import asyncio
from pathlib import Path
import sys
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class StartupTests(unittest.TestCase):
    def test_stdio_initialization_and_tool_discovery(self):
        async def check():
            root = Path(__file__).resolve().parents[1]
            parameters = StdioServerParameters(
                command=sys.executable,
                args=["-B", str(root / "amazon_order_mcp.py")],
                cwd=str(root),
            )
            async with stdio_client(parameters) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    result = await session.initialize()
                    self.assertEqual(result.serverInfo.name, "amazon-orders")
                    tools = await session.list_tools()
                    names = {tool.name for tool in tools.tools}
                    self.assertIn("amazon_get_order_history", names)
                    self.assertIn("amazon_get_order", names)

        asyncio.run(asyncio.wait_for(check(), timeout=15))


if __name__ == "__main__":
    unittest.main()
