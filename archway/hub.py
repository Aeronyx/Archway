"""The hub: Archway's state, and the API the launcher page talks to.

Everything the page shows comes from snapshot(); everything that changes is
pushed to the page as an event over /api/events. The page never decides what
to start: it names a game, and the hub plans the launch from the game's profile.
"""
from __future__ import annotations

import asyncio
import logging
import os
import pkgutil
import sys
import time
import uuid
from typing import Any, Optional

from . import __version__, room as roomlib, system
from .apclient import DataPackage
from .config import Config, ConfigError
from .feed import FeedError, FeedService
from .httpd import EventStream, HttpError, HttpServer, Request, Response, json_response
from .launch import LaunchError, Launcher, expand, set_patch_server
from .profiles import Profiles

log = logging.getLogger("archway")

UI_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
}
ROOM_FRESH_SECONDS = 20.0
ROOM_OK = (roomlib.OK, roomlib.OK_UNVERIFIED)
SHORTCUT_ABOUT = "One window for your Archipelago multiworld"


class Hub:
    def __init__(self, config: Config, profiles: Profiles, *, ap_dir: str, inside_archipelago: bool,
                 cache_dir: str, shared_datapackage_dir: str = "", wake_seconds: float = 50.0,
                 restart_args: tuple = ()) -> None:
        self.config = config
        self.profiles = profiles
        self.ap_dir = ap_dir
        self.inside_archipelago = inside_archipelago
        self.wake_seconds = wake_seconds
        self.poll_seconds = 2.5                       # how often a waking room is looked for
        self.restart_args = tuple(restart_args)       # what a shortcut must pass to start Archway this same way
        self.stop = asyncio.Event()

        self.subscribers: set = set()
        self.had_subscriber = False
        self.last_subscriber_gone = time.monotonic()

        self.launcher = Launcher(config, profiles, ap_dir=ap_dir, inside_archipelago=inside_archipelago,
                                 on_change=self._publish_games)
        self.datapackage = DataPackage(os.path.join(cache_dir, "datapackage"), [shared_datapackage_dir])
        self.feed = FeedService(datapackage=self.datapackage, publish=self.publish,
                                client_uuid=self._client_uuid(cache_dir), my_slots=config.slot_names)

        self.room = {"state": "unknown", "detail": "", "checked_at": 0.0, "busy": False}
        self._room_lock = asyncio.Lock()
        self.adapter: Optional[bool] = None
        self._adapter_checked = 0.0
        self._tasks: set = set()
        self._launching: dict[str, str] = {}          # game id -> what is happening right now
        self._clients: Optional[list[str]] = None

    # ------------------------------------------------------------------ small helpers
    @staticmethod
    def _client_uuid(cache_dir: str) -> str:
        path = os.path.join(cache_dir, "client-id.txt")
        try:
            with open(path, "r", encoding="ascii") as handle:
                value = handle.read().strip()
            if value:
                return value
        except OSError:
            pass
        value = uuid.uuid4().hex
        try:
            os.makedirs(cache_dir, exist_ok=True)
            with open(path, "w", encoding="ascii") as handle:
                handle.write(value)
        except OSError:
            pass
        return value

    def _spawn(self, coroutine: Any) -> None:
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def publish(self, kind: str, data: Optional[dict] = None) -> None:
        message = {"type": kind, **(data or {})}
        for queue in list(self.subscribers):
            if queue.qsize() < 2000:
                queue.put_nowait(message)

    def _save(self) -> None:
        try:
            self.config.save()
        except OSError as exc:
            raise HttpError(500, f"could not save the settings: {exc}") from exc

    # ------------------------------------------------------------------ what the page sees
    def room_view(self) -> dict:
        room = self.config.room
        return {
            "address": room.get("address", ""), "url": room.get("url", ""),
            "has_password": bool(room.get("password")), "knows_seed": bool(room.get("seed")),
            "state": self.room["state"], "detail": self.room["detail"],
            "checked_at": self.room["checked_at"], "busy": self.room["busy"],
        }

    def game_view(self, game: dict) -> dict:
        profile = self.profiles.get(game.get("profile", ""))
        view: dict[str, Any] = {
            "id": game["id"], "slot": game["slot"], "profile": game.get("profile", ""),
            "name": profile["name"] if profile else game.get("profile", ""),
            "problems": self.launcher.problems(game, profile),
            "running": self.launcher.running(game["id"]),
            "starting": self._launching.get(game["id"], ""),
            "settings": game.get("settings", {}),
            "settings_schema": profile.get("settings", {}) if profile else {},
            "tracker": {"kind": "none"},
            "controller": {"value": "", "resolved": "", "options": []},
        }
        if not profile:
            return view
        tracker = profile.get("tracker") or {}
        if tracker.get("kind") == "poptracker":
            try:
                pack = expand(str(tracker.get("pack", "")), self.launcher.values(game, profile, "", ""))
            except LaunchError:
                pack = ""
            if pack:
                view["tracker"] = {"kind": "poptracker", "enabled": bool(game.get("tracker", True))}
        elif tracker.get("kind") == "builtin":
            view["tracker"] = {"kind": "builtin", "label": tracker.get("label", "Built into the client")}
        options = self.launcher.controller_options(profile)
        value = game.get("controller") or "auto"
        if value not in [o["id"] for o in options]:
            value = options[0]["id"] if options else ""
        resolved = self.launcher.resolve_controller(game, profile, self.adapter)
        view["controller"] = {
            "value": value, "resolved": resolved, "options": options,
            "resolved_label": profile.get("controllers", {}).get(resolved, {}).get("label", ""),
        }
        return view

    def snapshot(self) -> dict:
        return {
            "app": {"version": __version__, "inside_archipelago": self.inside_archipelago,
                    "config_path": self.config.path, "archipelago_dir": self.ap_dir,
                    "platform": "windows" if system.IS_WINDOWS else "other",
                    "pages_open": len(self.subscribers),
                    "can_browse": system.IS_WINDOWS or self.inside_archipelago,
                    "can_shortcut": system.IS_WINDOWS,
                    "clients": self.archipelago_clients(),
                    "profile_problems": self.profiles.problems},
            "room": self.room_view(),
            "devices": {"gamecube_adapter": self.adapter},
            "games": [self.game_view(g) for g in self.config.games],
            "profiles": self.profiles.summary(),
            "feed": self.feed.view(),
            "entries": list(self.feed.entries)[-250:],
            "hints": self.feed.hints,
            "items": self.feed.items,
            "settings": {"feed": self.config.data["feed"], "tools": self.config.tools},
        }

    def _publish_games(self) -> None:
        self.publish("games", {"games": [self.game_view(g) for g in self.config.games]})

    def archipelago_clients(self) -> list[str]:
        """The clients this Archipelago install lists in its launcher, for the generic profile's name box."""
        if self._clients is None:
            self._clients = []
            if self.inside_archipelago:
                try:
                    from worlds.LauncherComponents import Type, components  # type: ignore
                    names = {c.display_name for c in components if getattr(c, "type", None) == Type.CLIENT}
                    self._clients = sorted(names, key=str.lower)
                except Exception:
                    pass
        return self._clients

    # ------------------------------------------------------------------ a shortcut to Archway
    def shortcut_command(self) -> tuple[str, list[str], str]:
        """(program, arguments, folder to start in) that starts Archway the way it is running now."""
        extra = list(self.restart_args)
        if self.inside_archipelago:
            return self.launcher.ap_launcher, ["Archway", *(["--", *extra] if extra else [])], self.ap_dir
        program = sys.executable
        windowless = os.path.join(os.path.dirname(program), "pythonw.exe")
        if system.IS_WINDOWS and os.path.isfile(windowless):
            program = windowless                       # no console window behind the launcher
        package_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return program, ["-m", "archway", *extra], package_parent

    def make_shortcut(self, folder: str = "") -> str:
        program, arguments, start_in = self.shortcut_command()
        icon = ""
        data = pkgutil.get_data(__package__, "data/icon.ico")
        if data:                                       # a shortcut needs its icon as a real file
            icon = os.path.join(os.path.dirname(self.config.path), "archway.ico")
            try:
                current = b""
                if os.path.isfile(icon):
                    with open(icon, "rb") as handle:
                        current = handle.read()
                if current != data:
                    os.makedirs(os.path.dirname(icon), exist_ok=True)
                    with open(icon, "wb") as handle:
                        handle.write(data)
            except OSError:
                icon = ""
        return system.create_shortcut("Archway", program, arguments, start_in, icon, SHORTCUT_ABOUT, folder)

    def _publish_room(self) -> None:
        self.publish("room", {"room": self.room_view()})

    # ------------------------------------------------------------------ the room
    def _set_room(self, state: str, detail: str = "", busy: bool = False) -> None:
        self.room.update({"state": state, "detail": detail, "busy": busy})
        if not busy:
            self.room["checked_at"] = time.time()
        self._publish_room()

    async def _room_progress(self, stage: str, text: str) -> None:
        self._set_room("waking" if stage == "waking" else "finding", text, busy=True)

    def _room_ok(self, result: "roomlib.Probe", outcome: str, note: str = "") -> None:
        if result.seed and not self.config.room.get("seed"):
            self.config.room["seed"] = result.seed          # remember which multiworld this is
            try:
                self.config.save()
            except OSError:
                pass
        detail = "Up" if outcome == roomlib.OK else "Up (could not confirm it is your multiworld)"
        self._set_room(outcome, note or detail)

    async def _adopt_address(self, address: str) -> None:
        """A new address is the truth from now on: save it and tell everything that keeps a copy."""
        room = self.config.room
        if room.get("address") == address:
            return
        log.info("room address: %s -> %s", room.get("address") or "(none)", address)
        room["address"] = address
        self._save()
        for game in self.config.games:                       # patch files carry their own copy of the address
            profile = self.profiles.get(game.get("profile", ""))
            if not profile or profile["address"].get("via") != "patch":
                continue
            try:
                patch = expand(str(profile["address"].get("file", "")),
                               self.launcher.values(game, profile, address, ""))
                if patch and os.path.isfile(patch):
                    await asyncio.to_thread(set_patch_server, patch, address)
            except Exception as exc:                          # never let one stale patch file block the rest
                log.warning("could not update the patch file of %s: %s", game["id"], exc)
        await self.feed.set_address(address, room.get("password", ""))

    async def room_check(self, find: bool = True) -> dict:
        """Check the saved address. If it fails and the room page is known, look the room up and wake it."""
        async with self._room_lock:
            room = self.config.room
            address = room.get("address", "")
            expected = room.get("seed", "")
            urls = roomlib.parse_room_url(room.get("url", ""))
            self._set_room("checking", f"Checking {address}" if address else "Looking for the room", busy=True)

            result = await roomlib.probe(address) if address else roomlib.Probe(address="", why="no address saved")
            outcome = roomlib.verdict(result, expected)
            if outcome in ROOM_OK:
                self._room_ok(result, outcome)
                return self.room_view()

            host = (roomlib.split_address(address) or ("archipelago.gg", 0))[0]
            if find and urls:
                found = await roomlib.find_room(urls, ap_host=host, expected_seed=expected, known_bad=address,
                                                wake_seconds=self.wake_seconds, poll_seconds=self.poll_seconds,
                                                progress=self._room_progress)
                if found:
                    await self._adopt_address(found.address)
                    note = "Awake" if found.woken else ""
                    if address and found.address != address:
                        note = f"Moved to {found.address}"
                    self._room_ok(found.probe, roomlib.verdict(found.probe, expected), note)
                    return self.room_view()
            elif urls:
                # Only looking: ask the site where the room is, but leave a sleeping room asleep.
                found, status = await roomlib.locate(urls, ap_host=host, expected_seed=expected, known_bad=address)
                if found:
                    await self._adopt_address(found.address)
                    note = f"Moved to {found.address}" if address else ""
                    self._room_ok(found.probe, roomlib.verdict(found.probe, expected), note)
                    return self.room_view()
                if status.answered:
                    self._set_room(roomlib.ASLEEP, "Asleep. Play wakes it.")
                    return self.room_view()

            if outcome == roomlib.OTHER_ROOM:
                detail = f"{address} now belongs to a different multiworld"
            elif not address:
                detail = "No room address yet"
            else:
                detail = f"No answer at {address} ({result.why})"
            if urls and find:
                detail += "; the room page did not help either"
            elif urls:
                detail += "; the Archipelago site did not answer either"
            self._set_room(outcome, detail)
            return self.room_view()

    async def room_set(self, text: str, force: bool = False) -> dict:
        """The player typed a port, an address, or pasted the room page link."""
        room = self.config.room
        urls = roomlib.parse_room_url(text)
        if urls:
            async with self._room_lock:
                self._set_room("finding", "Looking the room up", busy=True)
                host = (roomlib.split_address(room.get("address", "")) or (urls.host, 0))[0]
                found = await roomlib.find_room(urls, ap_host=host, expected_seed="",
                                                wake_seconds=self.wake_seconds, poll_seconds=self.poll_seconds,
                                                progress=self._room_progress)
                if not found:
                    self._set_room(self.room["state"] if room.get("address") else roomlib.UNREACHABLE,
                                   "No room found through that link")
                    raise HttpError(409, "No room found through that link. It was not saved.", "room")
                if room.get("url") != urls.page:
                    room["seed"] = ""                         # a different room page: learn its multiworld afresh
                room["url"] = urls.page
                self._save()
                await self._adopt_address(found.address)
                self._room_ok(found.probe, roomlib.verdict(found.probe, room.get("seed", "")))
                return self.room_view()

        host = (roomlib.split_address(room.get("address", "")) or ("archipelago.gg", 0))[0]
        address = roomlib.parse_address_input(text, host)
        if not address:
            raise HttpError(400, "That is not a port, an address or a room link.", "input")
        async with self._room_lock:
            if force:
                await self._adopt_address(address)
                self._set_room("unknown", "Saved without testing")
                return self.room_view()
            before = dict(self.room)                         # a mistyped address says nothing about the saved one
            self._set_room("checking", f"Testing {address}", busy=True)
            result = await roomlib.probe(address)
            outcome = roomlib.verdict(result, room.get("seed", ""))
            if outcome in (roomlib.UNREACHABLE, roomlib.OTHER_ROOM):
                self.room.update(before)
                self._publish_room()
                if outcome == roomlib.UNREACHABLE:
                    raise HttpError(409, f"No answer at {address} ({result.why}).", "room")
                raise HttpError(409, f"{address} belongs to a different multiworld.", "room")
            await self._adopt_address(address)
            self._room_ok(result, outcome)
            return self.room_view()

    async def ensure_room(self) -> None:
        """Before anything connects: make sure the saved address is the room, finding it if need be."""
        fresh = time.time() - self.room["checked_at"] < ROOM_FRESH_SECONDS
        if fresh and self.room["state"] in ROOM_OK:
            return
        view = await self.room_check(find=True)
        if view["state"] not in ROOM_OK:
            raise HttpError(409, view["detail"] or "The room could not be reached", "room")

    async def refresh_devices(self, max_age: float = 0.0) -> None:
        if max_age and time.monotonic() - self._adapter_checked < max_age:
            return
        self._adapter_checked = time.monotonic()
        present = await asyncio.to_thread(system.gamecube_adapter_present)
        if present != self.adapter:
            self.adapter = present
            self.publish("devices", {"devices": {"gamecube_adapter": present}})
            self._publish_games()

    # ------------------------------------------------------------------ lifecycle
    async def startup(self) -> None:
        """First look at the world. The room is only probed, never woken, until the player wants to play."""
        self._spawn(self.refresh_devices())
        if self.config.room.get("address") or self.config.room.get("url"):
            self._spawn(self.room_check(find=False))
        if self.config.data["feed"].get("auto_connect") and self.config.games:
            self._spawn(self._auto_feed())

    async def _auto_feed(self) -> None:
        try:
            await self.feed_connect()
        except HttpError as exc:
            self.publish("toast", {"level": "warn", "text": f"Feed not connected: {exc.message}"})

    def idle(self, seconds: float) -> bool:
        """True once the page has been closed for a while and nothing needs tidying up."""
        if self.subscribers or self.launcher.busy:
            return False
        if not self.had_subscriber:
            return time.monotonic() - self.last_subscriber_gone > max(seconds, 180)
        return time.monotonic() - self.last_subscriber_gone > seconds

    async def shutdown(self) -> None:
        await self.feed.shutdown()
        self.launcher.shutdown()
        for task in list(self._tasks):
            task.cancel()

    # ------------------------------------------------------------------ feed
    def _feed_slots(self, first: str = "") -> list[str]:
        names = self.config.slot_names()
        if first in names:
            names.remove(first)
            names.insert(0, first)
        return names if self.config.data["feed"].get("slots") == "all" else names[:1]

    async def feed_connect(self, first: str = "") -> dict:
        names = self._feed_slots(first)
        if not names:
            raise HttpError(409, "Add a slot first.", "setup")
        await self.ensure_room()
        try:
            await self.feed.connect(self.config.room["address"], self.config.room.get("password", ""), names)
        except FeedError as exc:
            raise HttpError(409, str(exc), "feed") from exc
        return self.feed.view()

    async def feed_say(self, slot: str, text: str) -> dict:
        if slot not in self.config.slot_names():
            raise HttpError(400, "That is not one of your slots.", "input")
        await self.ensure_room()
        try:
            how = await self.feed.say(slot, text, self.config.room["address"], self.config.room.get("password", ""))
        except FeedError as exc:
            raise HttpError(409, str(exc), "feed") from exc
        except Exception as exc:
            raise HttpError(409, f"Could not send: {exc}", "feed") from exc
        return {"sent": how}

    # ------------------------------------------------------------------ routes
    def register(self, server: HttpServer) -> None:
        def game_or_404(request: Request) -> dict:
            game = self.config.game(request.params[0])
            if not game:
                raise HttpError(404, "no such game")
            return game

        async def static(request: Request) -> Response:
            name, content_type = UI_FILES[request.path]
            data = pkgutil.get_data(__package__, f"data/ui/{name}")
            if data is None:
                raise HttpError(404, "missing page file")
            return Response(data, 200, content_type)

        async def state(_request: Request) -> Response:
            return json_response(self.snapshot())

        async def events(_request: Request) -> EventStream:
            async def feed(send: Any) -> None:
                queue: asyncio.Queue = asyncio.Queue()
                self.subscribers.add(queue)
                self.had_subscriber = True
                try:
                    await send({"type": "hello", "state": self.snapshot()})
                    while not self.stop.is_set():
                        try:
                            message = await asyncio.wait_for(queue.get(), 15)
                        except asyncio.TimeoutError:
                            message = None
                        await send(message)
                finally:
                    self.subscribers.discard(queue)
                    self.last_subscriber_gone = time.monotonic()
            return EventStream(feed)

        async def room_check(request: Request) -> Response:
            return json_response(await self.room_check(find=bool(request.json().get("find", True))))

        async def room_set(request: Request) -> Response:
            body = request.json()
            return json_response(await self.room_set(str(body.get("text", "")), bool(body.get("force"))))

        async def room_password(request: Request) -> Response:
            self.config.room["password"] = str(request.json().get("password", ""))
            self._save()
            self._publish_room()
            return json_response(self.room_view())

        async def room_players(_request: Request) -> Response:
            urls = roomlib.parse_room_url(self.config.room.get("url", ""))
            if not urls:
                raise HttpError(409, "Save the room link first.", "setup")
            status = await roomlib.site_status(urls)
            if not status.answered:
                raise HttpError(409, "The Archipelago site did not answer.", "room")
            mine = self.config.slot_names()
            return json_response({"players": [
                {"slot": name, "game": game, "profile": self.profiles.match(game) or "", "added": name in mine}
                for name, game in status.players]})

        async def game_add(request: Request) -> Response:
            body = request.json()
            profile, slot = str(body.get("profile", "")), str(body.get("slot", "")).strip()
            if not self.profiles.get(profile) or not slot:
                raise HttpError(400, "Give the slot name.", "input")
            game = self.config.add_game(profile, slot)
            self._save()
            self._publish_games()
            return json_response(self.game_view(game))

        async def game_remove(request: Request) -> Response:
            game = game_or_404(request)
            self.config.remove_game(game["id"])
            self._save()
            self._publish_games()
            return json_response({"removed": game["id"]})

        async def game_options(request: Request) -> Response:
            game, body = game_or_404(request), request.json()
            if "tracker" in body:
                game["tracker"] = bool(body["tracker"])
            if "controller" in body:
                game["controller"] = str(body["controller"])
            if "slot" in body and str(body["slot"]).strip():
                game["slot"] = str(body["slot"]).strip()
            if isinstance(body.get("settings"), dict):
                profile = self.profiles.get(game.get("profile", "")) or {}
                for name in profile.get("settings", {}):
                    if name in body["settings"]:
                        game.setdefault("settings", {})[name] = str(body["settings"][name]).strip().strip('"')
            self._save()
            self._publish_games()
            return json_response(self.game_view(game))

        async def make_plan(game: dict, tracker_only: bool) -> Any:
            room = self.config.room
            return await asyncio.to_thread(self.launcher.plan, game, room.get("address", ""),
                                           room.get("password", ""), adapter_present=self.adapter,
                                           tracker_only=tracker_only)

        async def game_play(request: Request) -> Response:
            game, body = game_or_404(request), request.json()
            tracker_only = bool(body.get("tracker_only"))
            if body.get("dry_run"):
                return json_response({"plan": (await make_plan(game, tracker_only)).as_dict()})
            key = game["id"] + (":tracker" if tracker_only else "")
            if key in self._launching:
                raise HttpError(409, "That is already starting.", "busy")
            if not tracker_only and self.launcher.running(game["id"]) and not body.get("again"):
                raise HttpError(409, "That game is already running.", "running")

            def tell(text: str) -> None:
                self._launching[key] = text
                if not tracker_only:
                    self.publish("launch", {"game": game["id"], "text": text})

            tell("checking the room")
            try:
                await asyncio.gather(self.ensure_room(), self.refresh_devices(max_age=20))
                plan = await make_plan(game, tracker_only)
                if plan.problems:
                    raise HttpError(409, "; ".join(plan.problems), "problems")
                try:
                    await self.launcher.execute(plan, progress=tell)
                except LaunchError as exc:
                    raise HttpError(409, str(exc), "launch") from exc
            finally:
                del self._launching[key]
                if not tracker_only:
                    self.publish("launch", {"game": game["id"], "text": ""})
                    self._publish_games()
            return json_response({"started": True, "plan": plan.as_dict()})

        async def app_show(_request: Request) -> Response:
            """A second start of Archway asks the running one how to show itself."""
            self.last_subscriber_gone = time.monotonic()        # give the window it opens time to connect
            return json_response({"app": "archway", "version": __version__, "pages_open": len(self.subscribers)})

        async def app_shortcut(_request: Request) -> Response:
            try:
                path = await asyncio.to_thread(self.make_shortcut)
            except OSError as exc:
                raise HttpError(409, f"Could not make the shortcut: {exc}", "shortcut") from exc
            return json_response({"path": path})

        async def pick(request: Request) -> Response:
            body = request.json()
            path = await asyncio.to_thread(system.pick_path, str(body.get("kind", "file")),
                                           str(body.get("title", ""))[:120], str(body.get("start", "")),
                                           str(body.get("pattern", ""))[:120])
            return json_response({"path": path or "", "supported": path is not None})

        async def feed_connect(request: Request) -> Response:
            return json_response(await self.feed_connect(str(request.json().get("slot", ""))))

        async def feed_disconnect(_request: Request) -> Response:
            await self.feed.disconnect()
            return json_response(self.feed.view())

        async def feed_say(request: Request) -> Response:
            body = request.json()
            return json_response(await self.feed_say(str(body.get("slot", "")), str(body.get("text", ""))))

        async def hint_request(request: Request) -> Response:
            body = request.json()
            item = str(body.get("item", "")).strip()
            if not item:
                raise HttpError(400, "Name the item.", "input")
            return json_response(await self.feed_say(str(body.get("slot", "")), f"!hint {item}"))

        async def item_names(request: Request) -> Response:
            return json_response({"items": self.feed.item_names(request.query.get("slot", ""))})

        async def settings_set(request: Request) -> Response:
            body = request.json()
            if isinstance(body.get("feed"), dict):
                feed = self.config.data["feed"]
                if "auto_connect" in body["feed"]:
                    feed["auto_connect"] = bool(body["feed"]["auto_connect"])
                if body["feed"].get("slots") in ("first", "all"):
                    feed["slots"] = body["feed"]["slots"]
            if isinstance(body.get("tools"), dict):
                for name in ("delfinovin", "poptracker"):
                    if name in body["tools"]:
                        self.config.tools[name] = str(body["tools"][name]).strip().strip('"')
            self._save()
            self.publish("settings", {"settings": {"feed": self.config.data["feed"], "tools": self.config.tools}})
            self._publish_games()
            return json_response({"saved": True})

        async def config_get(_request: Request) -> Response:
            return json_response({"config": self.config.data, "path": self.config.path})

        async def config_set(request: Request) -> Response:
            try:
                self.config.replace(request.json().get("config"))
            except ConfigError as exc:
                raise HttpError(400, str(exc), "input") from exc
            self._save()
            self.publish("hello", {"state": self.snapshot()})
            return json_response({"saved": True})

        for path in UI_FILES:
            server.add("GET", path.replace(".", r"\."), static)
        server.add("GET", "/api/state", state)
        server.add("GET", "/api/events", events)
        server.add("POST", "/api/room/check", room_check)
        server.add("POST", "/api/room/set", room_set)
        server.add("POST", "/api/room/password", room_password)
        server.add("POST", "/api/room/players", room_players)
        server.add("POST", "/api/games", game_add)
        server.add("POST", r"/api/games/([a-z0-9\-]+)/remove", game_remove)
        server.add("POST", r"/api/games/([a-z0-9\-]+)/options", game_options)
        server.add("POST", r"/api/games/([a-z0-9\-]+)/play", game_play)
        server.add("POST", "/api/app/show", app_show)
        server.add("POST", "/api/app/shortcut", app_shortcut)
        server.add("POST", "/api/pick", pick)
        server.add("POST", "/api/feed/connect", feed_connect)
        server.add("POST", "/api/feed/disconnect", feed_disconnect)
        server.add("POST", "/api/feed/say", feed_say)
        server.add("POST", "/api/hints/request", hint_request)
        server.add("GET", "/api/items", item_names)
        server.add("POST", "/api/settings", settings_set)
        server.add("GET", "/api/config", config_get)
        server.add("POST", "/api/config", config_set)
