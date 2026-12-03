"""DECKY_NOCONSOLE is "0" or "1" in a packaged build; "0" must mean the console build.

Run: PYTHONPATH=backend python3 -X utf8 -m unittest discover -s tests -p test_windows_noconsole.py
"""
import os
from pathlib import Path
import re
import unittest
from unittest import mock

from decky_loader import updater

ROOT = Path(__file__).resolve().parents[1]


class NoConsoleFlagTests(unittest.TestCase):
    def remote_name(self, value):
        env = {} if value is None else {"DECKY_NOCONSOLE": value}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(updater, "ON_WINDOWS", True), mock.patch.object(updater, "ON_LINUX", False), \
                mock.patch.object(updater, "ON_MAC", False), mock.patch.object(updater, "ON_ARM64", False):
            if value is None:
                os.environ.pop("DECKY_NOCONSOLE", None)
            return updater.Updater.get_remote_binary_name(object())

    def test_console_build_downloads_the_console_asset(self):
        self.assertEqual(self.remote_name("0"), "PluginLoader-win.exe")
        self.assertEqual(self.remote_name(None), "PluginLoader-win.exe")

    def test_noconsole_build_downloads_the_noconsole_asset(self):
        self.assertEqual(self.remote_name("1"), "PluginLoader-win-noconsole.exe")
        self.assertEqual(self.remote_name("true"), "PluginLoader-win-noconsole.exe")

    def test_pyinstaller_spec_parses_the_flag(self):
        spec = (ROOT / "backend/pyinstaller.spec").read_text(encoding="utf-8")
        line = next(l for l in spec.splitlines() if re.match(r"\s*noconsole\s*=", l))
        self.assertNotIn("bool(", line)
        expression = line.split("=", 1)[1]
        for value, expected in (("0", False), ("1", True), ("", False), ("true", True)):
            self.assertIs(eval(expression, {"noconsole_str": value}), expected, value)


if __name__ == "__main__":
    unittest.main()
