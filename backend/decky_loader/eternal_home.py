"""Eternal-Gauntlet's own home folder (Windows).

Upstream Decky keeps everything in one tree, <home>\\homebrew (UNPRIVILEGED_PATH, else
PRIVILEGED_PATH, else %USERPROFILE%\\homebrew): plugins, settings, data, logs and Core's
services. Gauntlet can live in a folder of its own instead, named by the environment variable
DECKY_HOME (an absolute path; Core sets %LOCALAPPDATA%\\Eternal\\Gauntlet). Plugins already
get that root as DECKY_HOME and their folders as DECKY_PLUGIN_*_DIR, so a plugin that follows
Decky's API moves with no change. Without DECKY_HOME, or when it names the old tree, nothing
changes.

The move is a one-time **copy**, never a move:

1. On the loader's first start with a new DECKY_HOME, every top-level folder of the old tree
   except services (Core's), logs (old logs stay where they are) and install staging is copied
   into a staging folder inside the new home (.gauntlet-migration-<id>).
2. Every copied file is checked against its source by SHA-256 (symbolic links by their target).
3. Only then is each folder renamed into place. A folder already in the new home is set aside
   as <name>.before-migration-<time>, never deleted or merged into.
4. The marker settings/gauntlet-home.json ("home": 2) is written last. It is the commit point:
   without it Gauntlet keeps using the old tree.

Nothing in the old tree is changed or deleted. A copy or check that fails leaves the old tree
in use (logged once, reported in gauntlet-containment.json) and is tried again at the next
start; only Gauntlet's own staging copy is removed. Plugin backends (child processes) never
migrate: they read the marker, so they always agree with the loader.

For one release the old tree stays readable as a fallback: the reports Core reads
(gauntlet-failures.json, gauntlet-containment.json) are mirrored into its settings folder
(mirror_settings_file), so a Core that still reads %USERPROFILE%\\homebrew\\settings sees
current data. MIRROR_LEGACY_REPORTS goes in the release after the one Core pins with DECKY_HOME.
"""
from __future__ import annotations

import json
import os
import shutil
import time
import uuid
from datetime import datetime, timezone
from hashlib import sha256
from logging import getLogger
from os import path
from typing import Any, Dict, List, Optional, Tuple, cast

logger = getLogger("EternalHome")

HOME_ENV = "DECKY_HOME"
MARKER_NAME = "gauntlet-home.json"  # in <home>/settings: a .json at the root would be moved by SettingsManager
HOME_FORMAT = 2
# Not copied: Core's own folder (loader executables, core-decky.json), old logs, install staging.
EXCLUDED = {"services", "logs", "plugins.gauntlet-staging"}
STAGING_PREFIX = ".gauntlet-migration-"
MIRROR_LEGACY_REPORTS = True  # the fallback release only

_state: Dict[str, Any] = {"key": None, "root": None, "legacy": None, "migration": None}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _same(a: str, b: str) -> bool:
    return path.normcase(path.normpath(path.abspath(a))) == path.normcase(path.normpath(path.abspath(b)))


def configured_home() -> Optional[str]:
    """DECKY_HOME when it is a usable absolute path, else None."""
    raw = os.getenv(HOME_ENV)
    if raw is None or not raw.strip():
        return None
    value = raw.strip()
    if not path.isabs(value):
        logger.warning(f"Ignoring {HOME_ENV}={value!r}: not an absolute path")
        return None
    return path.normpath(value)


def marker_path(home: str) -> str:
    return path.join(home, "settings", MARKER_NAME)


