"""The history of a room, across restarts, and the log and hints read from the site."""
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
from archway import apclient, feed as feedlib, hub as hublib                                         # noqa: E402
from archway.history import History                                       # noqa: E402
from archway.httpd import HttpServer                                      # noqa: E402
from archway.items import ItemBook                                         # noqa: E402
from archway.hub import Hub                                               # noqa: E402
from tests.fakes import GAMES, FakeApServer, FakeWsServer, closed_port                                     # noqa: E402
from tests.test_local import QuietSite, Sandbox, post                               # noqa: E402


def item_send(sender: int, receiver: int, item: int, location: int) -> dict:
    return {"cmd": "PrintJSON", "type": "ItemSend", "receiving": receiver, "item": {"item": item, "location": location, "player": sender, "flags": 1},
            "data": [{"type": "player_id", "text": str(sender)}, {"text": " sent "}, {"type": "item_id", "text": str(item), "player": receiver}]}


async def hang_up(_conn) -> None:
    """A server that is on its way down."""


class Files(Sandbox):
    def test_entries_survive_damage_and_leave_out_the_noise(self) -> None:
        history = History(self.dir, "../seed 1")
        self.assertEqual(os.path.dirname(history.entries_path), self.dir)                # a seed cannot leave the folder
        self.assertEqual((history.entries(10), history.state()), ([], {"hints": {}, "items": {}}))
        for n in range(3):
            history.add({"type": "Chat", "parts": [], "text": f"héllo {n}"})
        history.add({"type": "Join", "parts": [], "text": "joined"})
        with open(history.entries_path, "a", encoding="utf-8") as handle:
            handle.write('{"type": "Chat", "par')                                         # cut off by a crash
        self.assertEqual([entry["text"] for entry in history.entries(3)], ["héllo 1", "héllo 2"])
        with open(history.state_path, "w", encoding="utf-8") as handle:
            handle.write("[broken")
        self.assertEqual(history.state()["hints"], {})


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

    async def test_history_is_there_after_a_restart(self) -> None:
        async with FakeApServer() as server:
            hub = self.hub(server.port)
            await hub.feed_connect()
            await self.until(lambda: hub.feed.view()["state"] == "connected")
            await server.broadcast([item_send(1, 2, 2, 10)])
            await self.until(lambda: len(hub.feed.entries) == 1 and "Ann" in hub.feed.items)
            await hub.shutdown()

            again = self.hub(server.port)
            self.assertEqual([entry["text"] for entry in again.snapshot()["entries"]], ["Ann sent Hat"])
            self.assertEqual(again.snapshot()["items"]["Ann"]["count"], 1)
            ids = [entry["id"] for entry in again.feed.entries]
            self.assertEqual(ids, sorted(set(ids)))

    async def live(self, server: FakeApServer) -> Hub:
        hub = self.hub(server.port)
        hub.config.room["seed"] = server.seed
        await hub.feed_connect()
        await self.until(lambda: hub.feed.view()["state"] == "connected" and server.connections)
        return hub

    async def test_a_lost_connection_comes_back_by_itself(self) -> None:
        with mock.patch.object(feedlib, "RETRY_SECONDS", (0.02,)):
            async with FakeApServer() as server, FakeApServer() as moved, FakeWsServer(hang_up) as down:
                hub = await self.live(server)
                lost = mock.Mock()
                hub.feed.on_lost = lost
                right, hub.feed.address = hub.feed.address, f"127.0.0.1:{down.port}"
                server.connections[0].writer.close()
                await self.until(lambda: lost.call_count >= 2)                                   # far more than three attempts
                self.assertEqual(hub.feed.view()["state"], "connecting")                         # not given up
                hub.feed.address = right
                await self.until(lambda: hub.feed.view()["state"] == "connected" and server.connections)
                await server.broadcast([item_send(1, 2, 2, 10)])
                await self.until(lambda: len(hub.feed.entries) == 1)

                hub.feed.on_lost = lambda: hub._spawn(hub._adopt_address(f"127.0.0.1:{moved.port}"))      # the room moved
                hub.feed.address = f"127.0.0.1:{down.port}"
                server.connections[0].writer.close()
                await self.until(lambda: moved.connections)

    async def test_a_server_that_went_silent_is_noticed(self) -> None:
        with mock.patch.multiple(apclient, PING_SECONDS=0.05, SILENT_SECONDS=0.2), mock.patch.object(feedlib, "RETRY_SECONDS", (0.02,)):
            async with FakeApServer() as server:
                hub = await self.live(server)
                first = hub.feed.sessions["Ann"]
                await asyncio.sleep(0.6)
                self.assertIs(hub.feed.sessions["Ann"], first)                                   # quiet, but it answers pings
                with mock.patch("tests.fakes.Conn.send_frame", mock.AsyncMock()):                # still there, says nothing
                    await self.until(lambda: hub.feed.sessions["Ann"] is not first)
                await self.until(lambda: hub.feed.view()["state"] == "connected")

    async def test_another_room_on_the_port_is_not_logged_in_to(self) -> None:
        with mock.patch.object(feedlib, "RETRY_SECONDS", (0.02,)):
            async with FakeApServer() as server, FakeApServer(seed="strangers") as other:
                hub = await self.live(server)
                hub.feed.on_lost = lost = mock.Mock()
                hub.feed.address = f"127.0.0.1:{other.port}"
                server.connections[0].writer.close()
                await self.until(lambda: lost.called)
                self.assertEqual(other.received, [])

    async def test_each_multiworld_has_its_own_history(self) -> None:
        async with FakeApServer(seed="one") as one, FakeApServer(seed="two") as two:
            hub = self.hub(one.port)
            await hub.feed_connect()
            await self.until(lambda: hub.feed.view()["state"] == "connected" and "Ann" in hub.feed.items)
            await one.broadcast([item_send(1, 2, 2, 10)])
            await self.until(lambda: len(hub.feed.entries) == 1)
            first = hub.config.room["id"]
            await hub.room_set(str(two.port), as_new=True)
            self.assertEqual((list(hub.feed.entries), hub.feed.items), ([], {}))
            await hub.room_activate(first)
            self.assertEqual((len(hub.feed.entries), list(hub.feed.items)), (1, ["Ann"]))
            files = sorted(os.listdir(os.path.join(self.dir, "archway-history")))
            self.assertEqual(files, ["one.json", "one.jsonl"])
            with open(os.path.join(self.dir, "archway-history", "one.json"), encoding="utf-8") as handle:
                self.assertEqual(json.load(handle)["items"]["Ann"]["count"], 1)


