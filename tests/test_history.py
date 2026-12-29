"""The history of a room and the found and remaining checks of each slot, across restarts."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import unittest
from http.server import HTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import mock_site                                                          # noqa: E402
from archway import hub as hublib, sitelog                                # noqa: E402
from archway.history import History                                       # noqa: E402
from archway.httpd import HttpServer                                      # noqa: E402
from archway.hub import Hub                                               # noqa: E402
from tests.fakes import GAMES, FakeApServer, closed_port                                     # noqa: E402
from tests.test_local import QuietSite, Sandbox, post                               # noqa: E402


def item_send(sender: int, receiver: int, item: int, location: int) -> dict:
    return {"cmd": "PrintJSON", "type": "ItemSend", "receiving": receiver, "item": {"item": item, "location": location, "player": sender, "flags": 1},
            "data": [{"type": "player_id", "text": str(sender)}, {"text": " sent "}, {"type": "item_id", "text": str(item), "player": receiver}]}


class Files(Sandbox):
    def test_entries_survive_damage_and_leave_out_the_noise(self) -> None:
        history = History(self.dir, "../seed 1")
        self.assertEqual(os.path.dirname(history.entries_path), self.dir)                # a seed cannot leave the folder
        self.assertEqual((history.entries(10), history.state()), ([], {"progress": {}, "hints": {}, "items": {}}))
        for n in range(3):
            history.add({"type": "Chat", "parts": [], "text": f"héllo {n}"})
        history.add({"type": "Join", "parts": [], "text": "joined"})
        with open(history.entries_path, "a", encoding="utf-8") as handle:
            handle.write('{"type": "Chat", "par')                                         # cut off by a crash
        self.assertEqual([entry["text"] for entry in history.entries(3)], ["héllo 1", "héllo 2"])
        with open(history.state_path, "w", encoding="utf-8") as handle:
            handle.write("[broken")
        self.assertEqual(history.state()["progress"], {})


class Rooms(Sandbox, unittest.IsolatedAsyncioTestCase):
    def hub(self, port: int, **feed) -> Hub:
        path = os.path.join(self.dir, "archway.json")
        config = self.config(room={"address": f"127.0.0.1:{port}"}, feed=feed, games=[
            {"profile": "ap_component", "slot": slot, "settings": {"component": "Text Client"}} for slot in ("Ann", "Ben")])
        if os.path.exists(path):
            config.load()
        hub = Hub(config, self.profiles, ap_dir=self.ap_dir, inside_archipelago=False, cache_dir=os.path.join(self.dir, "cache"))
        self.messages: list = []
        hub.publish = lambda kind, data=None: self.messages.append((kind, data or {}))   # type: ignore[method-assign]
        hub.feed.publish = hub.publish
        self.addAsyncCleanup(hub.shutdown)
        return hub

    async def until(self, true) -> None:
        for _ in range(100):
            if true():
                return
            await asyncio.sleep(0.03)
        self.fail("did not happen")

    async def test_history_and_checks_are_there_after_a_restart(self) -> None:
        async with FakeApServer() as server:
            hub = self.hub(server.port)
            await hub.feed_connect()
            await self.until(lambda: "Ann" in hub.feed.progress)
            self.assertEqual(hub.feed.progress["Ann"]["left"], ["Cave", "Tower"])
            await server.broadcast([item_send(1, 2, 2, 10), {"cmd": "RoomUpdate", "checked_locations": [10]}])
            await self.until(lambda: hub.feed.progress["Ann"]["found"] == ["Cave"])
            self.assertEqual(hub.snapshot()["progress"]["Ann"]["found"], 1)
            await hub.shutdown()

            again = self.hub(server.port)
            texts = [entry["text"] for entry in again.snapshot()["entries"]]
            self.assertEqual(texts, ["Ann sent Hat"])
            self.assertEqual((again.feed.progress["Ann"]["found"], again.feed.progress["Ann"]["left"]), (["Cave"], ["Tower"]))
            self.assertEqual(again.snapshot()["items"]["Ann"]["count"], 1)
            ids = [entry["id"] for entry in again.feed.entries]
            self.assertEqual(ids, sorted(set(ids)))

    async def test_checks_found_meanwhile_are_named(self) -> None:
        async with FakeApServer() as server:
            hub = self.hub(server.port)
            await hub.feed_connect()
            await self.until(lambda: "Ann" in hub.feed.progress)
            await hub.feed.disconnect()
            server.checked = [11]
            await hub.feed_connect()
            await self.until(lambda: any(entry["type"] == "Away" for entry in hub.feed.entries))
            away = hub.feed.entries[-1]
            self.assertEqual("".join(part["text"] for part in away["parts"]), "Ann found 1 check while Archway was not connected: Tower")

    async def test_one_connection_keeps_the_other_slots_up_to_date(self) -> None:
        async with FakeApServer() as server:
            hub = self.hub(server.port)
            web = HttpServer("tok")
            hub.register(web)
            self.addAsyncCleanup(web.stop)
            port = await web.start()
            await hub.feed_connect()
            await self.until(lambda: "Ann" in hub.feed.progress)
            self.assertEqual((await post(port, "/api/checks/load", {"slot": "Ben"}))[0], 200)
            self.assertEqual(hub.feed.progress["Ben"]["left"], ["Roof", "Shop"])
            self.assertEqual(list(hub.feed.sessions), ["Ann"])                              # Ben was only there for a moment
            await server.broadcast([item_send(2, 1, 1, 11)])
            await self.until(lambda: hub.feed.progress["Ben"]["left"] == ["Shop"])
            self.assertEqual((await post(port, "/api/checks/load", {"slot": "Stranger"}))[0], 400)

    async def test_each_multiworld_has_its_own_history(self) -> None:
        async with FakeApServer(seed="one") as one, FakeApServer(seed="two") as two:
            hub = self.hub(one.port)
            await hub.feed_connect()
            await self.until(lambda: "Ann" in hub.feed.progress)
            await one.broadcast([item_send(1, 2, 2, 10)])
            await self.until(lambda: len(hub.feed.entries) == 1)
            first = hub.config.room["id"]
            await hub.room_set(str(two.port), as_new=True)
            self.assertEqual((list(hub.feed.entries), hub.feed.progress), ([], {}))
            await hub.room_activate(first)
            self.assertEqual((len(hub.feed.entries), list(hub.feed.progress)), (1, ["Ann"]))
            files = sorted(os.listdir(os.path.join(self.dir, "archway-history")))
            self.assertEqual(files, ["one.json", "one.jsonl"])
            with open(os.path.join(self.dir, "archway-history", "one.json"), encoding="utf-8") as handle:
                self.assertEqual(json.load(handle)["progress"]["Ann"]["found"], ["Cave"])


def page(rows: list) -> str:
    return ('<table id="received-table"><tr><td>x</td><td>1</td></tr></table><table id="locations-table" class="t"><thead><tr><th>Location</th></tr></thead><tbody>'
            + "".join(f'<tr>\n<td>{name}</td>\n<td class="c">\n{"&#10004;" if done else ""}\n</td></tr>' for name, done in rows) + "</tbody></table>")


class Site(Rooms):
    """The log and the checks of a room with a page on the web host: nobody is logged in."""

    def setUp(self) -> None:
        super().setUp()
        site = HTTPServer(("127.0.0.1", 0), QuietSite)
        threading.Thread(target=site.serve_forever, daemon=True).start()
        self.addCleanup(site.server_close)
        self.addCleanup(site.shutdown)
        self.base = f"http://127.0.0.1:{site.server_address[1]}"
        self.tracker = {"/api/static_tracker/x": {"datapackage": {game: {"checksum": data["checksum"]} for game, data in GAMES.items()}},
                        "/generic_tracker/x/0/2": page([("Shop &amp; Inn", True), ("Roof", False)])}
        for data in GAMES.values():
            self.tracker["/api/datapackage/" + data["checksum"]] = data
        self.items({1: [[1, 10, 2, 1]], 2: []})
        for patcher in (mock.patch.multiple(mock_site, PLAYERS=[["Ann", "Alpha"], ["Ben", "Beta"]], TRACKER=self.tracker, DEAD_PORT=closed_port()),
                        mock.patch.object(hublib, "SITE_FRESH_SECONDS", 0.0)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def items(self, received: dict) -> None:
        done: dict = {1: [], 2: []}
        for entries in received.values():
            for _item, location, finder, _flags in entries:
                done[finder].append(location)
        self.tracker["/api/tracker/x"] = {"player_items_received": [{"team": 0, "player": n, "items": e} for n, e in received.items()],
                                          "player_checks_done": [{"team": 0, "player": n, "locations": e} for n, e in done.items()]}

    async def test_the_log_shows_what_everyone_found_and_what_is_new(self) -> None:
        async with FakeApServer() as server:
            mock_site.LIVE_PORT = server.port
            hub = self.hub(server.port)
            await hub.room_set(self.base + "/room/UPlogxxxxx")
            self.assertTrue(await hub.refresh_site())
            rows = hub.sitelog.rows()
            self.assertEqual([(r["finder"], r["receiver"], r["item"], r["location"], r["time"], r["new"]) for r in rows],
                             [("Ben", "Ann", "Sword", "Shop", 0.0, False)])
            self.assertEqual(hub.site_view()["slots"]["Ben"], self.base + "/tracker/x/0/2")
            await hub.shutdown()

            self.items({1: [[1, 10, 2, 1], [2, 11, 1, 0]], 2: [[2, 10, 1, 4]]})                 # while Archway was closed
            again = self.hub(server.port)
            self.assertEqual(again.site_view()["new"], 0)
            self.assertTrue(await again.refresh_site())
            self.assertEqual(again.site_view()["new"], 2)
            self.assertEqual([(r["item"], r["new"]) for r in again.sitelog.rows()], [("Shield", True), ("Hat", True), ("Sword", False)])
            again.sitelog.since = again.sitelog.checked
            self.assertEqual(again.site_view()["new"], 0)
            self.assertFalse(any(p.get("cmd") == "Connect" for p in server.received))             # nobody was logged in

    async def test_checks_come_from_the_site_and_follow_it(self) -> None:
        async with FakeApServer() as server:
            mock_site.LIVE_PORT = server.port
            hub = self.hub(server.port)
            await hub.room_set(self.base + "/room/UPchecksxx")
            for slot in ("Ann", "Ben"):
                hub.config.add_game("ap_component", slot)
            await hub.load_checks("Ben")
            self.assertEqual((hub.feed.progress["Ben"]["found"], hub.feed.progress["Ben"]["left"]), (["Shop & Inn"], ["Roof"]))
            self.items({1: [[1, 10, 2, 1], [1, 11, 2, 1]], 2: []})
            self.tracker["/api/tracker/x"]["hints"] = [{"team": 0, "player": 1, "hints": [[1, 2, 11, 2, False, "", 1, 30]]}]
            await hub.refresh_site()
            hint = hub.feed.hints["Ann"][0]
            self.assertEqual((hint["receiving_name"], hint["item"], hint["finding_name"], hint["location"], hint["found"], hint["status"]),
                             ("Ann", "Shield", "Ben", "Roof", False, 30))
            self.assertEqual(hub.feed.progress["Ben"]["left"], [])
            self.assertFalse(any(p.get("cmd") == "Connect" for p in server.received))
            await hub.load_checks("Ann")                                                          # no page for this one: log in
            self.assertEqual(hub.feed.progress["Ann"]["left"], ["Cave", "Tower"])

    async def test_a_site_that_answers_nonsense_changes_nothing(self) -> None:
        async with FakeApServer() as server:
            mock_site.LIVE_PORT = server.port
            hub = self.hub(server.port)
            await hub.room_set(self.base + "/room/UPnonsense")
            self.assertTrue(await hub.refresh_site())
            for answer in ("<html>busy</html>", {"player_items_received": 3}, {"player_items_received": [{"player": 1, "items": [["x"]]}]}):
                self.tracker["/api/tracker/x"] = answer
                self.assertFalse(await hub.refresh_site())
                self.assertEqual(len(hub.sitelog.rows()), 1)
        self.assertIsNone(sitelog.slot_locations("<html>changed</html>"))


if __name__ == "__main__":
    unittest.main()
