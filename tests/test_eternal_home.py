"""Gauntlet's own home folder: DECKY_HOME, the one-time copy from homebrew, and the fallback.

Run: PYTHONPATH=backend python3 -X utf8 -m unittest discover -s tests -p test_eternal_home.py
"""
import json
import multiprocessing
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eternal_stubs  # noqa: E402

eternal_stubs.install()

from decky_loader import eternal_home, eternal_failures  # noqa: E402
from decky_loader.localplatform import localplatformwin  # noqa: E402


def snapshot(root):
    """Every file under root with its bytes and mode: proves the old tree is untouched."""
    found = {}
    for folder, _, names in os.walk(root):
        for name in names:
            file = os.path.join(folder, name)
            with open(file, "rb") as f:
                found[os.path.relpath(file, root)] = (f.read(), stat.S_IMODE(os.stat(file).st_mode))
    return found


def child_root(env, queue):
    """Spawned child (a plugin backend): resolves the root from the marker, never migrates."""
    os.environ.update(env)
    queue.put(localplatformwin.get_unprivileged_path())


class HomeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.legacy = os.path.join(self.tmp.name, "homebrew")
        self.home = os.path.join(self.tmp.name, "LocalAppData", "Eternal", "Gauntlet")
        files = {
            "plugins/eternal-mix/plugin.json": b'{"name": "Awesome Mix"}',
            "plugins/eternal-mix/main.py": b"class Plugin: pass\n",
            "settings/loader.json": b'{"pluginOrder": ["Awesome Mix"]}',
            "settings/eternal-mix/settings.json": b"{}",
            "data/eternal-collector/library.sqlite": os.urandom(300_000),
            "themes/Core/theme.css": b"body {}",
            "services/PluginLoader_noconsole.exe": b"MZ",
            "services/core-decky.json": b"{}",
            "logs/eternal-mix/plugin.log": b"old log",
            "plugins.gauntlet-staging/x/new/junk": b"",
        }
        for rel, data in files.items():
            file = os.path.join(self.legacy, *rel.split("/"))
            os.makedirs(os.path.dirname(file), exist_ok=True)
            with open(file, "wb") as f:
                f.write(data)
        readonly = os.path.join(self.legacy, "data", "eternal-collector", "readonly.bin")
        with open(readonly, "wb") as f:
            f.write(b"ro")
        os.chmod(readonly, stat.S_IREAD)
        self.addCleanup(os.chmod, readonly, stat.S_IREAD | stat.S_IWRITE)
        self.before = snapshot(self.legacy)
        eternal_home.reset_for_tests()
        self.addCleanup(eternal_home.reset_for_tests)
        env = mock.patch.dict(os.environ, {"DECKY_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)

    def test_without_decky_home_nothing_changes(self):
        with mock.patch.dict(os.environ, {"DECKY_HOME": ""}):
            self.assertEqual(eternal_home.prepare(self.legacy), self.legacy)
        self.assertFalse(os.path.exists(self.home))
        self.assertIsNone(eternal_home.migration_state())

    def test_relative_or_same_home_is_ignored(self):
        with mock.patch.dict(os.environ, {"DECKY_HOME": "Eternal/Gauntlet"}):
            self.assertEqual(eternal_home.prepare(self.legacy), self.legacy)
        with mock.patch.dict(os.environ, {"DECKY_HOME": self.legacy + os.sep}):
            self.assertEqual(eternal_home.prepare(self.legacy), self.legacy)
        self.assertFalse(os.path.exists(self.home))

    def test_copy_verify_commit_and_old_tree_untouched(self):
        self.assertEqual(eternal_home.prepare(self.legacy), self.home)
        self.assertEqual(snapshot(self.legacy), self.before)  # nothing changed or deleted
        for name in ("plugins", "settings", "data", "themes"):
            original = {k: v[0] for k, v in snapshot(os.path.join(self.legacy, name)).items()}
            copied = {k: v[0] for k, v in snapshot(os.path.join(self.home, name)).items()
                      if k != eternal_home.MARKER_NAME}
            self.assertEqual(copied, original, name)
        for name in ("services", "logs", "plugins.gauntlet-staging"):
            self.assertFalse(os.path.exists(os.path.join(self.home, name)), name)
        self.assertEqual([n for n in os.listdir(self.home) if n.startswith(".")], [])  # staging gone
        marker = eternal_home.read_marker(self.home)
        self.assertEqual(marker["home"], 2)
        self.assertEqual(marker["copied"], ["data", "plugins", "settings", "themes"])
        self.assertEqual(marker["files"], 7)
        state = eternal_home.migration_state()
        self.assertTrue(state["migrated"])
        self.assertIsNone(state["error"])
        self.assertEqual(eternal_home.legacy_root(), self.legacy)

    def test_copies_only_once(self):
        eternal_home.prepare(self.legacy)
        with open(os.path.join(self.legacy, "settings", "loader.json"), "wb") as f:
            f.write(b'{"changed": true}')
        eternal_home.reset_for_tests()
        self.assertEqual(eternal_home.prepare(self.legacy), self.home)
        with open(os.path.join(self.home, "settings", "loader.json"), "rb") as f:
            self.assertEqual(f.read(), b'{"pluginOrder": ["Awesome Mix"]}')

    def test_existing_folder_in_new_home_is_set_aside_not_deleted(self):
        os.makedirs(os.path.join(self.home, "settings"))
        with open(os.path.join(self.home, "settings", "mine.txt"), "w") as f:
            f.write("keep me")
        eternal_home.prepare(self.legacy)
        [aside] = [n for n in os.listdir(self.home) if n.startswith("settings.before-migration-")]
        with open(os.path.join(self.home, aside, "mine.txt")) as f:
            self.assertEqual(f.read(), "keep me")
        self.assertEqual(eternal_home.read_marker(self.home)["setAside"], [aside])
        self.assertTrue(os.path.isfile(os.path.join(self.home, "settings", "loader.json")))

    def test_failed_verification_keeps_the_old_tree_and_retries_next_start(self):
        real = eternal_home._hash
        def corrupt(file):
            digest = real(file)
            return "0" * 64 if eternal_home.STAGING_PREFIX in file and file.endswith("theme.css") else digest
        with mock.patch.object(eternal_home, "_hash", side_effect=corrupt):
            self.assertEqual(eternal_home.prepare(self.legacy), self.legacy)
        state = eternal_home.migration_state()
        self.assertFalse(state["migrated"])
        self.assertIn("copy differs", state["error"])
        self.assertIsNone(eternal_home.read_marker(self.home))
        self.assertEqual(os.listdir(self.home), [])  # only Gauntlet's own copy was removed
        self.assertEqual(snapshot(self.legacy), self.before)
        self.assertIsNone(eternal_home.legacy_root())
        eternal_home.reset_for_tests()
        self.assertEqual(eternal_home.prepare(self.legacy), self.home)

    def test_copy_error_keeps_the_old_tree(self):
        with mock.patch.object(eternal_home.shutil, "copytree", side_effect=PermissionError("in use")):
            self.assertEqual(eternal_home.prepare(self.legacy), self.legacy)
        self.assertIn("PermissionError", eternal_home.migration_state()["error"])
        self.assertEqual(snapshot(self.legacy), self.before)

    def test_leftover_staging_of_an_interrupted_copy_is_replaced(self):
        leftover = os.path.join(self.home, eternal_home.STAGING_PREFIX + "old", "settings")
        os.makedirs(leftover)
        eternal_home.prepare(self.legacy)
        self.assertFalse(os.path.exists(os.path.dirname(leftover)))

    @unittest.skipUnless(hasattr(os, "symlink"), "no symlinks")
    def test_links_are_copied_as_links(self):
        target = os.path.join(self.tmp.name, "elsewhere")
        os.makedirs(target)
        try:
            os.symlink(target, os.path.join(self.legacy, "data", "roms"))
        except OSError:
            self.skipTest("symlinks not allowed")
        eternal_home.prepare(self.legacy)
        link = os.path.join(self.home, "data", "roms")
        self.assertTrue(os.path.islink(link))
        # Windows may hand the copied link back in its \\?\ long-path form; both name the same folder.
        found = os.readlink(link)
        if found.startswith("\\\\?\\"):
            found = found[4:]
        self.assertEqual(found, target)

    def test_windows_platform_layer_follows_the_marker(self):
        with mock.patch.dict(os.environ, {"PRIVILEGED_PATH": self.legacy}):
            os.environ.pop("UNPRIVILEGED_PATH", None)
            self.assertEqual(localplatformwin.get_unprivileged_path(), self.legacy)  # not migrated yet
            eternal_home.prepare(localplatformwin.get_legacy_unprivileged_path())
            self.assertEqual(localplatformwin.get_unprivileged_path(), self.home)
            self.assertEqual(localplatformwin.get_privileged_path(), self.home)

    def test_plugin_backend_process_agrees_with_the_loader(self):
        eternal_home.prepare(self.legacy)
        ctx = multiprocessing.get_context("spawn")
        queue = ctx.Queue()
        env = {"PRIVILEGED_PATH": self.legacy, "DECKY_HOME": self.home, "PYTHONPATH": os.pathsep.join(sys.path)}
        proc = ctx.Process(target=child_root, args=(env, queue))
        proc.start()
        proc.join(30)
        self.assertEqual(queue.get(timeout=5), self.home)

    def test_reports_are_mirrored_into_the_old_settings_for_one_release(self):
        eternal_home.prepare(self.legacy)
        file = os.path.join(self.home, "settings", eternal_failures.FILE_NAME)
        eternal_failures.record("Awesome Mix", "start", "boom", file=file)
        with open(os.path.join(self.legacy, "settings", eternal_failures.FILE_NAME), encoding="utf-8") as f:
            mirrored = json.load(f)
        self.assertEqual(mirrored["failures"][0]["plugin"], "Awesome Mix")
        # Only reports in the new settings folder are mirrored, and only after a move.
        other = os.path.join(self.home, "data", "x.json")
        eternal_failures.record("X", "start", "boom", file=other)
        self.assertFalse(os.path.exists(os.path.join(self.legacy, "data", "x.json")))

    def test_no_mirror_without_a_move(self):
        with mock.patch.dict(os.environ, {"DECKY_HOME": ""}):
            eternal_home.prepare(self.legacy)
        file = os.path.join(self.legacy, "settings", eternal_failures.FILE_NAME)
        eternal_failures.record("P", "start", "boom", file=file)
        self.assertEqual(len(eternal_failures.read(file)["failures"]), 1)


if __name__ == "__main__":
    unittest.main()
