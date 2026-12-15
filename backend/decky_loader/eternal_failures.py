"""Eternal-Gauntlet failure report: plugin load and install failures, for Core Health.

The file is <homebrew>/settings/gauntlet-failures.json (see ETERNAL.md for the format). It holds
the failures that are still current: a later success of the same plugin and stage removes the
entry, a repeat failure replaces it and raises its count. Writing it never raises: a report that
cannot be written is logged and dropped, and never breaks a load or an install.

Written by the loader process and by each plugin's backend process (stage "start"), with
read-modify-write and an atomic replace. The read-modify-write holds an OS lock on a sibling
lock file (<file>.lock) across processes, and a thread lock inside it (the loader writes from its
event loop and from worker threads). If the OS lock cannot be had within LOCK_TIMEOUT seconds the
report is written anyway (logged once per process): a stale lock must never lose a report.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from logging import getLogger
from os import path, remove, replace, makedirs
from time import monotonic, sleep
from typing import Any, Dict, Generator, List, Optional, cast

logger = getLogger("EternalFailures")

FILE_NAME = "gauntlet-failures.json"
FORMAT_VERSION = 1
MAX_ENTRIES = 50
MAX_ERROR_CHARS = 4000
STAGES = ("scan", "load", "start", "frontend", "install", "uninstall")
LOCK_TIMEOUT = 2.0  # seconds to wait for another process's write
LOCK_RETRY_DELAY = 0.02

# Serializes every read-modify-write of the file in this process (read() takes no lock: it only
# reads a file that is always replaced whole).
_lock = threading.Lock()


def _reset_lock_in_child() -> None:
    # A plugin backend forked (Linux) while another loader thread held the lock would otherwise
    # inherit it locked and hang on its first record("start").
    global _lock
    _lock = threading.Lock()


if sys.platform != "win32":  # no fork on Windows
    os.register_at_fork(after_in_child=_reset_lock_in_child)

_lock_timeout_logged = False


def _try_lock(fd: int) -> bool:
    """One non-blocking attempt at an exclusive OS lock on the open lock file."""
    try:
        if sys.platform == "win32":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fd: int) -> None:
    if sys.platform == "win32":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_UN)


@contextmanager
def _file_lock(file: str) -> Generator[None, None, None]:
    """Cross-process lock on <file>.lock, waited for up to LOCK_TIMEOUT. Without it, go on unlocked."""
    global _lock_timeout_logged
    fd: Optional[int] = None
    locked = False
    try:
        makedirs(path.dirname(file), exist_ok=True)
        fd = os.open(f"{file}.lock", os.O_RDWR | os.O_CREAT, 0o644)
        deadline = monotonic() + LOCK_TIMEOUT
        while not (locked := _try_lock(fd)) and monotonic() < deadline:
            sleep(LOCK_RETRY_DELAY)
    except OSError as e:
        logger.debug(f"No lock file for {file}: {e}")
    if not locked and not _lock_timeout_logged:
        _lock_timeout_logged = True
        logger.warning(f"Could not lock {file}.lock within {LOCK_TIMEOUT} s; writing without it")
    try:
        yield
    finally:
        if fd is not None:
            try:
                if locked:
                    _unlock(fd)
            except OSError as e:
                logger.warning(f"Could not unlock {file}.lock: {e}")
            finally:
                os.close(fd)


@contextmanager
def _exclusive(file: str) -> Generator[None, None, None]:
    """The read-modify-write guard: the OS lock across processes, the thread lock inside it.
    The lock file is never deleted: removing it would let two writers lock different files."""
    with _file_lock(file):
        with _lock:
            yield


def default_path() -> str:
    from .localplatform.localplatform import get_privileged_path
    return path.join(get_privileged_path(), "settings", FILE_NAME)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _loader_version() -> str:
    try:
        from .helpers import get_loader_version
        return get_loader_version()
    except Exception:
        return "unknown"


def read(file: Optional[str] = None) -> Dict[str, Any]:
    file = file or default_path()
    try:
        with open(file, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            report = cast(Dict[str, Any], data)
            if isinstance(report.get("failures"), list):
                return report
    except FileNotFoundError:
        pass
    except Exception as e:
        logger.warning(f"Ignoring unreadable {file}: {e}")
    return {"format": FORMAT_VERSION, "updated": None, "failures": []}


def _write(file: str, failures: List[Dict[str, Any]]) -> None:
    data = {"format": FORMAT_VERSION, "updated": _now(), "failures": failures[-MAX_ENTRIES:]}
    makedirs(path.dirname(file), exist_ok=True)
    temp = f"{file}.{uuid.uuid4().hex}.tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    # Windows refuses the replace while a reader holds the file open; retry briefly.
    for attempt in range(10):
        try:
            replace(temp, file)
            break
        except PermissionError:
            if attempt == 9:
                remove(temp)
                raise
            sleep(0.05)
    # Gauntlet's own home folder: the old homebrew\settings keeps a current copy for one release.
    from . import eternal_home
    eternal_home.mirror_settings_file(file)


def record(plugin: str, stage: str, error: str | BaseException, folder: str | None = None,
           file: Optional[str] = None) -> None:
    """Record that `plugin` failed at `stage`. Never raises."""
    try:
        file = file or default_path()
        if isinstance(error, BaseException):
            error = f"{type(error).__name__}: {error}"
        error = str(error)
        if len(error) > MAX_ERROR_CHARS:
            error = "..." + error[-MAX_ERROR_CHARS:]  # keep the end: a traceback's last lines name the error
        loader = _loader_version()
        with _exclusive(file):
            failures = read(file)["failures"]
            count = 1
            kept: List[Dict[str, Any]] = []
            for entry in failures:
                if entry.get("plugin") == plugin and entry.get("stage") == stage:
                    count += int(entry.get("count", 1))
                else:
                    kept.append(entry)
            kept.append({
                "plugin": plugin,
                "folder": folder,
                "stage": stage,
                "error": error,
                "time": _now(),
                "count": count,
                "loader": loader,
            })
            _write(file, kept)
    except Exception as e:
        logger.error(f"Could not record the {stage} failure of {plugin}: {e}")


def current_error(plugin: str, stage: str, file: Optional[str] = None) -> Optional[str]:
    """The recorded error of `plugin` at `stage`, or None. Never raises."""
    try:
        for entry in read(file or default_path())["failures"]:
            if entry.get("plugin") == plugin and entry.get("stage") == stage:
                return str(entry.get("error") or "")
    except Exception:
        pass
    return None


def clear(plugin: str, stage: str, file: Optional[str] = None) -> None:
    """Remove the entry for `plugin` at `stage` after a success. Never raises."""
    try:
        file = file or default_path()
        with _exclusive(file):
            failures = read(file)["failures"]
            kept = [e for e in failures if not (e.get("plugin") == plugin and e.get("stage") == stage)]
            if len(kept) != len(failures):
                _write(file, kept)
    except Exception as e:
        logger.error(f"Could not clear the {stage} failure of {plugin}: {e}")


def forget(plugin: str, file: Optional[str] = None) -> None:
    """Remove every entry of `plugin` (it was uninstalled). Never raises."""
    try:
        file = file or default_path()
        with _exclusive(file):
            failures = read(file)["failures"]
            kept = [e for e in failures if e.get("plugin") != plugin]
            if len(kept) != len(failures):
                _write(file, kept)
    except Exception as e:
        logger.error(f"Could not forget the failures of {plugin}: {e}")


def keep_only(stage: str, plugins: set[str], file: Optional[str] = None) -> None:
    """Drop the entries of `stage` whose plugin is not in `plugins` (a rescan's current set). Never raises."""
    try:
        file = file or default_path()
        with _exclusive(file):
            failures = read(file)["failures"]
            kept = [e for e in failures if e.get("stage") != stage or e.get("plugin") in plugins]
            if len(kept) != len(failures):
                _write(file, kept)
    except Exception as e:
        logger.error(f"Could not prune {stage} failures: {e}")


def register_routes(context: Any) -> None:
    async def report_frontend_failure(plugin: str, error: str) -> None:
        record(str(plugin), "frontend", str(error))

    async def report_frontend_loaded(plugin: str) -> None:
        clear(str(plugin), "frontend")

    async def get_failures() -> Dict[str, Any]:
        return read()

    context.ws.add_route("eternal/report_frontend_failure", report_frontend_failure)
    context.ws.add_route("eternal/report_frontend_loaded", report_frontend_loaded)
    context.ws.add_route("eternal/get_failures", get_failures)
