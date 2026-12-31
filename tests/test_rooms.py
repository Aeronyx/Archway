"""Several rooms, changing address between multiworlds, and files from the room page."""
from __future__ import annotations

import asyncio
import io
import json
import urllib.request
import os
import sys
import threading
import unittest
import zipfile
from http.server import HTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import mock_site                                                          # noqa: E402
from archway import app as app_module, launch, patches, room as roomlib, system   # noqa: E402
from archway.config import Config                                         # noqa: E402
from archway.httpd import HttpError, HttpServer                           # noqa: E402
from archway.hub import Hub                                               # noqa: E402
from archway.players import owners                                       # noqa: E402
from tests.fakes import FakeApServer, closed_port                         # noqa: E402
from tests.test_local import QuietSite, Sandbox, post                     # noqa: E402


def patch_file(slot: str, server: str = "archipelago.gg:1") -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("archipelago.json", json.dumps({"server": server, "player_name": slot, "game": "G"}))
        archive.writestr("data.bin", b"\x00" * 50)
    return out.getvalue()


class SeveralRoomsInSettings(Sandbox):
    def test_an_old_settings_file_becomes_one_room(self) -> None:
        path = os.path.join(self.dir, "archway.json")
        old = {"version": 1, "room": {"address": "archipelago.gg:5", "seed": "s"}, "tools": {"poptracker": "x"},
               "games": [{"id": "me", "profile": "sotn", "slot": "Me"}]}
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(old, handle)
        config = Config(path).load()
        self.assertEqual((config.room["address"], config.room["seed"], config.games[0]["id"]), ("archipelago.gg:5", "s", "me"))
        self.assertEqual((config.tools["poptracker"], config.data["version"]), ("x", 2))
        config.save()
        self.assertEqual(Config(path).load().data, config.data)
        with open(path + ".v1", encoding="utf-8") as handle:                 # kept for an older Archway
            self.assertEqual(json.load(handle), old)

    def test_settings_of_the_archway_inside_archipelago_are_brought_over_once(self) -> None:
        home = os.path.join(self.dir, "home")
        path = os.path.join(home, ".archway", "archway.json")
        places = {"ProgramData": os.path.join(self.dir, "programdata"), "USERPROFILE": home, "HOME": home}
        with mock.patch.dict(os.environ, places):
            self.assertEqual(app_module.bring_settings(path), "")                # nothing to bring: nothing is made
            self.assertFalse(os.path.exists(os.path.dirname(path)))
            old = {"version": 1, "room": {"address": "archipelago.gg:5", "seed": "s"},
                   "games": [{"id": "me", "profile": "sotn", "slot": "Me"}]}
            earlier = self.file("programdata", "Archipelago", "archway.json", content=json.dumps(old).encode())[1]
            self.assertEqual(app_module.bring_settings(path), earlier)
            config = Config(path).load()
            self.assertEqual((config.room["address"], config.games[0]["slot"], len(config.rooms)), ("archipelago.gg:5", "Me", 1))
            config.room["address"] = "archipelago.gg:6"
            config.save()
            self.assertEqual(app_module.bring_settings(path), "")                # never over settings that are there
            self.assertEqual(Config(path).load().room["address"], "archipelago.gg:6")
        with open(earlier, encoding="utf-8") as handle:                      # the old Archway still has its own
            self.assertEqual(json.load(handle), old)

    def test_rooms_keep_their_own_games(self) -> None:
        config = self.config(room={"address": "h:1"}, games=[{"profile": "sotn", "slot": "Me"}])
        first = config.room
        second = config.add_room(address="h:2")
        config.data["active"] = second["id"]
        self.assertEqual(config.games, [])
        self.assertEqual(config.add_game("sotn", "Me")["id"], "me-2")            # ids differ across rooms
        self.assertTrue(config.remove_room(second["id"]))
        self.assertIs(config.room, first)
        config.remove_room(first["id"])
        self.assertEqual((len(config.rooms), config.room["address"]), (1, ""))   # never without a room

    def test_an_empty_room_is_filled_in(self) -> None:
        config = self.config()
        self.assertIs(config.add_room(address="h:1"), config.room)
        self.assertEqual(len(config.rooms), 1)


