# Injector code from https://github.com/SteamDeckHomebrew/steamdeck-ui-inject. More info on how it works there.

from asyncio import sleep, wait_for
from logging import getLogger
from typing import Any, AsyncGenerator, Callable, List, Set, TypedDict, Dict, cast

from aiohttp import ClientSession, ClientTimeout
from aiohttp.client_exceptions import ClientConnectorError, ClientOSError
from asyncio import Queue, create_task
from asyncio.exceptions import TimeoutError
import uuid

BASE_ADDRESS = "http://localhost:8080"
MAX_PENDING_MESSAGES = 256

logger = getLogger("Injector")

class _TabResponse(TypedDict):
    title: str
    id: str
    url: str
    webSocketDebuggerUrl: str

class Tab:
    cmd_id = 0

    def __init__(self, res: _TabResponse) -> None:
        self.title: str = res["title"]
        self.id: str = res["id"]
        self.url: str = res["url"]
        self.ws_url: str = res["webSocketDebuggerUrl"]
        self.queues: Set[Queue[Any]] = set()
        self.reader = None
        # CDP events that arrived while nobody else was listening (before the
        # reinjector's event loop subscribes, or while a command waited for its
        # acknowledgement). Bounded: excessive input invalidates this tab.
        self._pending_messages: List[Dict[str, Any]] = []

        self.websocket = None
        self.client = None

    async def open_websocket(self):
        self.client = ClientSession()
        self.websocket = await self.client.ws_connect(self.ws_url)

    async def close_websocket(self):
        if self.websocket:
            await self.websocket.close()
        if self.client:
            await self.client.close()

    async def message_reader(self):
        if self.websocket:
            try:
                async for message in self.websocket:
                    data = message.json()
                    if not self.queues:
                        # Nobody is subscribed yet: keep CDP events for the next
                        # listener instead of dropping startup Page/Runtime events.
                        if isinstance(data, dict) and "method" in data:
                            if len(self._pending_messages) >= MAX_PENDING_MESSAGES:
                                logger.warning(f"The Tab {self.title} sent too many unread debugger events; dropping the connection.")
                                break
                            self._pending_messages.append(cast(Dict[str, Any], data))
                        continue
                    # Each listener gets (message, whether it was the only listener).
                    sole = len(self.queues) == 1
                    for q in self.queues:
                        q.put_nowait((data, sole))
                logger.warning(f"The Tab {self.title} socket has been disconnected while listening for messages.")
            finally:
                for q in self.queues:
                    q.put_nowait(None)
                await self.close_websocket()

    def _subscribe(self) -> Queue[Any]:
        if not self.reader or self.reader.done():
            self.reader = create_task(self.message_reader())
        q: Queue[Any] = Queue()
        self.queues.add(q)
        return q

    async def listen_for_message(self, include_pending: bool = True) -> AsyncGenerator[Any]:
        if self.websocket:
            q = self._subscribe()
            try:
                if include_pending:
                    while self._pending_messages:
                        yield self._pending_messages.pop(0)
                while (item := await q.get()) is not None:
                    yield item[0]
            finally:
                self.queues.discard(q)

    def _keep_unseen_event(self, data: Any, sole: bool):
        # An event only this listener received would be lost when it stops
        # listening; keep it for the event consumer.
        if sole and isinstance(data, dict) and "method" in data:
            if len(self._pending_messages) >= MAX_PENDING_MESSAGES:
                raise ConnectionError("Too many pending debugger events")
            self._pending_messages.append(cast(Dict[str, Any], data))

    async def _send_devtools_cmd(self, dc: Dict[str, Any], receive: bool = True):
        if self.websocket:
            self.cmd_id += 1
            dc["id"] = self.cmd_id
            if not receive:
                await self.websocket.send_json(dc)
                return None
            # Subscribe before sending: the shared reader may otherwise deliver
            # the acknowledgement before this command is listening for it.
            q = self._subscribe()
            try:
                await self.websocket.send_json(dc)
                while (item := await q.get()) is not None:
                    msg, sole = item
                    if "id" in msg and msg["id"] == dc["id"]:
                        return msg
                    # CDP events may precede the command acknowledgement.
                    self._keep_unseen_event(msg, sole)
                return None
            finally:
                self.queues.discard(q)
                # Events the reader queued behind the acknowledgement.
                while not q.empty():
                    item = q.get_nowait()
                    if item is not None:
                        try:
                            self._keep_unseen_event(*item)
                        except ConnectionError:
                            break
        raise RuntimeError("Websocket not opened")

    async def evaluate_js(self, js: str, run_async: bool | None = False, manage_socket: bool | None = True, get_result: bool = True):
        try:
            if manage_socket:
                await self.open_websocket()

            res = await self._send_devtools_cmd({
                "method": "Runtime.evaluate",
                "params": {
                    "expression": js,
                    "userGesture": True,
                    "awaitPromise": run_async
                }
            }, get_result)

        finally:
            if manage_socket:
                await self.close_websocket()
        return res

    async def has_global_var(self, var_name: str, manage_socket: bool = True):
        res = await self.evaluate_js(f"window['{var_name}'] !== null && window['{var_name}'] !== undefined", False, manage_socket)
        assert res is not None

        if not "result" in res or not "result" in res["result"] or not "value" in res["result"]["result"]:
            return False

        return res["result"]["result"]["value"]

    async def close(self, manage_socket: bool = True):
        try:
            if manage_socket:
                await self.open_websocket()

            res = await self._send_devtools_cmd({
                "method": "Page.close",
            }, False)

        finally:
            if manage_socket:
                await self.close_websocket()
        return res

    async def enable(self):
        """
        Enables page domain notifications.
        """
        # A target can vanish after the write succeeds. Only the exact CDP
        # command acknowledgement confirms this lifecycle boundary.
        response = await wait_for(self._send_devtools_cmd({
            "method": "Page.enable",
        }, True), 3)
        if not isinstance(response, dict) or "error" in response or "result" not in response:
            raise ConnectionError("Page.enable was not acknowledged by the target")

    async def disable(self):
        """
        Disables page domain notifications.
        """
        await self._send_devtools_cmd({
            "method": "Page.disable",
        }, False)

    async def refresh(self, manage_socket: bool = True):
        try:
            if manage_socket:
                await self.open_websocket()

            await self._send_devtools_cmd({
                "method": "Page.reload",
            }, False)

        finally:
            if manage_socket:
                await self.close_websocket()

        return
    async def reload_and_evaluate(self, js: str, manage_socket: bool = True):
        """
        Reloads the current tab, with JS to run on load via debugger
        """
        try:
            if manage_socket:
                await self.open_websocket()

            await self._send_devtools_cmd({
                "method": "Debugger.enable"
            }, True)

            await self._send_devtools_cmd({
                "method": "Runtime.evaluate",
                "params": {
                    "expression": "location.reload();",
                    "userGesture": True,
                    "awaitPromise": False
                }
            }, False)

            breakpoint_res = await self._send_devtools_cmd({
                "method": "Debugger.setInstrumentationBreakpoint",
                "params": {
                    "instrumentation": "beforeScriptExecution"
                }
            }, True)

            assert breakpoint_res is not None

            logger.info(breakpoint_res)
            
            # Page finishes loading when breakpoint hits

            for _ in range(20):
                # this works around 1/5 of the time, so just send it 20 times.
                # the js accounts for being injected multiple times allowing only one instance to run at a time anyway
                await self._send_devtools_cmd({
                    "method": "Runtime.evaluate",
                    "params": {
                        "expression": js,
                        "userGesture": True,
                        "awaitPromise": False
                    }
                }, False)

            await self._send_devtools_cmd({
                "method": "Debugger.removeBreakpoint",
                "params": {
                    "breakpointId": breakpoint_res["result"]["breakpointId"]
                }
            }, False)

            for _ in range(4):
                await self._send_devtools_cmd({
                    "method": "Debugger.resume"
                }, False)

            await self._send_devtools_cmd({
                "method": "Debugger.disable"
            }, True)

        finally:
            if manage_socket:
                await self.close_websocket()
        return

    async def add_script_to_evaluate_on_new_document(self, js: str, add_dom_wrapper: bool = True, manage_socket: bool = True, get_result: bool = True):
        """
        How the underlying call functions is not particularly clear from the devtools docs, so stealing puppeteer's description:

        Adds a function which would be invoked in one of the following scenarios:
        * whenever the page is navigated
        * whenever the child frame is attached or navigated. In this case, the
          function is invoked in the context of the newly attached frame.

        The function is invoked after the document was created but before any of
        its scripts were run. This is useful to amend the JavaScript environment,
        e.g. to seed `Math.random`.

        Parameters
        ----------
        js : str
            The script to evaluate on new document
        add_dom_wrapper : bool
            True to wrap the script in a wait for the 'DOMContentLoaded' event.
            DOM will usually not exist when this execution happens,
            so it is necessary to delay til DOM is loaded if you are modifying it
        manage_socket : bool
            True to have this function handle opening/closing the websocket for this tab
        get_result : bool
            True to wait for the result of this call

        Returns
        -------
        int or None
            The identifier of the script added, used to remove it later.
            (see remove_script_to_evaluate_on_new_document below)
            None is returned if `get_result` is False
        """
        try:

            wrappedjs = """
            function scriptFunc() {
                {js}
            }
            if (document.readyState === 'loading') {
                addEventListener('DOMContentLoaded', () => {
                scriptFunc();
            });
            } else {
                scriptFunc();
            }
            """.format(js=js) if add_dom_wrapper else js

            if manage_socket:
                await self.open_websocket()

            res = await self._send_devtools_cmd({
                "method": "Page.addScriptToEvaluateOnNewDocument",
                "params": {
                    "source": wrappedjs
                }
            }, get_result)

        finally:
            if manage_socket:
                await self.close_websocket()
        return res

    async def remove_script_to_evaluate_on_new_document(self, script_id: str, manage_socket: bool = True):
        """
        Removes a script from a page that was added with `add_script_to_evaluate_on_new_document`

        Parameters
        ----------
        script_id : int
            The identifier of the script to remove (returned from `add_script_to_evaluate_on_new_document`)
        """

        try:
            if manage_socket:
                await self.open_websocket()

            await self._send_devtools_cmd({
                "method": "Page.removeScriptToEvaluateOnNewDocument",
                "params": {
                    "identifier": script_id
                }
            }, False)

        finally:
            if manage_socket:
                await self.close_websocket()

    async def has_element(self, element_name: str, manage_socket: bool = True):
        res = await self.evaluate_js(f"document.getElementById('{element_name}') != null", False, manage_socket)
        assert res is not None

        if not "result" in res or not "result" in res["result"] or not "value" in res["result"]["result"]:
            return False

        return res["result"]["result"]["value"]

    async def inject_css(self, style: str, manage_socket: bool = True) -> Any:
        try:
            css_id = str(uuid.uuid4())

            result = await self.evaluate_js(
                f"""
                (function() {{
                    const style = document.createElement('style');
                    style.id = "{css_id}";
                    document.head.append(style);
                    style.textContent = `{style}`;
                }})()
                """, False, manage_socket)

            assert result is not None

            if "exceptionDetails" in result["result"]:
                return {
                    "success": False,
                    "result": result["result"]
                }

            return {
                "success": True,
                "result": css_id
            }
        except Exception as e:
            return {
                "success": False,
                "result": e
            }

    async def remove_css(self, css_id: str, manage_socket: bool = True) -> Any:
        try:
            result = await self.evaluate_js(
                f"""
                (function() {{
                    let style = document.getElementById("{css_id}");

                    if (style.nodeName.toLowerCase() == 'style')
                        style.parentNode.removeChild(style);
                }})()
                """, False, manage_socket)

            assert result is not None

            if "exceptionDetails" in result["result"]:
                return {
                    "success": False,
                    "result": result
                }

            return {
                "success": True
            }
        except Exception as e:
            return {
                "success": False,
                "result": e
            }

    async def get_steam_resource(self, url: str):
        res = await self.evaluate_js(f'(async function test() {{ return await (await fetch("{url}")).text() }})()', True)
        assert res is not None
        return res["result"]["result"]["value"]

    async def get_module_scope(self, object_key: int):
        # Evaluate the value of the module function export to get its object id
        eval = await self._send_devtools_cmd({
                "method": "Runtime.evaluate",
                "params": {
                    "expression": f"window._deckyModuleResolverInternals.scopedObjects.get({object_key})",
                    "userGesture": True,
                    "generatePreview": False,
                    "returnByValue": False,
                    "awaitPromise": False
                }
            })

        if eval is not None and "result" in eval["result"]:
            fnObjId = eval["result"]["result"]["objectId"]
            # getProperties to get the internal [[Scopes]] property of V8 objectId
            props = await self._send_devtools_cmd({
                "method": "Runtime.getProperties",
                "params": {
                    "objectId": fnObjId
                }
            })
            if props is not None and "internalProperties" in props["result"]:
                internalProps = props["result"]["internalProperties"]
                modScopesObj = next(s for s in internalProps if s["name"] == "[[Scopes]]")
                # getProperties to get the Module scope objectId
                scopeListR = await self._send_devtools_cmd({
                    "method": "Runtime.getProperties",
                    "params": {
                        "objectId": modScopesObj["value"]["objectId"]
                    }
                })
                if scopeListR is not None and "result" in scopeListR["result"]:
                    scopeList = scopeListR["result"]["result"]
                    scope = next(s for s in scopeList if s["value"]["description"] == "Module")
                    scopeId = scope["value"]["objectId"]
                    # expose the module scope back to the JS side using its objectId
                    await self._send_devtools_cmd({
                        "method": "Runtime.callFunctionOn",
                        "params": {
                            "functionDeclaration": f"""function(_moduleKey, _moduleScope) {{
                                window._deckyModuleResolverInternals.scopes.set(_moduleKey, _moduleScope);
                            }}""",
                            "objectId": fnObjId,
                            "arguments": [
                                { "value": object_key },
                                { "objectId": scopeId }
                            ]
                        }
                    })

    def __repr__(self):
        return self.title


