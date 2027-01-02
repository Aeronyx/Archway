"""The setup checklists: what is found on the computer, what the player ticks, what is kept."""
from __future__ import annotations

import io
import json
import os
import sys
import unittest
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from archway import setup, steam                                          # noqa: E402
from archway.httpd import HttpServer                                      # noqa: E402
from archway.hub import Hub                                               # noqa: E402
from archway.launch import Launcher                                       # noqa: E402
from archway.profiles import ProfileError, _check                         # noqa: E402
from tests.test_local import Sandbox, post                                # noqa: E402

GAMES = ("sm64ex", "sotn", "tboir", "metroidprime", "kh2", "monster_sanctuary", "skul", "crosscode", "stardew_valley")


def zipped(name: str, value: dict) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(name, json.dumps(value))
    return out.getvalue()


class Lists(Sandbox):
    def test_every_game_has_a_sound_checklist(self) -> None:
        kinds = {"archipelago", "world", "setting", "tool", "host", "steam", "pack", "files"}
        for name in GAMES:
            profile = self.profiles.get(name)
            items = profile["setup"]
            self.assertTrue(items, name)
            self.assertEqual(len({i["id"] for i in items}), len(items), name)
            for item in items:
                check = item.get("check", {})
                self.assertTrue(not check or kinds & set(check), (name, item))
                if "setting" in check:
                    self.assertIn(check["setting"], profile["settings"], name)
            asked = {i["check"]["setting"] for i in items if "setting" in i.get("check", {})}
            needed = {key for key, spec in profile["settings"].items() if spec.get("required")}
            self.assertLessEqual(needed, asked, f"{name}: Play needs a path the checklist does not mention")

    def test_only_web_links_are_accepted(self) -> None:
        with self.assertRaises(ProfileError):
            _check({"id": "x", "name": "x", "steps": [{}], "setup": [{"id": "a", "label": "a", "link": "javascript:alert(1)"}]}, "x")