class PlayerNames(unittest.TestCase):
    def test_slots_of_one_person_are_found_by_name(self) -> None:
        for slots, expected in (
            (["ZoeKH2", "BenCC", "ZoeSkul", "BenMP", "ZoeSM64"], ["Zoe", "Ben", "Zoe", "Ben", "Zoe"]),
            (["Ann_1", "Ann-2", "ann 3", "Bob"], ["Ann", "Ann", "Ann", "Bob"]),
            (["zoekh2", "ZoeSkul", "ZoeSM64"], ["Zoe"] * 3),
            (["annkh2", "annskul", "bob"], ["ann", "ann", "bob"]),
            (["Al", "Alfred", "JKirby", "JMario"], ["Al", "Alfred", "JKirby", "JMario"]),
            (["Solo", "\u540d\u524d", ""], ["Solo", "\u540d\u524d", ""])):
            self.assertEqual(list(owners(slots).values()), expected)


class PatchFileTests(unittest.TestCase):
    def test_only_this_slots_patch_is_accepted(self) -> None:
        patches.check(patch_file("Me"), "Me")
        for content in (b"Game download not supported.", patch_file("Someone")):
            with self.assertRaises(patches.PatchError):
                patches.check(content, "Me")

    def test_names_cannot_leave_the_folder(self) -> None:
        self.assertEqual(patches.safe_name("P1_Me.apsotn", "x"), "P1_Me.apsotn")
        for name in (r"..\..\evil.exe", "../evil", "C:/x", ".."):
            safe = patches.safe_name(name, "x")
            self.assertEqual(os.path.basename(safe), safe)
            self.assertNotIn(safe, ("", ".", ".."))

    def test_links_come_from_this_room_only(self) -> None:
        urls = roomlib.parse_room_url("https://archipelago.gg/room/AbCdEfGh")
        page = ('<tr><td>1</td><td><a href="x">A &amp; B</a></td><td>G</td><td><a href="/dl_patch/AbCdEfGh/7" download>x</a></td></tr>'
                '<tr><td>2</td><td>C</td><td>G</td><td><a href="/dl_patch/OtherRoom/8">x</a></td></tr>'
                '<tr><td>3</td><td>D</td><td>G</td><td>No file</td></tr>')
        self.assertEqual(roomlib.patch_links(page, urls), {"A & B": "https://archipelago.gg/dl_patch/AbCdEfGh/7"})


