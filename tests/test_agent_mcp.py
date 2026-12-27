import asyncio
import importlib.util
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional MCP SDK is not installed")
class AgentMcpTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_tool_list_and_invalid_move(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        with TemporaryDirectory() as data:
            params = StdioServerParameters(command=sys.executable, args=["-m", "maomao.agent_mcp"],
                                           cwd=Path(__file__).resolve().parents[1],
                                           env={"LOCALAPPDATA": data})
            async with stdio_client(params) as (receive, send):
                async with ClientSession(receive, send) as session:
                    await session.initialize()
                    tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                    self.assertEqual(set(tools), {"position", "mobs", "menu", "daily_tasks", "daily_ring_status", "wait_marker",
                                                  "move_x", "escape_map2", "escape", "return_to_town"})
                    self.assertTrue(tools["position"].annotations.readOnlyHint)
                    self.assertTrue(tools["mobs"].annotations.readOnlyHint)
                    self.assertEqual(tools["position"].outputSchema["type"], "object")
                    catalogue = await session.call_tool("daily_tasks", {})
                    tasks = catalogue.structuredContent["tasks"]
                    self.assertEqual([task["id"] for task in tasks],
                                     ["daily/ring", "daily/heart-demons", "daily/arcane-park",
                                      "daily/extreme-park-ticket", "daily/extreme-park"])
                    self.assertEqual(len(tasks[1]["choices"]), 4)
                    self.assertEqual(tasks[2]["rounds"], 2)
                    result = await session.call_tool("move_x", {"map_id": -1, "x": 0, "y": 0})
                    self.assertTrue(result.isError)
                    self.assertIn("世界坐标", result.content[0].text)

    async def test_cancel_signals_worker_and_waits_for_cleanup(self):
        from maomao import agent_mcp

        ready, cleaned = Event(), Event()

        def worker(command, stop, arguments):
            ready.set()
            if stop.wait(2):
                cleaned.set()

        with patch.object(agent_mcp, "execute", worker):
            active = asyncio.create_task(agent_mcp.call("escape"))
            self.assertTrue(await asyncio.to_thread(ready.wait, 2))
            active.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await active
            self.assertTrue(cleaned.is_set())
