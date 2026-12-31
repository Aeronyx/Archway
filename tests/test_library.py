"""The Games page: guides read, releases chosen, setups worked out, and nothing replaced without a yes."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from archway import guide, library, worldfile                             # noqa: E402
from archway.httpd import HttpServer                                      # noqa: E402
from archway.hub import Hub                                               # noqa: E402
from archway.library import Library, LibraryProblem, choose, slug, words  # noqa: E402
from archway.profiles import Profiles                                     # noqa: E402
from tests.test_local import Sandbox, post                                # noqa: E402
from tests.test_worldfile import apworld                                  # noqa: E402

GUIDE = """# Demo Setup

## Required Software

- [Archipelago](https://github.com/ArchipelagoMW/Archipelago/releases)
- The latest [demo.apworld](https://github.com/x/demo/releases)
- [Demo Game](https://store.steampowered.com/app/12345/Demo/) on Steam
- One of these loaders:
  - [Loader A](https://github.com/x/a/releases) 2.7 or later
  - [Loader B][b]
- A Demo ROM of the **US version**. We cannot provide it.

[b]: https://example.org/b

## Optional Software
* [PopTracker](https://github.com/black-sliver/PopTracker/releases) with [a pack](https://github.com/x/pack)

## What is a YAML file and why do I need one?
- not this
"""


class Guides(unittest.TestCase):
    def test_the_list_of_what_is_needed(self) -> None:
        needed, optional, sure = guide.requirements(guide.parse(GUIDE))
        self.assertTrue(sure)
        self.assertEqual([len(needed), len(optional)], [5, 1])
        self.assertEqual(needed[3], {"text": "One of these loaders:", "notes": ["Loader A 2.7 or later", "Loader B"], "links": [["Loader A", "https://github.com/x/a/releases"], ["Loader B", "https://example.org/b"]]})
        self.assertEqual(needed[4]["text"], "A Demo ROM of the US version. We cannot provide it.")

    def test_nothing_but_text_and_https_links_gets_through(self) -> None:
        blocks = guide.parse('<script>alert(1)</script>[a](javascript:alert(1)) [b](data:x) <img src=x onerror=y> [c](docs/more.md) <a href="http://e.org/x">d</a> ![i](https://e.org/i.png)', "https://github.com/x/y/blob/main/README.md")
        links = [part.get("u") for block in blocks for part in block["parts"] if part.get("u")]
        self.assertEqual(links, ["https://github.com/x/y/blob/main/docs/more.md", "https://e.org/x"])
        self.assertNotIn("<", json.dumps(blocks))
        for text in ("[" * 5000, "`" * 5000, "*" * 5000 + "a", "| " * 3000, "- " * 3000, "[a](" * 2000):
            guide.parse(text)                                                    # and a strange one does not hang

    def test_without_a_list_the_downloads_stand_in(self) -> None:
        needed, _optional, sure = guide.requirements(guide.parse("# Game\n## Installing\nGet [the loader](https://thunderstore.io/c/x/p/y/z/), see [this](https://example.org).\n## Credits\n[Me](https://github.com/me/x/releases)"))
        self.assertEqual((sure, [need["text"] for need in needed]), (False, ["the loader"]))


def release(tag: str, *files: str, name: str = "", pre: bool = False) -> dict:
    return {"tag_name": tag, "name": name, "prerelease": pre, "html_url": "https://github.com/x/y", "assets": [{"name": file, "browser_download_url": f"https://github.com/x/y/{tag}/{file}"} for file in files]}


class Choosing(unittest.TestCase):
    def pick(self, releases: list, link: str, name: str) -> tuple:
        found, asset = choose(releases, link, name)
        return found["tag_name"], asset["name"]

    def test_one_author_many_games(self) -> None:
        many = [release("mmx2-v2.0", "mmx2.apworld", name="Mega Man X2 v2.0"), release("mm11_0.2", "mm11.apworld", name="Mega Man 11 0.2"), release("melee2", "melee.apworld", name="Archipelago Melee"),
                release("mm1_0.1", "mm1.apworld", name="Mega Man 1 0.1"), release("x1-1.6", "mmx.apworld", name="X1 1.6"), release("tool", "notes.txt")]
        base = "https://github.com/x/y/releases"
        self.assertEqual(self.pick(many, f"{base}?q=Mega+Man+1", "Mega Man 1"), ("mm1_0.1", "mm1.apworld"))
        self.assertEqual(self.pick(many, f"{base}?q=%22Mega+Man+X%22", "Mega Man X"), ("x1-1.6", "mmx.apworld"))
        self.assertEqual(self.pick(many, f"{base}/tag/mm11", "Something else"), ("mm11_0.2", "mm11.apworld"))
        self.assertEqual(self.pick(many, f"{base}?q=Smash+melee", "Super Smash Bros. Melee"), ("melee2", "melee.apworld"))
        with self.assertRaises(LibraryProblem) as asked:
            choose(many, base, "Unheard Of")
        self.assertEqual((asked.exception.code, len(asked.exception.choices)), ("choose", 5))

    def test_settled_releases_go_first_and_side_files_last(self) -> None:
        self.assertEqual(self.pick([release("2b", "a.apworld", pre=True), release("1", "a.apworld")], "", "A"), ("1", "a.apworld"))
        self.assertEqual(self.pick([release("2b", "a.apworld", pre=True)], "", "A"), ("2b", "a.apworld"))
        self.assertEqual(self.pick([release("3", "rush-debug.apworld", "rush.apworld", name="Rush 3")], "", "Rush"), ("3", "rush.apworld"))
        with self.assertRaises(LibraryProblem):
            choose([release("1", "x.zip")], "", "A")


class Working(Sandbox, unittest.IsolatedAsyncioTestCase):
    def publish(self, world: str, tag: str = "v1") -> None:
        with open(world, "rb") as handle:
            content = handle.read()
        entry = release(tag, "demo.apworld", name=f"Demo {tag}")
        entry["assets"][0]["digest"] = "sha256:" + hashlib.sha256(content).hexdigest()
        self.pages = {"https://api.github.com/repos/x/y/releases?per_page=100&page=1": json.dumps([entry]).encode(), f"https://github.com/x/y/{tag}/demo.apworld": content,
                      "https://raw.githubusercontent.com/x/y/main/setup.md": GUIDE.encode()}

    def get(self, url: str, _limit: int, _timeout: float = 0) -> bytes:
        if url not in self.pages:
            raise LibraryProblem("not there", "gone")
        return self.pages[url]

    def demo_world(self, **files: str) -> str:
        return apworld(os.path.join(self.dir, "demo.apworld"), os.path.join(self.dir, "ran"), **files)

    def library(self) -> Library:
        made = Library(os.path.join(self.dir, "archway-games"), Profiles().load_builtin(), get=self.get)
        made.catalog.append({"name": "Demo Game!", "stable": True, "links": [["APWorld", "https://github.com/x/y/releases"], ["Poptracker", "https://github.com/x/pack"]], "guide": ["https://github.com/x/y/blob/main/setup.md"]})
        return made

    CLIENT = '\nclass Patch(APPlayerContainer):\n    patch_file_ending = ".apdemo"\n'

    def test_a_listed_game_gets_a_setup(self) -> None:
        self.publish(self.demo_world())
        made = self.library()
        self.assertEqual(made.view("demo-game", "")["state"], "listed")
        taken = made.get_listed("demo-game")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "ran")))                     # the world was read, not run
        self.assertEqual(taken["game"], "Demo Game")
        profile = made.profiles.get(made.profiles.match("Demo Game"))
        items = {item["label"]: item for item in profile["setup"]}
        self.assertEqual(profile["address"]["via"], "ingame")
        self.assertEqual(items["Demo Game on Steam"]["check"], {"steam": 12345})
        self.assertEqual(items["One of these loaders"]["links"], [["Loader B", "https://example.org/b"]])
        self.assertTrue(items["World file (demo.apworld)"]["optional"] and items["PopTracker with a pack"]["optional"])
        self.assertNotIn("Archipelago", items)
        view = Library(made.folder, Profiles().load_builtin(), get=self.get).view("demo-game", "")      # and is there the next time
        self.assertEqual((view["state"], view["world"]["version"], view["guide"][0]["k"]), ("added", "1.02.3", "h"))

    def test_how_a_game_starts_is_told_by_its_world(self) -> None:
        for more, via, first in ((self.CLIENT, "patch", "{ap_launcher}"), ('\ncomponents.append(Component("Demo Client", func=run, component_type=Type.CLIENT))\n', "prefill", "{game_exe}"), ("", "ingame", None)):
            with self.subTest(via):
                facts = worldfile.about(self.demo_world(Extra__py=more))
                profile = library.recipe(facts, GUIDE, "", [], profile_id="own_demo")
                self.assertEqual((profile["address"]["via"], profile["steps"][0].get("start")), (via, first))
                self.assertEqual("Archipelago" in [item["label"] for item in profile["setup"]], via != "ingame")
        self.assertEqual(facts["clients"], [])
        self.assertEqual(profile["steps"][0], {"open": "steam://rungameid/12345", "unless": "game_exe", "role": "game"})

    def test_a_damaged_download_is_not_used(self) -> None:
        self.publish(self.demo_world())
        self.pages["https://github.com/x/y/v1/demo.apworld"] += b"x"
        with self.assertRaisesRegex(LibraryProblem, "damaged"):
            self.library().get_listed("demo-game")

    def test_a_world_in_archipelago_is_only_replaced_after_a_yes(self) -> None:
        self.publish(self.demo_world())
        made = self.library()
        made.get_listed("demo-game")
        own = made.find("demo-game")[2]
        there = os.path.join(self.ap_dir, "custom_worlds", "demo.apworld")
        os.makedirs(os.path.dirname(there), exist_ok=True)
        with open(there, "wb") as handle:
            handle.write(b"the one in use")
        with self.assertRaises(LibraryProblem) as asked:
            made.install(own, self.ap_dir)
        self.assertEqual(asked.exception.code, "exists")
        with open(there, "rb") as handle:
            self.assertEqual(handle.read(), b"the one in use")
        made.install(own, self.ap_dir, replace=True)
        self.assertTrue(made._same(own, self.ap_dir))
        kept = os.listdir(os.path.join(made.folder, "replaced"))
        with open(os.path.join(made.folder, "replaced", kept[0]), "rb") as handle:
            self.assertEqual(handle.read(), b"the one in use")

    def test_newer_releases_are_noticed(self) -> None:
        self.publish(self.demo_world())
        made = self.library()
        made.get_listed("demo-game")
        self.assertEqual(made.look_for_newer("demo-game"), "")
        self.publish(self.demo_world(), "v2")
        self.assertEqual(made.look_for_newer("demo-game", every=60), "")                    # asked a moment ago
        self.assertEqual(made.look_for_newer("demo-game"), "Demo v2")

    def test_the_games_that_come_along(self) -> None:
        made = Library(os.path.join(self.dir, "none"), Profiles().load_builtin(), get=self.get)
        rows = made.list()
        self.assertEqual(len({row["key"] for row in rows}), len(rows))
        self.assertGreater(len(rows), 700)
        self.assertEqual(made.view(slug("Kingdom Hearts 2"), "")["state"], "ready")
        self.assertEqual(made.profiles.match("Kingdom Hearts 2"), "kh2")                    # a hand-made profile stays
        emerald = made.profiles.get(made.profiles.match("Pokemon Emerald"))
        self.assertEqual((emerald["address"]["via"], "BizHawk" in emerald["how"]), ("patch", True))
        for row in rows:
            made.view(row["key"], "")
        self.assertNotIn("discord.com", json.dumps(made.catalog))
        self.assertEqual(words("Pok\u00e9mon Ranger (Quest)"), ["pokemon", "ranger", "quest"])

    async def test_page_flow_and_what_play_would_start(self) -> None:
        config = self.config(room={"address": "127.0.0.1:1"}, games=[{"profile": "ap_component", "slot": "Me", "ap_game": "Demo Game"}])
        hub = Hub(config, self.profiles, ap_dir=self.ap_dir, inside_archipelago=False, cache_dir=os.path.join(self.dir, "cache"))
        self.addAsyncCleanup(hub.shutdown)
        server = HttpServer("tok")
        hub.register(server)
        self.addAsyncCleanup(server.stop)
        port = await server.start()
        world = self.demo_world(Extra__py='\ncomponents.append(Component("Demo Client", func=run, component_type=Type.CLIENT))\n')
        _status, taken = await post(port, "/api/library/file", {"path": world})
        self.assertEqual(taken, {"key": "demo-game", "game": "Demo Game"})
        game = hub.config.games[0]
        self.assertEqual(game["profile"], "own_demo-game")                                  # it was in a room already
        _status, view = await post(port, "/api/library/open", {"key": "demo-game"})
        self.assertEqual((view["yaml"], [item["id"] for item in view["items"]][:2]), ("own_demo_game", ["archipelago", "world"]))
        self.assertEqual((await post(port, "/api/library/install", {"key": "demo-game"}))[0], 200)
        _status, view = await post(port, "/api/library/open", {"key": "demo-game"})
        self.assertTrue(next(item["done"] for item in view["items"] if item["id"] == "world"))
        plan = hub.launcher.plan(game, "127.0.0.1:1")
        self.assertEqual([(action.kind, action.args) for action in plan.actions], [("prefill", []), ("start", ["Demo Client"])])
        await post(port, "/api/library/remove", {"key": "demo-game"})
        self.assertEqual(game["profile"], "ap_component")
        self.assertGreaterEqual((await post(port, "/api/library/open", {"key": "demo-game"}))[0], 400)


if __name__ == "__main__":
    unittest.main()
