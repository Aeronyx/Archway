"""The yaml maker: values checked against the options, and opened yamls that lose nothing."""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from archway import yamls, yamltext                                       # noqa: E402
from archway.httpd import HttpServer                                      # noqa: E402
from archway.hub import Hub                                               # noqa: E402
from archway.profiles import BUILTIN, Profiles                            # noqa: E402
from tests.test_local import Sandbox, post                                # noqa: E402

BOOK = yamls.OptionBook()


class Options(unittest.TestCase):
    def test_every_game_with_a_profile_has_options(self) -> None:
        profiles = Profiles().load_builtin()
        games = {game: key for key in BUILTIN for game in profiles.all[key]["ap_games"]}
        known = {data["game"]: key for key, data in BOOK.games.items()}
        self.assertEqual({game: known.get(game) for game in games}, games)
        self.assertGreaterEqual(len(known), 100)
        self.assertEqual({entry["game"]: entry["version"] for entry in BOOK.catalog()}, {data["game"]: data["version"] for data in BOOK.games.values()})

    def test_every_default_and_preset_fits_the_form(self) -> None:
        for data in BOOK.games.values():
            for name, spec in data["options"].items():
                self.assertEqual(yamls.normal(data, name, spec["default"]), spec["default"], (data["game"], name))
                self.assertIn(spec["group"], data["groups"])
        self.assertIn("goal", BOOK.games["stardew_valley"]["presets"]["Easy"])

    def test_a_default_yaml_of_every_game_can_be_saved_and_opened(self) -> None:
        for key, data in BOOK.games.items():
            values = {name: spec["default"] for name, spec in data["options"].items()}
            text = yamls.build(BOOK, key, "Me", "", values)
            back = yamls.opened(BOOK, text)
            self.assertEqual((back["id"], back["name"], back["kept"], back["extra"]), (key, "Me", {}, []))
            self.assertEqual({**values, **back["values"]}, values, key)

    def test_values_are_read_the_way_archipelago_does(self) -> None:
        mario, ms, stardew = (BOOK.games[k] for k in ("sm64ex", "monster_sanctuary", "stardew_valley"))
        self.assertIs(yamls.normal(mario, "death_link", "false"), False)
        self.assertEqual(yamls.normal(mario, "area_rando", "Off"), "off")
        self.assertEqual(yamls.normal(ms, "remove_locked_doors", False), "off")               # off without quotes
        self.assertEqual(yamls.normal(mario, "progression_balancing", "normal"), "normal")
        self.assertEqual(yamls.normal(mario, "amount_of_stars", "random-range-high-50-100"), "random-range-high-50-100")
        self.assertEqual(yamls.normal(mario, "amount_of_stars", {"40": 0, "80": 50}), 80)     # a template with one on
        self.assertEqual(yamls.normal(stardew, "backpack_size", "12"), "12")
        for name, value in (("amount_of_stars", 5000), ("amount_of_stars", {"40": 1, "80": 1}), ("area_rando", "sideways"),
                            ("local_items", ["No Such Item"]), ("death_link", None), ("death_link", [])):
            with self.assertRaises(ValueError, msg=(name, value)):
                yamls.normal(mario, name, value)


    def test_groups_of_items_cannot_be_started_with(self) -> None:
        data = BOOK.games["dark_souls_iii"]
        self.assertEqual(yamls.normal(data, "local_items", ["Rings"]), ["Rings"])
        with self.assertRaises(ValueError):
            yamls.normal(data, "start_inventory", {"Rings": 1})


