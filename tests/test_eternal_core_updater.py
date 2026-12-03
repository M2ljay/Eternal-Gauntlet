"""Core is the only updater: a Core-managed Gauntlet never checks for, offers or installs an update.

Run: PYTHONPATH=backend python3 -X utf8 -m unittest discover -s tests -p test_eternal_core_updater.py
"""
import asyncio
import os
import types
import unittest
from unittest import mock

from decky_loader import eternal_policy, updater


class FakeSettings:
    def __init__(self, **values):
        self.values = dict(values)

    def getSetting(self, key, default=None):
        return self.values.get(key, default)

    def setSetting(self, key, value):
        self.values[key] = value


def make_context(settings):
    created = []

    def create_task(coro):
        created.append(coro)
        coro.close()

    emit = mock.AsyncMock()
    ws = types.SimpleNamespace(add_route=mock.Mock(), emit=emit)
    return types.SimpleNamespace(settings=settings, ws=ws, loop=types.SimpleNamespace(create_task=create_task)), created


def no_network(*args, **kwargs):
    raise AssertionError("the updater went to the network")


class CoreManagedUpdaterTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("DECKY_CORE_MANAGED", None)

    def test_env_switch_turns_off_every_update_path(self):
        os.environ["DECKY_CORE_MANAGED"] = "1"
        context, created = make_context(FakeSettings(branch=0))
        up = updater.Updater(context)
        self.assertEqual(created, [], "the 6-hourly update check must not start")

        with mock.patch.object(updater, "ClientSession", no_network):
            info = asyncio.run(up.check_for_updates())
            self.assertTrue(info["coreManaged"])
            self.assertFalse(info["supported"])
            self.assertIsNone(info["remote"])
            context.ws.emit.assert_not_awaited()
            with self.assertRaises(eternal_policy.CoreManagedError):
                asyncio.run(up.do_update())
            with self.assertRaises(eternal_policy.CoreManagedError):
                asyncio.run(up.download_testing_version(1, "abc"))
            self.assertEqual(asyncio.run(up.get_testing_versions()), [])

    def test_setting_switch_works_when_env_is_unset(self):
        context, created = make_context(FakeSettings(branch=0, **{"eternal.coreManagesUpdates": True}))
        up = updater.Updater(context)
        self.assertEqual(created, [])
        self.assertTrue(asyncio.run(up.get_version_info())["coreManaged"])

    def test_env_wins_over_setting(self):
        os.environ["DECKY_CORE_MANAGED"] = "0"
        settings = FakeSettings(**{"eternal.coreManagesUpdates": True})
        self.assertFalse(eternal_policy.core_manages_updates(settings))

    def test_upstream_behaviour_when_switch_is_off(self):
        context, created = make_context(FakeSettings(branch=0))
        up = updater.Updater(context)
        self.assertEqual(len(created), 1, "upstream starts its update check")
        self.assertFalse(asyncio.run(up.get_version_info())["coreManaged"])

    def test_pyinstaller_spec_bakes_the_switch_with_setdefault(self):
        from pathlib import Path
        spec = (Path(__file__).resolve().parents[1] / "backend/pyinstaller.spec").read_text(encoding="utf-8")
        self.assertIn("os.environ.setdefault('DECKY_CORE_MANAGED'", spec)


if __name__ == "__main__":
    unittest.main()
