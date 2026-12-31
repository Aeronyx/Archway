"""The Items page's list: which items matter, which are missing, and what the points are."""
from __future__ import annotations

import os
import pickle
import random
import sys
import unittest
import zipfile
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import item_groups                                                         # noqa: E402
import item_rules                                                          # noqa: E402
import build_items                                                         # noqa: E402
from archway.httpd import HttpError                                        # noqa: E402
from archway import items, multidata                                       # noqa: E402
from archway.items import PROGRESSION, ItemBook, listing                   # noqa: E402
from archway.profiles import BUILTIN, Profiles                             # noqa: E402
from tests.fakes import FakeApServer                                       # noqa: E402
from tests import test_history                                             # noqa: E402
from tests.test_local import Sandbox                                       # noqa: E402


class Lists(unittest.TestCase):
    def test_every_game_with_a_profile_has_important_items(self) -> None:
        book, profiles = ItemBook(), Profiles().load_builtin()
        for pid in BUILTIN:
            for game in profiles.all[pid]["ap_games"]:
                important = [row for row in book.game(game).values() if row[0] & PROGRESSION and row[1] > 0]
                self.assertTrue(important, game)
        self.assertEqual(book.game("Kingdom Hearts 2")["Torn Page"][:3], [1, 5, 5])
        self.assertEqual(book.game("No such game"), {})

    def test_summary_keeps_the_fewest_and_the_most(self) -> None:
        runs = [{"Key": [1, 2], "Hat": [2, 1]}, {"Key": [1, 3]}, {"Key": [0, 2], "Hat": [1, 1]}]
        self.assertEqual(build_items.summary(runs, {"Key": [41.6, True]}), {"Key": [1, 2, 3, 42, 1], "Hat": [3, 0, 1, 0, 0]})

    def test_the_room_decides_which_items_there_are(self) -> None:
        known = {"Key": [1, 1, 1, 40, 1], "Gone": [1, 1, 1, 0, 0]}
        rows = {row["name"]: row for row in listing(known, ["Key", "New"], {"Key": 1}, {"New": 1})}
        self.assertEqual(set(rows), {"Key", "New"})
        self.assertEqual((rows["Key"]["got"], rows["New"]["flags"], rows["New"]["known"]), (1, 1, False))
        self.assertEqual(len(listing(known, [], {}, {})), 2)                # nothing known of the room yet


    def test_groups(self) -> None:
        names = ["Fire", "Donald Fire Boost", "Fire Boost", "Star Seeker", "Rock"]
        rules = {"Magic": ["Fire", "Ice"], "Abilities": ["* Boost"], "Donald": ["Donald *"], "Keyblades": ["@Keyblade"]}
        found, idle = item_groups.sort(rules, names, {"Keyblade": {"Star Seeker", "Fire"}})
        self.assertEqual(found, {"Magic": [0], "Abilities": [2], "Donald": [1], "Keyblades": [3]})
        self.assertEqual(idle, ["Magic: Ice"])

    def test_the_big_games_are_grouped(self) -> None:
        book = ItemBook()
        groups = book.groups("Kingdom Hearts 2")
        self.assertEqual([groups[name] for name in ("Fire Element", "Oathkeeper", "Final Form", "Goofy Item Boost", "Ice Cream")],
                         ["Magic", "Keyblades", "Drive forms", "Donald's and Goofy's abilities", "World visits"])
        self.assertEqual(book.groups("No such game"), {})
        for game, data in book._games.items():
            important = [name for name, row in data["items"].items() if row[0] & PROGRESSION]
            if len(important) > 25:
                placed = book.groups(game)
                self.assertGreater(sum(name in placed for name in important) / len(important), 0.8, game)


