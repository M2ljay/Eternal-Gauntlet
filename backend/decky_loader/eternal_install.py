"""Eternal-Gauntlet transactional plugin installs.

A plugin ZIP is checked and extracted into a staging folder next to the plugins folder
(<homebrew>/plugins.gauntlet-staging/<transaction>/new/<folder>), validated (one top folder,
no path escapes, a parseable plugin.json with name, author and flags), and gets its remote
binaries there. Only then is the previous version moved aside (<transaction>/old/<folder>) and
the new folder renamed into plugins/. If the swap fails the previous version is moved back.
Nothing is ever extracted straight into plugins/, so a failed install leaves no half-installed
or orphan folder there. Interrupted transactions are recovered at the next start (recover()).
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import re
import sys
import time
import uuid
from hashlib import sha256
from io import BytesIO
from logging import getLogger
from os import path
from typing import Any, Dict, List, Set, cast
from urllib.parse import unquote
from zipfile import BadZipFile, ZipFile

logger = getLogger("EternalInstall")

STAGING_DIR_NAME = "plugins.gauntlet-staging"
MAX_UNCOMPRESSED_BYTES = 4 * 1024 * 1024 * 1024  # 4 GiB: refuse zip bombs
RENAME_ATTEMPTS = 10
RENAME_RETRY_DELAY = 0.05  # seconds
# Windows device names, refused as a folder name with or without an extension ("nul", "COM1.txt").
_RESERVED_NAME = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.IGNORECASE)


class InstallError(Exception):
    pass


def staging_root(plugin_path: str) -> str:
    return path.join(path.dirname(path.abspath(plugin_path)), STAGING_DIR_NAME)


def local_artifact_path(artifact: str) -> str:
    """file:// artifact to a path. Upstream used artifact[7:], which breaks file:///C:/... on Windows.

    The URL is percent-decoded, so file:///C:/Users/v/Awesome%20Mix.zip names "Awesome Mix.zip"."""
    local = unquote(artifact[len("file://"):])
    if len(local) >= 3 and local[0] == "/" and local[2] == ":" and local[1].isalpha():
        local = local[1:]
    return local


def rename(source: str, target: str) -> None:
    """os.rename, retried briefly on PermissionError: on Windows a scanner, indexer or reader holding
    a file open fails a rename with a sharing violation for a moment. Any other error is raised at once."""
    for attempt in range(RENAME_ATTEMPTS):
        try:
            os.rename(source, target)
            return
        except PermissionError:
            if attempt == RENAME_ATTEMPTS - 1:
                raise
            time.sleep(RENAME_RETRY_DELAY)


def rmtree(target: str) -> None:
    """shutil.rmtree that also removes read-only files (Windows refuses to delete them otherwise)."""
    def make_writable_and_retry(func: Any, failed: str, *_: Any) -> None:
        os.chmod(failed, stat.S_IWRITE | stat.S_IREAD)
        func(failed)

    if sys.version_info >= (3, 12):
        shutil.rmtree(target, onexc=make_writable_and_retry)
    else:
        shutil.rmtree(target, onerror=make_writable_and_retry)


def _top_folder(names: List[str]) -> str:
    tops: Set[str] = set()
    for raw in names:
        name = raw.replace("\\", "/")
        if name.startswith("/") or (len(name) > 1 and name[1] == ":"):
            raise InstallError(f"ZIP entry {raw!r} has an absolute path")
        parts = [p for p in name.split("/") if p]
        if any(p == ".." for p in parts):
            raise InstallError(f"ZIP entry {raw!r} escapes the plugin folder")
        if not parts:
            continue
        if len(parts) == 1 and not name.endswith("/"):
            raise InstallError(f"ZIP entry {raw!r} is outside a plugin folder")
        tops.add(parts[0])
    if len(tops) != 1:
        raise InstallError(f"Plugin ZIP must hold exactly one top folder, found {sorted(tops) or 'none'}")
    top = tops.pop()
    if (top.startswith(".") or top in (STAGING_DIR_NAME,) or top.endswith((".", " "))
            or _RESERVED_NAME.match(top)):
        raise InstallError(f"Invalid plugin folder name {top!r}")
    return top


def read_plugin_json(plugin_dir: str) -> Dict[str, Any]:
    file = path.join(plugin_dir, "plugin.json")
    try:
        with open(file, "r", encoding="utf-8") as f:
            loaded: Any = json.load(f)
    except FileNotFoundError:
        raise InstallError("plugin.json is missing")
    except (ValueError, UnicodeDecodeError) as e:
        raise InstallError(f"plugin.json is not valid JSON: {e}")
    if not isinstance(loaded, dict):
        raise InstallError("plugin.json is not a JSON object")
    data = cast(Dict[str, Any], loaded)
    if not isinstance(data.get("name"), str) or not data["name"].strip():
        raise InstallError("plugin.json has no name")
    if not isinstance(data.get("author"), str):
        raise InstallError("plugin.json has no author")
    if not isinstance(data.get("flags"), list):
        raise InstallError("plugin.json has no flags list")
    return data