class Files(unittest.TestCase):
    HAND_MADE = """
name: George{number}
game: Super Mario 64
requires:
  version: '0.6.7'
Super Mario 64:
  death_link: 'false'
  area_rando: off
  amount_of_stars:
    80: 20
    100: 30
  some_new_option: 3
  triggers:
    - option_name: area_rando
      option_result: 'off'
x_notes: [1, 2]
"""

    def test_what_the_form_does_not_show_is_kept(self) -> None:
        view = yamls.opened(BOOK, self.HAND_MADE)
        self.assertEqual(set(view["kept"]), {"amount_of_stars", "some_new_option", "triggers"})
        self.assertEqual(view["extra"], ["x_notes"])
        source = yamls.parse(self.HAND_MADE)
        text = yamls.build(BOOK, "sm64ex", view["name"], "", {**view["values"], "stars_to_finish": 60}, source)
        after = yamltext.load(text)
        before = yamltext.load(self.HAND_MADE)
        mine = after["Super Mario 64"]
        self.assertEqual(mine.pop("stars_to_finish"), 60)
        self.assertEqual(mine["area_rando"], "off")                                          # the one repair: quotes
        before["Super Mario 64"]["area_rando"] = "off"
        self.assertEqual(after, before)
        replaced = yamls.build(BOOK, "sm64ex", "Me", "", {"amount_of_stars": 100}, source)
        self.assertEqual(yamltext.load(replaced)["Super Mario 64"]["amount_of_stars"], 100)

    def test_mistakes_are_named(self) -> None:
        for name in ("", "   ", "ThisNameIsTooLong1", "Archipelago"):
            with self.assertRaises(yamls.YamlProblem):
                yamls.build(BOOK, "skul", name, "", {})
        with self.assertRaisesRegex(yamls.YamlProblem, "must be from"):
            yamls.build(BOOK, "sm64ex", "Me", "", {"amount_of_stars": 999})
        for text in ("just text", "name: x", "game: {A: 1, B: 1}\nname: x", "game: No Such Game\nname: x", "a: [", "game: Super Mario 64\nSuper Mario 64: 3"):
            with self.assertRaises(yamls.YamlProblem, msg=text):
                yamls.opened(BOOK, text)

    def test_a_name_of_digits_stays_a_name(self) -> None:
        self.assertEqual(yamltext.load(yamls.build(BOOK, "skul", "0123", "", {}))["name"], "0123")


class YamlHub(Sandbox, unittest.IsolatedAsyncioTestCase):
    async def test_page_flow(self) -> None:
        hub = Hub(self.config(), self.profiles, ap_dir=self.ap_dir, inside_archipelago=False, cache_dir=os.path.join(self.dir, "cache"))
        self.addAsyncCleanup(hub.shutdown)
        server = HttpServer("tok")
        hub.register(server)
        self.addAsyncCleanup(server.stop)
        port = await server.start()

        body = {"id": "skul", "name": "Me", "values": {"req_room_count": 12}}
        status, saved = await post(port, "/api/yaml/save", body)
        self.assertEqual((status, saved["file"]), (200, "Me.yaml"))
        self.assertEqual([entry["name"] for entry in hub.yaml_files()], ["Me.yaml"])
        status, again = await post(port, "/api/yaml/save", body)
        self.assertEqual((status, again["code"]), (409, "exists"))
        _status, view = await post(port, "/api/yaml/open", {"path": saved["path"]})
        self.assertEqual(view["values"]["req_room_count"], 12)
        view["values"]["req_room_count"] = 15
        status, _body = await post(port, "/api/yaml/save", {**view, "description": "x"})            # its own file: no question
        self.assertEqual(status, 200)

        outside = self.file("elsewhere", "Me.yaml", content=b"name: Other\ngame: 'Skul: The Hero Slayer'\n")[1]
        _status, view = await post(port, "/api/yaml/open", {"path": outside})
        status, saved = await post(port, "/api/yaml/save", {**view, "name": "../Other"})
        self.assertEqual((status, os.path.dirname(saved["path"])), (200, hub.yaml_folder))           # a copy, in our folder
        with open(outside, encoding="utf-8") as handle:
            self.assertIn("name: Other", handle.read())
        for path in (self.file("secret.txt")[1], os.path.join(self.dir, "none.yaml")):
            self.assertGreaterEqual((await post(port, "/api/yaml/open", {"path": path}))[0], 400)


if __name__ == "__main__":
    unittest.main()
