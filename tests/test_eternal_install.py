"""Transactional plugin installs: stage next to plugins/, validate, then swap; never leave orphans.

Run: PYTHONPATH=backend python3 -X utf8 -m unittest discover -s tests -p test_eternal_install.py
"""
import asyncio
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eternal_stubs  # noqa: E402

eternal_stubs.install()

from decky_loader import browser as browser_module  # noqa: E402
from decky_loader import eternal_failures, eternal_install  # noqa: E402


def plugin_json(name="Demo", **extra):
    data = {"name": name, "author": "me", "flags": []}
    data.update(extra)
    return json.dumps(data)


def make_zip(files):
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for name, content in files.items():
            z.writestr(name, content)
    return buffer.getvalue()


def good_zip(name="Demo", folder="Demo", version="1.0.0"):
    return make_zip({
        f"{folder}/plugin.json": plugin_json(name),
        f"{folder}/package.json": json.dumps({"name": name.lower(), "version": version}),
        f"{folder}/main.py": "class Plugin: pass\n",
        f"{folder}/dist/index.js": f"// {version}\n",
    })


class FakeSettings:
    def __init__(self, **values):
        self.values = values

    def getSetting(self, key, default=None):
        return self.values.get(key, default)

    def setSetting(self, key, value):
        self.values[key] = value


class InstallTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.plugins = self.home / "plugins"
        self.plugins.mkdir()
        self.failures_file = str(self.home / "settings" / "gauntlet-failures.json")
        for patcher in (
            mock.patch.object(eternal_failures, "default_path", return_value=self.failures_file),
            mock.patch.dict(os.environ, {"DECKY_STORE_URL": ""}),
            mock.patch.object(browser_module, "sleep", mock.AsyncMock()),
            mock.patch.object(eternal_install.time, "sleep"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def make_browser(self, **settings):
        loader = types.SimpleNamespace(
            ws=types.SimpleNamespace(emit=mock.AsyncMock()),
            watcher=types.SimpleNamespace(disabled=False),
            import_plugin=mock.AsyncMock(),
            plugins={},
        )
        self.settings = FakeSettings(pluginOrder=[], **settings)
        b = browser_module.PluginBrowser(str(self.plugins), loader.plugins, loader, self.settings)
        return b, loader

    def install(self, b, data, name="Demo", version="1.0.0", hash=None):
        artifact = self.home / f"{name}-{version}.zip"
        artifact.write_bytes(data)
        if hash is None:
            hash = sha256(data).hexdigest()
        asyncio.run(b._install(f"file://{artifact}", name, version, hash))

    def plugin_dirs(self):
        return sorted(p.name for p in self.plugins.iterdir())

    def staging_is_clean(self):
        root = Path(eternal_install.staging_root(str(self.plugins)))
        return not root.exists() or not any(root.iterdir())

    def failures(self):
        return eternal_failures.read(self.failures_file)["failures"]


class StageValidationTests(InstallTestCase):
    def assert_refused(self, data, message, hash=""):
        with self.assertRaises(eternal_install.InstallError) as caught:
            eternal_install.stage(BytesIO(data), hash, str(self.plugins))
        self.assertIn(message, str(caught.exception))
        self.assertEqual(self.plugin_dirs(), [])
        self.assertTrue(self.staging_is_clean())

    def test_refusals(self):
        self.assert_refused(b"not a zip", "Not a ZIP")
        self.assert_refused(good_zip(), "SHA-256 mismatch", hash="0" * 64)
        self.assert_refused(make_zip({"A/plugin.json": plugin_json(), "B/x": "1"}), "exactly one top folder")
        self.assert_refused(make_zip({"plugin.json": plugin_json(), "main.py": ""}), "outside a plugin folder")
        self.assert_refused(make_zip({"Demo/../../evil.py": ""}), "escapes")
        self.assert_refused(make_zip({"/abs/plugin.json": plugin_json()}), "absolute path")
        self.assert_refused(make_zip({"Demo/main.py": ""}), "plugin.json is missing")
        self.assert_refused(make_zip({"Demo/plugin.json": "{nope"}), "not valid JSON")
        self.assert_refused(make_zip({"Demo/plugin.json": json.dumps({"author": "x", "flags": []})}), "no name")
        self.assert_refused(make_zip({".hidden/plugin.json": plugin_json()}), "Invalid plugin folder name")

    def test_windows_invalid_folder_names_are_refused(self):
        for folder in ("Demo.", "Demo ", "CON", "con", "Nul", "aux.txt", "PRN.tar.gz", "COM1", "com9.zip",
                       "LPT1", "lpt9"):
            with self.subTest(folder=folder):
                self.assert_refused(make_zip({f"{folder}/plugin.json": plugin_json()}), "Invalid plugin folder name")

    def test_names_close_to_reserved_ones_are_allowed(self):
        for folder in ("CONSOLE", "Com10", "LPT0", "nul-plugin", "Auxiliary", "Demo.v2"):
            with self.subTest(folder=folder):
                self.assertEqual(eternal_install._top_folder([f"{folder}/plugin.json"]), folder)

    def test_staging_is_next_to_plugins(self):
        staged = eternal_install.stage(BytesIO(good_zip()), "", str(self.plugins))
        self.addCleanup(staged.discard)
        self.assertEqual(Path(staged.staged_dir).parents[2], self.home / eternal_install.STAGING_DIR_NAME)
        self.assertEqual(staged.name, "Demo")


class InstallFlowTests(InstallTestCase):
    def test_fresh_install(self):
        b, loader = self.make_browser()
        self.install(b, good_zip())
        self.assertEqual(self.plugin_dirs(), ["Demo"])
        self.assertTrue(self.staging_is_clean())
        self.assertEqual(self.settings.values["pluginOrder"], ["Demo"])
        loader.import_plugin.assert_awaited_once_with(str(self.plugins / "Demo" / "main.py"), "Demo")
        self.assertFalse(loader.watcher.disabled)
        loader.ws.emit.assert_any_await("loader/plugin_download_finish", "Demo")
        self.assertEqual(self.failures(), [])

    def test_update_replaces_and_keeps_settings(self):
        b, loader = self.make_browser()
        self.install(b, good_zip(version="1.0.0"))
        self.settings.values["hiddenPlugins"] = ["Demo"]
        running = types.SimpleNamespace(stop=mock.AsyncMock())
        loader.plugins["Demo"] = running
        self.install(b, good_zip(version="2.0.0"), version="2.0.0")
        self.assertEqual((self.plugins / "Demo" / "dist" / "index.js").read_text(), "// 2.0.0\n")
        running.stop.assert_awaited_once_with()  # not uninstall=True: the plugin's data is kept
        self.assertEqual(self.settings.values["hiddenPlugins"], ["Demo"])
        self.assertEqual(self.settings.values["pluginOrder"], ["Demo"])
        self.assertTrue(self.staging_is_clean())

    def test_failed_update_keeps_previous_version(self):
        b, loader = self.make_browser()
        self.install(b, good_zip(version="1.0.0"))
        broken = make_zip({**{f"Demo/{i}.txt": "x" for i in range(2000)}})  # no plugin.json
        self.install(b, broken, version="2.0.0")
        self.assertEqual(self.plugin_dirs(), ["Demo"])
        self.assertEqual((self.plugins / "Demo" / "dist" / "index.js").read_text(), "// 1.0.0\n")
        self.assertTrue(self.staging_is_clean())
        [failure] = self.failures()
        self.assertEqual((failure["plugin"], failure["stage"]), ("Demo", "install"))
        self.assertIn("plugin.json is missing", failure["error"])
        self.assertFalse(loader.watcher.disabled)
        loader.ws.emit.assert_any_await("loader/plugin_download_finish", "Demo")

    def test_root_level_zip_never_sprays_files_into_plugins(self):
        b, _ = self.make_browser()
        self.install(b, make_zip({"yes/" + str(i): "x" for i in range(5)} | {"stray.txt": "x"}))
        self.assertEqual(self.plugin_dirs(), [])
        self.assertTrue(self.staging_is_clean())

    def test_name_mismatch_is_refused(self):
        b, _ = self.make_browser()
        self.install(b, good_zip(name="Other", folder="Other"), name="Demo")
        self.assertEqual(self.plugin_dirs(), [])
        self.assertIn("expected 'Demo'", self.failures()[0]["error"])

    def test_dev_install_takes_the_name_from_plugin_json(self):
        b, loader = self.make_browser()
        self.install(b, good_zip(name="Real Name", folder="real-folder"), name="whatever", version="dev")
        self.assertEqual(self.plugin_dirs(), ["real-folder"])
        self.assertEqual(self.settings.values["pluginOrder"], ["Real Name"])

    def test_swap_failure_restores_and_restarts_previous_version(self):
        b, loader = self.make_browser()
        self.install(b, good_zip(version="1.0.0"))
        loader.import_plugin.reset_mock()
        real_rename = os.rename

        def failing_rename(src, dst):
            if Path(dst) == self.plugins / "Demo" and "new" in Path(src).parts:
                raise PermissionError(32, "The process cannot access the file")
            return real_rename(src, dst)

        with mock.patch.object(eternal_install.os, "rename", failing_rename):
            self.install(b, good_zip(version="2.0.0"), version="2.0.0")
        self.assertEqual((self.plugins / "Demo" / "dist" / "index.js").read_text(), "// 1.0.0\n")
        loader.import_plugin.assert_awaited_once_with(str(self.plugins / "Demo" / "main.py"), "Demo")
        self.assertTrue(self.staging_is_clean())
        self.assertIn("Could not move the plugin into place", self.failures()[0]["error"])

    def test_broken_leftover_with_same_folder_is_replaced(self):
        (self.plugins / "Demo").mkdir()
        (self.plugins / "Demo" / "junk.txt").write_text("x")
        b, _ = self.make_browser()
        self.install(b, good_zip())
        self.assertTrue((self.plugins / "Demo" / "plugin.json").exists())
        self.assertFalse((self.plugins / "Demo" / "junk.txt").exists())

    def test_other_plugins_folder_is_never_replaced(self):
        (self.plugins / "Demo").mkdir()
        (self.plugins / "Demo" / "plugin.json").write_text(plugin_json("Someone Else"))
        b, _ = self.make_browser()
        self.install(b, good_zip())
        self.assertEqual(json.loads((self.plugins / "Demo" / "plugin.json").read_text())["name"], "Someone Else")
        self.assertIn("belongs to another plugin", self.failures()[0]["error"])


class RenameRetryTests(InstallTestCase):
    def flaky_rename(self, failures, error=None):
        """os.rename that fails `failures` times (PermissionError by default), then renames."""
        real_rename = os.rename
        calls = []

        def rename(src, dst):
            calls.append((src, dst))
            if len(calls) <= failures:
                raise error or PermissionError(32, "The process cannot access the file")
            return real_rename(src, dst)
        return rename, calls

    def test_sharing_violation_is_retried(self):
        (self.home / "a").mkdir()
        rename, calls = self.flaky_rename(3)
        with mock.patch.object(eternal_install.os, "rename", rename):
            eternal_install.rename(str(self.home / "a"), str(self.home / "b"))
        self.assertEqual(len(calls), 4)
        self.assertTrue((self.home / "b").is_dir())
        self.assertEqual(eternal_install.time.sleep.call_count, 3)
        eternal_install.time.sleep.assert_called_with(eternal_install.RENAME_RETRY_DELAY)

    def test_gives_up_after_the_last_attempt(self):
        (self.home / "a").mkdir()
        rename, calls = self.flaky_rename(100)
        with mock.patch.object(eternal_install.os, "rename", rename), self.assertRaises(PermissionError):
            eternal_install.rename(str(self.home / "a"), str(self.home / "b"))
        self.assertEqual(len(calls), eternal_install.RENAME_ATTEMPTS)

    def test_other_errors_are_not_retried(self):
        rename, calls = self.flaky_rename(100, FileNotFoundError(2, "gone"))
        with mock.patch.object(eternal_install.os, "rename", rename), self.assertRaises(FileNotFoundError):
            eternal_install.rename(str(self.home / "a"), str(self.home / "b"))
        self.assertEqual(len(calls), 1)
        eternal_install.time.sleep.assert_not_called()

    def test_update_survives_a_brief_sharing_violation(self):
        b, _ = self.make_browser()
        self.install(b, good_zip(version="1.0.0"))
        rename, _ = self.flaky_rename(2)
        with mock.patch.object(eternal_install.os, "rename", rename):
            self.install(b, good_zip(version="2.0.0"), version="2.0.0")
        self.assertEqual((self.plugins / "Demo" / "dist" / "index.js").read_text(), "// 2.0.0\n")
        self.assertTrue(self.staging_is_clean())
        self.assertEqual(self.failures(), [])

    def test_rollback_rename_is_retried(self):
        b, _ = self.make_browser()
        self.install(b, good_zip(version="1.0.0"))
        real_rename = os.rename
        restore_attempts = []

        def rename(src, dst):
            if Path(dst) == self.plugins / "Demo" and "new" in Path(src).parts:
                raise FileExistsError(17, "swap refused")  # not retried: the rollback starts at once
            if Path(dst) == self.plugins / "Demo" and "old" in Path(src).parts:
                restore_attempts.append(src)
                if len(restore_attempts) <= 2:
                    raise PermissionError(32, "The process cannot access the file")
            return real_rename(src, dst)

        with mock.patch.object(eternal_install.os, "rename", rename):
            self.install(b, good_zip(version="2.0.0"), version="2.0.0")
        self.assertEqual(len(restore_attempts), 3)
        self.assertEqual((self.plugins / "Demo" / "dist" / "index.js").read_text(), "// 1.0.0\n")
        self.assertTrue(self.staging_is_clean())

    def test_uninstall_survives_a_brief_sharing_violation(self):
        b, _ = self.make_browser()
        self.install(b, good_zip())
        rename, calls = self.flaky_rename(2)
        with mock.patch.object(eternal_install.os, "rename", rename):
            asyncio.run(b.uninstall_plugin("Demo"))
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.plugin_dirs(), [])
        self.assertTrue(self.staging_is_clean())


class UninstallAndRecoveryTests(InstallTestCase):
    def test_uninstall_rename_failure_keeps_folder_whole(self):
        b, loader = self.make_browser()
        self.install(b, good_zip())
        with mock.patch.object(eternal_install.os, "rename", side_effect=PermissionError(32, "in use")):
            asyncio.run(b.uninstall_plugin("Demo"))
        self.assertEqual(sorted(p.name for p in (self.plugins / "Demo").iterdir()),
                         ["dist", "main.py", "package.json", "plugin.json"])
        self.assertEqual(self.failures()[0]["stage"], "uninstall")
        self.assertTrue(self.staging_is_clean())

    def test_uninstall_removes_folder_and_failures(self):
        b, _ = self.make_browser()
        self.install(b, good_zip())
        eternal_failures.record("Demo", "load", "old problem")
        asyncio.run(b.uninstall_plugin("Demo"))
        self.assertEqual(self.plugin_dirs(), [])
        self.assertEqual(self.failures(), [])
        self.assertTrue(self.staging_is_clean())

    def test_recover_restores_an_interrupted_swap(self):
        root = Path(eternal_install.staging_root(str(self.plugins)))
        (root / "tx1" / "old" / "Demo").mkdir(parents=True)
        (root / "tx1" / "old" / "Demo" / "plugin.json").write_text(plugin_json())
        (root / "tx1" / "new" / "Demo").mkdir(parents=True)
        (root / "tx2" / "removed" / "Gone").mkdir(parents=True)
        self.make_browser()  # PluginBrowser runs recover() at startup
        self.assertEqual(self.plugin_dirs(), ["Demo"])
        self.assertFalse(root.exists())

    def test_recover_never_deletes_the_only_copy(self):
        root = Path(eternal_install.staging_root(str(self.plugins)))
        (root / "tx1" / "old" / "Demo").mkdir(parents=True)
        with mock.patch.object(eternal_install.os, "rename", side_effect=PermissionError(32, "in use")):
            eternal_install.recover(str(self.plugins))
        self.assertTrue((root / "tx1" / "old" / "Demo").exists())

    def test_windows_file_url(self):
        self.assertEqual(eternal_install.local_artifact_path("file:///C:/Users/v/p.zip"), "C:/Users/v/p.zip")
        self.assertEqual(eternal_install.local_artifact_path("file://C:\\Users\\v\\p.zip"), "C:\\Users\\v\\p.zip")
        self.assertEqual(eternal_install.local_artifact_path("file:///home/v/p.zip"), "/home/v/p.zip")

    def test_file_url_is_percent_decoded(self):
        self.assertEqual(eternal_install.local_artifact_path("file:///C:/Users/v/Awesome%20Mix.zip"),
                         "C:/Users/v/Awesome Mix.zip")
        self.assertEqual(eternal_install.local_artifact_path("file:///home/v/My%20Plugins/caf%C3%A9.zip"),
                         "/home/v/My Plugins/caf\u00e9.zip")

    def test_install_from_a_folder_with_spaces(self):
        b, _ = self.make_browser()
        data = good_zip()
        folder = self.home / "My Downloads"
        folder.mkdir()
        artifact = folder / "Awesome Mix.zip"
        artifact.write_bytes(data)
        url = "file://" + artifact.as_posix().replace(" ", "%20")
        asyncio.run(b._install(url, "Demo", "1.0.0", sha256(data).hexdigest()))
        self.assertEqual(self.plugin_dirs(), ["Demo"])
        self.assertEqual(self.failures(), [])


if __name__ == "__main__":
    unittest.main()
