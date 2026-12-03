"""Windows: the user name must not depend on a console session.

os.getlogin() raises OSError without one (Decky started by a scheduled task, a service or a
windowless parent). Run: PYTHONPATH=backend python3 -X utf8 -m unittest discover -s tests -p test_windows_login.py
"""
import os
import unittest
from unittest import mock

from decky_loader.localplatform import localplatformwin as win


def no_console():
    raise OSError(6, "The handle is invalid")


class WindowsLoginTests(unittest.TestCase):
    def test_uses_getlogin_when_it_works(self):
        with mock.patch.object(win.os, "getlogin", return_value="Vonn"):
            self.assertEqual(win.get_username(), "Vonn")

    def test_falls_back_to_getpass(self):
        with mock.patch.object(win.os, "getlogin", side_effect=no_console), \
                mock.patch("getpass.getuser", return_value="FromGetpass"):
            self.assertEqual(win.get_username(), "FromGetpass")
            self.assertEqual(win.get_effective_username(), "FromGetpass")

    def test_falls_back_to_USERNAME(self):
        with mock.patch.object(win.os, "getlogin", side_effect=no_console), \
                mock.patch("getpass.getuser", side_effect=OSError("no pwd")), \
                mock.patch.dict(os.environ, {"USERNAME": "EnvUser"}):
            self.assertEqual(win.get_username(), "EnvUser")

    def test_unprivileged_user_does_not_call_getlogin_when_set(self):
        with mock.patch.object(win.os, "getlogin", side_effect=no_console), \
                mock.patch.dict(os.environ, {"UNPRIVILEGED_USER": "Configured"}):
            self.assertEqual(win.get_unprivileged_user(), "Configured")

    def test_unprivileged_user_survives_no_console(self):
        env = {k: v for k, v in os.environ.items() if k != "UNPRIVILEGED_USER"}
        with mock.patch.object(win.os, "getlogin", side_effect=no_console), \
                mock.patch("getpass.getuser", return_value="FromGetpass"), \
                mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(win.get_unprivileged_user(), "FromGetpass")


if __name__ == "__main__":
    unittest.main()