class Site(Rooms):
    """The log and the hints of a room with a page on the web host: nobody is logged in."""

    def setUp(self) -> None:
        super().setUp()
        site = HTTPServer(("127.0.0.1", 0), QuietSite)
        threading.Thread(target=site.serve_forever, daemon=True).start()
        self.addCleanup(site.server_close)
        self.addCleanup(site.shutdown)
        self.base = f"http://127.0.0.1:{site.server_address[1]}"
        self.tracker = {"/api/static_tracker/x": {"datapackage": {game: {"checksum": data["checksum"]} for game, data in GAMES.items()}}}
        for data in GAMES.values():
            self.tracker["/api/datapackage/" + data["checksum"]] = data
        self.items({1: [[1, 10, 2, 1]], 2: []})
        for patcher in (mock.patch.multiple(mock_site, PLAYERS=[["Ann", "Alpha"], ["Ben", "Beta"]], TRACKER=self.tracker, DEAD_PORT=closed_port()),
                        mock.patch.object(hublib, "SITE_FRESH_SECONDS", 0.0)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def items(self, received: dict) -> None:
        self.tracker["/api/tracker/x"] = {"player_items_received": [{"team": 0, "player": n, "items": e} for n, e in received.items()]}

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

    async def test_hints_come_from_the_site(self) -> None:
        async with FakeApServer() as server:
            mock_site.LIVE_PORT = server.port
            hub = self.hub(server.port)
            await hub.room_set(self.base + "/room/UPhintsxxx")
            for slot in ("Ann", "Ben"):
                hub.config.add_game("ap_component", slot)
            self.tracker["/api/tracker/x"]["hints"] = [{"team": 0, "player": 1, "hints": [[1, 2, 11, 2, False, "", 1, 30]]}]
            await hub.refresh_site()
            hint = hub.feed.hints["Ann"][0]
            self.assertEqual((hint["receiving_name"], hint["item"], hint["finding_name"], hint["location"], hint["found"], hint["status"]),
                             ("Ann", "Shield", "Ben", "Roof", False, 30))
            self.assertFalse(any(p.get("cmd") == "Connect" for p in server.received))

    async def test_the_items_follow_the_yaml_settings_from_the_site(self) -> None:
        async with FakeApServer() as server:
            mock_site.LIVE_PORT = server.port
            hub = self.hub(server.port)
            hub.items = ItemBook({"Alpha": {"items": {"Shield": [1, 0, 1, 50, 1, 0], "Trap Door": [1, 0, 1, 0, 0, 1]},
                                            "rules": [["shields", "=", 1, [1, 1], [0, 0]], ["traps", "=", 1, [1, 1], [0, 0]]]}})
            self.tracker["/api/slot_data_tracker/x"] = [{"player": 1, "slot_data": {"options": {"shields": True, "traps": False}, "secret": "x"}},
                                                        {"player": 2, "slot_data": {}}]
            await hub.room_set(self.base + "/room/UPsettings")
            hub.config.add_game("ap_component", "Ann")
            await hub.refresh_site()
            self.assertEqual(hub.sitelog.told["1"], {"shields": 1, "traps": 0})                   # and nothing else is kept
            rows = {row["name"]: row for row in (await hub.item_list("Ann"))["items"]}
            self.assertEqual([(rows[name]["min"], rows[name]["max"]) for name in ("Shield", "Trap Door")], [(1, 1), (0, 0)])
            self.assertEqual(rows["Sword"]["got"], 1)
            self.assertFalse(any(p.get("cmd") == "Connect" for p in server.received))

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


if __name__ == "__main__":
    unittest.main()
