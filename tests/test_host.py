"""The Host page: yamls collected and checked, generated, tried again when that can help, and whose fault it is."""
from __future__ import annotations

import asyncio
import os
import pickle
import subprocess
import sys
import unittest
import zipfile
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from archway import multidata                                             # noqa: E402
from archway.helper import Helper                                         # noqa: E402
from archway.host import TRIES, Host, explain                             # noqa: E402
from archway.httpd import HttpServer                                      # noqa: E402
from archway.hub import Hub                                               # noqa: E402
from tests.test_local import Sandbox, post                                # noqa: E402

HELPER = r'''
import json, re, socket, sys
line = socket.create_connection(("127.0.0.1", int(sys.argv[-2]))).makefile("rw", encoding="utf-8", newline="\n")
line.write(json.dumps({"key": sys.argv[-1]}) + "\n"); line.flush()
for text in line:
    ask = json.loads(text)
    files = [[{"name": name, "game": game, "version": "1.0.0", "missing": game == "Gone", "problem": "Bad option" if "bad" in yaml else ""}
              for name, game in re.findall(r"name: (\S+)\ngame: (\S+)", yaml)] for yaml in ask["yamls"]]
    line.write(json.dumps({"n": ask["n"], "files": files, "archipelago": "0.6.7"}) + "\n"); line.flush()
'''
UNLUCKY = 'Filling the multiworld with 9 items.\nTraceback (most recent call last):\n  File "Fill.py", line 637, in x\nFill.FillError: No more spots to place 4 items.\nUnplaced items:\nHat\nPress enter to close.Exception ignored'
BROKEN = 'Traceback (most recent call last):\n  File "worlds\\x.py", line 3, in y\nKeyError: \'Boots 12\'\n'
REFUSED = "Traceback (most recent call last):\n  File \"Generate.py\"\nValueError: Encountered 1 error(s) in player files. See logs for full tracebacks.\n\n1. File a.yaml is invalid. Please fix your yaml.\nException: oops\n"


def yaml(name: str, game: str = "Alpha", more: str = "") -> str:
    return f"name: {name}\ngame: {game}\n{game}: {{}}\n{more}"


class Words(unittest.TestCase):
    def test_what_the_generator_says(self) -> None:
        self.assertEqual(explain(UNLUCKY)[:2], ("Fill.FillError: No more spots to place 4 items.\nUnplaced items:\nHat", True))
        self.assertEqual(explain(BROKEN)[:2], ("KeyError: 'Boots 12'", False))
        self.assertEqual(explain(REFUSED)[:2], ("1. File a.yaml is invalid. Please fix your yaml.\nException: oops", False))
        self.assertFalse(explain("Fill.FillError: Not enough locations for progression items.")[1])
        self.assertIn("needs its ROM", explain("FileNotFoundError: C:/x.gba")[0])


