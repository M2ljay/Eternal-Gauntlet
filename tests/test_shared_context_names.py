"""The shared-context title must be Valve's real text, not its double-encoded form.

eternal/base carried "Valveâ„¢" (UTF-8 bytes of ™ read as cp1252), which no Steam tab ever has.
Run: PYTHONPATH=backend python3 -X utf8 -m unittest discover -s tests -p test_shared_context_names.py
"""
import unittest

from decky_loader import injector


class SharedContextNameTests(unittest.TestCase):
    def test_valve_title_is_not_double_encoded(self):
        self.assertIn("Steam Shared Context presented by Valve™", injector.SHARED_CTX_NAMES)
        self.assertFalse(any("â" in name for name in injector.SHARED_CTX_NAMES))

    def test_gamepadui_tab_matches_the_real_title(self):
        tab = injector.Tab({"title": "Steam Shared Context presented by Valve™", "id": "x",
                            "url": "https://steamloopback.host/routes/", "webSocketDebuggerUrl": "ws://127.0.0.1:1/x"})
        self.assertTrue(injector.tab_is_gamepadui(tab))


if __name__ == "__main__":
    unittest.main()
