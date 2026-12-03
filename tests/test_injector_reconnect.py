"""The reconnect patch against the real 4.x injector, over loopback HTTP/WebSocket.

Run: PYTHONPATH=backend python3 -X utf8 -m unittest discover -s tests -p test_injector_reconnect.py
Needs aiohttp (the backend's own dependency). Uses temporary loopback ports only: no Steam, no Decky, no port 1337.
"""
import ast
import asyncio
import json
import logging
from pathlib import Path
import types
import unittest
from unittest.mock import AsyncMock

from aiohttp import web, client_exceptions

from decky_loader import injector

ROOT = Path(__file__).resolve().parents[1]


def reinjector_function(namespace):
    tree = ast.parse((ROOT / "backend/decky_loader/main.py").read_text(encoding="utf-8"))
    node = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "loader_reinjector")
    exec(compile(ast.Module(body=[node], type_ignores=[]), "main.py", "exec"), namespace)
    return namespace["loader_reinjector"]


class Server:
    """A loopback debugger endpoint whose WebSocket handler is supplied per test."""

    def __init__(self, socket, discovery=None):
        self.app = web.Application()
        self.app.router.add_get("/ws/{which}", socket)
        if discovery:
            self.app.router.add_get("/json", discovery)

    async def __aenter__(self):
        self.runner = web.AppRunner(self.app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc):
        await self.runner.cleanup()

    def tab(self, which="live"):
        return injector.Tab({"title": "SharedJSContext", "id": which, "url": "https://steamloopback.host/index.html",
                             "webSocketDebuggerUrl": f"ws://127.0.0.1:{self.port}/ws/{which}"})


