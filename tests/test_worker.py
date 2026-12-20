"""Verify MCP dispatch moves every Amazon operation off the event loop."""

import asyncio
import threading
import unittest
from unittest.mock import Mock, patch

import amazon_order_mcp as server


class WorkerTests(unittest.TestCase):
    def test_mcp_dispatch_uses_one_worker_without_an_event_loop(self):
        main_thread = threading.get_ident()
        worker_threads = []

        def client_factory(*args, **kwargs):
            worker_threads.append(threading.get_ident())
            self.assertNotEqual(worker_threads[-1], main_thread)
            with self.assertRaises(RuntimeError):
                asyncio.get_running_loop()
            client = Mock()
            client.get_order_history.return_value = []
            client.get_order.return_value = object()
            return client

        async def check():
            tools = await server.mcp.list_tools()
            login = next(tool for tool in tools if tool.name == "amazon_login")
            self.assertIn("otp_code", login.inputSchema["properties"])
            for name, arguments in (
                ("amazon_login", {}),
                ("amazon_get_order_history", {"time_filter": "last30"}),
                ("amazon_get_order", {"order_id": "test-order"}),
                ("amazon_search_orders", {"search_term": "test"}),
            ):
                await server.mcp.call_tool(name, arguments)

        with patch.object(server, "get_orders_client", side_effect=client_factory), \
                patch.object(server, "order_to_dict", return_value={}):
            asyncio.run(asyncio.wait_for(check(), timeout=15))
        self.assertEqual(len(worker_threads), 4)
        self.assertEqual(len(set(worker_threads)), 1)


if __name__ == "__main__":
    unittest.main()
