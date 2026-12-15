"""Plugin containment: plugins that keep failing at start are skipped and named; the boot-loop guard.

Run: PYTHONPATH=backend python3 -X utf8 -m unittest discover -s tests -p test_eternal_containment.py
"""
import asyncio
import json
import multiprocessing
import os
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eternal_stubs  # noqa: E402

eternal_stubs.install()

from decky_loader import eternal_containment as ec, eternal_failures, eternal_policy  # noqa: E402
from decky_loader import loader as loader_module  # noqa: E402

T0 = 1_800_000_000.0


class Clock:
    def __init__(self, now=T0):
        self.now = now

    def __call__(self):
        return self.now


class FakeProc:
    def __init__(self, alive=True, exitcode=None):
        self.alive, self.exitcode = alive, exitcode

    def is_alive(self):
        return self.alive

    def die(self, code):
        self.alive, self.exitcode = False, code


class FakePlugin:
    """What containment reads of a PluginWrapper."""

    def __init__(self, root, name, folder=None, main="class Plugin: pass\n"):
        self.name = name
        self.plugin_directory = folder or name
        self.plugin_path = os.path.join(root, "plugins")
        self.version = "1.0.0"
        self.passive = False
        self.stopping = False
        self.terminated = []
        folder_path = os.path.join(self.plugin_path, self.plugin_directory)
        os.makedirs(folder_path, exist_ok=True)
        with open(os.path.join(folder_path, "plugin.json"), "w") as f:
            json.dump({"name": name, "author": "me", "flags": []}, f)
        with open(os.path.join(folder_path, "main.py"), "w") as f:
            f.write(main)
        self.new_process()

    def new_process(self):
        self.proc = FakeProc()
        self.started_event = types.SimpleNamespace(flag=False, is_set=lambda: self.started_event.flag)

    def started(self):
        self.started_event.flag = True

    def terminate(self, kill=False):
        self.terminated.append(kill)
        self.proc.die(-9)

    def get_display_name(self):
        return self.name


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings = os.path.join(self.tmp.name, "settings")
        self.failures = os.path.join(self.settings, eternal_failures.FILE_NAME)
        patcher = mock.patch.object(eternal_failures, "default_path", return_value=self.failures)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.clock = Clock()
        self.plugins = {}

    def plugin(self, name, folder=None):
        if name not in self.plugins:
            self.plugins[name] = FakePlugin(self.tmp.name, name, folder)
        return self.plugins[name]

    def boot(self, mode="on", essential=("gaming-mode",), advance=30.0):
        self.clock.now += advance
        return ec.Containment(self.settings, mode, set(essential), "v3.3.1", None, self.clock)

    def attempt(self, c, name, outcome, error=None):
        """One start attempt with an outcome, as the watcher records it."""
        plugin = self.plugin(name)
        c.watch(plugin, lambda p: None)
        entry = c.boot["plugins"][name]
        self.clock.now += 1
        c._outcome(plugin, entry["attempts"][-1], outcome, error)

    def settle(self, c):
        c.mark_settled()

    def ledger(self):
        with open(os.path.join(self.settings, ec.LEDGER_NAME), encoding="utf-8") as f:
            return json.load(f)

    def report(self):
        with open(os.path.join(self.settings, ec.REPORT_NAME), encoding="utf-8") as f:
            return json.load(f)