def read_marker(home: str) -> Optional[Dict[str, Any]]:
    try:
        with open(marker_path(home), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and cast(Dict[str, Any], data).get("home") == HOME_FORMAT:
            return cast(Dict[str, Any], data)
    except FileNotFoundError:
        pass
    except Exception as e:
        logger.warning(f"Ignoring unreadable {marker_path(home)}: {e}")
    return None


def resolve(legacy: str) -> str:
    """The root Gauntlet uses: DECKY_HOME once its migration is committed, else the old tree."""
    home = configured_home()
    key = (home, legacy)
    if _state["key"] == key and _state["root"]:
        return cast(str, _state["root"])
    root = legacy
    if home is not None and not _same(home, legacy) and read_marker(home) is not None:
        root = home
    _state.update(key=key, root=root, legacy=legacy)
    return root


def legacy_root() -> Optional[str]:
    """The old tree when Gauntlet runs from its own home (reports are mirrored there), else None."""
    root, legacy = _state.get("root"), _state.get("legacy")
    if root and legacy and not _same(root, legacy):
        return cast(str, legacy)
    return None


def migration_state() -> Optional[Dict[str, Any]]:
    """What prepare() did in this process (for the containment report), or None."""
    return cast(Optional[Dict[str, Any]], _state.get("migration"))


def reset_for_tests() -> None:
    _state.update(key=None, root=None, legacy=None, migration=None)


# ----- migration -----

def _hash(file: str) -> str:
    digest = sha256()
    with open(file, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _entries(legacy: str) -> List[str]:
    try:
        names = sorted(os.listdir(legacy))
    except FileNotFoundError:
        return []
    return [n for n in names if n not in EXCLUDED and not n.startswith(STAGING_PREFIX)
            and path.isdir(path.join(legacy, n)) and not path.islink(path.join(legacy, n))]


def _verify(source: str, copy: str) -> Tuple[int, int]:
    """Every file and link under `source` is in `copy`, byte for byte. Returns (files, bytes)."""
    files = size = 0
    for folder, dirs, names in os.walk(source, followlinks=False):
        rel = path.relpath(folder, source)
        for name in names + [d for d in dirs if path.islink(path.join(folder, d))]:
            src = path.join(folder, name)
            dst = path.normpath(path.join(copy, rel, name))
            if path.islink(src):
                if not path.islink(dst) or os.readlink(src) != os.readlink(dst):
                    raise OSError(f"link not copied: {path.join(rel, name)}")
                continue
            if not path.isfile(dst) or path.getsize(src) != path.getsize(dst) or _hash(src) != _hash(dst):
                raise OSError(f"copy differs: {path.join(rel, name)}")
            files += 1
            size += path.getsize(src)
    return files, size


def _write_json(file: str, data: Dict[str, Any]) -> None:
    os.makedirs(path.dirname(file), exist_ok=True)
    temp = f"{file}.{uuid.uuid4().hex}.tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(temp, file)  # written once, before anything reads it


def _remove_staging(folder: str) -> None:
    """Gauntlet's own copy (never the old tree): read-only files included. Never raises."""
    if not path.lexists(folder):
        return
    try:
        from .eternal_install import rmtree
        rmtree(folder)
    except Exception as e:
        logger.warning(f"Could not remove the migration copy {folder}: {e}")


def migrate(legacy: str, home: str) -> Dict[str, Any]:
    """Copy the old tree into `home` (see the module docstring). Never raises; returns what happened."""
    from .eternal_install import rename
    started = time.monotonic()
    result: Dict[str, Any] = {"legacy": legacy, "home": home, "migrated": False, "error": None,
                              "copied": [], "setAside": [], "files": 0, "bytes": 0}
    staging = path.join(home, STAGING_PREFIX + uuid.uuid4().hex[:12])
    try:
        os.makedirs(home, exist_ok=True)
        for leftover in os.listdir(home):  # an earlier attempt that stopped half-way: Gauntlet's own copy
            if leftover.startswith(STAGING_PREFIX):
                _remove_staging(path.join(home, leftover))
        names = _entries(legacy)
        os.makedirs(staging)
        for name in names:
            shutil.copytree(path.join(legacy, name), path.join(staging, name), symlinks=True)
        for name in names:
            files, size = _verify(path.join(legacy, name), path.join(staging, name))
            result["files"] += files
            result["bytes"] += size
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        for name in names:
            target = path.join(home, name)
            if path.lexists(target):
                aside = f"{target}.before-migration-{stamp}"
                rename(target, aside)
                result["setAside"].append(path.basename(aside))
            rename(path.join(staging, name), target)
            result["copied"].append(name)
        marker = {"home": HOME_FORMAT, "migratedFrom": legacy, "migratedAt": _now(),
                  "copied": result["copied"], "setAside": result["setAside"],
                  "files": result["files"], "bytes": result["bytes"]}
        _write_json(marker_path(home), marker)
        result["migrated"] = True
        logger.info(f"Gauntlet home: copied {', '.join(names) or 'nothing'} ({result['files']} files, "
                    f"{result['bytes']} bytes) from {legacy} to {home} in {time.monotonic() - started:.1f} s; "
                    f"the old folder is kept as it was")
    except Exception as e:
        result["error"] = f"{type(e).__name__}: {e}"
        logger.error(f"Gauntlet home: could not copy {legacy} to {home} ({result['error']}); "
                     f"using {legacy} as before, will try again at the next start")
    finally:
        _remove_staging(staging)
    return result


def prepare(legacy: str) -> str:
    """Loader start (main process only): migrate when DECKY_HOME asks for a new home, then resolve."""
    home = configured_home()
    _state.update(key=None, migration=None)
    if home is None or _same(home, legacy):
        return resolve(legacy)
    marker = read_marker(home)
    if marker is None:
        _state["migration"] = migrate(legacy, home)
    else:
        _state["migration"] = {"legacy": legacy, "home": home, "migrated": True, "error": None,
                               "migratedAt": marker.get("migratedAt")}
    _state["key"] = None
    return resolve(legacy)


def mirror_settings_file(file: str) -> None:
    """Copy a report written under <home>/settings into the old tree's settings folder. Never raises."""
    if not MIRROR_LEGACY_REPORTS:
        return
    legacy = legacy_root()
    root = cast(Optional[str], _state.get("root"))
    if legacy is None or root is None:
        return
    try:
        if not _same(path.dirname(file), path.join(root, "settings")):
            return
        target = path.join(legacy, "settings", path.basename(file))
        with open(file, "rb") as f:
            data = f.read()
        os.makedirs(path.dirname(target), exist_ok=True)
        temp = f"{target}.{uuid.uuid4().hex}.tmp"
        with open(temp, "wb") as f:
            f.write(data)
        for attempt in range(10):
            try:
                os.replace(temp, target)
                return
            except PermissionError:
                if attempt == 9:
                    os.remove(temp)
                    raise
                time.sleep(0.05)
    except Exception as e:
        logger.warning(f"Could not mirror {path.basename(file)} into the old homebrew folder: {e}")