class RoomHub(Sandbox, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        site = HTTPServer(("127.0.0.1", 0), QuietSite)
        threading.Thread(target=site.serve_forever, daemon=True).start()
        self.addCleanup(site.server_close)
        self.addCleanup(site.shutdown)
        self.link = f"http://127.0.0.1:{site.server_address[1]}/room/"
        mock_site.state.clear()
        players = [["Me", "Symphony of the Night"], ["Mod", "Skul: The Hero Slayer"], ["New", "Unknown Game"]]
        files = {1: ("P1_Me.apsotn", patch_file("Me")), 3: ("P3_New.apnew", patch_file("New"))}
        patcher = mock.patch.multiple(mock_site, PLAYERS=players, FILES=files)
        patcher.start()
        self.addCleanup(patcher.stop)

    def hub(self, **data) -> Hub:
        hub = Hub(self.config(**data), self.profiles, ap_dir=self.ap_dir, inside_archipelago=False,
                  cache_dir=os.path.join(self.dir, "cache"), wake_seconds=1)
        self.messages: list = []
        hub.publish = lambda kind, data=None: self.messages.append((kind, data or {}))   # type: ignore[method-assign]
        hub.feed.publish = hub.publish
        self.addAsyncCleanup(hub.shutdown)
        return hub

    async def serve(self, hub: Hub) -> int:
        server = HttpServer("tok")
        hub.register(server)
        self.addAsyncCleanup(server.stop)
        return await server.start()

    async def test_an_address_of_another_multiworld_becomes_its_own_room(self) -> None:
        async with FakeApServer(seed="old") as old, FakeApServer(seed="new") as new:
            hub = self.hub(room={"address": f"127.0.0.1:{old.port}", "seed": "old"}, games=[{"profile": "sotn", "slot": "Me"}])
            with self.assertRaises(HttpError) as refused:
                await hub.room_set(str(new.port))
            self.assertEqual(refused.exception.code, "other-room")
            view = await hub.room_set(str(new.port), as_new=True)
            self.assertEqual((view["state"], view["address"]), ("ok", f"127.0.0.1:{new.port}"))
            self.assertEqual((len(hub.config.rooms), hub.config.room["seed"], hub.config.games), (2, "new", []))
            self.assertEqual((await hub.room_check())["state"], "ok")             # and it stays usable
            view = await hub.room_activate(hub.config.rooms[0]["id"])
            self.assertEqual((view["address"], hub.config.games[0]["slot"]), (f"127.0.0.1:{old.port}", "Me"))

    async def test_save_anyway_forgets_the_old_multiworld(self) -> None:
        async with FakeApServer(seed="new") as new:
            hub = self.hub(room={"address": "127.0.0.1:1", "seed": "old"})
            with self.assertRaises(HttpError):
                await hub.room_set(str(new.port))
            await hub.room_set(str(new.port), force=True)
            self.assertEqual((await hub.room_check())["state"], "ok")
            self.assertEqual((len(hub.config.rooms), hub.config.room["seed"]), (1, "new"))

    async def test_links_make_rooms_and_never_duplicates(self) -> None:
        async with FakeApServer() as server:
            mock_site.LIVE_PORT, mock_site.DEAD_PORT = server.port, closed_port()
            hub = self.hub()
            await hub.room_set(self.link + "UPfirstxxx")
            self.assertEqual(len(hub.config.rooms), 1)                            # the empty one was filled in
            hub.config.room["seed"] = "something else"
            hub.config.add_game("sotn", "Me")
            await hub.room_set(self.link + "UPsecondxx")
            self.assertEqual((len(hub.config.rooms), hub.config.games), (2, []))
            await hub.room_set(self.link + "UPfirstxxx")
            self.assertEqual((len(hub.config.rooms), hub.config.games[0]["slot"]), (2, "Me"))
            with self.assertRaises(HttpError):
                await hub.room_set(f"http://127.0.0.1:{closed_port()}/room/UPnowherex")
            self.assertEqual((len(hub.config.rooms), hub.config.room["url"]), (2, self.link + "UPfirstxxx"))

    async def test_a_link_is_added_to_the_room_it_belongs_to(self) -> None:
        async with FakeApServer() as server:
            mock_site.LIVE_PORT, mock_site.DEAD_PORT = server.port, closed_port()
            hub = self.hub(room={"address": f"127.0.0.1:{server.port}", "seed": "seed-123"}, games=[{"profile": "sotn", "slot": "Me"}])
            await hub.room_set(self.link + "UPsamexxxx")
            self.assertEqual((len(hub.config.rooms), hub.config.games[0]["slot"]), (1, "Me"))
            self.assertEqual(hub.config.room["url"], self.link + "UPsamexxxx")

    async def test_adding_a_multiworld_never_changes_the_one_shown(self) -> None:
        async with FakeApServer(seed="old") as old, FakeApServer(seed="new") as new:
            hub = self.hub(room={"address": f"127.0.0.1:{old.port}"}, games=[{"profile": "sotn", "slot": "Me"}])      # its seed is not known yet
            before = json.dumps(hub.config.room)
            await hub.room_add(f"127.0.0.1:{new.port}")
            self.assertEqual((len(hub.config.rooms), hub.config.room["seed"], hub.config.games), (2, "new", []))
            self.assertEqual(json.dumps(hub.config.rooms[0]), before)
            await hub.room_activate(hub.config.rooms[0]["id"])
            await hub.room_add(f"127.0.0.1:{new.port}")                           # had already: it is only opened
            self.assertEqual((len(hub.config.rooms), hub.config.room["seed"]), (2, "new"))
            for wrong in ("nonsense!", f"127.0.0.1:{closed_port()}"):
                with self.assertRaises(HttpError):
                    await hub.room_add(wrong)
            self.assertEqual(len(hub.config.rooms), 2)

    async def test_choosing_a_player_is_remembered_for_the_next_multiworld(self) -> None:
        async with FakeApServer() as server:
            mock_site.LIVE_PORT, mock_site.DEAD_PORT = server.port, closed_port()
            mock_site.PLAYERS[:] = [["ZoeKH2", "Kingdom Hearts 2"], ["BenCC", "CrossCode"], ["ZoeSkul", "Skul: The Hero Slayer"], ["Solo", "Unknown Game"]]
            hub = self.hub()
            port = await self.serve(hub)
            await self.request(port, "/api/rooms", {"text": self.link + "UPplayersx"})
            listed = await self.request(port, "/api/room/players", {})
            self.assertEqual([player["player"] for player in listed["players"]], ["Zoe", "BenCC", "Zoe", "Solo"])
            self.assertEqual(listed["me"], "")
            await self.request(port, "/api/games/pick", {"player": "Zoe", "slots": [player for player in listed["players"] if player["player"] == "Zoe"]})
            self.assertEqual([game["slot"] for game in hub.config.games], ["ZoeKH2", "ZoeSkul"])
            self.assertEqual(hub.room_label(hub.config.room), "Kingdom Hearts 2, Skul: The Hero Slayer")
            await self.request(port, f"/api/rooms/{hub.config.room['id']}/name", {"name": "  New   Year "})
            self.assertEqual(hub.rooms_view()[0]["label"], "New Year")
            self.assertEqual((await self.request(port, "/api/room/players", {}))["me"], "Zoe")
            hub.config.data["player"] = ""                                        # added before Archway asked who it is
            self.assertEqual(hub._who_i_am({"zoe", "Ben"}), "zoe")

    async def request(self, port: int, path: str, body: dict) -> dict:
        def ask() -> dict:
            asked = urllib.request.Request(f"http://127.0.0.1:{port}{path}", json.dumps(body).encode(), {"X-Archway-Token": "tok", "Content-Type": "application/json"})
            with urllib.request.urlopen(asked, timeout=20) as answer:
                return json.load(answer)
        return await asyncio.to_thread(ask)

    async def test_picking_slots_fetches_their_files(self) -> None:
        async with FakeApServer() as server:
            mock_site.LIVE_PORT, mock_site.DEAD_PORT = server.port, closed_port()
            hub = self.hub()
            port = await self.serve(hub)
            self.assertEqual((await post(port, "/api/room/set", {"text": self.link + "UPpickxxxx"}))[0], 200)
            players = (await post(port, "/api/room/players", {}))[1]["players"]
            self.assertEqual([(p["slot"], p["profile"], p["known"]) for p in players],
                             [("Me", "sotn", True), ("Mod", "skul", True), ("New", "ap_patch", False)])
            status, body = await post(port, "/api/games/pick", {"slots": players})
            self.assertEqual((status, body["added"]), (200, ["me", "mod", "new"]))
            for task in list(hub._tasks):
                await task
            me, mod, new = hub.config.games
            self.assertEqual(os.path.basename(me["settings"]["patch"]), "P1_Me.apsotn")
            self.assertEqual(os.path.basename(new["settings"]["patch"]), "P3_New.apnew")
            self.assertTrue(me["settings"]["patch"].startswith(os.path.join(self.dir, "archway-files", "UPpickxxxx")))
            self.assertNotIn("patch", mod["settings"])
            self.assertEqual(hub.game_view(me)["problems"], [])
            self.assertTrue(hub.game_view(mod)["connects_in_game"])
            self.assertEqual([hub.game_view(g)["name"] for g in (me, mod, new)],
                             ["Castlevania: Symphony of the Night", "Skul: The Hero Slayer", "Unknown Game"])
            self.assertEqual(server.received, [])                                  # nobody was logged in

            # a second pick adds nothing twice, and a file that is there is not fetched again
            self.assertEqual((await post(port, "/api/games/pick", {"slots": players}))[1]["added"], [])
            with mock.patch.object(roomlib, "download", side_effect=AssertionError("downloaded again")):
                self.assertEqual(await hub.fetch_files(["me"]), {})

    async def test_a_wrong_file_is_refused_and_the_old_one_kept(self) -> None:
        async with FakeApServer() as server:
            mock_site.LIVE_PORT, mock_site.DEAD_PORT = server.port, closed_port()
            mine = self.file("mine.apsotn", content=patch_file("Me"))[1]
            hub = self.hub(room={"url": self.link + "UPwrongxxx"},
                           games=[{"profile": "sotn", "slot": "Me", "settings": {"patch": mine}}])
            mock_site.FILES[1] = ("P1_Me.apsotn", b"Game download not supported.")
            port = await self.serve(hub)
            status, body = await post(port, "/api/games/me/fetch", {})
            self.assertEqual((status, body["code"]), (409, "file"))
            self.assertEqual(hub.config.games[0]["settings"]["patch"], mine)
            self.assertFalse(os.path.exists(os.path.join(self.dir, "archway-files")))

    async def test_metroid_prime_gets_the_address_on_its_command_line(self) -> None:
        patch = self.file("P.apmp1")[1]
        hub = self.hub(room={"address": "h:1"}, games=[{"profile": "metroidprime", "slot": "Me", "settings": {"patch": patch}}])
        with mock.patch.object(system, "window_open", lambda _t: False):
            plan = hub.launcher.plan(hub.config.games[0], "archipelago.gg:5", "pw")
        self.assertEqual(plan.actions[-1].args, [patch, "--", "--connect", "archipelago.gg:5", "--password", "pw"])

    async def test_trackers_get_their_pack_layout_and_slot(self) -> None:
        exe = self.file("pop", "poptracker.exe")[1]
        patch = self.file("P.apmp1")[1]
        hub = self.hub(room={"address": "h:1"}, tools={"poptracker": exe}, games=[
            {"profile": "monster_sanctuary", "slot": "Me", "settings": {"game_exe": exe, "tracker_layout": "var_itemsonly"}},
            {"profile": "crosscode", "slot": "CC", "settings": {"tracker_layout": "gone"}},              # the game itself is not set up
            {"profile": "metroidprime", "slot": "MP", "settings": {"patch": patch}}])
        wanted = [("monster_sanctuary_ap", "var_itemsonly", "Me"), ("crosscode_maptracker_lurch9229", "1_map_tracker", "CC"),
                  ("MetroidPrime-Archipelago-lilDavid", "standard", "MP")]
        with mock.patch.object(system, "window_open", lambda _t: False):
            for game, (pack, layout, slot) in zip(hub.config.games, wanted):
                plan = hub.launcher.plan(game, "h:1", tracker_only=True)
                self.assertEqual(plan.problems, [])
                self.assertEqual(plan.actions[0].args, ["--load-pack", pack, "--pack-variant", layout, "--ap-host", "h:1", "--ap-slot", slot])

    async def test_a_tracker_left_open_on_another_room_is_pointed_out(self) -> None:
        exe = self.file("pop", "poptracker.exe")[1]
        hub = self.hub(tools={"poptracker": exe}, games=[{"profile": "monster_sanctuary", "slot": "Me", "settings": {"game_exe": exe}}])
        game = hub.config.games[0]
        with mock.patch.object(system, "window_open", lambda _t: False):
            plan = hub.launcher.plan(game, "h:1", tracker_only=True)
        with mock.patch.object(system, "start", lambda *_a, **_k: mock.Mock(poll=lambda: None)):
            await hub.launcher.execute(plan)
        with mock.patch.object(system, "window_open", lambda _t: True):
            self.assertEqual(hub.launcher.plan(game, "h:1", tracker_only=True).warnings, [])
            moved = hub.launcher.plan(game, "h:2", tracker_only=True)
        self.assertEqual((moved.actions[0].skip, len(moved.warnings)), ("already open", 1))

    async def test_two_clients_never_share_one_filled_in_address(self) -> None:
        hub = self.hub(room={"address": "h:1"}, games=[
            {"profile": "ap_component", "slot": slot, "settings": {"component": "Text Client"}} for slot in ("One", "Two")])
        bar: list = []
        read: list = []

        def start(*_args: object, **_kwargs: object) -> mock.Mock:
            loop = asyncio.get_running_loop()
            loop.call_later(0.2, lambda: read.append(bar[-1]))              # a client reads the bar a while after it starts
            return mock.Mock()
        told: list = []
        with mock.patch.object(launch, "PREFILL_SETTLE_SECONDS", 0.4), \
                mock.patch.object(launch, "prefill_address", lambda _dir, value, _inside: bar.append(value)), \
                mock.patch.object(system, "start", start):
            plans = [hub.launcher.plan(game, "h:1") for game in hub.config.games]
            await asyncio.gather(*(hub.launcher.execute(plan, told.append) for plan in plans))
            await asyncio.sleep(0.3)
        self.assertEqual(read, ["One:None@h:1", "Two:None@h:1"])
        self.assertIn("waiting for the other client", told)

    async def test_a_room_with_a_running_game_is_not_removed(self) -> None:
        hub = self.hub(room={"address": "h:1"}, games=[{"profile": "sotn", "slot": "Me"}])
        with mock.patch.object(hub.launcher, "running", lambda _id: True), self.assertRaises(HttpError):
            await hub.room_remove(hub.config.room["id"])
        await hub.room_remove(hub.config.room["id"])
        self.assertEqual((len(hub.config.rooms), hub.config.room["address"]), (1, ""))


if __name__ == "__main__":
    unittest.main()
