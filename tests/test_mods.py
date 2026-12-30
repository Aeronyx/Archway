"""Games whose mods are in a mod manager: found, started the way the manager does, loader put in place."""
from __future__ import annotations

import asyncio
import os
import sys
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from archway import launch, mods, steam, system                          # noqa: E402
from archway.launch import LaunchError, Launcher                          # noqa: E402
from archway.profiles import ProfileError, _check                         # noqa: E402
from tests.test_local import FakeProcess, Sandbox                         # noqa: E402

TMM = ("roaming", "Thunderstore Mod Manager", "DataFolder", "SkulTheHeroSlayer", "profiles")
R2 = ("roaming", "r2modmanPlus-local", "SkulTheHeroSlayer", "profiles")


class ModsSandbox(Sandbox):
    def setUp(self) -> None:
        super().setUp()
        self.file("steam", "steamapps", "appmanifest_1147560.acf", content=b'"AppState"\n{\n "installdir"  "Skul"\n}')
        self.game, self.exe = self.file("steam", "steamapps", "common", "Skul", "Skul.exe")
        self.client = self.file("steam", "steam.exe")[1]
        self.libraries = [os.path.join(self.dir, "steam", "steamapps")]
        for patcher in (mock.patch.multiple(steam, steam_libraries=lambda: self.libraries,
                                            steam_folder=lambda: os.path.join(self.dir, "steam")),
                        mock.patch.dict(os.environ, {"APPDATA": os.path.join(self.dir, "roaming")}),
                        mock.patch.multiple(system, window_open=lambda _t: False, image_running=lambda _i: False)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def mods_in(self, *where: str, mod: str = "SkulAPMod.dll", used: float = 0) -> str:
        """A set of mods as a manager keeps it."""
        self.file(*where, "BepInEx", "core", "BepInEx.Preloader.dll")
        self.file(*where, "BepInEx", "plugins", "Jeffdev-SkulAPMod", mod)
        self.file(*where, "winhttp.dll", content=b"loader")
        self.file(*where, "doorstop_config.ini", content=b"[UnityDoorstop]")
        self.file(*where, "2020.3.34", "deep", "mscorlib.dll", content=b"library")
        self.file(*where, "_state", "installation_state.yml")
        listing = self.file(*where, "mods.yml")[1]
        os.utime(listing, (used or time.time(),) * 2)
        return os.path.dirname(listing)

    def plan(self, settings: dict | None = None) -> launch.Plan:
        config = self.config(games=[{"id": "me", "profile": "skul", "slot": "Me", "settings": settings or {}}])
        self.launcher = Launcher(config, self.profiles, ap_dir=self.ap_dir)
        return self.launcher.plan(config.games[0], "archipelago.gg:38281")


class Starting(ModsSandbox):
    def test_the_same_command_as_the_mod_manager(self) -> None:
        profile = self.mods_in(*TMM, "Default")
        plan = self.plan()
        self.assertEqual(plan.problems, [])
        self.assertEqual([a.kind for a in plan.actions], ["loader", "start"])
        start = plan.actions[-1]
        self.assertEqual(start.exe, self.client)
        self.assertEqual(start.args, ["-applaunch", "1147560", "--doorstop-enable", "true", "--doorstop-target",
                                      profile.replace("\\", "/") + "/BepInEx/core/BepInEx.Preloader.dll"])

    def test_the_newer_loader_has_other_switches(self) -> None:
        self.mods_in(*R2, "Default")
        self.file(*R2, "Default", ".doorstop_version", content=b"4.3.0")
        self.assertEqual(self.plan().actions[-1].args[2:5:2], ["--doorstop-enabled", "--doorstop-target-assembly"])

    def test_the_set_played_last_wins_if_the_mod_is_on(self) -> None:
        old = self.mods_in(*TMM, "Old", used=1000)
        self.mods_in(*TMM, "Newest, mod off", mod="SkulAPMod.dll.old", used=3000)
        self.assertEqual(self.plan().actions[0].cwd, old)
        self.assertEqual(self.mods_in(*R2, "New"), self.plan().actions[0].cwd)

    def test_a_copy_that_is_not_steams_is_started_directly(self) -> None:
        self.mods_in(*TMM, "Default")
        exe = self.file("other shop", "Skul.exe")[1]
        start = self.plan({"game_exe": exe}).actions[-1]
        self.assertEqual((start.exe, start.args[0], start.cwd), (exe, "--doorstop-enable", os.path.dirname(exe)))
        self.assertEqual(self.plan({"game_exe": self.exe}).actions[-1].exe, self.client)      # this one is Steam's

    def test_mods_in_the_games_own_folder_need_no_switches(self) -> None:
        self.mods_in(*TMM, "Default")
        self.mods_in("steam", "steamapps", "common", "Skul")
        plan = self.plan()
        self.assertEqual([(a.kind, a.args) for a in plan.actions], [("start", ["-applaunch", "1147560"])])

    def test_a_folder_the_player_chose(self) -> None:
        profile = self.mods_in("elsewhere", "Mine")
        self.assertTrue(self.plan().problems)
        self.assertEqual(self.plan({"mod_profile": profile}).actions[0].cwd, profile)

    def test_what_is_missing_is_said_once(self) -> None:
        self.assertEqual(self.plan().problems, ["No set of mods has both the mod loader and SkulAPMod.dll, switched on"])
        self.mods_in(*TMM, "Default", mod="SkulAPMod.dll.old")
        self.assertEqual(len(self.plan().problems), 1)
        os.remove(self.exe)
        self.assertIn("Skul.exe was not found", self.plan().problems[0])

    def test_profiles_are_checked(self) -> None:
        for wrong in ({"steps": [{"modded": True}]}, {"steps": [{"modded": True}], "mods": {"folder": "X"}}):
            with self.assertRaises(ProfileError):
                _check({"id": "x", "name": "x", **wrong}, "x")


class Loader(ModsSandbox, unittest.IsolatedAsyncioTestCase):
    async def test_it_is_put_next_to_the_game_and_the_game_is_watched(self) -> None:
        self.mods_in(*TMM, "Default")
        self.file("steam", "steamapps", "common", "Skul", "winhttp.dll", content=b"older")
        seen = iter([False, True, True, False])
        started: list = []

        def start(exe, args=(), cwd="", path_prepend=()):
            started.append(exe)
            return FakeProcess()

        with mock.patch.multiple(system, start=start, image_running=lambda image: image == "Skul.exe" and next(seen, False)), \
                mock.patch.multiple(launch, APPEAR_POLL_SECONDS=0.05, GONE_POLL_SECONDS=0.05):
            await self.launcher_for().execute(self.launcher.plan(self.launcher.config.games[0], "archipelago.gg:38281"))
            self.assertEqual(started, [self.client])
            self.assertTrue(self.launcher.running("me"))
            await asyncio.sleep(0.5)
            self.assertFalse(self.launcher.running("me"))
        self.assertEqual(sorted(os.listdir(self.game)), ["2020.3.34", "Skul.exe", "doorstop_config.ini", "winhttp.dll"])
        with open(os.path.join(self.game, "winhttp.dll"), "rb") as handle:
            self.assertEqual(handle.read(), b"loader")
        self.assertTrue(os.path.isfile(os.path.join(self.game, "2020.3.34", "deep", "mscorlib.dll")))
        self.assertEqual([a.kind for a in self.plan().actions], ["start"])                    # nothing left to put there

    def launcher_for(self) -> Launcher:
        self.plan()
        return self.launcher

    async def test_a_loader_that_cannot_be_placed_stops_the_start(self) -> None:
        self.mods_in(*TMM, "Default")
        plan = self.plan()
        with mock.patch.object(mods.shutil, "copy2", side_effect=PermissionError("denied")), \
                mock.patch.object(system, "start") as start, self.assertRaises(LaunchError):
            await self.launcher.execute(plan)
        start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