class PluginStrikeTests(Base):
    def test_two_failed_starts_in_one_start_skip_it_next_time(self):
        c = self.boot()
        self.assertIsNone(c.allow(self.plugin("Forge")))
        self.attempt(c, "Forge", "crashed", "ImportError: no module named shiny")
        self.attempt(c, "Forge", "crashed", "ImportError: no module named shiny")
        self.settle(c)
        c = self.boot()
        skip = c.allow(self.plugin("Forge"))
        self.assertEqual(skip["reason"], "crashed-at-start")
        self.assertEqual(skip["strikes"], 2)
        self.assertIn("shiny", skip["error"])
        [item] = self.report()["skipped"]
        self.assertEqual((item["plugin"], item["folder"], item["reason"], item["enforced"]),
                         ("Forge", "Forge", "crashed-at-start", True))

    def test_failures_across_starts_count_and_a_success_breaks_the_run(self):
        c = self.boot(); c.allow(self.plugin("P")); self.attempt(c, "P", "crashed"); self.settle(c)
        c = self.boot(); self.assertIsNone(c.allow(self.plugin("P"))); self.attempt(c, "P", "started"); self.settle(c)
        c = self.boot(); self.assertIsNone(c.allow(self.plugin("P"))); self.attempt(c, "P", "crashed"); self.settle(c)
        c = self.boot(); self.assertIsNone(c.allow(self.plugin("P"))); self.attempt(c, "P", "hung"); self.settle(c)
        c = self.boot()
        self.assertEqual(c.allow(self.plugin("P"))["reason"], "hung-at-start")

    def test_the_skip_lasts_until_the_files_change(self):
        c = self.boot(); c.allow(self.plugin("P"))
        self.attempt(c, "P", "crashed"); self.attempt(c, "P", "crashed"); self.settle(c)
        for _ in range(3):
            c = self.boot()
            self.assertEqual(c.allow(self.plugin("P"))["reason"], "crashed-at-start")
            self.settle(c)
        self.assertEqual(c.report()["skipped"][0]["since"], self.ledger()["boots"][1]["startedAt"])
        with open(os.path.join(self.tmp.name, "plugins", "P", "main.py"), "a") as f:
            f.write("# 1.0.1\n")
        c = self.boot()
        self.assertIsNone(c.allow(self.plugin("P")))

    def test_enabling_it_again_releases_it(self):
        c = self.boot(); c.allow(self.plugin("P"))
        self.attempt(c, "P", "crashed"); self.attempt(c, "P", "crashed"); self.settle(c)
        c = self.boot()
        self.assertIsNotNone(c.allow(self.plugin("P")))
        self.assertTrue(c.skipped_now("P"))
        c.release("P")
        self.assertFalse(c.skipped_now("P"))
        self.attempt(c, "P", "crashed")  # one failure after a release is not two
        self.settle(c)
        c = self.boot()
        self.assertIsNone(c.allow(self.plugin("P")))

    def test_essential_plugins_are_never_skipped_for_failing(self):
        c = self.boot(); c.allow(self.plugin("Playhub", "gaming-mode"))
        self.attempt(c, "Playhub", "crashed"); self.attempt(c, "Playhub", "crashed"); self.settle(c)
        c = self.boot()
        self.assertIsNone(c.allow(self.plugin("Playhub", "gaming-mode")))

    def test_record_mode_names_but_loads(self):
        c = self.boot("record"); c.allow(self.plugin("P"))
        self.attempt(c, "P", "crashed"); self.attempt(c, "P", "crashed"); self.settle(c)
        c = self.boot("record")
        self.assertIsNone(c.allow(self.plugin("P")))
        [item] = self.report()["skipped"]
        self.assertEqual((item["reason"], item["enforced"]), ("crashed-at-start", False))
        self.assertEqual(self.report()["containment"], "record")
        self.attempt(c, "P", "started")
        self.settle(c)
        c = self.boot("on")  # switched on later: its record already broke the run
        self.assertIsNone(c.allow(self.plugin("P")))

    def test_corrupt_ledger_starts_over(self):
        os.makedirs(self.settings)
        with open(os.path.join(self.settings, ec.LEDGER_NAME), "w") as f:
            f.write("{nope")
        c = self.boot()
        self.assertIsNone(c.allow(self.plugin("P")))
        self.assertEqual(len(self.ledger()["boots"]), 1)

    def test_ledger_is_bounded(self):
        for _ in range(ec.MAX_BOOTS + 5):
            self.settle(self.boot())
        self.assertEqual(len(self.ledger()["boots"]), ec.MAX_BOOTS)


