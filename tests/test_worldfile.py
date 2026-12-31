"""Options read out of a world file, without running anything in it."""
from __future__ import annotations

import os
import sys
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from archway import worldfile, yamls, yamltext                            # noqa: E402
from archway.httpd import HttpServer                                      # noqa: E402
from archway.hub import Hub                                               # noqa: E402
from tests.test_local import Sandbox, post                                # noqa: E402

INIT = """
import os
os.makedirs(MARK)
from worlds.AutoWorld import World, WebWorld
from .Options import *
from .data import ITEMS

class DemoWeb(WebWorld):
    option_groups = [OptionGroup("Fighting", [Bosses, Goal])]
    options_presets = {"Hard": {"goal": Goal.option_all, "bosses": 9, "nonsense": 1}}

class DemoWorld(World):
    game = "Demo Game"
    web = DemoWeb()
    options_dataclass = DemoOptions
    item_name_to_id = {name: number for number, name in enumerate(ITEMS, 100)}
    location_name_to_id = make_locations()
"""
OPTIONS = '''
from dataclasses import dataclass
from Options import *
from .data import ITEMS, Level

class Goal(Choice):
    """What ends the game.

    All: **everything**."""
    display_name = "Goal"
    option_boss = Level.LOW
    option_all = Level.HIGH
    option_off = 5
    alias_everything = 2
    default = option_all

class Bosses(Range):
    """How many"""
    range_start = 1
    range_end = len(ITEMS) * 3
    default = range_end - 1

class Speed(NamedRange):
    range_end = 10
    special_range_names = {"slow": 1, "fast": 10}
    default = 1

class Allowed(OptionSet):
    valid_keys = frozenset(name for name in ITEMS if name != "Boot")
    default = {"Sword"}

class Weights(OptionCounter):
    min = 0
    valid_keys = ["a", "b"]
    default = dict.fromkeys(valid_keys, 1)
    default["b"] = 4

class Computed(Range):
    range_end = ask_somebody()

class Looped(Choice):
    for number in range(3):
        locals()[f"option_{number}"] = number

class OpenNames(OptionSet):
    valid_keys = ask_somebody()

class Hidden(Toggle):
    visibility = Visibility.none

class Hard(DefaultOnToggle):
    pass

@dataclass
class DemoOptions(DeathLinkMixin, PerGameCommonOptions):
    goal: Goal
    bosses: Bosses
    speed: "Speed"
    allowed: Allowed
    weights: Weights
    computed: Computed
    looped: Looped
    open_names: OpenNames
    hidden: Hidden
    hard: Hard
    start_inventory_from_pool: StartInventoryPool
'''
DATA = """
from enum import IntEnum
class Level(IntEnum):
    LOW = 1
    HIGH = 2
ITEMS = ["Sword", "Shield"]
ITEMS = [*ITEMS, "Boot"]
if somewhere():
    LIMIT = 1
else:
    LIMIT = 2
"""


def apworld(path: str, mark: str = "", **files: str) -> str:
    parts = {"__init__.py": INIT.replace("MARK", repr(mark)), "Options.py": OPTIONS, "data.py": DATA, "archipelago.json": '{"game": "Demo Game", "world_version": "1.02.3"}',
             **{name.replace("__py", ".py"): text for name, text in files.items()}}
    with zipfile.ZipFile(path, "w") as archive:
        for name, text in parts.items():
            archive.writestr(f"demo/{name}", text)
    return path


