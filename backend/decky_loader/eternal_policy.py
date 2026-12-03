"""Eternal-Gauntlet policy switches (Core-managed builds).

Each switch is read in this order: the environment variable (baked into a packaged build by
pyinstaller.spec with setdefault, so a value Core sets when it starts Decky wins), then the
loader setting (settings/loader.json), then the default. The defaults are upstream behaviour,
so a source checkout without any of these set behaves like upstream Decky.

| Switch                | Environment variable     | Setting                       | Default |
| --------------------- | ------------------------ | ----------------------------- | ------- |
| Core is the updater   | DECKY_CORE_MANAGED       | eternal.coreManagesUpdates    | off     |
"""
from __future__ import annotations

from logging import getLogger
from os import getenv
from typing import TYPE_CHECKING, Any, Dict, Protocol

if TYPE_CHECKING:
    from .main import PluginManager

logger = getLogger("Eternal")

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


class SettingsReader(Protocol):
    def getSetting(self, key: str, default: Any = None) -> Any: ...


def env_flag(name: str) -> bool | None:
    raw = getenv(name)
    if raw is None:
        return None
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE or value == "":
        return False
    logger.warning(f"Ignoring {name}={raw!r}: expected 1/0, true/false, yes/no or on/off")
    return None


def flag(settings: SettingsReader | None, env_name: str, setting_key: str, default: bool = False) -> bool:
    from_env = env_flag(env_name)
    if from_env is not None:
        return from_env
    if settings is not None:
        value = settings.getSetting(setting_key, None)
        if isinstance(value, bool):
            return value
    return default


def core_manages_updates(settings: SettingsReader | None) -> bool:
    """Core installs and updates Gauntlet: the loader never offers or performs its own update."""
    return flag(settings, "DECKY_CORE_MANAGED", "eternal.coreManagesUpdates")


class CoreManagedError(RuntimeError):
    pass


def refuse_if_core_managed(settings: SettingsReader | None, action: str) -> None:
    if core_manages_updates(settings):
        logger.warning(f"Refused {action}: Core manages Decky updates")
        raise CoreManagedError(f"{action} is disabled: Core installs and updates Decky (Eternal-Gauntlet)")


def get_policy(settings: SettingsReader | None) -> Dict[str, Any]:
    return {
        "coreManagesUpdates": core_manages_updates(settings),
    }


def register_routes(context: PluginManager) -> None:
    async def get_policy_route() -> Dict[str, Any]:
        return get_policy(context.settings)

    context.ws.add_route("eternal/get_policy", get_policy_route)
