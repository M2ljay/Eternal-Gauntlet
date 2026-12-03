"""Quiet developer surfaces: one switch hides developer mode, test branches/stores and console toggles.

The hiding is frontend-only (settings page); these tests pin the backend switch and the wiring.
Run: PYTHONPATH=backend python3 -X utf8 -m unittest discover -s tests -p test_eternal_quiet_developer.py
"""
import os
from pathlib import Path
import unittest
from unittest import mock

from decky_loader import eternal_policy

ROOT = Path(__file__).resolve().parents[1]


class FakeSettings:
    def __init__(self, **values):
        self.values = values

    def getSetting(self, key, default=None):
        return self.values.get(key, default)


class QuietDeveloperTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("DECKY_QUIET_DEVELOPER", None)

    def test_switch(self):
        self.assertFalse(eternal_policy.quiet_developer(FakeSettings()))
        self.assertTrue(eternal_policy.quiet_developer(FakeSettings(**{"eternal.quietDeveloper": True})))
        os.environ["DECKY_QUIET_DEVELOPER"] = "yes"
        self.assertTrue(eternal_policy.quiet_developer(FakeSettings(**{"eternal.quietDeveloper": False})))
        self.assertTrue(eternal_policy.get_policy(FakeSettings())["quietDeveloper"])

    def test_non_boolean_setting_is_ignored(self):
        self.assertFalse(eternal_policy.quiet_developer(FakeSettings(**{"eternal.quietDeveloper": "true"})))

    def test_settings_page_wiring(self):
        index = (ROOT / "frontend/src/components/settings/index.tsx").read_text(encoding="utf-8")
        self.assertIn("const showDeveloper = isDeveloper && !quietDeveloper;", index)
        self.assertEqual(index.count("visible: showDeveloper"), 2)
        self.assertNotIn("visible: isDeveloper", index)
        general = (ROOT / "frontend/src/components/settings/pages/general/index.tsx").read_text(encoding="utf-8")
        self.assertIn("{!eternalPolicy.quietDeveloper && (", general)
        self.assertIn("!eternalPolicy.quietDeveloper && <BranchSelect />", general)
        self.assertIn("!eternalPolicy.quietDeveloper && <StoreSelect />", general)


if __name__ == "__main__":
    unittest.main()