class Reading(Sandbox):
    def read(self, **files: str) -> dict:
        self.mark = os.path.join(self.dir, "ran")
        return worldfile.read(apworld(os.path.join(self.dir, "demo.apworld"), self.mark, **files), yamls.common_options(), "0.6.7")

    def test_options_are_read_without_running_the_world(self) -> None:
        data = self.read()
        self.assertFalse(os.path.exists(self.mark))
        options = data["options"]
        self.assertEqual((data["game"], data["version"], data["items"], data["locations"]), ("Demo Game", "1.2.3", ["Boot", "Shield", "Sword"], []))
        goal = options["goal"]
        self.assertEqual((goal["default"], goal["group"], goal["help"]), ("all", "Fighting", "What ends the game.\n\nAll: everything."))
        self.assertEqual(goal["choices"], [["boss", "Boss", 1], ["all", "All", 2], ["off", "Off", 5]])
        self.assertEqual(goal["aliases"], {"everything": "all", "false": "off"})
        self.assertEqual([options["bosses"][key] for key in ("min", "max", "default")], [1, 9, 8])
        self.assertEqual((options["speed"]["special"], options["speed"]["group"]), ({"slow": 1, "fast": 10}, "Game Options"))
        self.assertEqual((options["allowed"]["keys"], options["allowed"]["default"]), (["Shield", "Sword"], ["Sword"]))
        self.assertEqual(options["weights"]["default"], {"a": 1, "b": 4})
        self.assertIs(options["hard"]["default"], True)
        self.assertEqual(options["death_link"]["kind"], "Toggle")
        self.assertNotIn("hidden", options)
        self.assertTrue(options["open_names"]["open"])
        self.assertEqual(data["presets"]["Hard"]["goal"], 2)

    def test_what_cannot_be_told_is_named_not_guessed(self) -> None:
        self.assertEqual(self.read()["by_hand"], ["computed", "looped"])

    def test_hostile_and_broken_files(self) -> None:
        for text in ("range_end = 10 ** 10 ** 10", "range_end = len('a' * 10 ** 12)", "range_end = [x for x in range(10 ** 9)][0]",
                     "range_end = sum(a * b for a in range(9999) for b in range(9999))",
                     "range_end = 1 << 10 ** 9", "from .data import LIMIT\n    range_end = LIMIT", "range_end = __import__('os').getpid()", "range_end = 'x'.join(['y' * 9999] * 99999)"):
            with self.subTest(text[:40]):
                data = self.read(Options__py=OPTIONS.replace("range_end = ask_somebody()", text))
                self.assertIn("computed", data["by_hand"])
        for files in ({"Options__py": "def ("}, {"Options__py": OPTIONS + "x = " + "-" * 200000 + "1"}, {"__init____py": "x = 1"}):
            with self.assertRaises(worldfile.WorldProblem):
                self.read(**files)
        compiled = os.path.join(self.dir, "compiled.apworld")
        with zipfile.ZipFile(compiled, "w") as archive:
            archive.writestr("demo/__init__.pyc", b"x")
        for path in (compiled, self.file("text.apworld", content=b"no zip")[1], os.path.join(self.dir, "none.apworld")):
            with self.assertRaises(worldfile.WorldProblem):
                worldfile.read(path, {}, "0.6.7")


class Adding(Sandbox, unittest.IsolatedAsyncioTestCase):
    async def test_a_world_file_teaches_the_yaml_maker_a_game(self) -> None:
        hub = Hub(self.config(), self.profiles, ap_dir=self.ap_dir, inside_archipelago=False, cache_dir=os.path.join(self.dir, "cache"))
        self.addAsyncCleanup(hub.shutdown)
        server = HttpServer("tok")
        hub.register(server)
        self.addAsyncCleanup(server.stop)
        port = await server.start()
        count = len(hub.book.catalog())
        path = apworld(os.path.join(self.dir, "demo.apworld"), os.path.join(self.dir, "ran"))
        _status, added = await post(port, "/api/yaml/world", {"path": path})
        self.assertEqual(added, {"id": "own_demo_game", "game": "Demo Game", "known": False})
        self.assertEqual(len(hub.book.catalog()), count + 1)
        values = {"goal": "boss", "allowed": ["Shield"], "open_names": ["Anything"], "start_inventory": {"A new item": 1}}
        _status, saved = await post(port, "/api/yaml/save", {"id": added["id"], "name": "Me", "values": values})
        with open(saved["path"], encoding="utf-8") as handle:
            document = yamltext.load(handle.read())
        self.assertEqual(document["Demo Game"], values)
        self.assertEqual(document["requires"], {"version": "0.6.7", "game": {"Demo Game": "1.2.3"}})
        again = yamls.OptionBook(hub.book.folder)                            # it is still there the next time
        self.assertEqual(again.by_game("Demo Game"), "own_demo_game")
        await post(port, "/api/yaml/world", {"remove": "own_demo_game"})
        self.assertIsNone(hub.book.by_game("Demo Game"))
        for wrong in (self.file("x.txt")[1], self.file("bad.apworld")[1]):
            self.assertGreaterEqual((await post(port, "/api/yaml/world", {"path": wrong}))[0], 400)


if __name__ == "__main__":
    unittest.main()
