from logging import getLogger
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from .main import PluginManager
from .injector import Tab

logger = getLogger("Instrumentation")


class Instrumentation:
    def __init__(self, context: PluginManager):
        self.ctx: PluginManager = context
        self.tab: Tab | None = None

        self.ctx.ws.add_route("instrumentation/resolve_scope", self.get_module_scope)

    def set_tab(self, tab: Tab):
        self.tab = tab

    def release_tab(self, tab: Tab):
        # The reinjector drops a tab it no longer owns; a newer tab stays.
        if self.tab is tab:
            self.tab = None

    async def get_module_scope(self, object_key: int):
        assert self.tab is not None
        await self.tab.get_module_scope(object_key)