"""Failure report for Core Health: gauntlet-failures.json.

Run: PYTHONPATH=backend python3 -X utf8 -m unittest discover -s tests -p test_eternal_failures.py
"""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eternal_stubs  # noqa: E402

eternal_stubs.install()

from decky_loader import eternal_failures  # noqa: E402
from decky_loader import loader as loader_module  # noqa: E402


def record_many(file, prefix, times, start):
    """Child process of FailureFileTests.test_processes_lose_no_update (module level: spawn pickles it)."""
    start.wait(10)
    for _ in range(times):
        eternal_failures.record(prefix, "start", "boom", file=file)


class FailureFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = os.path.join(self.tmp.name, "settings", eternal_failures.FILE_NAME)

    def entries(self):
        with open(self.file, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["format"], 1)
        self.assertRegex(data["updated"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        return data["failures"]

    def test_record_shape(self):
        eternal_failures.record("Awesome Mix", "install", ValueError("no plugin.json"), folder=None, file=self.file)
        [entry] = self.entries()
        self.assertEqual(set(entry), {"plugin", "folder", "stage", "error", "time", "count", "loader"})
        self.assertEqual(entry["plugin"], "Awesome Mix")
        self.assertEqual(entry["stage"], "install")
        self.assertEqual(entry["error"], "ValueError: no plugin.json")
        self.assertEqual(entry["count"], 1)
        self.assertRegex(entry["time"], r"Z$")

    def test_repeat_replaces_and_counts_and_success_clears(self):
        for _ in range(3):
            eternal_failures.record("P", "load", "boom", file=self.file)
        eternal_failures.record("Q", "load", "other", file=self.file)
        entries = self.entries()
        self.assertEqual([(e["plugin"], e["count"]) for e in entries], [("P", 3), ("Q", 1)])
        eternal_failures.clear("P", "load", file=self.file)
        self.assertEqual([e["plugin"] for e in self.entries()], ["Q"])

    def test_bounded_and_long_errors_keep_their_end(self):
        for i in range(eternal_failures.MAX_ENTRIES + 10):
            eternal_failures.record(f"P{i}", "load", "x", file=self.file)
        entries = self.entries()
        self.assertEqual(len(entries), eternal_failures.MAX_ENTRIES)
        self.assertEqual(entries[-1]["plugin"], f"P{eternal_failures.MAX_ENTRIES + 9}")
        eternal_failures.record("Long", "start", "a" * 10000 + "THE END", file=self.file)
        self.assertTrue(self.entries()[-1]["error"].endswith("THE END"))

    def test_never_raises(self):
        with open(os.path.join(self.tmp.name, "blocker"), "w") as f:
            f.write("not a folder")
        bad = os.path.join(self.tmp.name, "blocker", "x.json")
        eternal_failures.record("P", "load", "boom", file=bad)
        eternal_failures.clear("P", "load", file=bad)

    def test_concurrent_writers_lose_no_update(self):
        import threading
        threads = [threading.Thread(target=lambda i=i: [eternal_failures.record(f"P{i}", "load", "x", file=self.file)
                                                     for _ in range(5)]) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        entries = self.entries()
        self.assertEqual(sorted((e["plugin"], e["count"]) for e in entries), [(f"P{i}", 5) for i in range(8)])
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.file))),  # no stray temp files
                         [eternal_failures.FILE_NAME, eternal_failures.FILE_NAME + ".lock"])

    def test_processes_lose_no_update(self):
        import multiprocessing
        ctx = multiprocessing.get_context("spawn")  # what Windows uses; also avoids forking the test runner
        start = ctx.Event()
        procs = [ctx.Process(target=record_many, args=(self.file, f"P{i}", 6, start)) for i in range(6)]
        for p in procs:
            p.start()
        start.set()
        for p in procs:
            p.join(60)
            self.assertEqual(p.exitcode, 0)
        self.assertEqual(sorted((e["plugin"], e["count"]) for e in self.entries()), [(f"P{i}", 6) for i in range(6)])

    def hold_os_lock(self):
        os.makedirs(os.path.dirname(self.file), exist_ok=True)
        fd = os.open(self.file + ".lock", os.O_RDWR | os.O_CREAT)
        self.assertTrue(eternal_failures._try_lock(fd))
        return fd

    def test_writer_waits_for_the_os_lock(self):
        import threading
        import time
        fd = self.hold_os_lock()
        writer = threading.Thread(target=eternal_failures.record, args=("P", "load", "x"), kwargs={"file": self.file})
        writer.start()
        time.sleep(0.3)
        self.assertFalse(os.path.exists(self.file))  # still waiting
        eternal_failures._unlock(fd)
        os.close(fd)
        writer.join(5)
        self.assertEqual([e["plugin"] for e in self.entries()], ["P"])

    def test_writes_anyway_when_the_lock_cannot_be_had_and_logs_once(self):
        fd = self.hold_os_lock()
        self.addCleanup(os.close, fd)
        with mock.patch.object(eternal_failures, "LOCK_TIMEOUT", 0.05), \
                mock.patch.object(eternal_failures, "_lock_timeout_logged", False), \
                self.assertLogs(eternal_failures.logger, "WARNING") as logs:
            eternal_failures.record("P", "load", "x", file=self.file)
            eternal_failures.record("Q", "load", "y", file=self.file)
        self.assertEqual([e["plugin"] for e in self.entries()], ["P", "Q"])
        self.assertEqual(len([m for m in logs.output if "Could not lock" in m]), 1)

    def test_temp_files_are_unique_per_write(self):
        temps = []
        real_replace = eternal_failures.replace

        def capture(src, dst):
            temps.append(src)
            return real_replace(src, dst)
        with mock.patch.object(eternal_failures, "replace", capture):
            eternal_failures.record("P", "load", "a", file=self.file)
            eternal_failures.record("Q", "load", "b", file=self.file)
        self.assertEqual(len(set(temps)), 2)
        for temp in temps:
            self.assertRegex(os.path.basename(temp), r"^gauntlet-failures\.json\.[0-9a-f]{32}\.tmp$")

    def test_forked_child_gets_a_free_lock(self):
        held = eternal_failures._lock
        with held:
            eternal_failures._reset_lock_in_child()
            self.addCleanup(setattr, eternal_failures, "_lock", held)
            self.assertTrue(eternal_failures._lock.acquire(blocking=False))
            eternal_failures._lock.release()

    def test_corrupt_file_is_replaced(self):
        os.makedirs(os.path.dirname(self.file))
        with open(self.file, "w") as f:
            f.write("{nope")
        eternal_failures.record("P", "load", "boom", file=self.file)
        self.assertEqual(len(self.entries()), 1)


class LoaderReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = os.path.join(self.tmp.name, "failures.json")
        patcher = mock.patch.object(eternal_failures, "default_path", return_value=self.file)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.plugins = os.path.join(self.tmp.name, "plugins")
        os.makedirs(os.path.join(self.plugins, "yes"))
        os.makedirs(os.path.join(self.plugins, "Broken"))
        with open(os.path.join(self.plugins, "Broken", "plugin.json"), "w") as f:
            f.write("{not json")
        os.makedirs(os.path.join(self.plugins, ".hidden"))

    def make_loader(self):
        loader = loader_module.Loader.__new__(loader_module.Loader)
        loader.plugin_path = self.plugins
        loader.plugins = {}
        loader.logger = mock.Mock()
        loader.context = types.SimpleNamespace()
        loader.loop = mock.Mock()
        loader.ws = mock.Mock()
        return loader

    def test_orphans_and_load_failures_are_reported(self):
        loader = self.make_loader()
        asyncio.run(loader.import_plugins())
        entries = eternal_failures.read(self.file)["failures"]
        by_stage = {(e["stage"], e["plugin"]) for e in entries}
        self.assertIn(("scan", "yes"), by_stage)
        self.assertIn(("load", "Broken"), by_stage)
        self.assertNotIn(("scan", ".hidden"), by_stage)

    def test_orphan_entry_goes_away_with_the_folder(self):
        loader = self.make_loader()
        asyncio.run(loader.import_plugins())
        os.rmdir(os.path.join(self.plugins, "yes"))
        asyncio.run(loader.import_plugins())
        entries = eternal_failures.read(self.file)["failures"]
        self.assertNotIn("scan", {e["stage"] for e in entries})


if __name__ == "__main__":
    unittest.main()


class PluginBackendStartTests(unittest.TestCase):
    """Stage "start": the plugin's own backend process fails to import or start main.py."""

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
        file = os.path.join(tmp.name, "failures.json")
        plugin = sp.SandboxedPlugin("Demo", False, [], main, "Demo", os.path.join(tmp.name, "plugins"), "1.0.0", "me", 1)
        env = dict(os.environ)
        import logging
        handlers, level = logging.root.handlers[:], logging.root.level
        saved_modules = dict(sys.modules)

        def restore():
            for h in logging.root.handlers:
                if h not in handlers:
                    h.close()
            logging.root.handlers[:] = handlers
            logging.root.setLevel(level)
            for name in [n for n in sys.modules if n not in saved_modules]:
                del sys.modules[name]
            sys.modules.update(saved_modules)
        self.addCleanup(restore)
        with mock.patch.object(eternal_failures, "default_path", return_value=file), \
                mock.patch.object(sp, "setgid"), mock.patch.object(sp, "setuid"), \
                mock.patch.object(sp, "get_username", return_value="u"), \
                mock.patch.object(sp, "get_home_path", return_value=tmp.name), \
                mock.patch.object(sp, "get_event_loop") as loop, \
                mock.patch.object(sp, "new_event_loop"), mock.patch.object(sp, "set_event_loop"), \
                mock.patch.object(sp.helpers, "get_homebrew_path", return_value=tmp.name), \
                mock.patch.object(sys, "path", list(sys.path)), mock.patch.dict(os.environ, env, clear=True):
            loop.return_value.run_forever.return_value = None
            try:
                plugin.initialize(mock.Mock())
            except SystemExit:
                pass
        return eternal_failures.read(file)["failures"]

    def test_import_error_is_recorded(self):
        [entry] = self.run_plugin("raise ImportError('no module named shiny')\n")
        self.assertEqual((entry["plugin"], entry["stage"], entry["folder"]), ("Demo", "start", "Demo"))
        self.assertIn("no module named shiny", entry["error"])

    def test_clean_start_records_nothing(self):
        self.assertEqual(self.run_plugin("class Plugin:\n    pass\n"), [])
