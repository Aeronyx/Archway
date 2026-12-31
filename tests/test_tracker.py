"""The Checks page: the right yaml, the hidden helper, and what the page is told."""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from archway import yamltext                                              # noqa: E402
from archway.helper import Helper as Runner                               # noqa: E402
from archway.hub import Hub                                               # noqa: E402
from archway.tracker import Tracker, _fits, find_yaml, settled            # noqa: E402
from tests import test_history                                            # noqa: E402
from tests.fakes import FakeApServer                                      # noqa: E402
from tests.test_local import Sandbox                                      # noqa: E402

HELPER = r'''
import json, socket, sys
port, key = int(sys.argv[-2]), sys.argv[-1]
mode = open(sys.argv[1]).read()
line = socket.create_connection(("127.0.0.1", port)).makefile("rw", encoding="utf-8", newline="\n")
line.write(json.dumps({"key": "wrong" if mode == "stranger" else key, "version": 1}) + "\n"); line.flush()
for text in line:
    ask = json.loads(text)
    if mode == "dies":
        sys.exit(1)
    if ask["do"] == "start":
        answer = {"problem": "yaml", "tracker": "v1"} if mode == "yaml" and not ask["yamls"] else {"tracker": "v1", "version": "1", "keys": ["doors_1"], "needs_yaml": True, "same_world": ask["checksum"] == "alpha-1"}
    else:
        have = {item[0] for item in ask["items"]}
        answer = {"reach": [[n, "Hill"] for n in ask["missing"] if n == 10 or 2 in have], "tricks": [], "goal": 2 in have, "entrances": sorted(ask["stored"]), "unknown": 0}
    line.write(json.dumps({**answer, "n": ask["n"]}) + "\n"); line.flush()
'''


class Yamls(Sandbox):
    def yaml(self, name: str, text: str) -> str:
        return self.file("yamls", name, content=text.encode())[1]

    def test_the_yaml_of_a_slot_is_found(self) -> None:
        folder = os.path.dirname(self.yaml("a.yaml", "name: Ann{number}\ngame: Alpha\nAlpha: {x: 1}\n"))
        self.yaml("b.yaml", "name: Ann2\ngame: Beta\n---\nname: Ann2\ngame: {Alpha: 5, Beta: 0}\nAlpha: {x: 2}\n")
        self.yaml("c.yaml", "name: [broken\n")
        self.yaml("d.txt", "name: Ann3\ngame: Alpha\n")
        self.assertEqual(find_yaml([folder], "Ann2", "Alpha")["Alpha"], {"x": 2})            # the very name goes first
        self.assertEqual(find_yaml([folder], "Ann3", "Alpha")["Alpha"], {"x": 1})
        self.assertIsNone(find_yaml([folder, os.path.join(folder, "none")], "Annie", "Alpha"))
        self.assertIsNone(find_yaml([folder], "Ann2", "Gamma"))
        for name, slot, fit in (("Me", "Me", 2), ("Me{PLAYER}", "Me", 1), ("Me{player}x", "Me12x", 1), ({"Me": 1, "You": 0}, "You", 0), ("A.b{number}", "Axb1", 0), ("SixteenLettersAndMore", "SixteenLettersAn", 2)):
            self.assertEqual(_fits(name, slot), fit, (name, slot))

    def test_what_was_left_to_chance_comes_from_the_game(self) -> None:
        options = {"goal": {"kind": "Choice", "label": "Goal", "choices": [["a", "A", 0], ["random_boss", "R", 1]]}, "stars": {"kind": "Range", "label": "Stars"}, "caps": {"kind": "Toggle", "label": "Caps"},
                   "start": {"kind": "OptionCounter", "label": "Start"}}
        document = {"name": "x{number}", "game": "Alpha", "requires": {"version": "9.9"}, "Alpha": {"goal": "random", "stars": {"50": 1, "60": 1}, "caps": "random", "start": {"Sword": 1, "Hat": 2}, "area": "random-low"}}
        made, unsure = settled(document, "Ann", "Alpha", {"options": {"goal": 1}, "stars": 60, "area": "random"}, options)
        self.assertEqual(made, {"name": "Ann", "game": "Alpha", "Alpha": {"goal": 1, "stars": 60, "caps": "random", "start": {"Sword": 1, "Hat": 2}, "area": "random-low"}})
        self.assertEqual(unsure, ["Caps", "area"])
        self.assertEqual(settled({"game": "Alpha", "Alpha": {"goal": "random_boss"}}, "Ann", "Alpha", {}, options)[1], [])        # a choice of that name
        self.assertEqual(document["Alpha"]["goal"], "random")