class PageEnableTests(unittest.IsolatedAsyncioTestCase):
    async def run_enable(self, case):
        started = asyncio.Event()

        async def socket(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            async for message in ws:
                cmd = json.loads(message.data)
                if cmd["method"] != "Page.enable":
                    continue
                started.set()
                if case == "close":
                    await ws.close()
                    break
                elif case == "error":
                    await ws.send_json({"id": cmd["id"], "error": {"code": -32000, "message": "fixture"}})
                elif case == "events":
                    await ws.send_json({"method": "Page.domContentEventFired", "params": {"timestamp": 1}})
                    await ws.send_json({"method": "Runtime.executionContextCreated", "params": {"context": {"id": 9}}})
                    await ws.send_json({"id": cmd["id"], "result": {}})
                    # After the acknowledgement, before anyone listens (4.x reader with no subscriber).
                    await ws.send_json({"method": "Page.loadEventFired", "params": {"timestamp": 2}})
                elif case == "flood":
                    for i in range(injector.MAX_PENDING_MESSAGES + 1):
                        await ws.send_json({"method": "Page.fixture", "params": {"i": i}})
            return ws

        async with Server(socket) as server:
            tab = server.tab()
            try:
                await tab.open_websocket()
                task = asyncio.create_task(tab.enable())
                if case == "cancel":
                    await started.wait()
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                    self.assertEqual(tab.queues, set())
                elif case == "events":
                    await asyncio.wait_for(task, 1)
                    await asyncio.sleep(0.05)
                    events = tab.listen_for_message()
                    self.assertEqual((await anext(events))["method"], "Page.domContentEventFired")
                    self.assertEqual((await anext(events))["method"], "Runtime.executionContextCreated")
                    self.assertEqual((await anext(events))["method"], "Page.loadEventFired")
                    await events.aclose()
                    self.assertEqual(tab._pending_messages, [])
                else:
                    loop = asyncio.get_running_loop()
                    before = loop.time()
                    with self.assertRaises((ConnectionError, asyncio.TimeoutError)):
                        await asyncio.wait_for(task, 3.6)
                    if case == "timeout":
                        self.assertTrue(2.8 <= loop.time() - before < 3.5)
                    if case == "flood":
                        self.assertEqual(len(tab._pending_messages), injector.MAX_PENDING_MESSAGES)
            finally:
                await tab.close_websocket()
                self.assertTrue(tab.client.closed)

    async def test_close_before_ack_is_rejected(self):
        await self.run_enable("close")

    async def test_cdp_error_is_rejected(self):
        await self.run_enable("error")

    async def test_events_before_and_after_ack_reach_the_first_listener(self):
        await self.run_enable("events")

    async def test_cancel_during_enable_unsubscribes(self):
        await self.run_enable("cancel")

    async def test_unresponsive_target_times_out_after_three_seconds(self):
        await self.run_enable("timeout")

    async def test_event_flood_is_bounded(self):
        await self.run_enable("flood")


class SharedReaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_fast_ack_is_not_lost_while_another_listener_is_active(self):
        """4.x shares one reader; a command must listen before it sends, or a quick reply is missed."""
        async def socket(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            async for message in ws:
                cmd = json.loads(message.data)
                await ws.send_json({"id": cmd["id"], "result": {"result": {"value": True}}})
            return ws

        async with Server(socket) as server:
            tab = server.tab()
            await tab.open_websocket()
            try:
                events = tab.listen_for_message()
                pending = asyncio.ensure_future(anext(events))
                await asyncio.sleep(0)
                for _ in range(20):
                    self.assertTrue(await asyncio.wait_for(tab.has_global_var("x", False), 1))
                pending.cancel()
                await events.aclose()
            finally:
                await tab.close_websocket()


class ReinjectorLoopbackTests(unittest.IsolatedAsyncioTestCase):
    async def run_loopback(self, close_before_ack=False):
        counts = {"json": 0, "stale": 0, "live": 0, "injection": 0}
        delays = []
        server_ref = {}

        async def discovery(request):
            counts["json"] += 1
            endpoint = "stale" if counts["json"] == 1 else "live"
            return web.json_response([{"title": "SharedJSContext", "id": endpoint,
                                       "url": "https://steamloopback.host/index.html",
                                       "webSocketDebuggerUrl": f"ws://127.0.0.1:{server_ref['port']}/ws/{endpoint}"}])

        async def socket(request):
            which = request.match_info["which"]
            counts[which] += 1
            if which == "stale":
                return web.Response(status=404)
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            async for message in ws:
                command = json.loads(message.data)
                if close_before_ack and counts["live"] == 1 and command["method"] == "Page.enable":
                    await ws.close()
                    break
                if command["method"] == "Runtime.evaluate":
                    await ws.close()
                    break
                await ws.send_json({"id": command["id"], "result": {}})
            return ws

        class Instrumentation:
            def __init__(self): self.tab = None; self.history = []
            def set_tab(self, tab): self.tab = tab; self.history.append(tab)
            def release_tab(self, tab):
                if self.tab is tab: self.tab = None

        owner = types.SimpleNamespace(reinject=True, js_ctx_tab=None, handle_crash=AsyncMock(),
                                      instrumentation=Instrumentation())

        async def injected(tab, first=False):
            counts["injection"] += 1
            await tab.evaluate_js("void 0", False, False, False)
            owner.reinject = False
        owner.inject_javascript = injected

        async def backoff(seconds):
            delays.append(seconds)
            await asyncio.sleep(0)

        async with Server(socket, discovery) as server:
            server_ref["port"] = server.port
            saved = injector.BASE_ADDRESS
            injector.BASE_ADDRESS = f"http://127.0.0.1:{server.port}"
            try:
                namespace = {"get_gamepadui_tab": injector.get_gamepadui_tab, "client_exceptions": client_exceptions,
                             "logger": logging.getLogger("fixture"), "format_exc": lambda: "expected fixture failure",
                             "sleep": backoff, "wait_for": asyncio.wait_for, "CancelledError": asyncio.CancelledError}
                await asyncio.wait_for(reinjector_function(namespace)(owner), 3)
            finally:
                injector.BASE_ADDRESS = saved
        self.assertEqual(counts, {"json": 3 if close_before_ack else 2, "stale": 1,
                                  "live": 2 if close_before_ack else 1, "injection": 1})
        self.assertIsNone(owner.js_ctx_tab)
        self.assertEqual(owner.handle_crash.await_count, 1)
        self.assertEqual(delays, [.25, .5] if close_before_ack else [.25])
        self.assertEqual(len(owner.instrumentation.history), 1)
        self.assertIsNone(owner.instrumentation.tab)

    async def test_stale_target_then_replacement(self):
        await self.run_loopback()

    async def test_close_before_page_enable_ack_then_replacement(self):
        await self.run_loopback(True)


class SharedContextNameTests(unittest.TestCase):
    def test_valve_trademark_title_is_real_text(self):
        # eternal/base (3.3.1 + reconnect) carried this name double-encoded, so it could never match.
        self.assertIn("Steam Shared Context presented by Valve™", injector.SHARED_CTX_NAMES)
        self.assertFalse(any("â" in name for name in injector.SHARED_CTX_NAMES))


if __name__ == "__main__":
    unittest.main()