class Hosting(Sandbox, unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def multiworld(protocol: int = 4) -> bytes:
        kind = pickle.dumps({"slot_info": {1: ("Ann", "Alpha")}, "note": "server_options", "server_options": {"port": 38281, "password": None, "hint_cost": 10, "release_mode": "auto", "collect_mode": "auto"},
                             "again": "auto", "names": ["Ann"] * 3, "big": "x" * 200_000, "locations": {1: {n: (n, 1, 0) for n in range(5000)}}}, protocol=protocol)
        return b"\x03" + zlib.compress(kind)

    def host(self, *answers) -> Host:
        """answers are what the generator does, one after the other; the last one again and again."""
        self.asked: list = []
        self.told = 0

        async def run(arguments: list, heard) -> tuple:
            self.asked.append(arguments)
            answer = answers[min(len(self.asked), len(answers)) - 1]
            if callable(answer):
                answer = answer(arguments)
            heard("Generating output files\n")
            await asyncio.sleep(0)
            if answer == "good":
                if "--skip_output" not in arguments:
                    with zipfile.ZipFile(os.path.join(arguments[3], "AP_77.zip"), "w") as archive:
                        archive.writestr("AP_77.archipelago", self.multiworld())
                        archive.writestr("AP_77_P1_Ann.patch", b"patch")
                return 0, "Done.\n"
            return 1, answer

        def changed() -> None:
            self.told += 1
        launcher = self.file("ap", "ArchipelagoLauncher.exe")[1]
        made = Host(os.path.join(self.dir, "archway-host"), Helper(lambda: launcher), changed, launcher=lambda: launcher, run=run)
        self.addAsyncCleanup(made.shutdown)
        return made

    async def made(self, host: Host) -> dict:
        host.generate()
        await host._task
        return host.job

    async def test_bad_luck_is_tried_again(self) -> None:
        host = self.host(UNLUCKY, UNLUCKY, "good")
        host.add("a.yaml", yaml("Ann"))
        job = await self.made(host)
        self.assertEqual((job["state"], job["tries"], job["seed"], job["slots"][0]["name"]), ("done", 3, "77", "Ann"))
        self.assertTrue(os.path.isfile(job["path"]))
        self.assertEqual([name for name in os.listdir(host.folder) if name.startswith(("try-", "one-"))], [])
        again = Host(host.folder, host.helper, lambda: None, launcher=host.launcher)                # and is there the next time
        self.assertEqual(again.job["file"], "AP_77.zip")

    async def test_the_rules_of_the_room(self) -> None:
        host = self.host("good")
        self.assertEqual(host.rules(), {"hint_cost": 10, "release_mode": "auto", "collect_mode": "auto", "remaining_mode": "goal"})
        self.file("ap", "host.yaml", content=b'server_options:\n  hint_cost: 7\n  release_mode: "goal"\n  collect_mode: "odd"\n')
        self.assertEqual(host.rules(), {"hint_cost": 7, "release_mode": "goal", "collect_mode": "auto", "remaining_mode": "goal"})
        for wrong in ({"hint_cost": 106}, {"hint_cost": True}, {"hint_cost": "5"}, {"remaining_mode": "auto"}, {"server_password": "x"}):
            with self.assertRaises(ValueError):
                await host.set_rules(wrong, True)
        await host.set_rules({"hint_cost": 15, "collect_mode": "disabled"}, True)
        host.add("a.yaml", yaml("Ann"))
        job = await self.made(host)
        inside = multidata.rules_in(job["path"])
        self.assertEqual(inside, {"port": 38281, "password": None, **job["rules"]})
        self.assertEqual((inside["hint_cost"], inside["release_mode"], inside["collect_mode"]), (15, "goal", "disabled"))
        await asyncio.gather(host.set_rules({"hint_cost": 20}, True), host.set_rules({"release_mode": "enabled"}, True))          # the finished one changes too
        inside = multidata.rules_in(job["path"])
        self.assertEqual((inside["hint_cost"], inside["release_mode"], host.job["changed"]), (20, "enabled", True))
        with zipfile.ZipFile(job["path"]) as archive:
            self.assertEqual((archive.testzip(), archive.read("AP_77_P1_Ann.patch")), (None, b"patch"))
        await host.set_rules({"hint_cost": 30}, False)                                              # it has its room: left alone
        self.assertEqual(multidata.rules_in(job["path"])["hint_cost"], 20)
        again = Host(host.folder, host.helper, lambda: None, launcher=host.launcher)
        self.assertEqual((again.rules()["hint_cost"], again.job["rules"]["hint_cost"]), (30, 20))
        await host.set_rules(None, True)
        self.assertEqual(multidata.rules_in(job["path"])["hint_cost"], 7)

    def test_rules_in_any_kind_of_file(self) -> None:
        for protocol in (2, 3, 4, 5):
            raw = self.multiworld(protocol)
            data = zlib.decompress(raw[1:])
            self.assertEqual(pickle.loads(multidata._with_rules(data, {"hint_cost": 0, "new": "é"})), {**pickle.loads(data), "server_options": {**pickle.loads(data)["server_options"], "hint_cost": 0, "new": "é"}})
        path = self.file("AP_1.zip")[1]
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("AP_1.archipelago", b"\x03" + zlib.compress(pickle.dumps({"x": 1})))
        with open(path, "rb") as handle:
            before = handle.read()
        with self.assertRaises(ValueError):
            multidata.set_rules(path, {"hint_cost": 5})
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), before)
        self.assertFalse(os.path.exists(path + ".new"))

    async def test_a_mistake_is_not(self) -> None:
        for answer, tries in ((REFUSED, 1), (BROKEN, 3), (UNLUCKY, TRIES)):
            host = self.host(answer)
            host.remove()
            host.add("a.yaml", yaml("Ann"))
            job = await self.made(host)
            self.assertEqual((job["state"], job["tries"], len(self.asked)), ("failed", tries, tries))

    async def test_whose_game_it_is(self) -> None:
        def answer(arguments: list) -> str:
            folder = arguments[1]
            text = ""
            for name in os.listdir(folder):
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    text += handle.read()
            return BROKEN if "Ben" in text else "good"
        host = self.host(answer)
        host.add("both.yaml", yaml("Ann") + "---\n" + yaml("Ben", "Beta"))
        host.add("c.yaml", yaml("Cas"))
        job = await self.made(host)
        self.assertEqual([(slot["name"], slot["game"], slot["said"]) for slot in job["alone"]], [("Ben", "Beta", "KeyError: 'Boots 12'")])

    async def test_stopping(self) -> None:
        host = self.host("good")

        async def forever(_arguments: list, _heard) -> tuple:
            await asyncio.sleep(60)
            return 0, ""
        host.run = forever
        host.add("a.yaml", yaml("Ann"))
        host.generate()
        await asyncio.sleep(0.05)
        await host.stop()
        self.assertEqual(host.job["state"], "stopped")

    def test_files_are_taken_over_carefully(self) -> None:
        host = self.host("good")
        self.assertEqual(host.add("../../Ann (1).yaml", yaml("Ann")), "_.._Ann.yaml")
        self.assertEqual(host.add("Ben.yaml", yaml("Ben")), host.add("Ben (2).yaml", yaml("Ben2")))         # a corrected one replaces it
        self.assertEqual([slot["name"] for slot in host.slots()], ["Ann", "Ben2"])
        for name, text in (("x.exe", "x"), ("big.yaml", "x" * (1024 * 1024 + 1))):
            with self.assertRaises(ValueError):
                host.add(name, text)
        host.add("Other.yaml", yaml("ann"))
        self.assertEqual(sum("called" in slot["problem"] for slot in host.slots()), 2)

    async def test_the_generator_is_really_run_and_ended(self) -> None:
        host = self.host("good")
        real = asyncio.create_subprocess_exec
        started = []

        async def stand_in(_program: str, *_arguments: str, **more) -> asyncio.subprocess.Process:
            process = await real(sys.executable, "-c", "import time; print('Creating Items', flush=True); time.sleep(60)", **{**more, "cwd": None})
            started.append(process)
            return process
        from unittest import mock
        heard: list = []
        with mock.patch("archway.host.asyncio.create_subprocess_exec", stand_in):
            task = asyncio.create_task(host._run([], heard.append))
            for _ in range(200):
                if heard:
                    break
                await asyncio.sleep(0.05)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(heard[0].strip(), "Creating Items")
        self.assertIsNotNone(started[0].returncode)

    async def test_page_flow(self) -> None:
        hub = Hub(self.config(), self.profiles, ap_dir=self.ap_dir, inside_archipelago=False, cache_dir=os.path.join(self.dir, "cache"))
        self.addAsyncCleanup(hub.shutdown)
        script = self.file("helper.py", content=HELPER.encode())[1]
        open(hub.launcher.ap_launcher, "ab").close()
        hub.host.helper.start = lambda _exe, arguments, _cwd: subprocess.Popen([sys.executable, script, *arguments])
        server = HttpServer("tok")
        hub.register(server)
        self.addAsyncCleanup(server.stop)
        port = await server.start()
        self.assertEqual((await post(port, "/api/host/generate", {}))[0], 409)
        self.assertEqual((await post(port, "/api/host/add", {"files": [{"name": "a.txt", "text": "x"}]}))[0], 400)
        await post(port, "/api/host/add", {"files": [{"name": "a.yaml", "text": yaml("Ann")}, {"name": "b.yaml", "text": yaml("Ben", "Gone")}, {"name": "c.yaml", "text": yaml("Cas", more="# bad\n")}]})
        for _ in range(200):
            view = hub.host_view()
            if view["slots"] and all(slot["checked"] for slot in view["slots"]) and not view["checking"]:
                break
            await asyncio.sleep(0.05)
        self.assertEqual([slot["problem"] for slot in view["slots"]], ["", "Your Archipelago does not have Gone.", "Bad option"])
        self.assertEqual((view["archipelago"], view["problem"]), ("0.6.7", ""))
        self.assertEqual((await post(port, "/api/host/generate", {}))[1]["code"], "yaml")
        await post(port, "/api/host/remove", {"file": "b.yaml"})
        _status, view = await post(port, "/api/host/remove", {"file": "c.yaml"})
        self.assertEqual([slot["name"] for slot in view["slots"]], ["Ann"])
        status, view = await post(port, "/api/host/rules", {"rules": {"hint_cost": 25}})
        self.assertEqual((status, view["rules"]["hint_cost"], view["own_rules"]), (200, 25, True))
        self.assertEqual((await post(port, "/api/host/rules", {"rules": {"hint_cost": -1}}))[0], 409)
        self.assertEqual((await post(port, "/api/host/rules", {"rules": None}))[1]["own_rules"], False)


if __name__ == "__main__":
    unittest.main()