async def get_tabs() -> List[Tab]:
    unavailable = False
    delay = 0.1
    while True:
        try:
            async with ClientSession() as web:
                async with web.get(f"{BASE_ADDRESS}/json", timeout=ClientTimeout(total=3),
                                   allow_redirects=False) as response:
                    if response.status != 200:
                        raise RuntimeError(f"/json did not return 200: {response.status}")
                    targets = await response.json()
            return [Tab(target) for target in targets]
        except ClientConnectorError:
            if not unavailable:
                logger.debug("Steam isn't available yet. Wait for a moment...")
                unavailable = True
        except ClientOSError:
            logger.debug("Steam debugger connection was reset; retrying")
        except TimeoutError:
            logger.debug("Steam debugger timed out; retrying")
        await sleep(delay)
        delay = min(2.0, delay * 2)


async def get_tab(tab_name: str) -> Tab:
    tabs = await get_tabs()
    tab = next((i for i in tabs if i.title == tab_name), None)
    if not tab:
        raise ValueError(f"Tab {tab_name} not found")
    return tab

async def get_tab_lambda(test: Callable[[Tab], bool]) -> Tab:
    tabs = await get_tabs()
    tab = next((i for i in tabs if test(i)), None)
    if not tab:
        raise ValueError(f"Tab not found by lambda")
    return tab