class Helper(Sandbox, unittest.IsolatedAsyncioTestCase):
    hub, until = test_history.Rooms.hub, test_history.Rooms.until

    def ready(self, hub: Hub, mode: str = "") -> None:
        """A stand-in for Archipelago with Universal Tracker in it."""
        launcher = hub.launcher.ap_launcher
        os.makedirs(os.path.join(os.path.dirname(launcher), "custom_worlds"), exist_ok=True)
        for path in (launcher, os.path.join(os.path.dirname(launcher), "custom_worlds", "tracker.apworld")):
            with open(path, "ab"):
                pass
        script, self.mode = self.file("helper.py", content=HELPER.encode())[1], self.file("mode", content=mode.encode())[1]
        self.started: list = []

        def start(exe: str, args: list, cwd: str) -> subprocess.Popen:
            self.started.append((exe, args[:2]))
            process = subprocess.Popen([sys.executable, script, self.mode, *args])
            processes.append(process)
            return process

        async def end() -> None:
            await hub.tracker.stop()
            for process in processes:
                await asyncio.to_thread(process.wait, 10)
        processes: list = []
        hub.tracker.helper.start = start
        self.addAsyncCleanup(end)

    async def shown(self, hub: Hub, state: str, slot: str = "Ann") -> dict:
        await self.until(lambda: hub.checks_view(slot)["state"] == state)
        return hub.checks_view(slot)

    async def test_the_list_follows_the_slot(self) -> None:
        async with FakeApServer() as server:
            server.hints["doors_1"] = ["east"]
            server.hints["_read_hints_0_1"] = [{"receiving_player": 2, "finding_player": 1, "location": 10, "item": 2, "found": False, "entrance": "", "item_flags": 1, "status": 30}]
            hub = self.hub(server.port)
            self.ready(hub)
            self.file("archway-yamls", "Ann.yaml", content=b"name: Ann\ngame: Alpha\nAlpha: {luck: random}\n")
            self.assertEqual((await hub.checks_open("Ann"))["state"], "offline")
            self.assertEqual(self.started, [])                                                # nothing runs before it is needed
            await hub.feed_connect("Ann")
            await self.until(lambda: hub.feed.received("Ann") and hub.feed.hints.get("Ann") is not None)
            self.assertEqual((await hub.checks_open("Ann"))["state"], "starting")
            view = await self.shown(hub, "ready")
            self.assertEqual([check["name"] for check in view["reach"]], ["Cave"])
            self.assertEqual(view["reach"][0]["hint"], {"item": "Hat", "flags": 1, "for": "Ben"})
            self.assertEqual([check["name"] for check in view["later"]], ["Tower"])
            self.assertEqual((view["goal"], view["unsure"], view["same_world"], view["total"]), (False, ["luck"], True, 2))
            await self.until(lambda: hub.checks_view("Ann").get("entrances") == ["doors_1"])  # what the game stored was asked for, and used
            await server.broadcast([{"cmd": "ReceivedItems", "index": 1, "items": [{"item": 2, "location": 11, "player": 2, "flags": 1}]}, {"cmd": "RoomUpdate", "checked_locations": [10]}])
            await self.until(lambda: [check["name"] for check in hub.checks_view("Ann").get("reach", [])] == ["Tower"])
            self.assertTrue(hub.checks_view("Ann")["goal"])
            self.assertEqual(len(self.started), 1)
            self.assertEqual(self.started[0][1], ["Archway Tracker", "--"])
            with zipfile.ZipFile(os.path.join(os.path.dirname(hub.launcher.ap_launcher), "custom_worlds", "archway_tracker.apworld")) as made:
                self.assertEqual(sorted(made.namelist()), ["archway_tracker/__init__.py", "archway_tracker/archipelago.json"])
            with open(os.path.join(hub.tracker.folder, "Ann", "player.yaml"), encoding="utf-8") as handle:
                self.assertEqual(yamltext.load(handle.read())["name"], "Ann")
            process = hub.tracker.helper.process
            await hub.tracker.stop()
            await asyncio.to_thread(process.wait, 10)                                         # and it leaves by itself

    async def test_what_is_in_the_way_is_named(self) -> None:
        async with FakeApServer() as server:
            hub = self.hub(server.port)
            self.assertEqual((await hub.checks_open("Ann"))["problem"], "setup")
            self.ready(hub, "yaml")
            await hub.feed_connect("Ann")
            await self.until(lambda: hub.feed.view()["state"] == "connected")
            await hub.checks_open("Ann")
            self.assertEqual((await self.shown(hub, "problem"))["problem"], "yaml")
            with open(self.mode, "w") as handle:
                handle.write("dies")
            await hub.tracker.stop()
            await hub.checks_open("Ann", again=True)
            self.assertEqual((await self.shown(hub, "problem"))["problem"], "error")
            with open(self.mode, "w") as handle:                                              # and it can be started again
                handle.write("")
            await hub.checks_open("Ann", again=True)
            await self.shown(hub, "ready")

    async def test_only_the_program_archway_started_is_listened_to(self) -> None:
        hub = self.hub(1)
        self.ready(hub, "stranger")
        import archway.helper as module
        before, module.START_SECONDS = module.START_SECONDS, 1.5
        self.addCleanup(setattr, module, "START_SECONDS", before)
        with self.assertRaises(module.HelperProblem):
            await hub.tracker.helper.ensure()

    def test_a_tracker_that_is_there_is_left_alone(self) -> None:
        launcher = self.file("ap", "ArchipelagoLauncher.exe")[1]
        there = self.file("ap", "custom_worlds", "tracker.apworld", content=b"theirs")[1]
        tracker = Tracker(self.dir, Runner(lambda: launcher), lambda _slot: None)
        tracker.install(self.file("new.apworld", content=b"newer")[1])
        with open(there, "rb") as handle:
            self.assertEqual(handle.read(), b"theirs")


if __name__ == "__main__":
    unittest.main()