class BootLoopTests(Base):
    def unclean(self, loading=("Forge",), mode="on", advance=30.0):
        """A start that never settled: the loader ended while these were starting."""
        c = self.boot(mode, advance=advance)
        for name in loading:
            if c.allow(self.plugin(name)) is None:
                c.watch(self.plugin(name), lambda p: None)
        return c

    def test_two_unclean_starts_mean_safe_start_and_the_culprit_is_skipped(self):
        self.settle(self.boot())
        self.unclean(("Awesome Mix", "Forge"))
        self.unclean(("Awesome Mix", "Forge"))
        c = self.boot()
        self.assertEqual(c.start["mode"], "safe")
        self.assertEqual(c.start["culprit"], "Forge")  # the last one still starting in both
        self.assertEqual(c.allow(self.plugin("Forge"))["reason"], "boot-loop")
        self.assertEqual(c.allow(self.plugin("Awesome Mix"))["reason"], "safe-start")
        self.assertIsNone(c.allow(self.plugin("Playhub", "gaming-mode")))
        self.assertEqual(self.report()["start"]["mode"], "safe")
        self.assertEqual(self.report()["start"]["uncleanStarts"], 2)
        self.settle(c)
        c = self.boot()  # the safe start settled: a normal start, the culprit still out
        self.assertEqual(c.start["mode"], "normal")
        self.assertIsNone(c.allow(self.plugin("Awesome Mix")))
        self.assertEqual(c.allow(self.plugin("Forge"))["reason"], "boot-loop")

    def test_the_first_to_crash_is_the_culprit(self):
        for _ in range(2):
            c = self.unclean(("A", "B"))
            entry = c.boot["plugins"]["A"]
            self.clock.now += 1
            c._outcome(self.plugin("A"), entry["attempts"][-1], "crashed", "boom")
        c = self.boot()
        self.assertEqual(c.start["culprit"], "A")

    def test_different_culprits_quarantine_nobody(self):
        self.unclean(("A",))
        self.unclean(("B",))
        c = self.boot()
        self.assertEqual(c.start["mode"], "safe")
        self.assertIsNone(c.start["culprit"])
        self.assertEqual(c.allow(self.plugin("A"))["reason"], "safe-start")
        self.settle(c)
        c = self.boot()
        self.assertIsNone(c.allow(self.plugin("A")))

    def test_unclean_starts_far_apart_are_no_loop(self):
        self.unclean(("A",))
        self.unclean(("A",), advance=ec.LOOP_WINDOW + 60)
        c = self.boot()
        self.assertEqual(c.start["mode"], "normal")

    def test_a_deliberate_shutdown_is_clean(self):
        self.unclean(("A",)).shutdown()
        self.unclean(("A",))
        self.assertEqual(self.boot().start["mode"], "normal")

    def test_unclean_after_safe_start_stands_down(self):
        self.unclean(("A",))
        self.unclean(("A",))
        safe = self.boot()
        self.assertEqual(safe.start["mode"], "safe")  # and this one never settles either
        c = self.boot()
        self.assertEqual(c.start["mode"], "stand-down")
        self.assertEqual(c.allow(self.plugin("Playhub", "gaming-mode"))["reason"], "stand-down")
        self.settle(c)
        self.assertEqual(self.boot().start["mode"], "normal")

    def test_record_mode_never_acts(self):
        for _ in range(3):
            self.unclean(("A",), mode="record")
        c = self.boot("record")
        self.assertEqual(c.boot["mode"], "normal")
        self.assertEqual(self.report()["start"]["wouldBe"], "safe")  # record boots are never "safe"
        self.assertIsNone(c.allow(self.plugin("A")))
        self.assertIsNone(c.allow(self.plugin("B")))

    def test_load_them_again(self):
        self.unclean(("A",))
        self.unclean(("A",))
        c = self.boot()
        c.allow(self.plugin("A")); c.allow(self.plugin("B"))
        self.assertEqual(sorted(c.reset()), ["A", "B"])
        self.assertEqual(c.boot["mode"], "normal")
        self.settle(c)
        c = self.boot()
        self.assertEqual(c.start["mode"], "normal")
        self.assertIsNone(c.allow(self.plugin("A")))


