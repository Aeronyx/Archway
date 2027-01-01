"""Installing by Archway: where files go, what is refused, and that all of it can be taken out again."""
from __future__ import annotations

import io
import json
import os
import struct
import sys
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from archway import library                                               # noqa: E402
from archway.httpd import HttpServer                                      # noqa: E402
from archway.hub import Hub                                               # noqa: E402
from archway.installs import Installs, game_bits, source             # noqa: E402
from archway.library import LibraryProblem                                # noqa: E402
from tests.test_local import Sandbox, post                                # noqa: E402

PLUGIN, PLUGIN6, MELON = b"MZ BSJB BepInPlugin", b"MZ BSJB BepInPlugin BepInEx.Core", b"MZ BSJB MelonInfoAttribute"
PACK = b'\xef\xbb\xbf// mine\n{"name": "Demo // pack", "game_name": "Demo", "package_uid": "demo_ap", "package_version": "2.0", /* x */ "variants": {"items": {"flags": ["ap"]}, "map": {"flags": ["ap", ]}},}'



def packed(files: dict) -> bytes:
    made = io.BytesIO()
    with zipfile.ZipFile(made, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return made.getvalue()


def program(bits: int = 64) -> bytes:
    return b"MZ" + bytes(58) + struct.pack("<I", 64) + b"PE\0\0" + struct.pack("<H", 0x8664 if bits == 64 else 0x14C)



LOADER = packed({"winhttp.dll": b"loader", "doorstop_config.ini": b"x", "BepInEx/core/BepInEx.dll": b"core"})


class Installing(Sandbox, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        self.web: dict[str, bytes] = {}
        self.game = os.path.join(self.dir, "Game")
        self.file("Game", "Demo.exe", content=program())
        os.makedirs(os.path.join(self.game, "Demo_Data", "Managed"))
        self.installs = Installs(os.path.join(self.dir, "programs"), get=self.get)
        self.publish("BepInEx/BepInEx", "v5.4.23", {"BepInEx_win_x64_5.4.23.zip": LOADER, "BepInEx_win_x86_5.4.23.zip": b"32", "BepInEx_linux_x64_5.4.23.zip": b"no"})

    def get(self, address: str, limit: int, timeout: float = 30.0) -> bytes:
        if address not in self.web:
            raise LibraryProblem("gone", "gone")
        return self.web[address]

    def publish(self, repository: str, tag: str, files: dict, pre: bool = False) -> None:
        """One more release, the newest."""
        page = f"https://api.github.com/repos/{repository}/releases?per_page=40"
        entry = {"tag_name": tag, "prerelease": pre, "assets": [{"name": name, "browser_download_url": f"https://github.com/{repository}/releases/download/{tag}/{name}"} for name in files]}
        self.web[page] = json.dumps([entry, *json.loads(self.web.get(page, b"[]"))]).encode()
        self.web[f"https://api.github.com/repos/{repository}/releases/tags/{tag}"] = json.dumps(entry).encode()
        for name, content in files.items():
            self.web[f"https://github.com/{repository}/releases/download/{tag}/{name}"] = content

    def there(self) -> dict:
        found = {}
        for folder, _folders, names in os.walk(self.dir):
            for name in names:
                if name != "installed.json":
                    with open(os.path.join(folder, name), "rb") as handle:
                        found[os.path.relpath(os.path.join(folder, name), self.dir).replace("\\", "/")] = handle.read()
        return found

    def put(self, link: str = "https://github.com/x/mod/releases", item: str = "need1", file: str = "", poptracker: str = "", **more) -> dict:
        return self.installs.install({"id": "demo"}, {"id": item, "label": more.pop("label", "The mod"), "link": link, **more}, self.game, poptracker, file)

    def test_a_mod_brings_its_loader_and_leaves_without_a_trace(self) -> None:
        self.file("Game", "winhttp.dll", content=b"from before")
        before = self.there()
        self.publish("x/mod", "v2", {"Mod.zip": packed({"Mod/Mod.dll": PLUGIN, "Mod/Lib.dll": b"x"}), "demo.apworld": b"", "Mod-linux.zip": b""})
        record = self.put()
        now = self.there()
        self.assertEqual((record["kind"], record["version"]), ("bepinex", "v2"))
        self.assertEqual((now["Game/BepInEx/plugins/Mod/Mod.dll"], now["Game/BepInEx/core/BepInEx.dll"], now["Game/winhttp.dll"]), (PLUGIN, b"core", b"loader"))
        again = Installs(self.installs.folder)                                                       # is remembered
        self.assertTrue(again.record("demo", "need1"))
        self.assertEqual(again.remove("demo", "need1"), 0)
        self.assertEqual(self.there(), before)
        self.assertFalse(os.path.exists(os.path.join(self.game, "BepInEx")))

    def test_what_changed_since_is_left(self) -> None:
        self.publish("x/mod", "v2", {"Mod.zip": packed({"BepInEx/plugins/a.dll": PLUGIN, "BepInEx/config/a.cfg": b"x"})})
        self.put()
        self.file("Game", "BepInEx", "config", "a.cfg", content=b"mine")
        self.assertEqual(self.installs.remove("demo", "need1"), 1)
        self.assertEqual([name for name in self.there() if "BepInEx" in name], ["Game/BepInEx/config/a.cfg"])

    def test_places(self) -> None:
        os.makedirs(os.path.join(self.game, "MelonLoader"))
        for files, kind, place in (({"a.dll": MELON, "b.dll": b"", "README.md": b""}, "melon", "Game/Mods/a.dll"), ({"X/Mods/a.dll": MELON, "X/UserLibs/b.dll": b""}, "melon", "Game/UserLibs/b.dll"),
                                   ({"mod.xml": b"", "init.lua": b""}, "folder", "Game/mods/Mod/mod.xml"), ({"everest.yaml": b""}, "everest", "Game/Mods/Mod.zip"),
                                   ({"plugins/a.dll": PLUGIN}, "bepinex", "Game/BepInEx/plugins/a.dll"), ({"C/Client.exe": b"MZ", "C/x.dll": b""}, "program", "programs/x-mod/Client.exe")):
            self.web.pop("https://api.github.com/repos/x/mod/releases?per_page=40", None)
            self.publish("x/mod", "v1", {"Mod.zip": packed(files)})
            self.assertEqual(self.put()["kind"], kind)
            self.assertIn(place, self.there())
            self.installs.remove("demo", "need1")

    def test_what_is_refused_changes_nothing(self) -> None:
        before = self.there()
        for files, code in (({"Mod.zip": packed({"data/x.bin": b""})}, "unknown"), ({"Mod.zip": packed({"plugins/a.dll": PLUGIN, "data/b": b""})}, "unknown"), ({"Mod.zip": packed({"a.dll": PLUGIN6})}, "loader"),
                            ({"Mod.zip": packed({"a.dll": MELON})}, "loader"), ({"Mod.zip": packed({"BepInEx/a": b"", "../../evil.exe": b""})}, "install"), ({"Mod.zip": b"damaged"}, "install"),
                            ({"A.zip": b"", "B.zip": b""}, "choose"), ({"Setup.exe": b""}, "none")):
            self.web.pop("https://api.github.com/repos/x/mod/releases?per_page=40", None)
            self.publish("x/mod", "v0", {"Mod.zip": packed({"BepInEx/plugins/old.dll": PLUGIN})})              # an older one that would fit is not taken instead
            self.publish("x/mod", "v1", files)
            with self.assertRaises(LibraryProblem) as caught:
                self.put()
            self.assertEqual((caught.exception.code, self.there()), (code, before))
        self.assertEqual(self.installs.records, {})

    def test_a_failure_halfway_is_undone(self) -> None:
        self.file("Game", "a.txt", content=b"old")
        os.makedirs(os.path.join(self.game, "z.txt"))                                                # a folder where a file should go
        before = self.there()
        self.publish("x/mod", "v1", {"Mod.zip": packed({"BepInEx/x": b"", "a.txt": b"new", "z.txt": b""})})
        with self.assertRaises((LibraryProblem, OSError)):
            self.put()
        self.assertEqual(self.there(), before)

    def test_the_choice_and_the_fitting_file(self) -> None:
        self.publish("x/mod", "v1", {"A.zip": packed({"A.exe": b"MZ"}), "B.zip": packed({"B.exe": b"MZ"})})
        self.assertIn("programs/x-mod/B.exe", self.put(file="B.zip") and self.there())
        self.file("Game", "UnityPlayer.dll", content=program(32))
        self.assertEqual(game_bits(self.game), 32)
        self.publish("y/mod", "v1", {"mod-win-x64.zip": b"64", "mod-win-x86.zip": packed({"y.exe": b"MZ"})})
        self.assertTrue(self.put("https://github.com/y/mod", "need2"))

    def test_packs(self) -> None:
        home = os.path.join(self.dir, "pt", "poptracker.exe")
        with self.assertRaises(LibraryProblem) as caught:
            self.put("https://github.com/x/pack", "pack")
        self.assertEqual(caught.exception.code, "poptracker")
        self.web["https://codeload.github.com/x/pack/zip/HEAD"] = packed({"pack-main/manifest.json": PACK})              # no release: the repository
        self.web["https://api.github.com/repos/x/pack/releases?per_page=40"] = b"[]"
        self.put("https://github.com/x/pack", "pack", poptracker=home)
        self.assertIn("pt/packs/pack.zip", self.there())
        self.assertEqual(self.installs.trackers(), {"demo": {"kind": "poptracker", "pack": "demo_ap", "variant": "map", "window_title": "PopTracker - Demo"}})
        self.publish("x/other", "v1", {"other.zip": packed({"readme.md": b""})})
        with self.assertRaises(LibraryProblem):
            self.put("https://github.com/x/other", "pack", poptracker=home)

    def test_thunderstore_with_what_it_needs(self) -> None:
        def package(owner: str, name: str, needs: list, files: dict) -> None:
            address = f"https://thunderstore.io/package/download/{owner}/{name}/1.0.0/"
            self.web[f"https://thunderstore.io/api/experimental/package/{owner}/{name}/"] = json.dumps({"latest": {"version_number": "1.0.0", "dependencies": needs, "download_url": address}}).encode()
            self.web[address] = packed({"manifest.json": b"", "icon.png": b"", **files})
        package("BepInEx", "BepInExPack_Demo", [], {"BepInExPack/winhttp.dll": b"", "BepInExPack/BepInEx/core/BepInEx.dll": b""})
        package("Lib", "Help", ["BepInEx-BepInExPack_Demo-1.0.0"], {"patchers/p.dll": b"", "config/h.cfg": b""})
        package("Me", "Mod", ["Lib-Help-1.0.0"], {"Mod.dll": PLUGIN, "assets/x": b""})
        self.put("https://thunderstore.io/c/demo/p/Me/Mod/")
        now = set(self.there())
        self.assertLessEqual({"Game/winhttp.dll", "Game/BepInEx/core/BepInEx.dll", "Game/BepInEx/patchers/Lib-Help/p.dll", "Game/BepInEx/config/h.cfg", "Game/BepInEx/plugins/Me-Mod/Mod.dll", "Game/BepInEx/plugins/Me-Mod/assets/x"}, now)
        self.assertFalse([name for name in now if "icon" in name])

    def test_smapi(self) -> None:
        self.file("Game", "Stardew Valley.deps.json", content=b"deps")
        inner = packed({"StardewModdingAPI.exe": b"MZ", "smapi-internal/x.dll": b""})
        self.publish("Pathoschild/SMAPI", "4.5", {"SMAPI-4.5.0-installer.zip": packed({"SMAPI 4.5.0 installer/internal/windows/install.dat": inner}), "SMAPI-4.5.0-installer-double-zipped.zip": b""})
        self.put(install={"kind": "smapi", "link": "https://github.com/Pathoschild/SMAPI/releases/latest"})
        self.assertEqual(self.there()["Game/StardewModdingAPI.deps.json"], b"deps")

    def test_what_is_offered(self) -> None:
        for label, link, kind in (("The mod", "https://github.com/x/y/releases", "mod"), ("Map tracker", "https://github.com/x/y", "pack"), ("BizHawk 2.9", "https://github.com/TASEmulators/BizHawk/releases", ""),
                                  ("Universal Tracker", "https://github.com/x/y", ""), ("x", "https://thunderstore.io/c/a/p/b/c/", "mod"), ("r2modman", "https://thunderstore.io/package/ebkr/r2modman/", ""),
                                  ("x", "https://github.com/ArchipelagoMW/Archipelago/releases", ""), ("x", "https://example.org/x.zip", ""),
                                  ("The game", "https://github.com/x/Archipelago-Demo/releases", ""), ("Archipelago mod 1.3", "https://github.com/x/archipelago-demo/releases/tag/v1", "mod")):
            self.assertEqual(source({"id": "need1", "label": label, "link": link})[0], kind, label)
        self.assertEqual(source({"id": "need1", "label": "x", "link": "https://github.com/x/y", "install": False})[0], "")
        self.assertEqual(source({"id": "game", "label": "x", "link": "https://github.com/x/y", "check": {"steam": 1}})[0], "")


class Pages(Sandbox, unittest.IsolatedAsyncioTestCase):
    async def test_from_the_setup_list(self) -> None:
        hub = Hub(self.config(), self.profiles, ap_dir=self.ap_dir, inside_archipelago=False, cache_dir=os.path.join(self.dir, "cache"))
        self.addAsyncCleanup(hub.shutdown)
        web = {"https://api.github.com/repos/black-sliver/PopTracker/releases?per_page=40": json.dumps([{"tag_name": "v1", "assets": [{"name": "poptracker_1_win64.zip", "browser_download_url": "https://github.com/p.zip"}]}]).encode(),
               "https://github.com/p.zip": packed({"poptracker/poptracker.exe": b"MZ"}), "https://api.github.com/repos/x/pack/releases?per_page=40": json.dumps([{"tag_name": "v1", "assets": [{"name": "p.zip", "browser_download_url": "https://github.com/pack.zip"}]}]).encode(),
               "https://github.com/pack.zip": packed({"manifest.json": PACK}), "https://api.github.com/repos/x/c/releases?per_page=40": json.dumps([{"tag_name": "v1", "assets": [{"name": "c.zip", "browser_download_url": "https://github.com/c.zip"}]}]).encode(),
               "https://github.com/c.zip": packed({"DemoClient.exe": b"MZ"})}
        hub.installs.get = lambda address, *_more: web[address]
        facts = {"game": "Demo Game", "files": [], "clients": [], "patch": "", "bizhawk": False, "sni": False, "folder": "demo", "version": "1.0"}
        text = "# Demo\n\n## Required Software\n\n- [The Client](https://github.com/x/c/releases)\n"
        hub.profiles.add(library.recipe(facts, text, "", [["Poptracker", "https://github.com/x/pack"]], profile_id="own_demo"))
        server = HttpServer("tok")
        hub.register(server)
        self.addAsyncCleanup(server.stop)
        port = await server.start()

        async def rows() -> dict:
            return {row["id"]: row for row in (await post(port, "/api/library/open", {"key": "demo-game"}))[1]["items"]}
        before = await rows()
        self.assertEqual([name for name, row in before.items() if row["install"]], ["need1", "poptracker", "pack"])
        self.assertEqual((await post(port, "/api/install", {"key": "demo-game", "item": "pack"}))[1]["code"], "poptracker")
        for item in ("poptracker", "pack", "need1"):
            self.assertEqual((await post(port, "/api/install", {"key": "demo-game", "item": item}))[0], 200)
        now = await rows()
        self.assertEqual([now[name]["done"] for name in ("poptracker", "pack", "need1")], [True, True, False])              # a program is not set up by being unzipped
        self.assertEqual(hub.profiles.get("own_demo")["tracker"]["pack"], "demo_ap")
        self.assertTrue(now["need1"]["program"].endswith("DemoClient.exe"))
        done = (await post(port, "/api/library/open", {"key": "demo-game", "settings": {"game_exe": now["need1"]["program"]}}))[1]["items"]
        self.assertEqual([(row["done"], row["program"]) for row in done if row["id"] == "need1"], [(True, "")])
        self.assertEqual((await post(port, "/api/install", {"key": "demo-game", "item": "pack"}))[0], 409)
        self.assertEqual((await post(port, "/api/install", {"key": "demo-game", "item": "pack", "remove": True}))[1], {"removed": True, "left": 0})
        self.assertNotIn("tracker", hub.profiles.get("own_demo"))
        self.assertEqual((await post(port, "/api/install", {"key": "demo-game", "item": "nothing"}))[0], 404)


if __name__ == "__main__":
    unittest.main()
