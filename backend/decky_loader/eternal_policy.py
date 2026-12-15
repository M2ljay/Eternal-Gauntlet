"""Eternal-Gauntlet policy switches (Core-managed builds).

Each switch is read in this order: the environment variable (baked into a packaged build by
pyinstaller.spec with setdefault, so a value Core sets when it starts Decky wins), then the
loader setting (settings/loader.json), then the default. The defaults are upstream behaviour,
so a source checkout without any of these set behaves like upstream Decky.

| Switch                | Environment variable     | Setting                       | Default |
| --------------------- | ------------------------ | ----------------------------- | ------- |
| Core is the updater   | DECKY_CORE_MANAGED       | eternal.coreManagesUpdates    | off     |
| Store catalogue URL   | DECKY_STORE_URL          | eternal.storeUrl              | none: upstream's store select |
| Hide the store        | DECKY_HIDE_STORE         | eternal.hideStore             | off     |
| Quiet developer UI    | DECKY_QUIET_DEVELOPER    | eternal.quietDeveloper        | off     |
| Plugin containment    | DECKY_CONTAINMENT        | eternal.containment           | record  |
| Essential plugins     | DECKY_ESSENTIAL_PLUGINS  | eternal.essentialPlugins      | gaming-mode (Core's plugin) |

Containment's default, record, keeps upstream behaviour (every plugin loads) and only writes the
start ledger and the report; "on" skips plugins and guards against boot loops; "off" writes nothing
(eternal_containment.py).
"""
from __future__ import annotations

from logging import getLogger
from os import getenv
from typing import TYPE_CHECKING, Any, Dict, List, Protocol, cast
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from .main import PluginManager

logger = getLogger("Eternal")

# Upstream's store (frontend/src/store.tsx keeps the same literal). Core's catalogue replaces it
# through DECKY_STORE_URL / eternal.storeUrl; nothing else in the code needs to change.
UPSTREAM_STORE_URL = "https://plugins.deckbrew.xyz/plugins"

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


def _valid_store_url(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    url = value.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http") or not parts.netloc or parts.query or parts.fragment:
        logger.warning(f"Ignoring store URL {value!r}: expected an http(s) URL without query or fragment")
        return None
    return url


def store_url(settings: SettingsReader | None) -> str | None:
    """The catalogue URL Core pins, or None to keep upstream's store select (default/testing/custom)."""
    from_env = _valid_store_url(getenv("DECKY_STORE_URL"))
    if from_env:
        return from_env
    if settings is not None:
        return _valid_store_url(settings.getSetting("eternal.storeUrl", None))
    return None


def hide_store(settings: SettingsReader | None) -> bool:
    """Hide the store entry (the QAM store button and the store select in settings)."""
    return flag(settings, "DECKY_HIDE_STORE", "eternal.hideStore")


def quiet_developer(settings: SettingsReader | None) -> bool:
    """Hide developer mode, test branches/stores and console toggles from Decky's settings page."""
    return flag(settings, "DECKY_QUIET_DEVELOPER", "eternal.quietDeveloper")


CONTAINMENT_MODES = ("off", "record", "on")
DEFAULT_CONTAINMENT = "record"
# Core's own plugin folder: never skipped (only a stand-down loads nothing at all).
DEFAULT_ESSENTIAL = ("gaming-mode",)


def containment_mode(settings: SettingsReader | None) -> str:
    """off: upstream; record: ledger and report only; on: skip failing plugins, safe start, stand down."""
    raw = getenv("DECKY_CONTAINMENT")
    if raw is not None and raw.strip():
        value = raw.strip().lower()
        if value in CONTAINMENT_MODES:
            return value
        logger.warning(f"Ignoring DECKY_CONTAINMENT={raw!r}: expected off, record or on")
    if settings is not None:
        value = settings.getSetting("eternal.containment", None)
        if isinstance(value, str) and value in CONTAINMENT_MODES:
            return value
    return DEFAULT_CONTAINMENT


def essential_plugins(settings: SettingsReader | None) -> set[str]:
    """Plugin names or folder names never skipped for failing (DECKY_ESSENTIAL_PLUGINS is ;-separated)."""
    names: set[str] = set(DEFAULT_ESSENTIAL)
    raw = getenv("DECKY_ESSENTIAL_PLUGINS")
    if raw:
        names.update(part.strip() for part in raw.split(";") if part.strip())
    if settings is not None:
        value = settings.getSetting("eternal.essentialPlugins", None)
        if isinstance(value, list):
            items = cast(List[Any], value)
            names.update(item.strip() for item in items if isinstance(item, str) and item.strip())
    return names


class CoreManagedError(RuntimeError):
    pass


def refuse_if_core_managed(settings: SettingsReader | None, action: str) -> None:
    if core_manages_updates(settings):
        logger.warning(f"Refused {action}: Core manages Decky updates")
        raise CoreManagedError(f"{action} is disabled: Core installs and updates Decky (Eternal-Gauntlet)")


def get_policy(settings: SettingsReader | None) -> Dict[str, Any]:
    return {
        "coreManagesUpdates": core_manages_updates(settings),
        "storeUrl": store_url(settings),
        "hideStore": hide_store(settings),
        "quietDeveloper": quiet_developer(settings),
        "containment": containment_mode(settings),
    }


def register_routes(context: PluginManager) -> None:
    async def get_policy_route() -> Dict[str, Any]:
        return get_policy(context.settings)

    context.ws.add_route("eternal/get_policy", get_policy_route)