class WatchTests(Base):
    """The watcher on a real event loop, with fake processes."""

    def setUp(self):
        super().setUp()
        for name, value in (("START_TIMEOUT", 0.3), ("POLL_INTERVAL", 0.01), ("RETRY_DELAY", 0.01)):
            patcher = mock.patch.object(ec, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_watch(self, mode, plugin, act, essential=("gaming-mode",)):
        retries = []

        async def main():
            c = ec.Containment(self.settings, mode, set(essential), "v3.3.1", asyncio.get_running_loop(), self.clock)
            c.allow(plugin)
            c.watch(plugin, retries.append)
            await act(plugin)
            await asyncio.wait_for(c.watches[plugin.name], 5)
            await asyncio.sleep(0.05)  # a scheduled retry
            return c
        return asyncio.run(main()), retries

    def outcomes(self, c, name):
        return [a["outcome"] for a in c.boot["plugins"][name]["attempts"]]

    def test_started(self):
        async def act(p):
            await asyncio.sleep(0.05); p.started()
        c, retries = self.run_watch("on", self.plugin("P"), act)
        self.assertEqual(self.outcomes(c, "P"), ["started"])
        self.assertEqual(retries, [])

    def test_crash_is_recorded_and_retried_once(self):
        async def act(p):
            await asyncio.sleep(0.02); p.proc.die(3)
        c, retries = self.run_watch("on", self.plugin("P"), act)
        self.assertEqual(self.outcomes(c, "P"), ["crashed"])
        self.assertEqual(retries, [self.plugin("P")])
        [entry] = eternal_failures.read(self.failures)["failures"]
        self.assertEqual(entry["stage"], "start")
        self.assertIn("exit code 3", entry["error"])

    def test_a_handled_start_failure_keeps_its_own_record(self):
        eternal_failures.record("P", "start", "Traceback...\nImportError: nope", folder="P")
        async def act(p):
            p.proc.die(0)
        c, _ = self.run_watch("on", self.plugin("P"), act)
        [entry] = eternal_failures.read(self.failures)["failures"]
        self.assertEqual(entry["count"], 1)
        self.assertIn("nope", c.boot["plugins"]["P"]["attempts"][0]["error"])

    def test_hang_is_ended_and_retried(self):
        async def act(p):
            pass
        c, retries = self.run_watch("on", self.plugin("P"), act)
        self.assertEqual(self.outcomes(c, "P"), ["hung"])
        self.assertEqual(self.plugin("P").terminated, [True])
        self.assertEqual(len(retries), 1)
        self.assertIn("did not finish starting", eternal_failures.read(self.failures)["failures"][0]["error"])

    def test_second_failure_names_it_for_the_next_start_and_is_not_retried(self):
        c = self.boot(); c.allow(self.plugin("P")); self.attempt(c, "P", "crashed"); self.settle(c)
        async def act(p):
            p.proc.die(1)
        c, retries = self.run_watch("on", self.plugin("P"), act)
        self.assertEqual(retries, [])  # already its second failure in a row: it waits for the next start
        [item] = c.report()["willSkip"]
        self.assertEqual((item["plugin"], item["reason"], item["strikes"]), ("P", "crashed-at-start", 2))

    def test_record_mode_leaves_a_slow_plugin_alone(self):
        async def act(p):
            await asyncio.sleep(0.5); p.started()
        c, retries = self.run_watch("record", self.plugin("P"), act)
        self.assertEqual(self.outcomes(c, "P"), ["slow"])
        self.assertEqual(self.plugin("P").terminated, [])
        self.assertEqual(retries, [])
        self.assertEqual(c.report()["willSkip"], [])

    def test_an_essential_plugin_is_never_ended(self):
        async def act(p):
            await asyncio.sleep(0.5); p.started()
        c, _ = self.run_watch("on", self.plugin("Playhub", "gaming-mode"), act)
        self.assertEqual(self.outcomes(c, "Playhub"), ["slow"])
        self.assertEqual(self.plugin("Playhub").terminated, [])

    def test_a_stop_is_not_a_failure(self):
        async def act(p):
            p.stopping = True; p.proc.die(-15)
        c, retries = self.run_watch("on", self.plugin("P"), act)
        self.assertEqual(self.outcomes(c, "P"), ["stopped"])
        self.assertEqual(retries, [])
        self.assertEqual(eternal_failures.read(self.failures)["failures"], [])

    def test_settles_once_every_plugin_has_an_outcome(self):
        with mock.patch.object(ec, "SETTLE_SECONDS", 0.05):
            async def main():
                c = ec.Containment(self.settings, "on", set(), "v3.3.1", asyncio.get_running_loop(), self.clock)
                p = self.plugin("P")
                c.allow(p); c.watch(p, lambda _: None)
                c.all_queued()
                await asyncio.sleep(0.1)
                self.assertFalse(c.boot["settled"])
                p.started()
                await asyncio.wait_for(c.settle_task, 5)
                return c
            c = asyncio.run(main())
        self.assertTrue(self.ledger()["boots"][-1]["settled"])


def real_backend(event, behaviour):
    """Module level (spawn pickles it): a stand-in backend process."""
    if behaviour == "start":
        event.set()
        time.sleep(5)
    elif behaviour == "crash":
        raise SystemExit(4)
    else:
        time.sleep(5)


class RealProcessTests(Base):
    """The watcher against real processes and a real multiprocessing Event, as PluginWrapper.start makes them."""

    def setUp(self):
        super().setUp()
        for name, value in (("START_TIMEOUT", 1.5), ("POLL_INTERVAL", 0.02), ("RETRY_DELAY", 60)):
            patcher = mock.patch.object(ec, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_real(self, behaviour):
        ctx = multiprocessing.get_context("spawn")
        plugin = self.plugin("P")
        plugin.started_event = ctx.Event()
        plugin.proc = ctx.Process(target=real_backend, args=(plugin.started_event, behaviour))
        plugin.terminate = lambda kill=False: plugin.proc.kill()
        plugin.proc.start()
        self.addCleanup(plugin.proc.join, 5)
        self.addCleanup(lambda: plugin.proc.is_alive() and plugin.proc.kill())

        async def main():
            c = ec.Containment(self.settings, "on", set(), "v3.3.1", asyncio.get_running_loop(), self.clock)
            c.allow(plugin)
            c.watch(plugin, lambda _: None)
            await asyncio.wait_for(c.watches["P"], 15)
            return c
        c = asyncio.run(main())
        return c.boot["plugins"]["P"]["attempts"][-1]

    def test_started(self):
        self.assertEqual(self.run_real("start")["outcome"], "started")

    def test_crashed(self):
        attempt = self.run_real("crash")
        self.assertEqual(attempt["outcome"], "crashed")
        self.assertIn("exit code 4", attempt["error"])

    def test_hung_and_ended(self):
        self.assertEqual(self.run_real("hang")["outcome"], "hung")


class BackendSignalTests(unittest.TestCase):
    """sandboxed_plugin sets the started event only after main.py imported and its socket is open."""

    def run_plugin(self, source):
        from decky_loader.plugin import sandboxed_plugin as sp
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = os.path.join(tmp.name, "plugins", "Demo")
        os.makedirs(folder)
        for kind in ("logs", "settings", "data"):
            os.makedirs(os.path.join(tmp.name, kind, "Demo"))
        main = os.path.join(folder, "main.py")
        with open(main, "w", encoding="utf-8") as f:
            f.write(source)
        plugin = sp.SandboxedPlugin("Demo", False, [], main, "Demo", os.path.join(tmp.name, "plugins"), "1.0.0", "me", 1)
        import logging
        handlers, level = logging.root.handlers[:], logging.root.level

        def restore_logging():
            for h in logging.root.handlers:
                if h not in handlers:
                    h.close()
            logging.root.handlers[:] = handlers
            logging.root.setLevel(level)
        self.addCleanup(restore_logging)
        started = multiprocessing.Event()
        socket = mock.Mock()
        socket.setup_server = mock.AsyncMock()
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        run_forever = loop.run_forever
        loop.run_forever = lambda: (loop.call_later(0.1, loop.stop), run_forever())
        saved_modules = dict(sys.modules)
        self.addCleanup(lambda: (sys.modules.clear(), sys.modules.update(saved_modules)))
        with mock.patch.object(eternal_failures, "default_path", return_value=os.path.join(tmp.name, "f.json")), \
                mock.patch.object(sp, "setgid"), mock.patch.object(sp, "setuid"), \
                mock.patch.object(sp, "get_username", return_value="u"), \
                mock.patch.object(sp, "get_home_path", return_value=tmp.name), \
                mock.patch.object(sp, "get_event_loop", return_value=loop), \
                mock.patch.object(sp, "new_event_loop", return_value=loop), mock.patch.object(sp, "set_event_loop"), \
                mock.patch.object(sp.helpers, "get_homebrew_path", return_value=tmp.name), \
                mock.patch.object(sys, "path", list(sys.path)), mock.patch.dict(os.environ, dict(os.environ), clear=True):
            loop.close = lambda: None
            try:
                plugin.initialize(socket, started)
            except SystemExit:
                pass
        return started.is_set(), socket.setup_server.await_count

    def test_started_after_the_socket_opens(self):
        self.assertEqual(self.run_plugin("class Plugin:\n    async def _main(self):\n        pass\n"), (True, 1))

    def test_not_started_when_main_py_fails(self):
        self.assertEqual(self.run_plugin("raise ImportError('nope')\n"), (False, 0))

    def test_not_started_while_main_blocks_the_loop(self):
        source = "import time\nclass Plugin:\n    async def _main(self):\n        time.sleep(0.2)\n        raise SystemExit\n"
        started, _ = self.run_plugin(source)
        self.assertFalse(started)


class LoaderTests(Base):
    """The loader lists a skipped plugin as disabled and does not start it; loading it by hand releases it."""

    def setUp(self):
        super().setUp()
        # PluginWrapper creates the plugin's settings/data/logs folders under the homebrew root: keep them here.
        from decky_loader.plugin import plugin as plugin_module
        patcher = mock.patch.object(plugin_module, "get_homebrew_path", return_value=self.tmp.name)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_loader(self, containment):
        loader = loader_module.Loader.__new__(loader_module.Loader)
        loader.plugin_path = os.path.join(self.tmp.name, "plugins")
        loader.plugins = {}
        loader.logger = mock.Mock()
        loader.context = types.SimpleNamespace(containment=containment)
        loader.loop = mock.Mock()
        loader.loop.create_task = lambda coro: coro.close()  # dispatch_plugin: no frontend here
        loader.ws = mock.Mock()
        loader.reload_queue = asyncio.Queue()
        return loader

    def test_skipped_plugin_is_listed_disabled_and_not_started(self):
        c = self.boot(); c.allow(self.plugin("Forge"))
        self.attempt(c, "Forge", "crashed"); self.attempt(c, "Forge", "crashed"); self.settle(c)
        self.plugin("Awesome Mix")
        c = self.boot()
        loader = self.make_loader(c)
        started = []
        with mock.patch.object(loader_module.PluginWrapper, "start", lambda self: started.append(self.name) or self), \
                mock.patch.object(ec.Containment, "watch"):
            asyncio.run(loader.import_plugins())
            plugins = asyncio.run(loader.get_plugins())
            self.assertEqual(started, ["Awesome Mix"])
            self.assertEqual({p["name"]: p["disabled"] for p in plugins}, {"Forge": True, "Awesome Mix": False})
            self.assertTrue(c.skipped_now("Forge"))
            # Decky's Enable (utilities.enable_plugin) pops it and imports it again, not as a batch:
            loader.plugins.pop("Forge")
            asyncio.run(loader.import_plugin(os.path.join(loader.plugin_path, "Forge", "main.py"), "Forge"))
            self.assertEqual(started, ["Awesome Mix", "Forge"])
            self.assertFalse(c.skipped_now("Forge"))

    def test_without_containment_everything_loads(self):
        self.plugin("Forge")
        loader = self.make_loader(None)
        loader.context = types.SimpleNamespace()
        started = []
        with mock.patch.object(loader_module.PluginWrapper, "start", lambda self: started.append(self.name) or self):
            asyncio.run(loader.import_plugins())
        self.assertEqual(started, ["Forge"])

    def test_retry_reloads_only_the_current_wrapper(self):
        loader = self.make_loader(None)
        current, stale = mock.Mock(file="f", plugin_directory="d"), mock.Mock()
        current.name = stale.name = "P"
        loader.plugins["P"] = current
        loader.retry_start(stale)
        self.assertTrue(loader.reload_queue.empty())
        loader.retry_start(current)
        self.assertEqual(loader.reload_queue.get_nowait(), ("f", "d", False))


class PolicyTests(unittest.TestCase):
    def test_mode(self):
        settings = types.SimpleNamespace(getSetting=lambda key, default=None: {"eternal.containment": "on"}.get(key, default))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(eternal_policy.containment_mode(None), "record")
            self.assertEqual(eternal_policy.containment_mode(settings), "on")
        with mock.patch.dict(os.environ, {"DECKY_CONTAINMENT": "OFF"}):
            self.assertEqual(eternal_policy.containment_mode(settings), "off")
        with mock.patch.dict(os.environ, {"DECKY_CONTAINMENT": "bogus"}):
            self.assertEqual(eternal_policy.containment_mode(None), "record")

    def test_essential(self):
        with mock.patch.dict(os.environ, {"DECKY_ESSENTIAL_PLUGINS": "eternal-collector; The Collector ;"}):
            self.assertEqual(eternal_policy.essential_plugins(None), {"gaming-mode", "eternal-collector", "The Collector"})

    def test_off_creates_nothing(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"DECKY_CONTAINMENT": "off"}):
            self.assertIsNone(ec.Containment.begin(None, tmp))
            self.assertEqual(os.listdir(tmp), [])


if __name__ == "__main__":
    unittest.main()
