"""Eternal-Gauntlet plugin containment: skip plugins that keep failing at start, and guard against boot loops.

Not a sandbox: a plugin backend is still Python with the user's rights. This limits the damage a
**broken** plugin does to every later start.

Start ledger, <home>/settings/gauntlet-starts.json (loader only; see ETERNAL.md for the format).
Every loader start appends a "boot". For each plugin backend the loader starts, the boot records
its attempts: "starting", then "started" (the backend imported main.py, ran _migration, created
Plugin and opened its socket), "crashed" (its process ended first), "hung" (not started within
START_TIMEOUT seconds), "slow" (started after that, record mode only) or "stopped" (the loader
stopped it on purpose). A boot is "settled" once every backend has an outcome and the loader
stayed up SETTLE_SECONDS more, or when the loader shuts down on purpose. Every boot is unclean
until then: Decky on Windows is ended with TerminateProcess, so no exit hook can be relied on.

Decisions, made when the next boot begins:

- A plugin whose last two start attempts (same plugin files, across starts or within one) were
  crashes or hangs is skipped. It stays skipped at later starts until its files change (a newer
  version is installed), it is enabled again from Decky's plugin list, or Core asks to try it
  again (eternal/retry_plugin).
- Two unclean boots in a row within LOOP_WINDOW seconds: safe start. Only the essential plugins
  load (Core's plugin, and the plugins Core names). The plugin that was the culprit of both
  unclean boots (the first to crash or hang in it, else the last one still starting when it
  ended) is skipped for good, as above ("boot-loop").
- A third unclean boot, after a safe start: stand down. No plugin loads; Big Picture and Decky's
  own UI still do.

Within one start, a plugin that crashes or hangs at start is started once more after
RETRY_DELAY seconds; a second failure leaves it down and it is skipped at the next start.
Essential plugins are never skipped for failing and never ended for being slow.

Modes (eternal_policy.containment_mode): "off" writes nothing (upstream); "record" (default)
writes the ledger and the report with what *would* be skipped and changes nothing; "on" acts.

Report for Core, <home>/settings/gauntlet-containment.json (also eternal/get_containment):
which plugins this start skipped and why, which will be skipped at the next start, the start
mode, and the home folder's migration. Skipped plugins are listed by Decky as disabled, so the
frontend and every route keep working unchanged.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from asyncio import AbstractEventLoop, Task, sleep
from datetime import datetime, timezone
from hashlib import sha256
from logging import getLogger
from os import path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Set, cast

from . import eternal_failures, eternal_home, eternal_policy

if TYPE_CHECKING:
    from .plugin.plugin import PluginWrapper

logger = getLogger("EternalContainment")

LEDGER_NAME = "gauntlet-starts.json"
REPORT_NAME = "gauntlet-containment.json"
FORMAT_VERSION = 1
MAX_BOOTS = 20
START_TIMEOUT = 90.0     # seconds for a backend to import main.py and open its socket
SETTLE_SECONDS = 60.0    # up this long after every backend has an outcome: a clean start
LOOP_WINDOW = 600.0      # two unclean starts within this: safe start
STRIKES_TO_SKIP = 2
RETRY_DELAY = 2.0
POLL_INTERVAL = 0.25
MAX_ERROR_CHARS = 500

STRIKE_OUTCOMES = ("crashed", "hung")
SUCCESS_OUTCOMES = ("started", "slow")
STICKY_REASONS = ("crashed-at-start", "hung-at-start", "boot-loop")

Ledger = Dict[str, Any]
Boot = Dict[str, Any]


def _now_iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _short(error: str | None) -> str | None:
    if not error:
        return None
    error = str(error)
    return error if len(error) <= MAX_ERROR_CHARS else "..." + error[-MAX_ERROR_CHARS:]


def fingerprint(plugin_dir: str) -> str:
    """Changes when the plugin's files change (plugin.json, package.json, main.py): a new version."""
    digest = sha256()
    for name in ("plugin.json", "package.json", "main.py"):
        digest.update(name.encode())
        try:
            with open(path.join(plugin_dir, name), "rb") as f:
                digest.update(f.read())
        except OSError:
            digest.update(b"-")
    return digest.hexdigest()[:16]


# ----- files -----

def empty_ledger() -> Ledger:
    return {"format": FORMAT_VERSION, "resetAt": None, "releases": {}, "boots": []}