SHARED_CTX_NAMES = ["SharedJSContext", "Steam Shared Context presented by Valve™", "Steam", "SP"]
CLOSEABLE_URLS = ["about:blank", "data:text/html,%3Cbody%3E%3C%2Fbody%3E"] # Closing anything other than these *really* likes to crash Steam
DO_NOT_CLOSE_URLS = ["Valve Steam Gamepad/default", "Valve%20Steam%20Gamepad"] # Steam Big Picture Mode tab

def tab_is_gamepadui(t: Tab) -> bool:
    return ("https://steamloopback.host/routes/" in t.url or "https://steamloopback.host/index.html" in t.url) and t.title in SHARED_CTX_NAMES

async def get_gamepadui_tab() -> Tab:
    tabs = await get_tabs()
    tab = next((i for i in tabs if tab_is_gamepadui(i)), None)
    if not tab:
        raise ValueError(f"GamepadUI Tab not found")
    return tab

async def inject_to_tab(tab_name: str, js: str, run_async: bool = False):
    tab = await get_tab(tab_name)

    return await tab.evaluate_js(js, run_async)

async def close_old_tabs():
    tabs = await get_tabs()
    for t in tabs:
        if not t.title or (t.title not in SHARED_CTX_NAMES and any(url in t.url for url in CLOSEABLE_URLS) and not any(url in t.url for url in DO_NOT_CLOSE_URLS)):
            logger.debug("Closing tab: " + getattr(t, "title", "Untitled"))
            await t.close()
            # await sleep(0.5)
