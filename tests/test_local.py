"""Settings, profiles, launch planning, the bridge lifecycle, the page server and the hub."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import HTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import mock_site                                                          # noqa: E402
from archway import app as app_module, art, launch, system                     # noqa: E402
from archway.config import Config, ConfigError                            # noqa: E402
from archway.httpd import EventStream, HttpServer, json_response          # noqa: E402
from archway.hub import Hub                                               # noqa: E402
from archway.launch import LaunchError, Launcher, expand, prefill_address, set_patch_server   # noqa: E402
from archway.profiles import Profiles                                     # noqa: E402
from tests.fakes import FakeApServer, closed_port                         # noqa: E402


REAL_PROGRAMS = system.programs


class Sandbox(unittest.TestCase):
    """A temporary folder with stand-in files for the programs a profile points at."""

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = temp.name
        self.ap_dir = self.file("ap", "ArchipelagoLauncher.exe" if system.IS_WINDOWS else "ArchipelagoLauncher")[0]
        self.profiles = Profiles().load_builtin()
        self.copied: list[str] = []                        # no test touches the real clipboard
        patcher = mock.patch.object(system, "copy_text", lambda text: not self.copied.append(text))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(system, "programs", lambda: {})     # nor sees the games running on this PC
        patcher.start()
        self.addCleanup(patcher.stop)
        self.asked: list[str] = []                         # nor asks the web for pictures
        self.web: dict[str, bytes] = {}
        patcher = mock.patch.object(art, "download", lambda url: (self.asked.append(url), self.web.get(url, b""))[1])
        patcher.start()
        self.addCleanup(patcher.stop)

    def file(self, *parts: str, content: bytes = b"") -> tuple[str, str]:
        path = os.path.join(self.dir, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(content)
        return os.path.dirname(path), path

    def config(self, **data) -> Config:
        config = Config(os.path.join(self.dir, "archway.json"))
        config.replace(data)
        return config


class ConfigTests(Sandbox):
    def test_defaults_ids_and_round_trip(self) -> None:
        config = self.config(games=[{"profile": "sm64ex", "slot": "My Slot"}, {"profile": "sotn", "slot": "My Slot"}])
        self.assertEqual([g["id"] for g in config.games], ["my-slot", "my-slot-2"])
        self.assertTrue(config.games[0]["tracker"])
        self.assertEqual(config.slot_names(), ["My Slot"])
        config.room["address"] = "archipelago.gg:38281"
        config.save()
        again = Config(config.path).load()
        self.assertEqual(again.data, config.data)
        self.assertFalse([n for n in os.listdir(self.dir) if n.endswith(".tmp")])

    def test_rejects_nonsense(self) -> None:
        for bad in ([], {"games": {}}, {"games": [{"slot": "no profile"}]}, {"games": ["text"]}):
            with self.assertRaises(ConfigError):
                Config("unused").replace(bad)


class ProfileTests(Sandbox):
    def test_built_in_profiles_load_and_match(self) -> None:
        self.assertEqual(self.profiles.problems, [])
        self.assertEqual(set(self.profiles.all), {"sm64ex", "sotn", "tboir", "metroidprime", "kh2", "ap_ingame",
                                                  "monster_sanctuary", "skul", "crosscode", "stardew_valley",
                                                  "ap_patch", "ap_component"})
        self.assertEqual(self.profiles.match("Super Mario 64"), "sm64ex")
        self.assertEqual(self.profiles.match("Symphony of the Night"), "sotn")
        self.assertIsNone(self.profiles.match("Some Other Game"))

    def test_a_players_own_profile_replaces_a_built_in(self) -> None:
        self.file("mine", "sotn.json", content=json.dumps({"id": "sotn", "name": "My SOTN", "steps": [{"open": "x"}]}).encode())
        self.file("mine", "broken.json", content=b"{not json")
        profiles = Profiles().load_builtin().load_folder(os.path.join(self.dir, "mine"))
        self.assertEqual(profiles.get("sotn")["name"], "My SOTN")
        self.assertEqual(len(profiles.problems), 1)


class TextTests(unittest.TestCase):
    def test_expand(self) -> None:
        values = {"exe": os.path.join("games", "sm64", "game.exe"), "patch": r"D:\Hub\SOTN\P1_Me.apsotn", "empty": ""}
        self.assertEqual(expand("{exe:dir}", values), os.path.join("games", "sm64"))
        self.assertEqual(expand("{patch:fs}", values), "D:/Hub/SOTN/P1_Me.apsotn")
        self.assertEqual(expand("{exe:stem}", values), "game")
        self.assertEqual(expand("x{empty}y", values), "xy")
        with self.assertRaises(LaunchError):
            expand("{nope}", values)


class PatchTests(Sandbox):
    def _patch(self) -> str:
        _folder, path = self.file("P1_Me.apsotn")
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("options.json", json.dumps({"a": 1}), compress_type=zipfile.ZIP_DEFLATED)
            archive.writestr("token_data.bin", bytes(range(256)) * 40, compress_type=zipfile.ZIP_STORED)
            archive.writestr("archipelago.json", json.dumps({"server": "archipelago.gg:11111", "player": 1,
                                                              "game": "Symphony of the Night", "version": 7}))
        return path

    def test_only_the_server_field_changes(self) -> None:
        path = self._patch()
        with open(path, "rb") as handle:
            before = handle.read()
        self.assertTrue(set_patch_server(path, "archipelago.gg:22222"))
        with zipfile.ZipFile(path) as archive:
            self.assertIsNone(archive.testzip())
            manifest = json.loads(archive.read("archipelago.json"))
            self.assertEqual(manifest, {"server": "archipelago.gg:22222", "player": 1,
                                        "game": "Symphony of the Night", "version": 7})
            self.assertEqual(archive.read("token_data.bin"), bytes(range(256)) * 40)
            self.assertEqual(json.loads(archive.read("options.json")), {"a": 1})
            self.assertEqual(archive.getinfo("token_data.bin").compress_type, zipfile.ZIP_STORED)
        with open(path + ".original", "rb") as handle:
            self.assertEqual(handle.read(), before)                    # the untouched copy
        self.assertFalse(set_patch_server(path, "archipelago.gg:22222"))  # already right: nothing to do
        self.assertTrue(set_patch_server(path, "archipelago.gg:33333"))
        with open(path + ".original", "rb") as handle:
            self.assertEqual(handle.read(), before)                    # still the first one
        self.assertFalse(os.path.exists(path + ".tmp"))

    def test_not_a_patch_file(self) -> None:
        _folder, path = self.file("other.zip")
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("readme.txt", "hi")
        with self.assertRaises(LaunchError):
            set_patch_server(path, "archipelago.gg:1")

    def test_prefill_without_archipelago(self) -> None:
        path = os.path.join(self.dir, "_persistent_storage.yaml")
        prefill_address(self.dir, "Me:None@archipelago.gg:1", False)
        with open(path, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "client:\n  last_server_address: Me:None@archipelago.gg:1\n")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("client:\n  last_server_address: old:9\n  other: 1\nmore:\n  x: 2\n")
        prefill_address(self.dir, "Me:None@archipelago.gg:2", False)
        with open(path, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "client:\n  last_server_address: Me:None@archipelago.gg:2\n  other: 1\nmore:\n  x: 2\n")


class HubSandbox(Sandbox):
    """Stand-ins for one player's hub: three games, their trackers, the controller bridge."""

    def setUp(self) -> None:
        super().setUp()
        self.exe_dir, self.exe = self.file("SM64", "us_pc", "sm64.us.f3dex2e.exe")
        self.runtime = self.file("SM64", "mingw64", "bin", "x.dll")[0]
        self.tracker_dir, self.tracker = self.file("Trackers", "PopTracker-SM64", "poptracker.exe")
        self.bridge_dir, self.bridge = self.file("Delfinovin", "DelfinovinUI.exe")
        self.patch_dir, self.patch = self.file("SOTN", "P1_Me.apsotn")
        self.config_ = self.config(
            tools={"delfinovin": self.bridge},
            games=[
                {"id": "sm64", "profile": "sm64ex", "slot": "MeSM64",
                 "settings": {"exe": self.exe, "runtime_path": self.runtime, "tracker_exe": self.tracker}},
                {"id": "sotn", "profile": "sotn", "slot": "MeSOTN", "settings": {"patch": self.patch, "tracker_exe": self.tracker}},
                {"id": "isaac", "profile": "tboir", "slot": "MeIsaac", "controller": "pad"},
            ])
        self.launcher = Launcher(self.config_, self.profiles, ap_dir=self.ap_dir)
        patcher = mock.patch.multiple(system, window_open=lambda _t: False, image_running=lambda _i: False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def plan(self, game_id: str, **kwargs) -> launch.Plan:
        return self.launcher.plan(self.config_.game(game_id), "archipelago.gg:38281", **kwargs)


class PlanTests(HubSandbox):
    """The plans must come out as the commands the tested batch launchers issued."""

    def test_sm64_with_the_gamecube_adapter(self) -> None:
        plan = self.plan("sm64", adapter_present=True)
        self.assertEqual((plan.problems, plan.warnings, plan.controller), ([], [], "gamecube"))
        tracker, bridge, game = plan.actions
        self.assertEqual((tracker.kind, tracker.exe, tracker.cwd), ("tracker", self.tracker, self.tracker_dir))
        self.assertEqual(tracker.args, ["--load-pack", "pharware-sm64-pack", "--pack-variant", "standard",
                                        "--ap-host", "archipelago.gg:38281", "--ap-slot", "MeSM64"])
        self.assertEqual((bridge.kind, bridge.exe, bridge.skip), ("bridge", self.bridge, ""))
        self.assertEqual((game.kind, game.exe, game.cwd, game.path_prepend), ("start", self.exe, self.exe_dir, [self.runtime]))
        self.assertEqual(game.args, ["--sm64ap_name", "MeSM64", "--sm64ap_ip", "archipelago.gg:38281",
                                     "--configfile", "sm64config_gc.txt"])
        self.assertEqual(plan.watch, {"step": 0})

    def test_sm64_choices(self) -> None:
        game = self.config_.game("sm64")
        plain = self.plan("sm64", adapter_present=False)
        self.assertEqual(plain.controller, "pad")
        self.assertEqual([a.kind for a in plain.actions], ["tracker", "start"])
        self.assertNotIn("--configfile", plain.actions[-1].args)

        game["tracker"] = False
        game["controller"] = "pad"                                 # explicit choice beats the plugged-in adapter
        chosen = self.plan("sm64", adapter_present=True)
        self.assertEqual([a.kind for a in chosen.actions], ["start"])

        with_password = self.launcher.plan(game, "archipelago.gg:38281", "secret", adapter_present=False)
        self.assertEqual(with_password.actions[-1].args[-2:], ["--sm64ap_passwd", "secret"])

        tracker_only = self.plan("sm64", tracker_only=True)        # works even with the tracker switched off
        self.assertEqual([a.kind for a in tracker_only.actions], ["tracker"])

    def test_tracker_already_open_and_bridge_already_running(self) -> None:
        with mock.patch.multiple(system, window_open=lambda _t: True, image_running=lambda _i: True):
            plan = self.plan("sm64", adapter_present=True)
        self.assertEqual([(a.kind, a.skip) for a in plan.actions],
                         [("tracker", "already open"), ("bridge", "already running"), ("start", "")])

    def test_sotn(self) -> None:
        plan = self.plan("sotn", adapter_present=False)
        self.assertEqual(plan.problems, [])
        tracker, patch, game = plan.actions
        self.assertEqual(tracker.args[:4], ["--load-pack", "sotn_ap_maptracker", "--pack-variant", "standard"])
        self.assertEqual((patch.kind, patch.target), ("patch", self.patch))
        self.assertEqual(game.exe, self.launcher.ap_launcher)
        self.assertEqual(game.args, [self.patch.replace("\\", "/")])            # forward slashes for this patcher
        self.assertEqual(game.cwd, self.patch_dir)
        self.assertEqual(plan.watch["image"], "EmuHawk.exe")

    def test_isaac_never_gets_the_bridge(self) -> None:
        self.config_.game("isaac")["controller"] = "auto"
        plan = self.plan("isaac", adapter_present=True)
        self.assertEqual([a.kind for a in plan.actions], ["prefill", "open", "start"])
        self.assertEqual(plan.actions[0].target, "MeIsaac:None@archipelago.gg:38281")
        self.assertEqual(plan.actions[1].target, "steam://rungameid/250900")
        self.assertEqual((plan.actions[2].exe, plan.actions[2].args), (self.launcher.ap_launcher, ["Isaac Client"]))

    def test_problems_and_warnings(self) -> None:
        game = self.config_.game("sm64")
        game["settings"]["exe"] = os.path.join(self.dir, "missing.exe")
        self.assertTrue(any("was not found" in p for p in self.plan("sm64").problems))
        game["settings"]["exe"] = ""
        self.assertEqual(self.launcher.problems(game, self.profiles.get("sm64ex")), ["Game executable is not set"])
        game["settings"]["exe"] = self.exe
        game["settings"]["tracker_exe"] = ""
        self.config_.tools["delfinovin"] = ""
        plan = self.plan("sm64", adapter_present=True)
        self.assertEqual(plan.problems, [])
        self.assertEqual(len(plan.warnings), 2)                    # no tracker, no bridge: start anyway
        self.assertEqual([a.kind for a in plan.actions], ["start"])
        self.assertEqual(self.launcher.plan(game, "").problems, ["the room address is not set"])


class FakeProcess:
    def __init__(self) -> None:
        self.done = threading.Event()
        self.terminated = False

    def wait(self) -> int:
        self.done.wait(10)
        return 0

    def terminate(self) -> None:
        self.terminated = True


class LifecycleTests(HubSandbox, unittest.IsolatedAsyncioTestCase):
    async def test_bridge_is_closed_when_the_last_game_using_it_ends(self) -> None:
        started: list = []

        def start(exe, args=(), cwd="", path_prepend=()):
            process = FakeProcess()
            started.append((os.path.basename(exe), process))
            return process

        running = {"DelfinovinUI.exe": False}
        with mock.patch.multiple(system, start=start, image_running=lambda image: running.get(image, False)), \
                mock.patch.object(launch, "BRIDGE_SETTLE_SECONDS", 0):
            self.config_.game("sm64")["tracker"] = False
            first = self.plan("sm64", adapter_present=True)
            await self.launcher.execute(first)
            self.assertEqual([name for name, _p in started], ["DelfinovinUI.exe", "sm64.us.f3dex2e.exe"])
            bridge = started[0][1]
            self.assertTrue(self.launcher.running("sm64"))
            self.assertTrue(self.launcher.busy)

            running["DelfinovinUI.exe"] = True                       # a second game finds the bridge running
            self.config_.add_game("sm64ex", "Second")["settings"] = dict(self.config_.game("sm64")["settings"])
            second = self.launcher.plan(self.config_.game("second"), "archipelago.gg:38281", adapter_present=True)
            self.assertEqual([(a.kind, a.skip) for a in second.actions if a.kind == "bridge"], [("bridge", "already running")])
            await self.launcher.execute(second)

            started[1][1].done.set()                                  # the first game exits
            await asyncio.sleep(0.2)
            self.assertFalse(self.launcher.running("sm64"))
            self.assertFalse(bridge.terminated)                       # still needed by the second
            started[-1][1].done.set()
            await asyncio.sleep(0.2)
            self.assertTrue(bridge.terminated)
            self.assertFalse(self.launcher.busy)

    async def test_a_bridge_someone_else_started_is_left_alone(self) -> None:
        started: list = []

        def start(exe, args=(), cwd="", path_prepend=()):
            process = FakeProcess()
            started.append((os.path.basename(exe), process))
            return process

        with mock.patch.multiple(system, start=start, image_running=lambda image: image == "DelfinovinUI.exe"):
            self.config_.game("sm64")["tracker"] = False
            await self.launcher.execute(self.plan("sm64", adapter_present=True))
            self.assertEqual([name for name, _p in started], ["sm64.us.f3dex2e.exe"])
            started[0][1].done.set()
            await asyncio.sleep(0.2)
            self.assertIsNone(self.launcher._bridge)

    async def test_a_game_started_by_another_program_is_watched_by_name(self) -> None:
        """SOTN: Archipelago starts the emulator, so Archway watches for EmuHawk.exe to come and go."""
        started: list = []
        emulator = iter([False, True, True, False])                 # starting, running, running, gone

        def start(exe, args=(), cwd="", path_prepend=()):
            started.append((os.path.basename(exe), FakeProcess()))
            return started[-1][1]

        def image_running(image):
            return next(emulator, False) if image == "EmuHawk.exe" else False

        _folder, patch = self.patch_dir, self.patch
        with zipfile.ZipFile(patch, "w") as archive:
            archive.writestr("archipelago.json", json.dumps({"server": "old:1"}))
        with mock.patch.multiple(system, start=start, image_running=image_running), \
                mock.patch.multiple(launch, BRIDGE_SETTLE_SECONDS=0, APPEAR_POLL_SECONDS=0.05, GONE_POLL_SECONDS=0.05):
            self.config_.game("sotn")["tracker"] = False
            await self.launcher.execute(self.plan("sotn", adapter_present=True))
            self.assertEqual([name for name, _p in started], ["DelfinovinUI.exe", os.path.basename(self.launcher.ap_launcher)])
            self.assertTrue(self.launcher.running("sotn"))
            with zipfile.ZipFile(patch) as archive:                  # the address went into the patch file first
                self.assertEqual(json.loads(archive.read("archipelago.json"))["server"], "archipelago.gg:38281")
            await asyncio.sleep(0.5)
            self.assertFalse(self.launcher.running("sotn"))
            self.assertTrue(started[0][1].terminated)                # bridge closed once the emulator was gone

    async def test_problems_stop_a_launch(self) -> None:
        self.config_.game("sm64")["settings"]["exe"] = ""
        with self.assertRaises(LaunchError):
            await self.launcher.execute(self.plan("sm64"))


async def http(port: int, method: str, path: str, headers: dict, body: bytes = b"") -> tuple[int, bytes]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    lines = [f"{method} {path} HTTP/1.1"] + [f"{k}: {v}" for k, v in headers.items()]
    if body:
        lines.append(f"Content-Length: {len(body)}")
    writer.write(("\r\n".join(lines) + "\r\n\r\n").encode() + body)
    await writer.drain()
    raw = await asyncio.wait_for(reader.read(), 5)
    writer.close()
    head, _, payload = raw.partition(b"\r\n\r\n")
    return int(head.split(b" ")[1]), payload


class PageServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.server = HttpServer("the-token")

        async def hello(_request):
            return json_response({"hello": True})

        async def echo(request):
            return json_response(request.json())

        self.server.add("GET", "/api/hello", hello)
        self.server.add("POST", "/api/echo", echo)
        self.port = await self.server.start()
        self.host = {"Host": f"127.0.0.1:{self.port}"}

    async def asyncTearDown(self) -> None:
        await self.server.stop()

    async def test_access_rules(self) -> None:
        good = {**self.host, "X-Archway-Token": "the-token"}
        self.assertEqual((await http(self.port, "GET", "/api/hello", good))[0], 200)
        self.assertEqual((await http(self.port, "GET", "/api/hello?t=the-token", self.host))[0], 200)
        self.assertEqual((await http(self.port, "GET", "/api/hello", self.host))[0], 403)                      # no token
        self.assertEqual((await http(self.port, "GET", "/api/hello", {**good, "X-Archway-Token": "x"}))[0], 403)
        self.assertEqual((await http(self.port, "GET", "/api/hello", {**good, "Host": "evil.example"}))[0], 403)
        self.assertEqual((await http(self.port, "GET", "/api/nothing", good))[0], 404)
        self.assertEqual((await http(self.port, "DELETE", "/api/hello", {**good, "Content-Type": "application/json"}))[0], 405)
        # a form post from another page could not set the JSON content type without asking first
        self.assertEqual((await http(self.port, "POST", "/api/echo", {**good, "Content-Type": "text/plain"}, b"{}"))[0], 400)
        status, body = await http(self.port, "POST", "/api/echo", {**good, "Content-Type": "application/json"}, b'{"a": 1}')
        self.assertEqual((status, json.loads(body)), (200, {"a": 1}))
        self.assertEqual((await http(self.port, "POST", "/api/echo", {**good, "Content-Type": "application/json"}, b"{oops"))[0], 400)


async def post(port: int, path: str, body: dict) -> tuple[int, dict]:
    status, payload = await http(port, "POST", path, {"Host": f"127.0.0.1:{port}", "X-Archway-Token": "tok",
                                                      "Content-Type": "application/json"}, json.dumps(body).encode())
    return status, json.loads(payload)


class PlayTests(HubSandbox, unittest.IsolatedAsyncioTestCase):
    """Pressing Play, through the same route the page uses."""

    async def test_progress_is_told_and_a_running_game_is_not_started_twice(self) -> None:
        started: list = []

        def start(exe, args=(), cwd="", path_prepend=()):
            started.append((os.path.basename(exe), FakeProcess()))
            return started[-1][1]

        async with FakeApServer() as room:
            self.config_.room["address"] = f"127.0.0.1:{room.port}"
            hub = Hub(self.config_, self.profiles, ap_dir=self.ap_dir, inside_archipelago=False,
                      cache_dir=os.path.join(self.dir, "cache"))
            told: list = []
            hub.publish = lambda kind, data=None: told.append((kind, data or {}))   # type: ignore[method-assign]
            server = HttpServer("tok")
            hub.register(server)
            port = await server.start()
            with mock.patch.multiple(system, start=start, gamecube_adapter_present=lambda: False):
                status, body = await post(port, "/api/games/sm64/play", {"dry_run": True})
                self.assertEqual((status, [a["kind"] for a in body["plan"]["actions"]], started), (200, ["tracker", "start"], []))
                self.assertEqual(room.received, [])                              # the room was looked at, not logged in to

                status, body = await post(port, "/api/games/sm64/play", {})
                self.assertEqual((status, body["started"], body["copied"]), (200, True, True))
                self.assertEqual(self.copied, [hub.config.room["address"]])      # not by the dry run before it
                self.assertEqual([name for name, _p in started], ["poptracker.exe", "sm64.us.f3dex2e.exe"])
                self.assertEqual([data["text"] for kind, data in told if kind == "launch"],
                                 ["checking the room", "opening the tracker", "starting the game", ""])
                for _ in range(100):                                             # Play makes the log live, as the game's slot
                    if hub.feed.wanted and room.received:
                        break
                    await asyncio.sleep(0.03)
                self.assertEqual((hub.feed.primary, room.received[0]["cmd"]), (hub.config.game("sm64")["slot"], "GetDataPackage"))
                self.assertTrue(hub.snapshot()["games"][0]["running"])

                status, body = await post(port, "/api/games/sm64/play", {})
                self.assertEqual((status, body["code"]), (409, "running"))
                self.assertEqual(len(started), 2)
                status, _body = await post(port, "/api/games/sm64/play", {"again": True})
                self.assertEqual((status, len(started)), (200, 4))

                started[1][1].done.set()                                         # the first copy exits
                await asyncio.sleep(0.2)
                self.assertTrue(hub.launcher.running("sm64"))                    # the second is still the running one
                started[3][1].done.set()
                await asyncio.sleep(0.2)
                self.assertFalse(hub.launcher.running("sm64"))
            await hub.shutdown()
            await server.stop()

    async def test_a_game_started_elsewhere_is_noticed(self) -> None:
        async with FakeApServer() as room:
            self.config_.room["address"] = f"127.0.0.1:{room.port}"
            hub = Hub(self.config_, self.profiles, ap_dir=self.ap_dir, inside_archipelago=False, cache_dir=os.path.join(self.dir, "cache"))
            self.addAsyncCleanup(hub.shutdown)
            server = HttpServer("tok")
            hub.register(server)
            port = await server.start()
            self.addAsyncCleanup(server.stop)
            name, open_now = os.path.basename(self.exe), {}
            paths = {7: os.path.join(self.dir, "elsewhere", name), 8: self.exe.upper()}
            running = lambda: [g["id"] for g in self.config_.games if hub.launcher.running(g["id"])]             # noqa: E731
            with mock.patch.multiple(system, programs=lambda: dict(open_now), program_path=lambda pid: paths.get(pid, "")):
                open_now.update({7: name, 9: "EmuHawk.exe"})                     # another copy of the game; some game in an emulator
                await hub.look_for_games()
                self.assertEqual((running(), hub.feed.wanted), ([], False))
                open_now[8] = name
                status, body = await post(port, "/api/games/sm64/play", {})      # looked for before anything is started
                self.assertEqual((status, body["code"], running()), (409, "running", ["sm64"]))
                for _ in range(100):
                    if hub.feed.wanted:
                        break
                    await asyncio.sleep(0.03)
                self.assertEqual(hub.feed.primary, "MeSM64")                      # and the log is live
                await hub.feed.disconnect()
                await hub.look_for_games()                                        # the player disconnected: it stays so
                await asyncio.sleep(0.1)
                self.assertFalse(hub.feed.wanted)
                del open_now[8]
                await hub.look_for_games()
                self.assertEqual(running(), [])

    async def test_kh2_without_its_mods_warns_once(self) -> None:
        home = os.path.join(self.dir, "openkh")
        scripts = os.path.join(home, "mod", "kh2", "scripts")
        os.makedirs(scripts)
        os.makedirs(os.path.join(home, "Apps"))
        ticked = os.path.join(home, "mods-KH2.txt")

        def tick(*names: str) -> None:
            with open(ticked, "w", encoding="utf-8") as handle:
                handle.write("\n".join(names))
        everything = ("P4_Me_room", "JaredWeakStrike/APCompanion", "TopazTK/KH2-ArchipelagoEnablersLITE", "KH2FM-Mods-Num/GoA-ROM-Edition")
        config = self.config_
        config.room["games"] = [{"id": "kh2", "profile": "kh2", "slot": "Me", "settings": {
            "mod_manager": os.path.join(home, "OpenKh.Tools.ModsManager.exe"), "patch": os.path.join(self.dir, "P4_Me_room.zip")}}]
        hub = Hub(config, self.profiles, ap_dir=self.ap_dir, inside_archipelago=False, cache_dir=os.path.join(self.dir, "cache"))
        self.addAsyncCleanup(hub.shutdown)
        open_now, told = {5: "KINGDOM HEARTS II FINAL MIX.exe"}, []
        warning = lambda: hub.game_view(config.games[0])["warning"]                                            # noqa: E731
        with mock.patch.multiple(system, programs=lambda: dict(open_now), alert=lambda title, text: told.append(text)):
            await hub.look_for_games()                                   # no list to read: nothing can be told
            self.assertEqual((warning(), told), ("", []))
            tick()
            await hub.look_for_games()
            await hub.look_for_games()
            self.assertIn("this room's seed, APCompanion, KH2-ArchipelagoEnablers, GoA-ROM-Edition", warning())
            self.assertEqual(len(told), 1)
            self.assertIn("Kingdom Hearts 2 is running without", told[0])
            tick(*everything)
            await hub.look_for_games()
            self.assertIn("not built", warning())
            with open(os.path.join(scripts, "F266B00B GoA ROM.lua"), "w", encoding="utf-8"):
                pass
            await hub.look_for_games()
            self.assertEqual(warning(), "")
            tick("P4_Me_other", *everything[1:])                         # another room's seed
            config.games[0]["settings"]["mod_manager"] = os.path.join(home, "Apps", "OpenKh.Tools.ModsManager.exe")
            open_now.clear()
            await hub.look_for_games()                                   # not running: nothing to warn about
            self.assertEqual(warning(), "")
            open_now[6] = "KINGDOM HEARTS II FINAL MIX.exe"
            await hub.look_for_games()
            self.assertTrue(warning().startswith("Switched off: this room's seed. Close the game"))
            self.assertEqual(len(told), 2)
            config.games[0]["settings"]["patch"] = ""                    # no seed file known: only the others count
            await hub.look_for_games()
            self.assertEqual(warning(), "")

    def test_the_program_of_each_game(self) -> None:
        def program(profile: str, **settings) -> str:
            return self.launcher._program({"profile": profile, "settings": settings})
        self.assertEqual([program(name) for name in ("skul", "tboir", "kh2", "sotn", "metroidprime", "ap_patch")],
                         ["Skul.exe", "isaac-ng.exe", "KINGDOM HEARTS II FINAL MIX.exe", "", "", ""])
        self.assertEqual(program("monster_sanctuary", game_exe=self.exe), self.exe)

    def test_a_game_in_two_rooms_counts_once(self) -> None:
        other = self.config_.add_room(url="")
        other["games"] = [{"id": "again", "profile": "tboir", "slot": "Me", "settings": {}}]
        first = [g for room in self.config_.rooms for g in room["games"] if g["id"] == "isaac"]
        self.assertEqual(self.launcher.notice({5: "isaac-ng.exe"}, first), first)
        self.assertEqual(self.launcher.notice({5: "isaac-ng.exe"}, other["games"]), [])

    @unittest.skipUnless(system.IS_WINDOWS, "asks Windows")
    def test_windows_tells_what_is_running(self) -> None:
        with mock.patch.object(system, "programs", REAL_PROGRAMS):
            self.assertEqual(system.programs()[os.getpid()].lower(), os.path.basename(system.program_path(os.getpid())).lower())

    async def test_browse_and_a_second_start_are_served(self) -> None:
        hub = Hub(self.config_, self.profiles, ap_dir=self.ap_dir, inside_archipelago=False,
                  cache_dir=os.path.join(self.dir, "cache"))
        server = HttpServer("tok")
        hub.register(server)
        port = await server.start()
        asked: list = []

        def pick_path(kind, title, start, pattern):
            asked.append((kind, title, start, pattern))
            return self.exe if kind == "file" else None

        with mock.patch.object(system, "pick_path", pick_path):
            status, body = await post(port, "/api/pick", {"kind": "file", "title": "Game executable", "start": "", "pattern": "*.exe"})
            self.assertEqual((status, body), (200, {"path": self.exe, "supported": True}))
            status, body = await post(port, "/api/pick", {"kind": "folder"})
            self.assertEqual(body, {"path": "", "supported": False})             # no dialog here: the box is typed in
        self.assertEqual(asked[0], ("file", "Game executable", "", "*.exe"))

        # a second start of Archway: finds this copy through its note, and no second copy is needed
        note = app_module.instance_file(os.path.join(self.dir, "cache"), self.config_.path)
        self.assertNotEqual(note, app_module.instance_file(os.path.join(self.dir, "cache"), self.config_.path + ".other"))
        self.assertIsNone(await asyncio.to_thread(app_module.hand_over, note, False))       # no note yet
        app_module._note_instance(note, port, "tok")
        hub.last_subscriber_gone = 0.0
        opened: list = []
        with mock.patch.multiple(system, raise_window=lambda *_a: False,
                                 open_window=lambda url: opened.append(url) or "app"):
            url = await asyncio.to_thread(app_module.hand_over, note, True)
        self.assertEqual(url, f"http://127.0.0.1:{port}/?t=tok")
        self.assertEqual(opened, [url])                                          # no page was open: a window onto this copy
        self.assertGreater(hub.last_subscriber_gone, 0.0)                        # and it waits for that window
        app_module._note_instance(note, closed_port(), "tok")                    # a note left behind by a copy that is gone
        self.assertIsNone(await asyncio.to_thread(app_module.hand_over, note, False))
        app_module._forget_instance(note)
        self.assertFalse(os.path.exists(note))
        await hub.shutdown()
        await server.stop()

    async def test_shortcut_starts_archway_the_way_it_is_running(self) -> None:
        inside = Hub(self.config_, self.profiles, ap_dir=self.ap_dir, inside_archipelago=True,
                     cache_dir=os.path.join(self.dir, "cache"), restart_args=("--config", "elsewhere.json"))
        self.assertEqual(inside.shortcut_command(),
                         (inside.launcher.ap_launcher, ["Archway", "--", "--config", "elsewhere.json"], self.ap_dir))
        alone = Hub(self.config_, self.profiles, ap_dir=self.ap_dir, inside_archipelago=False,
                    cache_dir=os.path.join(self.dir, "cache"))
        _program, arguments, start_in = alone.shortcut_command()
        self.assertEqual(arguments, ["-m", "archway"])
        self.assertTrue(os.path.isdir(os.path.join(start_in, "archway")))
        with mock.patch.object(sys, "frozen", True, create=True):                # Archway.exe starts itself
            self.assertEqual(alone.shortcut_command(), (sys.executable, [], os.path.dirname(sys.executable)))
        made: list = []
        with mock.patch.object(system, "create_shortcut", lambda *args: made.append(args) or "Archway.lnk"):
            self.assertEqual(alone.make_shortcut(), "Archway.lnk")
        name, _target, _arguments, _start_in, icon, _about, _folder = made[0]
        self.assertEqual(name, "Archway")
        with open(icon, "rb") as handle:
            self.assertEqual(handle.read(6), b"\x00\x00\x01\x00\x09\x00")       # an .ico holding nine pictures


class QuietSite(mock_site.Handler):
    def log_message(self, fmt, *args) -> None:               # the stand-in site need not narrate the tests
        pass


class HubTests(Sandbox, unittest.IsolatedAsyncioTestCase):
    def site(self, live: int, dead: int) -> str:
        mock_site.LIVE_PORT, mock_site.DEAD_PORT = live, dead
        mock_site.state.clear()
        site = HTTPServer(("127.0.0.1", 0), QuietSite)
        threading.Thread(target=site.serve_forever, daemon=True).start()
        self.addCleanup(site.server_close)
        self.addCleanup(site.shutdown)
        return f"http://127.0.0.1:{site.server_address[1]}/room/"

    def hub(self, address: str, **room) -> Hub:
        config = self.config(room={"address": address, **room},
                             games=[{"profile": "ap_component", "slot": "Ann", "controller": "pad", "settings": {"component": "Text Client"}}])
        hub = Hub(config, self.profiles, ap_dir=self.ap_dir, inside_archipelago=False,
                  cache_dir=os.path.join(self.dir, "cache"), wake_seconds=1)
        self.messages: list = []
        hub.publish = lambda kind, data=None: self.messages.append((kind, data or {}))   # type: ignore[method-assign]
        hub.feed.publish = hub.publish
        return hub

    async def test_room_check_learns_the_multiworld_and_notices_a_stranger(self) -> None:
        async with FakeApServer(seed="mine") as server:
            hub = self.hub(f"127.0.0.1:{server.port}")
            view = await hub.room_check()
            self.assertEqual((view["state"], view["knows_seed"]), ("ok", True))
            self.assertEqual(Config(hub.config.path).load().room["seed"], "mine")      # saved
            self.assertEqual(server.received, [])                                        # nobody logged in
        async with FakeApServer(seed="someone-else") as other:
            hub.config.room["address"] = f"127.0.0.1:{other.port}"
            view = await hub.room_check()
            self.assertEqual(view["state"], "other-room")
            self.assertIn("different multiworld", view["detail"])

    async def test_a_sleeping_room_is_left_asleep_until_the_player_wants_it(self) -> None:
        async with FakeApServer() as server:
            dead = closed_port()
            hub = self.hub(f"127.0.0.1:{dead}", url=self.site(server.port, dead) + "SLEEPxxxxx", seed="seed-123")
            view = await hub.room_check(find=False)                              # what happens when Archway opens
            self.assertEqual(view["state"], "asleep")
            self.assertFalse(mock_site.state["SLEEPxxxxx"]["woken"])
            hub.wake_seconds, hub.poll_seconds = 20, 0.1
            view = await hub.room_check(find=True)                               # what Play does
            self.assertEqual((view["state"], view["address"]), ("ok", f"127.0.0.1:{server.port}"))
            self.assertTrue(mock_site.state["SLEEPxxxxx"]["woken"])
            self.assertEqual(Config(hub.config.path).load().room["address"], f"127.0.0.1:{server.port}")

    async def test_a_moved_room_is_followed_without_waking_anything(self) -> None:
        async with FakeApServer() as server:
            dead = closed_port()
            hub = self.hub(f"127.0.0.1:{dead}", url=self.site(server.port, dead) + "UPxxxxxxxx", seed="seed-123")
            view = await hub.room_check(find=False)
            self.assertEqual((view["state"], view["address"]), ("ok", f"127.0.0.1:{server.port}"))
            self.assertFalse(mock_site.state["UPxxxxxxxx"]["woken"])

    async def test_a_mistyped_port_changes_nothing(self) -> None:
        from archway.httpd import HttpError
        async with FakeApServer() as server:
            hub = self.hub(f"127.0.0.1:{server.port}")
            await hub.room_check()
            for text in ("abc", str(closed_port())):
                with self.assertRaises(HttpError):
                    await hub.room_set(text)
            self.assertEqual(hub.config.room["address"], f"127.0.0.1:{server.port}")
            self.assertEqual(hub.room["state"], "ok")

    async def test_feed_follows_the_room_and_sends_commands(self) -> None:
        async with FakeApServer() as server:
            hub = self.hub(f"127.0.0.1:{server.port}")
            await hub.feed_connect()
            for _ in range(50):
                if hub.feed.view()["state"] == "connected":
                    break
                await asyncio.sleep(0.05)
            self.assertEqual(hub.feed.view()["state"], "connected")
            self.assertEqual(hub.feed.item_names("Ann"), ["Shield", "Sword", "Trap Door"])
            await hub.feed_say("Ann", "!hint Sword")
            await asyncio.sleep(0.2)
            self.assertEqual(hub.feed.entries[-1]["message"], "!hint Sword")
            self.assertEqual(hub.snapshot()["items"]["Ann"]["count"], 1)
            await hub.shutdown()
            self.assertIn({"cmd": "Say", "text": "!hint Sword"}, server.received)

    async def test_snapshot_describes_each_game(self) -> None:
        hub = self.hub(f"127.0.0.1:{closed_port()}")
        game = hub.snapshot()["games"][0]
        self.assertEqual((game["slot"], game["problems"], game["tracker"]["kind"]), ("Ann", [], "none"))
        self.assertEqual(game["controller"]["resolved"], "pad")


if __name__ == "__main__":
    unittest.main()