def read_ledger(file: str) -> Ledger:
    try:
        with open(file, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and cast(Dict[str, Any], data).get("format") == FORMAT_VERSION \
                and isinstance(cast(Dict[str, Any], data).get("boots"), list):
            ledger = cast(Ledger, data)
            if not isinstance(ledger.get("releases"), dict):
                ledger["releases"] = {}
            return ledger
    except FileNotFoundError:
        pass
    except Exception as e:
        logger.warning(f"Starting a new start ledger: {file} is unreadable ({e})")
    return empty_ledger()


def write_json(file: str, data: Dict[str, Any]) -> None:
    """Atomic replace, retried while a reader holds the file on Windows. Raises on failure."""
    os.makedirs(path.dirname(file), exist_ok=True)
    temp = f"{file}.{uuid.uuid4().hex}.tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    for attempt in range(10):
        try:
            os.replace(temp, file)
            return
        except PermissionError:
            if attempt == 9:
                os.remove(temp)
                raise
            time.sleep(0.05)


# ----- decisions (pure) -----

def _boot_clean(boot: Boot) -> bool:
    return bool(boot.get("settled")) or boot.get("ended") == "shutdown"


def unclean_run(ledger: Ledger, now: float) -> List[Boot]:
    """The unclean boots just before this one, newest first, within LOOP_WINDOW, after any reset."""
    reset = ledger.get("resetAt") or 0
    run: List[Boot] = []
    for boot in reversed(cast(List[Boot], ledger.get("boots", []))):
        epoch = float(boot.get("epoch", 0))
        if epoch < reset or now - epoch > LOOP_WINDOW or _boot_clean(boot):
            break
        run.append(boot)
    return run


def culprit(boot: Boot) -> Optional[str]:
    """The first plugin to crash or hang in this boot, else the last one still starting when it ended."""
    plugins = cast(Dict[str, Dict[str, Any]], boot.get("plugins", {}))
    first: tuple[float, str] | None = None
    for name, entry in plugins.items():
        for attempt in entry.get("attempts", []):
            if attempt.get("outcome") in STRIKE_OUTCOMES:
                when = float(attempt.get("epoch", 0))
                if first is None or when < first[0]:
                    first = (when, name)
    if first is not None:
        return first[1]
    for name in reversed(cast(List[str], boot.get("order", []))):
        attempts = plugins.get(name, {}).get("attempts", [])
        if attempts and attempts[-1].get("outcome") == "starting":
            return name
    return None


def decide_start(ledger: Ledger, now: float) -> Dict[str, Any]:
    """Mode for the boot that begins now: normal, safe or stand-down, and the boot-loop culprit."""
    run = unclean_run(ledger, now)
    decision: Dict[str, Any] = {"mode": "normal", "reason": None, "uncleanStarts": len(run), "culprit": None}
    if len(run) >= 2:
        first, second = culprit(run[0]), culprit(run[1])
        if first is not None and first == second:
            decision["culprit"] = first
        if len(run) >= 3 and run[0].get("mode") in ("safe", "stand-down"):
            decision.update(mode="stand-down", reason="unclean-after-safe-start")
        else:
            decision.update(mode="safe", reason="two-unclean-starts")
    return decision


def _since(ledger: Ledger, name: str) -> float:
    return max(float(ledger.get("resetAt") or 0), float(cast(Dict[str, Any], ledger.get("releases", {})).get(name) or 0))


def plugin_history(ledger: Ledger, name: str, fprint: str) -> Dict[str, Any]:
    """The plugin's recent start record with these files: consecutive strikes, and a skip carried over
    from the last start it was part of. A start that skipped it (no attempts) neither adds nor breaks."""
    since = _since(ledger, name)
    result: Dict[str, Any] = {"strikes": 0, "lastStrike": None, "carried": None}
    newest = True
    for boot in reversed(cast(List[Boot], ledger.get("boots", []))):
        if float(boot.get("epoch", 0)) < since:
            break
        entry = cast(Dict[str, Dict[str, Any]], boot.get("plugins", {})).get(name)
        if entry is None:
            continue
        if entry.get("fingerprint") != fprint:
            break  # other files: a different version, whose record does not count
        skipped = entry.get("skipped")
        if newest:
            newest = False
            if isinstance(skipped, dict) and cast(Dict[str, Any], skipped).get("enforced") \
                    and cast(Dict[str, Any], skipped).get("reason") in STICKY_REASONS:
                result["carried"] = skipped
        for attempt in reversed(cast(List[Dict[str, Any]], entry.get("attempts", []))):
            if float(attempt.get("epoch", 0)) < since:
                return result
            outcome = attempt.get("outcome")
            if outcome in STRIKE_OUTCOMES:
                result["strikes"] += 1
                if result["lastStrike"] is None:
                    result["lastStrike"] = attempt
            elif outcome in SUCCESS_OUTCOMES:
                return result
            # "starting" (the loader ended first) and "stopped" neither count nor break the run
    return result


def decide_plugin(ledger: Ledger, start: Dict[str, Any], name: str, folder: str, fprint: str,
                  essential: bool) -> Optional[Dict[str, Any]]:
    """Why this plugin is skipped at the boot that begins now, or None."""
    if start["mode"] == "stand-down":
        return {"reason": "stand-down"}
    if essential:
        return None
    history = plugin_history(ledger, name, fprint)
    carried = history["carried"]
    if carried is not None:
        return {"reason": carried.get("reason"), "since": carried.get("since"), "strikes": carried.get("strikes"),
                "error": carried.get("error")}
    if start.get("culprit") in (name, folder):
        last_strike = cast(Optional[Dict[str, Any]], history["lastStrike"])
        return {"reason": "boot-loop", "strikes": history["strikes"],
                "error": last_strike.get("error") if last_strike else None}
    if history["strikes"] >= STRIKES_TO_SKIP:
        last = cast(Dict[str, Any], history["lastStrike"])
        reason = "hung-at-start" if last.get("outcome") == "hung" else "crashed-at-start"
        return {"reason": reason, "strikes": history["strikes"], "error": last.get("error")}
    if start["mode"] == "safe":
        return {"reason": "safe-start"}
    return None


# ----- runtime -----

class Containment:
    """One loader start. Created by PluginManager.load_plugins before any plugin is imported."""

    def __init__(self, settings_dir: str, mode: str, essential: Set[str], loader: str,
                 loop: Optional[AbstractEventLoop] = None, clock: Callable[[], float] = time.time) -> None:
        self.mode = mode
        self.enforced = mode == "on"
        self.essential = essential
        self.loader = loader
        self.loop = loop
        self.clock = clock
        self.ledger_file = path.join(settings_dir, LEDGER_NAME)
        self.report_file = path.join(settings_dir, REPORT_NAME)
        self.ledger = read_ledger(self.ledger_file)
        now = clock()
        self.history: Ledger = json.loads(json.dumps(self.ledger))  # decisions read the boots before this one
        self.start = decide_start(self.history, now)
        self.boot: Boot = {
            "id": uuid.uuid4().hex[:12], "epoch": now, "startedAt": _now_iso(now), "loader": loader,
            "containment": mode, "enforced": self.enforced,
            "mode": self.start["mode"] if self.enforced else "normal",
            "decided": dict(self.start), "settled": False, "settledAt": None, "ended": None,
            "plugins": {}, "order": [],
        }
        self.will_skip: Dict[str, Dict[str, Any]] = {}
        self.watches: Dict[str, Task[None]] = {}
        self.settle_task: Optional[Task[None]] = None
        self.pending_retries = 0
        self.ledger["boots"] = (cast(List[Boot], self.ledger["boots"]) + [self.boot])[-MAX_BOOTS:]
        if self.start["mode"] != "normal":
            verb = "Starting" if self.enforced else "Would start (record only)"
            logger.warning(f"{verb} in {self.start['mode']} after {self.start['uncleanStarts']} unclean starts in a row"
                           + (f"; {self.start['culprit']} was loading in both" if self.start["culprit"] else ""))
        self.save()

    @classmethod
    def begin(cls, settings: Any, settings_dir: str, loop: Optional[AbstractEventLoop] = None) -> Optional["Containment"]:
        mode = eternal_policy.containment_mode(settings)
        if mode == "off":
            return None
        try:
            from .helpers import get_loader_version
            loader = get_loader_version()
        except Exception:
            loader = "unknown"
        try:
            return cls(settings_dir, mode, eternal_policy.essential_plugins(settings), loader, loop)
        except Exception as e:
            logger.error(f"Plugin containment is off for this start: {e}")
            return None

    # ----- plugin entries -----

    def _entry(self, plugin: PluginWrapper) -> Dict[str, Any]:
        plugins = cast(Dict[str, Dict[str, Any]], self.boot["plugins"])
        entry = plugins.get(plugin.name)
        if entry is None:
            entry = plugins[plugin.name] = {
                "folder": plugin.plugin_directory, "version": plugin.version,
                "fingerprint": fingerprint(path.join(plugin.plugin_path, plugin.plugin_directory)),
                "attempts": [], "skipped": None,
            }
        return entry

    def is_essential(self, plugin: PluginWrapper) -> bool:
        return plugin.name in self.essential or plugin.plugin_directory in self.essential

    def allow(self, plugin: PluginWrapper) -> Optional[Dict[str, Any]]:
        """At the boot's own import: the skip to apply (mode "on"), else None. Records would-be skips."""
        try:
            entry = self._entry(plugin)
            skip = decide_plugin(self.history, self.start, plugin.name, plugin.plugin_directory,
                                 entry["fingerprint"], self.is_essential(plugin))
            if skip is None:
                return None
            skip = {k: v for k, v in skip.items() if v is not None}
            skip.setdefault("since", self.boot["startedAt"])
            skip["enforced"] = self.enforced
            entry["skipped"] = skip
            if self.enforced:
                logger.warning(f"Skipping {plugin.get_display_name()} at this start: {skip['reason']}")
            else:
                logger.info(f"Would skip {plugin.get_display_name()} (record only): {skip['reason']}")
            self.save()
            return skip if self.enforced else None
        except Exception as e:
            logger.error(f"Containment could not judge {plugin.name}; loading it: {e}")
            return None

    def skipped_now(self, name: str) -> bool:
        entry = cast(Dict[str, Dict[str, Any]], self.boot["plugins"]).get(name)
        return bool(entry and entry.get("skipped") and cast(Dict[str, Any], entry["skipped"]).get("enforced"))

    def release(self, name: str) -> None:
        """Try a skipped plugin again (enabled by hand, or Core's Try again): its old strikes stop counting."""
        now = self.clock()
        cast(Dict[str, float], self.ledger["releases"])[name] = now
        cast(Dict[str, float], self.history["releases"])[name] = now
        entry = cast(Dict[str, Dict[str, Any]], self.boot["plugins"]).get(name)
        if entry is not None:
            entry["skipped"] = None
        self.will_skip.pop(name, None)
        logger.info(f"{name} will be tried again")
        self.save()

    def reset(self) -> List[str]:
        """Core's Load them again: forget every strike and unclean start. Returns the plugins this start skipped."""
        now = self.clock()
        self.ledger["resetAt"] = self.history["resetAt"] = now
        skipped = [name for name in cast(Dict[str, Any], self.boot["plugins"]) if self.skipped_now(name)]
        for entry in cast(Dict[str, Dict[str, Any]], self.boot["plugins"]).values():
            entry["skipped"] = None
        self.boot["mode"] = "normal"
        self.will_skip.clear()
        logger.info("Containment reset: every plugin is tried again")
        self.save()
        return skipped

    # ----- watching a start -----

    def watch(self, plugin: PluginWrapper, retry: Callable[[PluginWrapper], None]) -> None:
        """Called right after plugin.start(): follow it until it has started, crashed or hung."""
        if plugin.passive or plugin.proc is None:
            return
        try:
            entry = self._entry(plugin)
            entry["attempts"].append({"outcome": "starting", "epoch": self.clock()})
            self.boot["order"].append(plugin.name)
            self.save()
            if self.loop is not None:
                old = self.watches.pop(plugin.name, None)
                if old is not None and not old.done():
                    old.cancel()
                self.watches[plugin.name] = self.loop.create_task(self._watch(plugin, entry["attempts"][-1], retry))
        except Exception as e:
            logger.error(f"Containment could not watch {plugin.name}: {e}")

    async def _watch(self, plugin: PluginWrapper, attempt: Dict[str, Any], retry: Callable[[PluginWrapper], None]) -> None:
        deadline = time.monotonic() + START_TIMEOUT
        hung = False
        while True:
            event = getattr(plugin, "started_event", None)
            if getattr(plugin, "stopping", False):
                if attempt["outcome"] == "starting":
                    self._outcome(plugin, attempt, "stopped")
                return
            if event is not None and event.is_set():
                self._outcome(plugin, attempt, "slow" if hung else "started")
                return
            proc = plugin.proc
            if proc is None or not proc.is_alive():
                if event is not None and event.is_set():
                    continue  # it started, then ended: not a start failure
                if not hung:
                    self._crashed(plugin, attempt, proc.exitcode if proc is not None else None, retry)
                return
            if not hung and time.monotonic() >= deadline:
                hung = True
                self._hung(plugin, attempt, retry)
                if self.enforced and not self.is_essential(plugin):
                    return  # ended; record mode and essential plugins are left to finish ("slow")
            await sleep(POLL_INTERVAL)

    def _crashed(self, plugin: PluginWrapper, attempt: Dict[str, Any], code: int | None, retry: Callable[[PluginWrapper], None]) -> None:
        error = eternal_failures.current_error(plugin.name, "start")
        if code not in (0, None) or error is None:
            # A handled start failure records itself and exits with 0; anything else is recorded here.
            error = f"The backend process ended while starting (exit code {code})"
            eternal_failures.record(plugin.name, "start", error, folder=plugin.plugin_directory)
        self._outcome(plugin, attempt, "crashed", error)
        self._after_strike(plugin, retry)

    def _hung(self, plugin: PluginWrapper, attempt: Dict[str, Any], retry: Callable[[PluginWrapper], None]) -> None:
        error = f"The backend did not finish starting within {int(START_TIMEOUT)} s"
        eternal_failures.record(plugin.name, "start", error, folder=plugin.plugin_directory)
        self._outcome(plugin, attempt, "hung", error)
        if self.enforced and not self.is_essential(plugin):
            logger.warning(f"Ending {plugin.get_display_name()}: {error}")
            try:
                plugin.terminate(True)
            except Exception as e:
                logger.error(f"Could not end {plugin.name}: {e}")
            self._after_strike(plugin, retry)
        else:
            self._after_strike(plugin, None)

    def _after_strike(self, plugin: PluginWrapper, retry: Optional[Callable[[PluginWrapper], None]]) -> None:
        entry = self._entry(plugin)
        since = _since(self.ledger, plugin.name)
        mine = [a for a in entry["attempts"] if a.get("outcome") in STRIKE_OUTCOMES and float(a.get("epoch", 0)) >= since]
        history = plugin_history(self.ledger, plugin.name, entry["fingerprint"])
        if history["strikes"] >= STRIKES_TO_SKIP and not self.is_essential(plugin):
            last = cast(Dict[str, Any], history["lastStrike"])
            self.will_skip[plugin.name] = {
                "plugin": plugin.name, "folder": plugin.plugin_directory,
                "reason": "hung-at-start" if last.get("outcome") == "hung" else "crashed-at-start",
                "strikes": history["strikes"], "error": last.get("error"), "enforced": self.enforced,
            }
            verb = "will be skipped" if self.enforced else "would be skipped (record only)"
            logger.warning(f"{plugin.get_display_name()} failed to start {history['strikes']} times in a row; it {verb} at the next start")
            self.save()
        # One more try per start, unless this was already its second failure in a row (then it waits for the
        # next start, where it is skipped). Essential plugins always get their one more try.
        again = history["strikes"] < STRIKES_TO_SKIP or self.is_essential(plugin)
        if self.enforced and retry is not None and len(mine) == 1 and again and self.loop is not None:
            logger.info(f"Starting {plugin.get_display_name()} once more in {RETRY_DELAY:.0f} s")
            self.pending_retries += 1

            def again_now() -> None:
                self.pending_retries -= 1
                retry(plugin)
            self.loop.call_later(RETRY_DELAY, again_now)

    def _outcome(self, plugin: PluginWrapper, attempt: Dict[str, Any], outcome: str, error: str | None = None) -> None:
        attempt["outcome"] = outcome
        attempt["epoch"] = self.clock()
        if error:
            attempt["error"] = _short(error)
        if outcome in SUCCESS_OUTCOMES:
            self.will_skip.pop(plugin.name, None)
        self.save()

    # ----- the boot as a whole -----

    def all_queued(self) -> None:
        """Every plugin of the boot was imported: settle once they all have an outcome."""
        if self.loop is not None and self.settle_task is None:
            self.settle_task = self.loop.create_task(self._settle())

    def starting_count(self) -> int:
        count = 0
        for entry in cast(Dict[str, Dict[str, Any]], self.boot["plugins"]).values():
            attempts = entry.get("attempts", [])
            if attempts and attempts[-1].get("outcome") == "starting":
                count += 1
        return count

    def busy(self) -> bool:
        return self.starting_count() > 0 or self.pending_retries > 0

    async def _settle(self) -> None:
        # Settled: nothing starting and no retry pending for SETTLE_SECONDS (bounded, so a plugin that never
        # finishes starting cannot keep the boot unclean forever).
        give_up = time.monotonic() + 3 * (START_TIMEOUT + RETRY_DELAY) + SETTLE_SECONDS
        while True:
            while self.busy() and time.monotonic() < give_up:
                await sleep(1)
            await sleep(SETTLE_SECONDS)
            if not self.busy() or time.monotonic() >= give_up:
                break
        self.mark_settled()

    def mark_settled(self) -> None:
        self.boot["settled"] = True
        self.boot["settledAt"] = _now_iso(self.clock())
        logger.info("This start is settled (clean)")
        self.save()

    def shutdown(self) -> None:
        """A deliberate stop (not a TerminateProcess): the boot counts as clean."""
        self.boot["ended"] = "shutdown"
        for task in self.watches.values():
            task.cancel()
        if self.settle_task is not None:
            self.settle_task.cancel()
        self.save()

    # ----- report -----

    def report(self) -> Dict[str, Any]:
        skipped: List[Dict[str, Any]] = []
        for name, entry in cast(Dict[str, Dict[str, Any]], self.boot["plugins"]).items():
            skip = entry.get("skipped")
            if isinstance(skip, dict):
                item: Dict[str, Any] = {"plugin": name, "folder": entry.get("folder"), "version": entry.get("version")}
                item.update(cast(Dict[str, Any], skip))
                skipped.append(item)
        start = {
            "id": self.boot["id"], "startedAt": self.boot["startedAt"], "mode": self.boot["mode"],
            "wouldBe": self.start["mode"], "reason": self.start["reason"],
            "uncleanStarts": self.start["uncleanStarts"], "culprit": self.start["culprit"],
            "settled": self.boot["settled"],
        }
        return {
            "format": FORMAT_VERSION, "updated": _now_iso(self.clock()), "loader": self.loader,
            "containment": self.mode, "start": start, "skipped": skipped,
            "willSkip": list(self.will_skip.values()), "home": eternal_home.migration_state(),
        }

    def save(self) -> None:
        """Ledger and report. Never raises: containment must never stop a plugin from loading."""
        try:
            write_json(self.ledger_file, self.ledger)
        except Exception as e:
            logger.error(f"Could not write {self.ledger_file}: {e}")
        try:
            write_json(self.report_file, self.report())
            eternal_home.mirror_settings_file(self.report_file)
        except Exception as e:
            logger.error(f"Could not write {self.report_file}: {e}")


def read_report(file: str) -> Dict[str, Any]:
    try:
        with open(file, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return cast(Dict[str, Any], data)
    except FileNotFoundError:
        pass
    except Exception as e:
        logger.warning(f"Ignoring unreadable {file}: {e}")
    return {"format": FORMAT_VERSION, "containment": "off", "skipped": [], "willSkip": []}


def register_routes(context: Any) -> None:
    def current() -> Optional[Containment]:
        return cast(Optional[Containment], getattr(context, "containment", None))

    async def get_containment() -> Dict[str, Any]:
        containment = current()
        if containment is None:
            return {"format": FORMAT_VERSION, "containment": "off", "skipped": [], "willSkip": [],
                    "home": eternal_home.migration_state()}
        return containment.report()

    async def retry_plugin(name: str) -> bool:
        """Core's Try <plugin> again: release it and load it now. False when it is not installed."""
        containment = current()
        folder = context.plugin_browser.find_plugin_folder(str(name))
        if folder is None:
            return False
        if containment is not None:
            containment.release(str(name))
        loader = context.plugin_loader
        loader.plugins.pop(str(name), None)
        await loader.import_plugin(path.join(loader.plugin_path, folder, "main.py"), folder)
        return True

    async def reset() -> List[str]:
        """Core's Load them again (after a safe start): every skipped plugin is loaded now."""
        containment = current()
        if containment is None:
            return []
        names = containment.reset()
        for name in names:
            await retry_plugin(name)
        return names

    context.ws.add_route("eternal/get_containment", get_containment)
    context.ws.add_route("eternal/retry_plugin", retry_plugin)
    context.ws.add_route("eternal/containment_reset", reset)