class Settings(unittest.TestCase):
    def test_slot_data_becomes_plain_settings(self) -> None:
        told = items.settings({"options": {"goal": 2, "deep": {"on": True}}, "list": ["a", "b"], "table": [1, 2], "none": None})
        self.assertEqual(told, {"goal": 2, "deep.on": 1, "list#": 2, "list#a": 1, "list#b": 1})

    def test_rules_are_found_and_used(self) -> None:
        pick = random.Random(1)
        told = [{"keys": pick.randint(0, 1), "stars": pick.randint(0, 100), "moves": pick.randint(0, 255), "noise": pick.randint(0, 9)} for _ in range(240)]
        rules = item_rules.learn(told, {
            "Key": [world["keys"] for world in told], "Star": [2 if world["stars"] <= 50 else 5 for world in told],
            "Jump": [world["moves"] >> 3 & 1 for world in told], "Luck": [pick.randint(0, 1) for _ in told]})
        self.assertEqual(set(rules), {"Key", "Star", "Jump"})                           # luck is not explained by anything
        self.assertEqual(items.amount(rules["Key"], {"keys": 1}), [1, 1])
        self.assertEqual(items.amount(rules["Jump"], {"moves": 8}), [1, 1])
        self.assertEqual(items.amount(rules["Jump"], {"moves": 247}), [0, 0])
        self.assertEqual((items.amount(rules["Star"], {"stars": 9}), items.amount(rules["Star"], {"stars": 99})), ([2, 2], [5, 5]))
        self.assertEqual(items.amount(rules["Star"], {}), [2, 5])                       # not told: both stay possible

    def test_a_real_games_rule(self) -> None:
        book = ItemBook()
        self.assertIn("lock_explore_abilities", book.wanted("Monster Sanctuary"))
        free, locked = (book.game("Monster Sanctuary", {"lock_explore_abilities": way}) for way in (0, 4))                 # off, progression
        self.assertEqual(free["Progressive Mobility"][1:3], [0, 0])
        self.assertGreater(locked["Progressive Mobility"][2], 0)


class Generated(Sandbox):
    def write(self, data: object, seed: str = "42") -> str:
        with zipfile.ZipFile(os.path.join(self.dir, f"AP_{seed}.zip"), "w") as archive:
            archive.writestr(f"AP_{seed}.archipelago", b"\x03" + zlib.compress(pickle.dumps(data)))
        return self.dir

    def test_the_hosts_file_tells_exact_numbers(self) -> None:
        folder = self.write({"seed_name": "42", "locations": {1: {10: (7, 2, 1), 11: (7, 2, 1)}, 2: {10: (3, 1, 0)}}, "precollected_items": {1: [3], 2: []}})
        self.assertEqual(multidata.counts(folder, "42"), {2: {7: 2}, 1: {3: 2}})
        self.assertEqual(multidata.counts(folder, "43"), {})
        self.assertEqual(multidata.counts(folder, "../42"), {})

    def test_a_file_cannot_run_anything(self) -> None:
        class Evil:
            def __reduce__(self):
                return os.mkdir, (os.path.join(folder, "made"),)
        folder = self.dir
        self.write({"seed_name": "42", "locations": Evil(), "precollected_items": {}})
        self.assertEqual(multidata.counts(folder, "42"), {})
        self.assertFalse(os.path.exists(os.path.join(folder, "made")))


class Room(Sandbox, unittest.IsolatedAsyncioTestCase):
    hub, until = test_history.Rooms.hub, test_history.Rooms.until

    async def test_items_hints_and_points_of_a_slot(self) -> None:
        async with FakeApServer() as server:
            server.hints["_read_hints_0_1"] = [
                {"receiving_player": 1, "finding_player": 2, "location": 11, "item": 2, "found": False, "entrance": "", "item_flags": 1, "status": 30},
                {"receiving_player": 2, "finding_player": 1, "location": 10, "item": 2, "found": False, "entrance": "", "item_flags": 1, "status": 30}]
            hub = self.hub(server.port)
            hub.items = ItemBook({"Alpha": {"items": {"Sword": [1, 1, 1, 9, 0], "Shield": [1, 1, 1, 0, 1]}}})
            with self.assertRaises(HttpError):
                await hub.item_list("Somebody else")
            await hub.feed_connect("Ann")
            await self.until(lambda: hub.feed.hints.get("Ann") and hub.feed.items.get("Ann"))
            result = await hub.item_list("Ann")
            rows = {row["name"]: row for row in result["items"]}
            self.assertEqual((result["game"], result["known"], set(rows)), ("Alpha", True, {"Sword", "Shield", "Trap Door"}))
            self.assertEqual((rows["Sword"]["got"], rows["Sword"]["hints"]), (1, []))
            self.assertEqual(rows["Shield"]["hints"], [{"finding_name": "Ben", "location": "Roof", "entrance": ""}])
            self.assertEqual(hub.feed.view()["points"], {"Ann": {"points": 4, "cost": 1, "per_check": 1}})
            await server.broadcast([{"cmd": "RoomUpdate", "hint_points": 3}])
            await self.until(lambda: hub.feed.view()["points"]["Ann"]["points"] == 3)

    async def test_asking_for_another_slot_tells_its_points(self) -> None:
        async with FakeApServer() as server:
            hub = self.hub(server.port)
            await hub.feed_connect("Ann")
            await self.until(lambda: "Ann" in hub.feed.view()["points"])
            await hub.feed_say("Ben", "!hint Boots")
            await self.until(lambda: "Ben" in hub.feed.view()["points"])
            await self.until(lambda: {"cmd": "Say", "text": "!hint Boots"} in server.received)


if __name__ == "__main__":
    unittest.main()