class StagedPlugin:
    def __init__(self, transaction: str, folder: str, plugin_json: Dict[str, Any]) -> None:
        self.transaction = transaction
        self.folder = folder
        self.plugin_json = plugin_json

    @property
    def name(self) -> str:
        return self.plugin_json["name"]

    @property
    def staged_dir(self) -> str:
        return path.join(self.transaction, "new", self.folder)

    def discard(self) -> None:
        if path.exists(self.transaction):
            try:
                rmtree(self.transaction)
            except Exception as e:
                logger.error(f"Could not remove staging folder {self.transaction}: {e}")


def stage(zip_data: BytesIO, expected_hash: str, plugin_path: str) -> StagedPlugin:
    """Check the hash, extract into a new staging transaction and validate. Raises InstallError."""
    if expected_hash:
        actual = sha256(zip_data.getbuffer()).hexdigest()
        if actual != expected_hash:
            raise InstallError(f"SHA-256 mismatch: expected {expected_hash}, got {actual}")
    try:
        archive = ZipFile(zip_data)
    except BadZipFile as e:
        raise InstallError(f"Not a ZIP file: {e}")
    with archive:
        folder = _top_folder(archive.namelist())
        if sum(info.file_size for info in archive.infolist()) > MAX_UNCOMPRESSED_BYTES:
            raise InstallError("Plugin ZIP is too large when extracted")
        transaction = path.join(staging_root(plugin_path), uuid.uuid4().hex)
        os.makedirs(path.join(transaction, "new"))
        staged = StagedPlugin(transaction, folder, {})
        try:
            archive.extractall(path.join(transaction, "new"))
            staged.plugin_json = read_plugin_json(staged.staged_dir)
        except InstallError:
            staged.discard()
            raise
        except Exception as e:
            staged.discard()
            raise InstallError(f"Could not extract the plugin: {e}")
    return staged


def _is_other_plugin(folder_path: str, name: str) -> bool:
    try:
        with open(path.join(folder_path, "plugin.json"), "r", encoding="utf-8") as f:
            other: Any = json.load(f)
        return isinstance(other, dict) and cast(Dict[str, Any], other).get("name") not in (None, name)
    except Exception:
        return False


def commit(staged: StagedPlugin, plugin_path: str, previous_folder: str | None) -> str:
    """Move the previous version aside and the staged one into plugins/. Returns the folder name.

    On failure every moved folder is put back, the transaction is removed, and InstallError is raised.
    """
    target = path.join(plugin_path, staged.folder)
    old_root = path.join(staged.transaction, "old")
    moved: List[str] = []
    try:
        os.makedirs(old_root, exist_ok=True)
        aside: List[str] = []
        if previous_folder:
            aside.append(previous_folder)
        if staged.folder != previous_folder and path.lexists(target):
            if _is_other_plugin(target, staged.name):
                raise InstallError(f"Folder {staged.folder!r} belongs to another plugin")
            aside.append(staged.folder)  # a broken leftover with the same folder name
        for folder in aside:
            source = path.join(plugin_path, folder)
            if path.lexists(source):
                rename(source, path.join(old_root, folder))
                moved.append(folder)
        rename(staged.staged_dir, target)
    except Exception as e:
        for folder in reversed(moved):
            try:
                rename(path.join(old_root, folder), path.join(plugin_path, folder))
            except Exception as restore_error:
                logger.critical(f"Could not restore {folder} from {old_root}: {restore_error}; recover() retries at next start")
                raise InstallError(f"Install failed ({e}) and the previous version is still in {old_root}")
        staged.discard()
        if isinstance(e, InstallError):
            raise
        raise InstallError(f"Could not move the plugin into place: {e}")
    staged.discard()
    return staged.folder


def remove_plugin_dir(plugin_dir: str, plugin_path: str) -> None:
    """Uninstall: move the folder out of plugins/ in one rename, then delete it.

    If the rename fails (Windows: a file in use) the folder stays whole and the error is raised;
    a partial delete can only happen in the staging folder, which recover() cleans."""
    transaction = path.join(staging_root(plugin_path), uuid.uuid4().hex)
    os.makedirs(path.join(transaction, "removed"))
    try:
        rename(plugin_dir, path.join(transaction, "removed", path.basename(plugin_dir)))
    except Exception:
        rmtree(transaction)
        raise
    try:
        rmtree(transaction)
    except Exception as e:
        logger.warning(f"Uninstalled, but {transaction} could not be fully deleted yet ({e}); cleaned at next start")


def recover(plugin_path: str) -> None:
    """At startup: put back previous versions an interrupted install moved aside, then delete staging."""
    root = staging_root(plugin_path)
    if not path.isdir(root):
        return
    for transaction in os.listdir(root):
        tx = path.join(root, transaction)
        old_root = path.join(tx, "old")
        stuck = False
        if path.isdir(old_root):
            for folder in os.listdir(old_root):
                target = path.join(plugin_path, folder)
                if not path.lexists(target):
                    try:
                        rename(path.join(old_root, folder), target)
                        logger.warning(f"Restored {folder} from an interrupted install")
                    except Exception as e:
                        logger.error(f"Could not restore {folder} from {old_root}: {e}")
                        stuck = True
        if stuck:
            continue  # never delete the only copy of a plugin
        try:
            rmtree(tx)
        except Exception as e:
            logger.error(f"Could not delete staging transaction {tx}: {e}")
    try:
        os.rmdir(root)
    except OSError:
        pass
