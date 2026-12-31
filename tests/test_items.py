"""The Items page's list: which items matter, which are missing, and what the points are."""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import build_items                                                         # noqa: E402
from archway.httpd import HttpError                                        # noqa: E402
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
                hub.item_list("Somebody else")
            await hub.feed_connect("Ann")
            await self.until(lambda: hub.feed.hints.get("Ann") and hub.feed.items.get("Ann"))
            result = hub.item_list("Ann")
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