class Finding(Sandbox):
    def setUp(self) -> None:
        super().setUp()
        self.steam = os.path.join(self.dir, "steam", "steamapps")
        self.home = os.path.join(self.dir, "home")
        for patcher in (mock.patch.object(steam, "steam_libraries", lambda: [self.steam]),
                        mock.patch.dict(os.environ, {"USERPROFILE": self.home, "HOME": self.home,
                                                     "APPDATA": os.path.join(self.home, "roaming")})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def rows(self, profile: str, settings: dict | None = None, ticked: list | None = None, tools: dict | None = None) -> dict:
        config = self.config(games=[{"profile": profile, "slot": "Me", "settings": settings or {}}], tools=tools or {})
        launcher = Launcher(config, self.profiles, ap_dir=self.ap_dir)
        rows = setup.Checker(launcher, config.games[0], self.profiles.get(profile), ticked or []).run()
        return {row["id"]: row for row in rows}

    def install(self, app: int, folder: str) -> str:
        self.file("steam", "steamapps", f"appmanifest_{app}.acf", content=f'"AppState"\n{{\n "installdir"  "{folder}"\n}}'.encode())
        path = os.path.join(self.steam, "common", folder)
        os.makedirs(path, exist_ok=True)
        return path

    def test_nothing_installed(self) -> None:
        for name in GAMES:
            rows = self.rows(name)
            found = {key for key, row in rows.items() if row["found"]}
            self.assertLessEqual(found, {"archipelago"}, name)

    def test_stardew_needs_the_matching_mod_version(self) -> None:
        game = self.install(413150, "Stardew [Valley]")                      # brackets mean something to glob
        exe = self.file("steam", "steamapps", "common", "Stardew [Valley]", "StardewModdingAPI.exe")[1]
        manifest = os.path.join(game, "Mods", "StardewArchipelago", "manifest.json")
        os.makedirs(os.path.dirname(manifest))
        for version, fits in (("8.2.3", False), ("7.4.28", True)):
            with open(manifest, "w", encoding="utf-8-sig") as handle:
                handle.write('{ "Name": "x", /* note */ "Version": "%s" }' % version)
            row = self.rows("stardew_valley")["mod"]
            self.assertEqual((row["found"], version in row["detail"]), (fits, True))
        rows = self.rows("stardew_valley")
        self.assertTrue(rows["game"]["found"] and rows["smapi"]["found"])
        self.assertEqual(os.path.normpath(rows["start"]["use"]), os.path.normpath(exe))
        self.assertTrue(self.rows("stardew_valley", {"game_exe": exe})["start"]["found"])

    def test_isaac_workshop_mod(self) -> None:
        self.install(250900, "Isaac")
        self.assertFalse(self.rows("tboir")["mod"]["found"])
        os.makedirs(os.path.join(self.steam, "workshop", "content", "250900", "3640861678"))
        self.assertTrue(self.rows("tboir")["mod"]["found"])

    def test_isaac_mod_switched_on(self) -> None:
        self.install(250900, "Isaac")
        mod = ("steam", "steamapps", "common", "Isaac", "mods", "the archipelago of isaac_3640861678")
        row = self.rows("tboir")["enabled"]                                  # the game has not copied the mod yet
        self.assertEqual((row["found"], row["can_tick"]), (False, True))
        self.file(*mod, "metadata.xml")
        self.assertTrue(self.rows("tboir")["enabled"]["found"])
        self.file(*mod, "disable.it")                                        # what the game's Mods menu leaves behind
        row = self.rows("tboir")["enabled"]
        self.assertEqual((row["found"], row["detail"], row["can_tick"]), (False, "Found, but switched off", True))

    def test_skul_mods_in_a_mod_manager(self) -> None:
        self.file("home", "roaming", "Thunderstore Mod Manager", "DataFolder", "SkulTheHeroSlayer", "profiles", "Default",
                  "BepInEx", "plugins", "Jeffdev-SkulAPMod", "SkulAPMod.dll")
        self.assertTrue(self.rows("skul")["mod"]["found"])

    def test_kh2_mods_and_this_rooms_seed(self) -> None:
        manager = self.file("openkh", "OpenKh.Tools.ModsManager.exe")[1]
        seed = self.file("P4_Me_room.zip")[1]
        self.file("openkh", "mods", "kh2", "KH2FM-Mods-Num", "GoA-ROM-Edition", "mod.yml")
        rows = self.rows("kh2", {"mod_manager": manager, "patch": seed})
        self.assertEqual([rows[k]["found"] for k in ("openkh", "goa", "companion", "patch", "seed")], [True, True, False, True, False])
        self.file("openkh", "mods", "kh2", "P4_Me_room", "mod.yml")
        self.assertTrue(self.rows("kh2", {"mod_manager": manager, "patch": seed})["seed"]["found"])

    def test_archipelago_worlds_and_host_yaml(self) -> None:
        self.file("ap", "custom_worlds", "metroidprime.apworld",
                  content=zipped("metroidprime/archipelago.json", {"world_version": "0.5.4"}))
        self.file("ap", "prime.iso")
        self.file("ap", "host.yaml", content=b'other_options:\n  rom_file: "x"\nmetroidprime_options:\n  # File name: of the ISO\n'
                  b'  rom_file: "prime.iso"\n  emulator_settings:\n    executable_path: "None"\n')
        rows = self.rows("metroidprime")
        self.assertEqual((rows["world"]["found"], rows["world"]["detail"]), (True, "Version 0.5.4"))
        self.assertTrue(rows["iso"]["found"])
        self.assertFalse(rows["emulator"]["found"])

    def test_tracker_pack_is_found_by_its_id(self) -> None:
        exe = self.file("pop", "poptracker.exe")[1]
        self.file("pop", "packs", "broken.zip", content=b"not a zip")
        self.file("pop", "packs", "other.zip", content=zipped("manifest.json", {"package_uid": "other"}))
        self.assertFalse(self.rows("sotn", tools={"poptracker": exe})["pack"]["found"])
        self.file("pop", "packs", "sotn.zip", content=zipped("SOTN-main/manifest.json", {"package_uid": "sotn_ap_maptracker"}))
        rows = self.rows("sotn", tools={"poptracker": exe})
        self.assertTrue(rows["pack"]["found"] and rows["poptracker"]["found"])

    def test_ticks_only_count_where_archway_cannot_know(self) -> None:
        rows = self.rows("sotn", ticked=["bios", "world", "patch"])
        self.assertEqual([rows[k]["done"] for k in ("bios", "world", "patch")], [True, False, False])
        self.assertEqual([rows[k]["can_tick"] for k in ("bios", "world", "patch")], [True, False, False])


class SetupHub(Finding, unittest.IsolatedAsyncioTestCase):
    async def test_page_flow(self) -> None:
        self.install(814370, "Monster Sanctuary")
        exe = self.file("steam", "steamapps", "common", "Monster Sanctuary", "Monster Sanctuary.exe")[1]
        old = {"profile": "ap_ingame", "ap_game": "Monster Sanctuary", "slot": "Me"}      # as saved before it had a profile
        hub = Hub(self.config(games=[old]), self.profiles, ap_dir=self.ap_dir, inside_archipelago=False,
                  cache_dir=os.path.join(self.dir, "cache"))
        self.addAsyncCleanup(hub.shutdown)
        self.assertEqual(hub.config.games[0]["profile"], "monster_sanctuary")
        server = HttpServer("tok")
        hub.register(server)
        self.addAsyncCleanup(server.stop)
        port = await server.start()

        self.assertTrue(hub.game_view(hub.config.games[0])["checking"])       # Play waits until the list has been looked through
        status, body = await post(port, "/api/games/me/setup", {})
        self.assertFalse(body["game"]["checking"])
        items = {item["id"]: item for item in body["items"]}
        self.assertEqual((status, body["game"]["setup"]), (200, {"done": 1, "total": 3, "tracker": False}))
        await post(port, "/api/games/me/options", {"settings": {"game_exe": items["start"]["use"]}})
        self.assertEqual(os.path.normpath(hub.config.games[0]["settings"]["game_exe"]), os.path.normpath(exe))
        _status, body = await post(port, "/api/games/me/setup", {"tick": "mod", "on": True})
        self.assertEqual(body["game"]["setup"], {"done": 3, "total": 3, "tracker": False})
        await post(port, "/api/games/me/setup", {"tick": "no such item", "on": True})
        self.assertEqual(hub.config.data["ticked"], {"monster_sanctuary": ["mod"]})

        # the next room starts with the same set-up, but not with the old patch file
        hub.config.games[0]["settings"]["patch"] = "old"
        hub.config.data["active"] = hub.config.add_room(address="h:2")["id"]
        game = hub.config.add_game("monster_sanctuary", "Me", "Monster Sanctuary")
        self.assertEqual((os.path.normpath(game["settings"]["game_exe"]), "patch" in game["settings"]), (os.path.normpath(exe), False))
        await hub.refresh_setup()
        self.assertEqual(hub.game_view(game)["setup"], {"done": 3, "total": 3, "tracker": False})


if __name__ == "__main__":
    unittest.main()
