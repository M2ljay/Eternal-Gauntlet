"""pyinstaller.spec writes build_config.py, the runtime hook every packaged build runs first.

Unset build variables must not produce a hook that fails at startup.
Run: PYTHONPATH=backend python3 -X utf8 -m unittest discover -s tests -p test_build_config.py
"""
import os
from pathlib import Path
import re
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def hook_source(env):
    spec = (ROOT / "backend/pyinstaller.spec").read_text(encoding="utf-8")
    head = spec.split("name = \"PluginLoader\"")[0]
    head = re.sub(r"^from PyInstaller.*$", "", head, flags=re.M)
    written = {}

    class Capture:
        def __init__(self, *_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def write(self, text):
            written["source"] = text

    with mock.patch.dict(os.environ, env, clear=True):
        exec(head, {"open": Capture, "__name__": "spec"})
    return written["source"]


class BuildConfigTests(unittest.TestCase):
    def run_hook(self, env):
        source = hook_source(env)
        with mock.patch.dict(os.environ, {}, clear=True):
            exec(compile(source, "build_config", "exec"), {})
            return dict(os.environ)

    def test_hook_runs_with_no_build_variables(self):
        result = self.run_hook({})
        self.assertEqual(result["DECKY_NOCONSOLE"], "0")
        self.assertEqual(result["DECKY_CORE_MANAGED"], "0")

    def test_core_managed_is_baked_with_setdefault(self):
        source = hook_source({"DECKY_CORE_MANAGED": "1"})
        with mock.patch.dict(os.environ, {"DECKY_CORE_MANAGED": "0"}, clear=True):
            exec(compile(source, "build_config", "exec"), {})
            self.assertEqual(os.environ["DECKY_CORE_MANAGED"], "0", "a value set at launch wins")
        self.assertEqual(self.run_hook({"DECKY_CORE_MANAGED": "1"})["DECKY_CORE_MANAGED"], "1")


if __name__ == "__main__":
    unittest.main()
