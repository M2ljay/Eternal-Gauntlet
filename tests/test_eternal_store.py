"""Plugin store: Core can pin its own catalogue URL and hide the store entry.

Run: PYTHONPATH=backend python3 -X utf8 -m unittest discover -s tests -p test_eternal_store.py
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


class StorePolicyTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("DECKY_STORE_URL", "DECKY_HIDE_STORE"):
            os.environ.pop(name, None)

    def test_unset_keeps_upstream_store_select(self):
        self.assertIsNone(eternal_policy.store_url(FakeSettings()))
        self.assertFalse(eternal_policy.hide_store(FakeSettings()))

    def test_setting_pins_the_catalogue(self):
        settings = FakeSettings(**{"eternal.storeUrl": "https://core.example/catalogue/plugins/"})
        self.assertEqual(eternal_policy.store_url(settings), "https://core.example/catalogue/plugins")

    def test_env_wins_over_setting(self):
        os.environ["DECKY_STORE_URL"] = "http://127.0.0.1:8765/plugins"
        settings = FakeSettings(**{"eternal.storeUrl": "https://core.example/plugins"})
        self.assertEqual(eternal_policy.store_url(settings), "http://127.0.0.1:8765/plugins")

    def test_invalid_urls_are_ignored(self):
        for bad in ("", "   ", "ftp://x/plugins", "file:///C:/plugins", "https://x/plugins?a=1", "not a url", 42):
            self.assertIsNone(eternal_policy.store_url(FakeSettings(**{"eternal.storeUrl": bad})), bad)

    def test_hide_store_switch(self):
        self.assertTrue(eternal_policy.hide_store(FakeSettings(**{"eternal.hideStore": True})))
        os.environ["DECKY_HIDE_STORE"] = "0"
        self.assertFalse(eternal_policy.hide_store(FakeSettings(**{"eternal.hideStore": True})))

    def test_policy_reports_store_fields(self):
        policy = eternal_policy.get_policy(FakeSettings(**{"eternal.storeUrl": "https://c/p", "eternal.hideStore": True}))
        self.assertEqual(policy["storeUrl"], "https://c/p")
        self.assertTrue(policy["hideStore"])

    def test_backend_install_count_uses_the_pinned_url(self):
        source = (ROOT / "backend/decky_loader/browser.py").read_text(encoding="utf-8")
        self.assertIn("storeUrl = eternal_policy.store_url(self.settings) or storeUrl", source)

    def test_upstream_default_is_one_constant_on_each_side(self):
        self.assertEqual(eternal_policy.UPSTREAM_STORE_URL, "https://plugins.deckbrew.xyz/plugins")
        store = (ROOT / "frontend/src/store.tsx").read_text(encoding="utf-8")
        self.assertIn("(await getEternalPolicy()).storeUrl", store)


if __name__ == "__main__":
    unittest.main()
