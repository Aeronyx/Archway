"""The hub: Archway's state, and the API the launcher page talks to.

Everything the page shows comes from snapshot(); everything that changes is
pushed to the page as an event over /api/events. The page never decides what
to start: it names a game, and the hub plans the launch from the game's profile.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import os
import pkgutil
import re
import sys
import time
import uuid
import zlib
from collections import Counter
from typing import Any, Optional

from . import __version__, art, multidata, patches, room as roomlib, setup, steam, system, update, yamls, yamltext
from .apclient import DataPackage
from .config import Config, ConfigError
from .feed import FeedError, FeedService
from .helper import Helper
from .history import History
from .host import Host
from .installs import Installs
from .httpd import EventStream, HttpError, HttpServer, Request, Response, json_response
from .items import ItemBook, listing, settings
from .launch import LaunchError, Launcher, expand, set_patch_server
from .library import Library, LibraryProblem
from .players import owners
from .profiles import Profiles
from .sitelog import SiteLog
from .tracker import SOURCE as TRACKER_SOURCE, Tracker, find_yaml, settled

log = logging.getLogger("archway")

UI_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
}
ROOM_FRESH_SECONDS = 20.0
SITE_SECONDS = 60.0                 # how often the site's tracker is read while the page is open; half as often with a live log
GAMES_SECONDS = 3.0                 # how often Archway looks which games are running
SITE_FRESH_SECONDS = 55.0          # the site renews it once a minute: asking more often gives the same
ROOM_OK = (roomlib.OK, roomlib.OK_UNVERIFIED)
SHORTCUT_ABOUT = "One window for your Archipelago multiworld"


class Hub:
    def __init__(self, config: Config, profiles: Profiles, *, ap_dir: str, inside_archipelago: bool,
                 cache_dir: str, shared_datapackage_dir: str = "", wake_seconds: float = 50.0,
                 restart_args: tuple = (), update_feed: str = "") -> None:
        self.config = config
        self.profiles = profiles
        self.ap_dir = ap_dir
        self.inside_archipelago = inside_archipelago
        self.wake_seconds = wake_seconds
        self.poll_seconds = 2.5                       # how often a waking room is looked for
        self.restart_args = tuple(restart_args)       # what a shortcut must pass to start Archway this same way
        self.stop = asyncio.Event()
        packaged = getattr(sys, "frozen", False) and system.IS_WINDOWS and not inside_archipelago
        self.updater = update.Updater(self.publish, exe=sys.executable if packaged else "", feed=update_feed)

        self.subscribers: set = set()
        self.had_subscriber = False
        self.last_subscriber_gone = time.monotonic()

        self.launcher = Launcher(config, profiles, ap_dir=ap_dir, inside_archipelago=inside_archipelago,
                                 on_change=self._publish_games)
        self.datapackage = DataPackage(os.path.join(cache_dir, "datapackage"), [shared_datapackage_dir])
        self.feed = FeedService(datapackage=self.datapackage, publish=self.publish,
                                client_uuid=self._client_uuid(cache_dir), my_slots=config.slot_names,
                                on_lost=lambda: self._spawn(self.room_check(find=False)), on_change=self._slot_changed)
        self.tracker = Tracker(os.path.join(cache_dir, "tracker"), Helper(lambda: self.launcher.ap_launcher), self._publish_checks)

        self.room = {"state": "unknown", "detail": "", "checked_at": 0.0, "busy": False}
        self._room_lock = asyncio.Lock()
        self.adapter: Optional[bool] = None
        self._adapter_checked = 0.0
        self._tasks: set = set()
        self._launching: dict[str, str] = {}          # game id -> what is happening right now
        self._without_mods: dict[str, tuple[int, str]] = {}   # game id -> process id, and what is wrong with its mods
        self._warned: set[int] = set()                # processes the player has been warned about
        self._fetching: set = set()                   # game ids whose file is being downloaded
        self._stranger = ""                           # last address refused as another multiworld's
        self._clients: Optional[list[str]] = None
        self._book: Optional[yamls.OptionBook] = None # the options for the yaml maker, read when first needed
        self.items = ItemBook()
        self._generated: tuple[str, dict] = ("", {})   # seed, and what each slot gets, from the host's own file
        self.sitelog: Optional[SiteLog] = None        # what every player found, for a room with a link
        self._site_lock = asyncio.Lock()
        self._library_lock = asyncio.Lock()
        self.host = Host(os.path.join(os.path.dirname(config.path), "archway-host"), Helper(lambda: self.launcher.ap_launcher), self._publish_host, launcher=lambda: self.launcher.ap_launcher)
        self._setup: dict[str, Optional[dict]] = {}   # game id -> how far its setup checklist is
        self.art = art.Art(os.path.join(os.path.dirname(config.path), "archway-art"))
        self._art: dict[str, dict] = {}               # game id -> where its pictures are, see art.py
        self._art_asked: set = set()                  # (profile, kind) looked for on the web since Archway started
        self.installs = Installs(os.path.join(os.path.dirname(config.path), "archway-programs"))
        self._installing = asyncio.Lock()
        profiles.trackers = self.installs.trackers()
        self.library = Library(os.path.join(os.path.dirname(config.path), "archway-games"), profiles)
        self._own_profiles()
        self._open_history()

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
            "id": room["id"], "label": self.room_label(room),
            "address": room.get("address", ""), "url": room.get("url", ""),
            "has_password": bool(room.get("password")), "knows_seed": bool(room.get("seed")),
            "state": self.room["state"], "detail": self.room["detail"],
            "checked_at": self.room["checked_at"], "busy": self.room["busy"],
        }

    def room_label(self, room: dict) -> str:
        """What the player calls the multiworld, or else the games they have in it."""
        games = [self.game_name(game, self.profiles.get(game["profile"])) for game in room["games"]]
        return room["name"] or ", ".join(dict.fromkeys(games)) or "New multiworld"

    def _who_i_am(self, people: set[str]) -> str:
        """Which of the people in a room the player is, going by the multiworlds they already have."""
        before = [self.config.data["player"]]
        for room in reversed(self.config.rooms):
            before += owners(game["slot"] for game in room["games"]).values()
        names = {name.casefold(): name for name in people}
        return next((names[name.casefold()] for name in before if name.casefold() in names), "")

    def rooms_view(self) -> list[dict]:
        return [{"id": room["id"], "label": self.room_label(room), "name": room["name"], "address": room["address"], "url": room["url"],
                 "active": room is self.config.room,
                 "games": [{"id": game["id"], "slot": game["slot"], "name": self.game_name(game, self.profiles.get(game["profile"])),
                            "running": self.launcher.running(game["id"]), "art": self.art_view(game["id"])} for game in room["games"]]}
                for room in self.config.rooms if room["games"] or room["address"] or room["url"]]

    def room_folder(self, room: dict) -> str:
        """Where this room's downloaded files are kept; "" for a room without a link."""
        urls = roomlib.parse_room_url(room["url"])
        return os.path.join(os.path.dirname(self.config.path), "archway-files", urls.room_id) if urls else ""

    @staticmethod
    def game_name(game: dict, profile: Optional[dict]) -> str:
        if profile and len(profile["ap_games"]) == 1:
            return profile["name"]
        return game.get("ap_game") or (profile["name"] if profile else game.get("profile", ""))   # a shared profile

    def game_view(self, game: dict) -> dict:
        profile = self.profiles.get(game.get("profile", ""))
        view: dict[str, Any] = {
            "id": game["id"], "slot": game["slot"], "profile": game.get("profile", ""),
            "name": self.game_name(game, profile),
            "problems": self.launcher.problems(game, profile),
            "running": self.launcher.running(game["id"]),
            "warning": self._without_mods.get(game["id"], (0, ""))[1],
            "starting": self._launching.get(game["id"], ""),
            "fetching": game["id"] in self._fetching,
            "after": profile["after"] if profile else "",
            "takes_file": bool(profile and "patch" in profile.get("settings", {})),
            "connects_in_game": bool(profile and profile["address"].get("via") == "ingame"),
            "setup": self._setup.get(game["id"]),
            "checking": bool(profile and profile.get("setup")) and not self._setup.get(game["id"]),     # its list has not been looked through yet
            "settings": game.get("settings", {}),
            "settings_schema": profile.get("settings", {}) if profile else {},
            "art": self.art_view(game["id"]),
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
            "rooms": self.rooms_view(),
            "devices": {"gamecube_adapter": self.adapter},
            "games": [self.game_view(g) for g in self.config.games],
            "profiles": self.profiles.summary(),
            "feed": self.feed.view(),
            "entries": list(self.feed.entries)[-250:],
            "hints": self.feed.hints,
            "items": self.feed.items,
            "site": self.site_view(),
            "settings": self.settings_view(),
            "update": self.updater.view(),
        }

    def settings_view(self) -> dict:
        return {"feed": self.config.data["feed"], "tools": self.config.tools, "update": self.config.data["update"]}

    def _publish_games(self) -> None:
        self.publish("games", {"games": [self.game_view(g) for g in self.config.games], "rooms": self.rooms_view()})

    # ------------------------------------------------------------------ the Host page
    def host_view(self) -> dict:
        view = self.host.view()
        own = {entry["profile"]["ap_games"][0]: name for name, entry in self.library.own.items()}
        for slot in view["slots"]:
            slot["own_world"] = own.get(slot["game"], "") if slot["missing"] else ""
        room = self.config.room_by_seed(str(view["job"].get("seed", "")))
        view["job"]["room"] = room["url"] if room else ""
        return view

    def _publish_host(self) -> None:
        self.publish("host", {"host": self.host_view()})

    async def host_add(self, body: dict) -> dict:
        """Yamls dropped on the page, or all from a folder: "mine" are those made here, "players" Archipelago's."""
        files, refused = [], []
        for each in body.get("files") if isinstance(body.get("files"), list) else []:
            if isinstance(each, dict):
                files.append((str(each.get("name", "")), str(each.get("text", ""))))
        folder = {"mine": self.yaml_folder, "players": os.path.join(self.ap_dir or "", "Players")}.get(str(body.get("place", "")))
        if folder and os.path.isdir(folder):
            for entry in sorted(os.scandir(folder), key=lambda each: each.name.lower()):
                if entry.is_file() and entry.name.lower().endswith((".yaml", ".yml")):
                    files.append((entry.name, await asyncio.to_thread(self._read_yaml, entry.path)))
        for name, text in files:
            try:
                self.host.add(name, text)
            except ValueError as exc:
                refused.append(str(exc))
            except OSError as exc:
                raise HttpError(500, f"Could not save {name}: {exc}") from exc
        if refused:
            raise HttpError(400, " ".join(refused[:3]), "input")
        if not files:
            raise HttpError(409, "There are no yamls there.", "file")
        return self._host_checked()

    def _host_checked(self) -> dict:
        if os.path.isfile(self.launcher.ap_launcher) and self.host.files():
            self.host.check()
        return self.host_view()

    # ------------------------------------------------------------------ the Checks page
    def _slot_changed(self, slot: str) -> None:
        if slot in self.tracker.slots:
            session = self.feed.sessions.get(slot)
            self.tracker.slots[slot]["session"] = session
            self.tracker.refresh(slot, 0.4)

    def _publish_checks(self, slot: str) -> None:
        self.publish("checks", {"checks": self.checks_view(slot)})

    def _tracker_question(self, slot: str, game: str, told: dict) -> dict:
        """What the tracker needs to rebuild a slot beyond its connection. Reads files."""
        mine = next((each for each in self.config.games if each["slot"] == slot), {})
        places = [str(mine.get("yaml") or "")] if mine.get("yaml") else [self.yaml_folder, os.path.join(self.ap_dir or "", "Players")]
        document = find_yaml([place for place in places if place], slot, game)
        folder, unsure = "", []
        if document:
            key = self.book.by_game(game)
            document, unsure = settled(document, slot, game, told, self.book.games[key]["options"] if key else {})
            folder = self.tracker.yaml_folder(slot)
            with open(os.path.join(folder, "player.yaml"), "w", encoding="utf-8", newline="\n") as handle:
                handle.write(yamltext.dump(document))
        session = self.feed.sessions.get(slot)
        checksums = (session.room_info.get("datapackage_checksums") or {}) if session else {}
        return {"question": {"game": game, "yamls": folder, "checksum": str(checksums.get(game, ""))}, "unsure": unsure}

    async def checks_open(self, slot: str, again: bool = False) -> dict:
        """Show which checks a slot can reach, and keep that up to date while it is connected."""
        if not any(game["slot"] == slot for game in self.config.games):
            raise HttpError(400, "That is not one of your slots.", "input")
        if again:
            self.tracker.forget(slot)
        session = self.feed.sessions.get(slot)
        if session and session.state == "connected" and (slot not in self.tracker.slots or self.tracker.slots[slot]["session"] is not session):
            game = session.game_of(session.slot)
            self.tracker.watch(slot, session, lambda: self._tracker_question(slot, game, self.tracker.slots[slot]["session"].slot_data or {}))
        return self.checks_view(slot)

    def checks_view(self, slot: str) -> dict:
        state, session = self.tracker.slots.get(slot), self.feed.sessions.get(slot)
        if not session or session.state != "connected":
            return {"slot": slot, "state": "offline" if self.tracker.installed() else "problem", "problem": "" if self.tracker.installed() else "setup"}
        game = session.game_of(session.slot)
        view: dict[str, Any] = {"slot": slot, "game": game, "state": state["state"] if state else "starting", "problem": (state or {}).get("problem", ""), "detail": (state or {}).get("detail", ""),
                                "done": session.checked, "total": session.total_locations, "tracker": self.tracker.version}
        if view["problem"] == "world":
            own = next((entry for entry in self.library.own.values() if entry["profile"]["ap_games"] == [game]), None)
            view["own_world"] = own["profile"]["id"] if own else ""
        if view["state"] == "ready" and state:
            here = {hint["location"]: {"item": hint["item"], "flags": hint["flags"], "for": hint["receiving_name"]} for hints in self.feed.hints.values() for hint in hints
                    if hint["finding"] == session.slot and not hint["found"]}
            names = {number: session.location_name(number, session.slot) for number in session.missing_ids}

            def row(number: int, region: str) -> dict:
                return {"name": names[number], "region": region, **({"hint": here[names[number]]} if names[number] in here else {})}
            reach, tricks = ([row(*each) for each in state[kind] if each[0] in names] for kind in ("reach", "tricks"))
            listed = {each[0] for each in [*state["reach"], *state["tricks"]]}
            view.update({"reach": reach, "tricks": tricks, "later": sorted((row(number, "") for number in names if number not in listed), key=lambda each: each["name"].lower()), "goal": state["goal"], "entrances": state["entrances"],
                         "unknown": state["unknown"], "unsure": state["unsure"], "same_world": state["same_world"]})
        return view

    async def tracker_setup(self) -> None:
        """Get Universal Tracker from its own page and put it in Archipelago. The player asked for it."""
        if not os.path.isfile(self.launcher.ap_launcher):
            raise HttpError(409, "Install Archipelago first, and choose its folder under Settings if Archway does not find it.", "setup")
        if not self.tracker.installed():
            path = await self.library_do(self.library.fetch, TRACKER_SOURCE, "Tracker", "tracker.apworld")
            try:
                await asyncio.to_thread(self.tracker.install, path)
            except OSError as exc:
                raise HttpError(500, f"Could not write into Archipelago: {exc}") from exc
        self.tracker.forget()

    # ------------------------------------------------------------------ the Games page
    def _own_profiles(self) -> bool:
        """Give the games in the player's rooms the profile written for them, where there is one now, and a general one where it is gone."""
        changed = False
        for game in [game for room in self.config.rooms for game in room["games"]]:
            better = self.profiles.match(game["ap_game"]) if game.get("ap_game") else None
            if game["profile"].startswith("ap_") and better or not self.profiles.get(game["profile"]) and re.match("(own|core)_", game["profile"]):
                game["profile"] = better or ("ap_patch" if game.get("settings", {}).get("patch") else "ap_ingame" if game.get("settings", {}).get("game_exe") else "ap_component")
                changed = True
        return changed

    async def library_view(self, key: str, change: Optional[dict] = None) -> dict:
        """One game: how it is played, what it needs and what of that is there."""
        view = self.library.view(key, self.ap_dir)
        profile = self.profiles.get(view["profile"])
        view["yaml"] = self.book.by_game(view["game"]) if view["game"] else None
        view["items"], view["settings_schema"] = [], profile.get("settings", {}) if profile else {}
        if not profile:
            return view
        chosen = self.config.data["library"].get(profile["id"])
        if not isinstance(chosen, dict):                    # what was set up for a room holds here too
            same = next((game for room in reversed(self.config.rooms) for game in room["games"] if game["profile"] == profile["id"]), None)
            chosen = {name: value for name, value in same["settings"].items() if name != "patch"} if same else {}
        if change:
            if "tick" in change:
                ticked = self.config.data["ticked"].setdefault(profile["id"], [])
                if change["tick"] in ticked:
                    ticked.remove(change["tick"])
                if change.get("on") and any(item["id"] == change["tick"] for item in profile["setup"]):
                    ticked.append(change["tick"])
            for name, value in (change.get("settings") or {}).items():
                if name in profile["settings"] and name != "patch":
                    chosen[name] = str(value).strip().strip('"')
                    self.config.data["library"][profile["id"]] = chosen
            self._save()
        checker = setup.Checker(self.launcher, {"id": "", "settings": chosen}, profile, list(self.config.data["ticked"].get(profile["id"], [])), self.installs)
        view["items"] = [row for row in await asyncio.to_thread(checker.run) if not row["room"]]
        return view

    async def library_do(self, work: Any, *args: Any) -> Any:
        """Run something of the library that may take a while; what it reports as a problem reaches the page."""
        try:
            return await asyncio.to_thread(work, *args)
        except LibraryProblem as exc:
            if exc.choices:
                return {"choices": exc.choices, "text": str(exc)}
            raise HttpError(409, str(exc), exc.code) from exc
        except OSError as exc:
            raise HttpError(500, f"Could not write the file: {exc}") from exc

    async def install(self, body: dict) -> dict:
        """Install one item of a setup list, or take it out again. game is one of a room, key one of the Games page."""
        game = next((each for each in self.config.games if each["id"] == body.get("game")), None)
        name = game["profile"] if game else (await self.library_do(self.library.find, str(body.get("key", ""))))[1]
        profile = self.profiles.get(name) if game else name
        item = next((each for each in (profile or {}).get("setup", []) if each["id"] == body.get("item")), None)
        if not profile or not item:
            raise HttpError(404, "That is not in the setup list.", "gone")
        profile = copy.deepcopy(profile)
        if not game:
            chosen = self.config.data["library"].get(profile["id"])
            same = next((each for room in reversed(self.config.rooms) for each in room["games"] if each["profile"] == profile["id"]), None)
            game = {"id": "", "settings": chosen if isinstance(chosen, dict) else dict(same["settings"]) if same else {}}
        if body.get("open"):
            record = self.installs.record(profile["id"], item["id"])
            if record and record.get("folder"):
                await asyncio.to_thread(system.open_folder, record["folder"])
            return {"opened": True}
        async with self._installing:
            if body.get("remove"):
                left = await self.library_do(self.installs.remove, profile["id"], item["id"])
                if item["id"] == "poptracker" and not os.path.isfile(self.config.data["tools"]["poptracker"]):
                    self.config.data["tools"]["poptracker"] = ""
                    self._save()
                done: Any = {"removed": True, "left": left}
            else:
                checker = setup.Checker(self.launcher, copy.deepcopy(game), profile, [], self.installs)
                row = next(each for each in await asyncio.to_thread(checker.run) if each["id"] == item["id"])
                if row["found"]:
                    raise HttpError(409, f"{item['label']} is there already.", "exists")
                if row["done"] and not row["installed"] and not body.get("again"):
                    raise HttpError(409, "You ticked that you have this. Take the tick away to install it.", "exists")
                done = await self.library_do(self.installs.install, profile, item, checker.game_folder(), checker.poptracker(), str(body.get("file") or ""))
                if "choices" in done:
                    return done
                if done["kind"] == "poptracker":
                    self.config.data["tools"]["poptracker"] = done["exes"][0]
                    self._save()
                done = {"installed": True, "version": done["version"], "unfinished": done["kind"] == "program"}
        self.profiles.trackers = self.installs.trackers()
        self._publish_games()
        self._spawn(self.refresh_setup())
        return done

    async def library_take(self, work: Any, *args: Any) -> dict:
        """Get a game into the library: its setup, and its options for the yaml maker."""
        async with self._library_lock:
            taken = await self.library_do(work, *args)
        if "choices" in taken:
            return taken
        try:
            await asyncio.to_thread(self.book.add, taken["file"])
        except (yamls.YamlProblem, OSError) as exc:
            log.info("no yaml options for %s: %s", taken["game"], exc)
        if self._own_profiles():
            self._save()
        self._publish_games()
        self._spawn(self.refresh_setup())
        return {"key": taken["key"], "game": taken["game"]}

    # ------------------------------------------------------------------ player yamls
    @property
    def book(self) -> "yamls.OptionBook":
        if self._book is None:
            self._book = yamls.OptionBook(os.path.join(os.path.dirname(self.config.path), "archway-options"))
        return self._book

    @property
    def yaml_folder(self) -> str:
        return os.path.join(os.path.dirname(self.config.path), "archway-yamls")

    def yaml_files(self) -> list[dict]:
        """The yamls made here, newest first."""
        try:
            found = [entry for entry in os.scandir(self.yaml_folder)
                     if entry.name.lower().endswith((".yaml", ".yml")) and entry.is_file()]
        except OSError:
            return []
        found.sort(key=lambda entry: entry.stat().st_mtime, reverse=True)
        return [{"name": entry.name, "path": entry.path} for entry in found]

    @staticmethod
    def _read_yaml(path: str) -> str:
        if not path.lower().endswith((".yaml", ".yml")):
            raise HttpError(400, "Choose a .yaml file.", "input")
        try:
            with open(path, "rb") as handle:
                raw = handle.read(1024 * 1024 + 1)
        except OSError as exc:
            raise HttpError(409, "That file could not be opened.", "file") from exc
        if len(raw) > 1024 * 1024:
            raise HttpError(409, "That file is too large to be a player yaml.", "file")
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HttpError(409, "That file is not saved as UTF-8 text.", "file") from exc

    def yaml_open(self, path: str) -> dict:
        try:
            return {**yamls.opened(self.book, self._read_yaml(path)), "source": path}
        except yamls.YamlProblem as exc:
            raise HttpError(409, str(exc), "yaml") from exc

    def yaml_save(self, body: dict) -> dict:
        """Write the yaml into Archway's own folder. A yaml opened from elsewhere is left as it was."""
        key, source = str(body.get("id", "")), str(body.get("source") or "")
        values = body.get("values")
        if key not in self.book.games or not isinstance(values, dict):
            raise HttpError(400, "Pick a game first.", "input")
        name = str(body.get("name", ""))
        try:
            document = yamls.parse(self._read_yaml(source)) if source else None
            text = yamls.build(self.book, key, name, str(body.get("description", "")), values, document)
        except yamls.YamlProblem as exc:
            raise HttpError(409, str(exc), "yaml") from exc
        file = patches.safe_name(name.strip(), "player") + ".yaml"
        path = os.path.join(self.yaml_folder, file)
        ours = source and os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(path))
        if os.path.exists(path) and not ours and not body.get("replace"):
            raise HttpError(409, f"You already have a {file}.", "exists")
        try:
            patches.save(self.yaml_folder, file, text.encode("utf-8"))
        except OSError as exc:
            raise HttpError(500, f"Could not save the yaml: {exc}") from exc
        return {"path": path, "file": file}

    # ------------------------------------------------------------------ history
    def _open_history(self) -> None:
        """The history belongs to the multiworld, known by its seed. Without one there is nothing to keep yet."""
        seed = self.config.room.get("seed", "")
        if seed:
            history = History(os.path.join(os.path.dirname(self.config.path), "archway-history"), seed)
            self.feed.open_history(history)
            if not self.sitelog or self.sitelog.history.name != history.name:
                self.sitelog = SiteLog(history, self.datapackage, lambda game: self.items.wanted(game))

    # ------------------------------------------------------------------ the site's trackers
    def site_view(self) -> dict:
        urls = roomlib.parse_room_url(self.config.room.get("url", ""))
        if not self.sitelog or not urls:
            return {"multiworld": "", "slots": {}, "new": 0, "checked": 0, "since": 0}
        return {**self.sitelog.links(urls), "new": self.sitelog.new_count(), "checked": self.sitelog.checked, "since": self.sitelog.since}

    async def refresh_site(self) -> bool:
        """Read the site's public tracker, unless that was just done. Logs nobody in and does not wake the room."""
        urls = roomlib.parse_room_url(self.config.room.get("url", ""))
        self._open_history()
        sitelog = self.sitelog
        if not urls or not sitelog:
            return False
        async with self._site_lock:
            if sitelog.answered and time.time() - sitelog.checked < SITE_FRESH_SECONDS:
                return True
            answered = await sitelog.refresh(urls)
        if sitelog is not self.sitelog:                # another room is being shown by now
            return False
        if answered:
            try:
                self.feed.set_hints({name: sitelog.hints(name) for name in self.config.slot_names() if sitelog.number(name)})
            except (ValueError, TypeError) as exc:
                log.info("the site's hints could not be read: %s", exc)
        self.publish("site", {"site": self.site_view()})
        return answered

    async def _follow_site(self) -> None:
        while not self.stop.is_set():
            if self.subscribers or not self.had_subscriber:
                await self.refresh_site()
            await asyncio.sleep(SITE_SECONDS * (2 if self.feed.view()["state"] == "connected" else 1))

    # ------------------------------------------------------------------ pictures
    def art_view(self, game_id: str) -> dict:
        """Which pictures there are. Each is a mark that changes with the picture, or ""."""
        found = self._art.get(game_id) or {}
        view: dict[str, Any] = {"own": bool(found.get("own")), "at": 25}
        for kind in ("cover", "hero"):
            path = found.get(kind, "")
            if kind == "hero" and os.path.basename(path).startswith("igdb-"):       # drawn for a cover: which part to show
                view["at"] = self.art.numbers.get((self.config.any_game(game_id) or {}).get("profile", ""), {}).get("at", 25)
            view[kind] = f"{zlib.crc32(path.encode('utf-8')):x}-{found[kind + '_time']}" if path else ""
        return view

    async def refresh_art(self, only: str = "") -> None:
        """Look the pictures up, off the event loop; tell the page if any changed."""
        def look(name: str, app_ids: list[int], libraries: list[str], profile_id: str) -> dict:
            found = self.art.find(name, app_ids, libraries, profile_id)
            for kind in ("cover", "hero"):
                try:
                    found[kind + "_time"] = os.stat(found[kind]).st_mtime_ns if found[kind] else 0
                except OSError:
                    found[kind], found[kind + "_time"] = "", 0
            return found

        before = dict(self._art)
        libraries = await asyncio.to_thread(steam.steam_libraries)
        for game in [game for room in self.config.rooms for game in room["games"]]:
            if only in ("", game["id"]):
                profile = self.profiles.get(game.get("profile", ""))
                self._art[game["id"]] = await asyncio.to_thread(look, self.game_name(game, profile), art.steam_ids(profile), libraries, game["profile"])
        if self._art != before:
            self._publish_games()
        self._spawn(self._fetch_art())

    async def _fetch_art(self) -> None:
        """Get the public pictures of the games that have none, once per start, while the page is already in use."""
        got = False
        for game in [game for room in self.config.rooms for game in room["games"]]:
            profile = self.profiles.get(game["profile"])
            for kind in ("cover", "hero"):
                key = (game["profile"], kind)
                if key in self._art_asked or (self._art.get(game["id"]) or {}).get(kind):
                    continue
                self._art_asked.add(key)
                got = await asyncio.to_thread(self.art.fetch, kind, art.steam_ids(profile), game["profile"]) or got
        if got:
            await self.refresh_art()

    # ------------------------------------------------------------------ setup checklists
    async def checklist(self, game: dict) -> list[dict]:
        profile = self.profiles.get(game.get("profile", ""))
        if not profile or not profile.get("setup"):
            return []
        checker = setup.Checker(self.launcher, copy.deepcopy(game), profile,
                                list(self.config.data["ticked"].get(profile["id"], [])), self.installs)
        rows = await asyncio.to_thread(lambda: checker.run())
        self._setup[game["id"]] = setup.count(rows)
        return rows

    async def refresh_setup(self) -> None:
        await self.refresh_art()
        before = dict(self._setup)
        for game in list(self.config.games):
            await self.checklist(game)
        if self._setup != before:
            self._publish_games()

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
        if getattr(sys, "frozen", False):              # Archway.exe
            return program, extra, os.path.dirname(program)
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
        self.publish("room", {"room": self.room_view(), "rooms": self.rooms_view()})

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

    def _may_leave_room(self) -> None:
        if self._launching:
            raise HttpError(409, "Wait until the game has started.", "busy")
        if self._room_lock.locked() and self.room["state"] == "waking":
            raise HttpError(409, "Wait until the room is awake.", "busy")

    async def _show_room(self, room: dict) -> None:
        """Make this the room the page is about. Games already running are still watched."""
        await self.feed.forget()
        await self.tracker.stop()
        self.config.data["active"] = room["id"]
        self._stranger = ""
        self.sitelog = None
        self._open_history()
        self.room.update({"state": "unknown", "detail": "", "checked_at": 0.0, "busy": False})
        self._save()
        self.publish("hello", {"state": self.snapshot()})
        self._spawn(self.refresh_setup())
        self._spawn(self.refresh_site())

    async def room_activate(self, room_id: str) -> dict:
        room = self.config.find_room(room_id)
        if not room:
            raise HttpError(404, "no such room")
        self._may_leave_room()
        async with self._room_lock:
            if room is not self.config.room:
                await self._show_room(room)
        if room["address"] or room["url"]:
            self._spawn(self.room_check(find=False))
        if self.config.data["feed"].get("auto_connect") and room["games"]:
            self._spawn(self._auto_feed())
        return self.room_view()

    async def room_remove(self, room_id: str) -> dict:
        room = self.config.find_room(room_id)
        if not room:
            raise HttpError(404, "no such room")
        if any(self.launcher.running(game["id"]) for game in room["games"]):
            raise HttpError(409, "A game of that room is still running.", "running")
        self._may_leave_room()
        async with self._room_lock:
            shown = room is self.config.room
            self.config.remove_room(room_id)
            if shown:
                await self._show_room(self.config.room)
            else:
                self._save()
                self._publish_room()
        return {"removed": room_id}

    async def room_add(self, text: str) -> dict:
        """The player adds a multiworld. The one shown now is never changed, whatever was typed."""
        if roomlib.parse_room_url(text):
            return await self.room_set(text)                    # a link always gets a room of its own
        self._may_leave_room()
        address = roomlib.parse_address_input(text, "archipelago.gg")
        if not address:
            raise HttpError(400, "That is not a room link or an address.", "input")
        async with self._room_lock:
            result = await roomlib.probe(address)
            if roomlib.verdict(result) == roomlib.UNREACHABLE:
                raise HttpError(409, f"No answer at {address} ({result.why}).", "link")
            room = self.config.room_by_seed(result.seed)
            if not room:
                room = self.config.add_room(address=address, seed=result.seed or "")
                await self._show_room(room)
                self._room_ok(result, roomlib.OK)
                return self.room_view()
        return await self.room_activate(room["id"])

    async def room_set(self, text: str, force: bool = False, as_new: bool = False) -> dict:
        """The player typed a port, an address, or pasted a room page link.

        A link to another room, or an address the player says is another room's
        (as_new), becomes a room of its own; the one shown now is kept."""
        self._may_leave_room()
        room = self.config.room
        urls = roomlib.parse_room_url(text)
        if urls:
            known = self.config.room_by_url(urls.page)
            if known and known is not room:
                return await self.room_activate(known["id"])
            async with self._room_lock:
                before = dict(self.room)
                self._set_room("finding", "Looking the room up", busy=True)
                here = not room["address"] or room["url"] == urls.page
                host = ((roomlib.split_address(room["address"]) if here else None) or (urls.host, 0))[0]
                found = await roomlib.find_room(urls, ap_host=host, expected_seed="",
                                                wake_seconds=self.wake_seconds, poll_seconds=self.poll_seconds,
                                                progress=self._room_progress)
                if not found:
                    self.room.update(before)
                    self._publish_room()
                    raise HttpError(409, "No room found through that link. It was not saved.", "link")
                empty = not (room["url"] or room["address"])
                same = not room["url"] and room["seed"] and room["seed"] == found.probe.seed
                if room["url"] != urls.page and not empty and not same:
                    room = self.config.add_room(url=urls.page)      # another multiworld: a room of its own
                    await self._show_room(room)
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
                if address == self._stranger:                # the player knows better: forget the old multiworld
                    room["seed"] = room["url"] = ""
                await self._adopt_address(address)
                self._set_room("unknown", "Saved without testing")
                return self.room_view()
            before = dict(self.room)                         # a mistyped address says nothing about the saved one
            self._set_room("checking", f"Testing {address}", busy=True)
            result = await roomlib.probe(address)
            outcome = roomlib.verdict(result, room.get("seed", ""))
            if as_new and outcome == roomlib.OTHER_ROOM:
                room = self.config.add_room(address=address, seed=result.seed or "")
                await self._show_room(room)
                self._room_ok(result, roomlib.OK)
                return self.room_view()
            if outcome in (roomlib.UNREACHABLE, roomlib.OTHER_ROOM):
                self.room.update(before)
                self._publish_room()
                if outcome == roomlib.UNREACHABLE:
                    raise HttpError(409, f"No answer at {address} ({result.why}).", "room")
                self._stranger = address
                raise HttpError(409, f"{address} belongs to a different multiworld.", "other-room")
            await self._adopt_address(address)
            self._room_ok(result, outcome)
            return self.room_view()

    # ------------------------------------------------------------------ files from the room page
    async def fetch_files(self, game_ids: list[str], again: bool = False) -> dict[str, str]:
        """Download the patch file of each of these games. Returns game id -> what went wrong, if anything.

        A game that already has its file is left alone unless the player asks again.
        One whose slot has no file on the room page simply needs none."""
        room = self.config.room
        folder, urls = self.room_folder(room), roomlib.parse_room_url(room["url"])
        games = []
        for game_id in game_ids:
            game = self.config.game(game_id)
            profile = self.profiles.get(game.get("profile", "")) if game else None
            if not profile or "patch" not in profile.get("settings", {}) or game_id in self._fetching:
                continue
            if again or not os.path.isfile(str(game["settings"].get("patch") or "")):
                games.append(game)
        if not games:
            return {}
        if not urls:
            return {game["id"]: "Save the room link first." for game in games}
        self._fetching.update(game["id"] for game in games)
        self._publish_games()
        problems: dict[str, str] = {}
        try:
            links = await roomlib.slot_files(urls)
            for game in games:
                if links is None:
                    problems[game["id"]] = "The room page did not answer."
                    continue
                link = links.get(game["slot"])
                if not link:
                    if again:
                        problems[game["id"]] = f"The room has no file for {game['slot']}."
                    continue
                try:
                    content, name = await roomlib.download(link)
                    patches.check(content, game["slot"])
                    name = patches.safe_name(name, f"{game['slot']}.zip")
                    game["settings"]["patch"] = await asyncio.to_thread(patches.save, folder, name, content)
                except patches.PatchError as exc:
                    problems[game["id"]] = f"{game['slot']}: {exc}"
                except (OSError, ValueError) as exc:           # URLError is an OSError
                    log.warning("could not fetch the file of %s: %s", game["id"], exc)
                    problems[game["id"]] = f"Could not download the file of {game['slot']}."
            self._save()
        finally:
            self._fetching.difference_update(game["id"] for game in games)
            self._publish_games()
            self._spawn(self.refresh_setup())
        return problems

    async def _fetch_quietly(self, game_ids: list[str]) -> None:
        problems = await self.fetch_files(game_ids)
        if problems:
            self.publish("toast", {"level": "warn", "text": next(iter(problems.values()))})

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
        self._spawn(self.refresh_setup())
        self._spawn(self._follow_site())
        self._spawn(self._follow_games())
        self._spawn(self._follow_updates())
        if self.config.room.get("address") or self.config.room.get("url"):
            self._spawn(self.room_check(find=False))
        if self.config.data["feed"].get("auto_connect") and self.config.games:
            self._spawn(self._auto_feed())

    # ------------------------------------------------------------------ games started elsewhere
    async def look_for_games(self) -> None:
        """Notice a game that is running although Archway did not start it, and make the log live for it as Play does."""
        programs = await asyncio.to_thread(system.programs)
        for game in self.launcher.notice(programs, [g for g in self.config.games if g["id"] not in self._launching]):
            log.info("%s is running already", game["id"])
            self._spawn(self._join_running(game))
        await self._look_for_mods(programs)

    async def _look_for_mods(self, programs: dict[int, str]) -> None:
        """Warn when a game runs without the mods it needs: on the page, and once per start on top of the game."""
        games = list(self.config.games)
        found = await asyncio.to_thread(lambda: {game["id"]: self.launcher.without_mods(game, programs) for game in games})
        now = {game_id: result for game_id, result in found.items() if result[0]}
        if now == self._without_mods:
            return
        self._without_mods = now
        for game in games:
            pid, wrong = now.get(game["id"], (0, ""))
            if pid and pid not in self._warned:
                self._warned.add(pid)
                name = self.game_name(game, self.profiles.get(game["profile"]))
                log.warning("%s runs without its mods: %s", game["id"], wrong)
                system.alert("Archway", f"{name} is running without its Archipelago mods.\n\n{wrong}")
        self._publish_games()

    async def _join_running(self, game: dict) -> None:
        """The log follows a room that is up. One that sleeps is left asleep: the player may not be playing this room."""
        if self.config.room.get("address") or self.config.room.get("url"):
            if (await self.room_check(find=False))["state"] in ROOM_OK and game in self.config.games \
                    and self.feed.view()["state"] in ("off", "failed"):
                await self._auto_feed(game["slot"])

    async def _follow_games(self) -> None:
        while not self.stop.is_set():
            try:
                await self.look_for_games()
            except OSError as exc:
                log.warning("could not look for running games: %s", exc)
            await asyncio.sleep(GAMES_SECONDS)

    async def _follow_updates(self) -> None:
        await self.updater.tidy()
        while not self.stop.is_set():
            if self.config.data["update"].get("auto"):
                await self.updater.check()
            await asyncio.sleep(update.EVERY_SECONDS)

    def update_now(self) -> None:
        """Exit, and come back as the new version. Not while a game is on: the next copy would not know about it."""
        if self.updater.state != "ready":
            raise HttpError(409, "There is no update ready.", "update")
        if self._launching or any(self.launcher.running(game["id"]) for room in self.config.rooms for game in room["games"]):
            raise HttpError(409, "A game is running. Archway updates by itself once you close it.", "running")
        self.updater.restart = True
        self.stop.set()

    async def _auto_feed(self, first: str = "") -> None:
        try:
            await self.feed_connect(first)
        except HttpError as exc:
            self.publish("toast", {"level": "warn", "text": f"Feed not connected: {exc.message}"})

    def idle(self, seconds: float) -> bool:
        """True once the page has been closed for a while and nothing needs tidying up."""
        if self.subscribers or self.launcher.busy or self.host.job["state"] == "running":
            return False
        if not self.had_subscriber:
            return time.monotonic() - self.last_subscriber_gone > max(seconds, 180)
        return time.monotonic() - self.last_subscriber_gone > seconds

    async def shutdown(self) -> None:
        await self.tracker.stop()
        await self.host.shutdown()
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
        self._open_history()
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

    async def item_list(self, slot: str) -> dict:
        """The items of a slot's game, how important they are and how many it has. Asks nobody."""
        sitelog = self.sitelog
        mine = next((game for game in self.config.games if game["slot"] == slot), None)
        if not mine:
            raise HttpError(400, "That is not one of your slots.", "input")
        number, game = self.feed.who(slot)
        if not number and sitelog:
            number, game = sitelog.number(slot), sitelog.game_of(slot)
        if not game:
            fixed = (self.profiles.all.get(mine["profile"]) or {}).get("ap_games") or []
            game = fixed[0] if len(fixed) == 1 else mine["ap_game"]
        # Both sources only ever grow, so the longer one is the newer one.
        received = max(self.feed.received(slot), sitelog.received(slot) if sitelog else [], key=len)
        hints = [hint for hint in self.feed.hints.get(slot, []) if (hint["receiving"] == number if number else hint["receiving_name"] == slot)]
        seen: dict[str, int] = {}
        for name, flags in [*received, *((hint["item"], hint["flags"]) for hint in hints)]:
            seen[name] = seen.get(name, 0) | flags
        names = self.feed.item_names(slot) or (sitelog.item_names(game) if sitelog else [])
        told = settings(self.feed.told(slot)) or (sitelog.told.get(str(number), {}) if sitelog else {})
        seed = self.config.room.get("seed", "")
        if self._generated[0] != seed:
            self._generated = (seed, await asyncio.to_thread(lambda: multidata.counts(os.path.join(self.ap_dir, "output"), seed) or multidata.counts(os.path.join(self.host.folder, "output"), seed)))
        exact = {self.datapackage.item_name(game, item): many for item, many in self._generated[1].get(number, {}).items()} if names else {}
        known = self.items.game(game, told)
        rows = {row["name"]: row for row in listing(known, names, Counter(name for name, _flags in received), seen, exact)}
        for hint in hints:
            if not hint["found"] and hint["item"] in rows:
                rows[hint["item"]]["hints"].append({key: hint[key] for key in ("finding_name", "location", "entrance")})
        groups = self.items.groups(game)
        for name, row in rows.items():
            row["group"] = groups.get(name, "")
        checks = self.feed.open_checks(slot)
        if checks is None:
            checks = self.datapackage.location_names(game)
        return {"slot": slot, "game": game, "known": bool(known), "items": list(rows.values()), "groups": list(dict.fromkeys(groups.values())), "checks": checks}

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
            return json_response(await self.room_set(str(body.get("text", "")), bool(body.get("force")),
                                                     bool(body.get("as_new"))))

        async def room_add(request: Request) -> Response:
            return json_response(await self.room_add(str(request.json().get("text", ""))))

        async def room_name(request: Request) -> Response:
            room = self.config.find_room(request.params[0])
            if not room:
                raise HttpError(404, "no such room")
            room["name"] = " ".join(str(request.json().get("name", "")).split())[:60]
            self._save()
            self._publish_room()
            return json_response({"label": self.room_label(room)})

        async def room_open(request: Request) -> Response:
            return json_response(await self.room_activate(request.params[0]))

        async def room_remove(request: Request) -> Response:
            return json_response(await self.room_remove(request.params[0]))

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
            people = owners(name for name, _game in status.players)
            players = []
            for number, (name, game) in enumerate(status.players, 1):
                known = self.profiles.match(game)
                players.append({"slot": name, "game": game, "player": people[name], "added": name in mine, "known": bool(known),
                                "profile": known or ("ap_patch" if number in status.with_file else "ap_component")})
            return json_response({"players": players, "me": self._who_i_am(set(people.values()))})

        async def games_pick(request: Request) -> Response:
            """Add several of the room's slots at once, and fetch the files they need."""
            body = request.json()
            wanted = body.get("slots")
            wanted = [w for w in wanted if isinstance(w, dict)] if isinstance(wanted, list) else []
            picks = [(str(w.get("profile", "")), str(w.get("slot", "")).strip(), str(w.get("game", ""))) for w in wanted]
            if not picks or any(not self.profiles.get(profile) or not slot for profile, slot, _game in picks):
                raise HttpError(400, "Pick at least one slot.", "input")
            mine = self.config.slot_names()
            added = [self.config.add_game(profile, slot, game)["id"]
                     for profile, slot, game in picks if slot not in mine]
            self._save()
            self._publish_games()
            self._publish_room()
            self._spawn(self.refresh_setup())
            if body.get("player"):
                self.config.data["player"] = str(body["player"])
                self._save()
            if self.config.room["url"]:
                self._spawn(self._fetch_quietly(added))
            return json_response({"added": added})

        async def game_fetch(request: Request) -> Response:
            game = game_or_404(request)
            problems = await self.fetch_files([game["id"]], again=True)
            if problems:
                raise HttpError(409, problems[game["id"]], "file")
            return json_response(self.game_view(game))

        async def game_folder(request: Request) -> Response:
            path = str(game_or_404(request).get("settings", {}).get("patch") or "")
            if not os.path.isfile(path):
                raise HttpError(409, "There is no file yet.", "file")
            await asyncio.to_thread(system.open_folder, os.path.dirname(path))
            return json_response({"path": path})

        async def game_add(request: Request) -> Response:
            body = request.json()
            profile, slot = str(body.get("profile", "")), str(body.get("slot", "")).strip()
            if not self.profiles.get(profile) or not slot:
                raise HttpError(400, "Give the slot name.", "input")
            game = self.config.add_game(profile, slot)
            self._save()
            await self.checklist(game)
            await self.refresh_art(game["id"])
            self._publish_games()
            return json_response(self.game_view(game))

        async def game_art(request: Request) -> Response:
            path = (self._art.get(request.params[0]) or {}).get(request.params[1], "")      # of any room
            if not path:
                raise HttpError(404, "no picture")
            try:
                content, kind = await asyncio.to_thread(self.art.read, path)
            except art.ArtError as exc:
                raise HttpError(404, "no picture") from exc
            return Response(content, 200, art.TYPES[kind])

        async def game_art_set(request: Request) -> Response:
            """{"path": picture} keeps a copy of the player's own picture; "" goes back to Steam's."""
            game, path = game_or_404(request), str(request.json().get("path", ""))
            name = self.game_name(game, self.profiles.get(game.get("profile", "")))
            try:
                await asyncio.to_thread(self.art.choose, name, path) if path else await asyncio.to_thread(self.art.forget, name)
            except art.ArtError as exc:
                raise HttpError(409, str(exc), "file") from exc
            except OSError as exc:
                raise HttpError(500, f"Could not change the picture: {exc}") from exc
            await self.refresh_art()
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
            await self.checklist(game)
            self._publish_games()
            return json_response(self.game_view(game))

        async def game_setup(request: Request) -> Response:
            """The game's checklist, looked up afresh; {"tick": item, "on": bool} ticks an item first."""
            game, body = game_or_404(request), request.json()
            if "tick" in body:
                ticked = self.config.data["ticked"].setdefault(game["profile"], [])
                item = str(body["tick"])
                known = (self.profiles.get(game["profile"]) or {}).get("setup", [])
                if item in ticked:
                    ticked.remove(item)
                if body.get("on") and any(entry["id"] == item for entry in known):
                    ticked.append(item)
                self._save()
            items = await self.checklist(game)
            self._publish_games()
            return json_response({"items": items, "game": self.game_view(game)})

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
            if not tracker_only:
                await self.look_for_games()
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
                # the address is certain now, and a game or client may still ask for it
                copied = not tracker_only and await asyncio.to_thread(system.copy_text, self.config.room["address"])
                try:
                    await self.launcher.execute(plan, progress=tell)
                except LaunchError as exc:
                    raise HttpError(409, str(exc), "launch") from exc
            finally:
                del self._launching[key]
                if not tracker_only:
                    self.publish("launch", {"game": game["id"], "text": ""})
                    self._publish_games()
            if not tracker_only and self.feed.view()["state"] in ("off", "failed"):
                self._spawn(self._auto_feed(game["slot"]))        # the game logs this slot in anyway: make the log live
            return json_response({"started": True, "copied": copied, "plan": plan.as_dict()})

        async def host_open(_request: Request) -> Response:
            return json_response(self.host_view() if self.host.problem else self._host_checked())

        async def host_add(request: Request) -> Response:
            return json_response(await self.host_add(request.json()))

        async def host_remove(request: Request) -> Response:
            self.host.remove(str(request.json().get("file") or ""))
            return json_response(self.host_view())

        async def host_check(_request: Request) -> Response:
            await self.host.helper.drop()                  # something may have been installed since
            self.host.check(again=True)
            return json_response(self.host_view())

        async def host_generate(request: Request) -> Response:
            view = self.host.view()
            if not view["ready"]:
                raise HttpError(409, "Generating needs Archipelago on this computer.", "setup")
            if not view["slots"] or any(slot["problem"] for slot in view["slots"]):
                raise HttpError(409, "Fix the yamls first." if view["slots"] else "Add the yamls first.", "yaml")
            self.host.generate(bool(request.json().get("spoiler", True)))
            return json_response(self.host_view())

        async def host_rules(request: Request) -> Response:
            chosen = request.json().get("rules")
            if chosen is not None and not isinstance(chosen, dict):
                raise HttpError(400, "Those are no rules.", "input")
            try:                                           # a multiworld that already has its room stays as it is
                await self.host.set_rules(chosen, finished=not self.host_view()["job"]["room"])
            except ValueError as exc:
                raise HttpError(409, str(exc), "rules") from exc
            return json_response(self.host_view())

        async def host_stop(_request: Request) -> Response:
            await self.host.stop()
            return json_response(self.host_view())

        async def host_folder(_request: Request) -> Response:
            folder = os.path.join(self.host.folder, "output")
            os.makedirs(folder, exist_ok=True)
            await asyncio.to_thread(system.open_folder, folder)
            return json_response({"path": folder})

        async def checks_open(request: Request) -> Response:
            body = request.json()
            return json_response(await self.checks_open(str(body.get("slot", "")), bool(body.get("again"))))

        async def checks_setup(_request: Request) -> Response:
            await self.tracker_setup()
            return json_response({"installed": True})

        async def checks_restart(_request: Request) -> Response:
            await self.tracker.stop()                      # a running Archipelago does not see a new world
            return json_response({"stopped": True})

        async def checks_yaml(request: Request) -> Response:
            body = request.json()
            slot, path = str(body.get("slot", "")), str(body.get("path", ""))
            game = next((each for each in self.config.games if each["slot"] == slot), None)
            if not game:
                raise HttpError(400, "That is not one of your slots.", "input")
            played = self.feed.who(slot)[1] or game["ap_game"]
            if not await asyncio.to_thread(find_yaml, [path], slot, played):
                raise HttpError(409, f"That file has no {played} for {slot}.", "yaml")
            game["yaml"] = path
            self._save()
            return json_response(await self.checks_open(slot, True))

        async def library_list(_request: Request) -> Response:
            return json_response({"games": self.library.list()})

        async def library_open(request: Request) -> Response:
            body = request.json()
            try:
                return json_response(await self.library_view(str(body.get("key", "")), body if "tick" in body or "settings" in body else None))
            except LibraryProblem as exc:
                raise HttpError(404, str(exc), exc.code) from exc

        async def library_get(request: Request) -> Response:
            body = request.json()
            key, link, file = (str(body.get(name) or "") for name in ("key", "link", "file"))
            if link:
                return json_response(await self.library_take(self.library.get_link, link, None, file))
            return json_response(await self.library_take(self.library.get_listed, key, file))

        async def library_file(request: Request) -> Response:
            path = str(request.json().get("path", ""))
            if not path.lower().endswith(".apworld"):
                raise HttpError(400, "Choose an .apworld file.", "input")
            return json_response(await self.library_take(self.library.take, path))

        async def library_newer(request: Request) -> Response:
            body = request.json()
            return json_response({"newer": await self.library_do(self.library.look_for_newer, str(body.get("key", "")), float(body.get("every") or 0))})

        async def library_install(request: Request) -> Response:
            body = request.json()
            own = self.library.own.get(str(body.get("profile") or "")) or (await self.library_do(self.library.find, str(body.get("key", ""))))[2]
            if not own:
                raise HttpError(409, "Get the game first.", "setup")
            path = await self.library_do(self.library.install, own, self.ap_dir, bool(body.get("replace")))
            await self.host.worlds_changed()
            self._spawn(self.refresh_setup())
            return json_response({"path": path})

        async def install(request: Request) -> Response:
            return json_response(await self.install(request.json()))

        async def library_remove(request: Request) -> Response:
            await self.library_do(self.library.remove, str(request.json().get("key", "")))
            if self._own_profiles():
                self._save()
            self._publish_games()
            return json_response({"removed": True})

        async def yaml_list(_request: Request) -> Response:
            return json_response({"games": self.book.catalog(), "files": self.yaml_files(), "folder": self.yaml_folder})

        async def yaml_options(request: Request) -> Response:
            data = self.book.games.get(request.params[0])
            if not data:
                raise HttpError(404, "no options for that game")
            return json_response(data)

        async def yaml_world(request: Request) -> Response:
            """Learn a game's options from its world file, or forget them again."""
            body = request.json()
            if body.get("remove"):
                self.book.remove(str(body["remove"]))
                return json_response({"removed": True})
            path = str(body.get("path", ""))
            if not path.lower().endswith(".apworld"):
                raise HttpError(400, "Choose an .apworld file.", "input")
            try:
                return json_response(await asyncio.to_thread(self.book.add, path))
            except yamls.YamlProblem as exc:
                raise HttpError(409, str(exc), "file") from exc
            except OSError as exc:
                raise HttpError(500, f"Could not keep the options: {exc}") from exc

        async def yaml_open(request: Request) -> Response:
            return json_response(await asyncio.to_thread(self.yaml_open, str(request.json().get("path", ""))))

        async def yaml_save(request: Request) -> Response:
            return json_response(await asyncio.to_thread(self.yaml_save, request.json()))

        async def yaml_folder(_request: Request) -> Response:
            os.makedirs(self.yaml_folder, exist_ok=True)
            await asyncio.to_thread(system.open_folder, self.yaml_folder)
            return json_response({"path": self.yaml_folder})

        async def app_show(_request: Request) -> Response:
            """A second start of Archway asks the running one how to show itself."""
            self.last_subscriber_gone = time.monotonic()        # give the window it opens time to connect
            return json_response({"app": "archway", "version": __version__, "pages_open": len(self.subscribers)})

        async def update_check(_request: Request) -> Response:
            await self.updater.check()
            return json_response(self.updater.view())

        async def update_apply(_request: Request) -> Response:
            self.update_now()
            return json_response({"updating": self.updater.version})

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
            await self.tracker.stop()
            return json_response(self.feed.view())

        async def feed_say(request: Request) -> Response:
            body = request.json()
            return json_response(await self.feed_say(str(body.get("slot", "")), str(body.get("text", ""))))

        async def hint_request(request: Request) -> Response:
            body = request.json()
            item, check = (str(body.get(key, "")).strip() for key in ("item", "check"))
            if not item and not check:
                raise HttpError(400, "Name the item or the check.", "input")
            return json_response(await self.feed_say(str(body.get("slot", "")), f"!hint {item}" if item else f"!hint_location {check}"))

        async def site_log(_request: Request) -> Response:
            """What every player found so far, newest first."""
            rows = await asyncio.to_thread(self.sitelog.rows) if self.sitelog else []
            return json_response({"rows": rows, "site": self.site_view()})

        async def site_refresh(_request: Request) -> Response:
            return json_response({"answered": await self.refresh_site()})

        async def site_read(_request: Request) -> Response:
            if self.sitelog:
                self.sitelog.since = self.sitelog.checked
            self.publish("site", {"site": self.site_view()})
            return json_response({"site": self.site_view()})

        async def history_all(_request: Request) -> Response:
            history = self.feed.history
            entries = await asyncio.to_thread(history.entries, 5000) if history else list(self.feed.entries)
            return json_response({"entries": entries})

        async def item_list(request: Request) -> Response:
            return json_response(await self.item_list(request.query.get("slot", "")))

        async def settings_set(request: Request) -> Response:
            body = request.json()
            if isinstance(body.get("feed"), dict):
                feed = self.config.data["feed"]
                if "auto_connect" in body["feed"]:
                    feed["auto_connect"] = bool(body["feed"]["auto_connect"])
                if body["feed"].get("slots") in ("first", "all"):
                    feed["slots"] = body["feed"]["slots"]
            if isinstance(body.get("update"), dict) and "auto" in body["update"]:
                self.config.data["update"]["auto"] = bool(body["update"]["auto"])
                if self.config.data["update"]["auto"]:
                    self._spawn(self.updater.check())
            if isinstance(body.get("tools"), dict):
                for name in ("delfinovin", "poptracker"):
                    if name in body["tools"]:
                        self.config.tools[name] = str(body["tools"][name]).strip().strip('"')
            if "archipelago_dir" in body and not self.inside_archipelago:
                folder = str(body["archipelago_dir"]).strip().strip('"')
                if folder and not os.path.isfile(os.path.join(folder, os.path.basename(self.launcher.ap_launcher))):
                    raise HttpError(400, "Archipelago's launcher is not in that folder.", "input")
                self.config.data["archipelago_dir"] = folder
                if folder:
                    self.ap_dir = self.launcher.ap_dir = folder
            self._save()
            self.publish("settings", {"settings": self.settings_view()})
            self._publish_games()
            await self.refresh_setup()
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
        server.add("POST", "/api/rooms", room_add)
        server.add("POST", r"/api/rooms/([a-z0-9\-]+)/name", room_name)
        server.add("POST", r"/api/rooms/([a-z0-9\-]+)/open", room_open)
        server.add("POST", r"/api/rooms/([a-z0-9\-]+)/remove", room_remove)
        server.add("POST", "/api/games", game_add)
        server.add("POST", "/api/games/pick", games_pick)
        server.add("POST", r"/api/games/([a-z0-9\-]+)/fetch", game_fetch)
        server.add("POST", r"/api/games/([a-z0-9\-]+)/folder", game_folder)
        server.add("POST", r"/api/games/([a-z0-9\-]+)/remove", game_remove)
        server.add("POST", r"/api/games/([a-z0-9\-]+)/options", game_options)
        server.add("POST", r"/api/games/([a-z0-9\-]+)/setup", game_setup)
        server.add("POST", r"/api/games/([a-z0-9\-]+)/play", game_play)
        server.add("GET", r"/api/games/([a-z0-9\-]+)/art/(cover|hero)", game_art)
        server.add("POST", r"/api/games/([a-z0-9\-]+)/art", game_art_set)
        server.add("GET", "/api/host", host_open)
        server.add("POST", "/api/host/add", host_add)
        server.add("POST", "/api/host/remove", host_remove)
        server.add("POST", "/api/host/check", host_check)
        server.add("POST", "/api/host/generate", host_generate)
        server.add("POST", "/api/host/rules", host_rules)
        server.add("POST", "/api/host/stop", host_stop)
        server.add("POST", "/api/host/folder", host_folder)
        server.add("POST", "/api/checks", checks_open)
        server.add("POST", "/api/checks/setup", checks_setup)
        server.add("POST", "/api/checks/restart", checks_restart)
        server.add("POST", "/api/checks/yaml", checks_yaml)
        server.add("GET", "/api/library", library_list)
        server.add("POST", "/api/library/open", library_open)
        server.add("POST", "/api/library/get", library_get)
        server.add("POST", "/api/library/file", library_file)
        server.add("POST", "/api/library/newer", library_newer)
        server.add("POST", "/api/library/install", library_install)
        server.add("POST", "/api/library/remove", library_remove)
        server.add("POST", "/api/install", install)
        server.add("GET", "/api/yaml", yaml_list)
        server.add("GET", r"/api/yaml/options/([a-z0-9_]+)", yaml_options)
        server.add("POST", "/api/yaml/world", yaml_world)
        server.add("POST", "/api/yaml/open", yaml_open)
        server.add("POST", "/api/yaml/save", yaml_save)
        server.add("POST", "/api/yaml/folder", yaml_folder)
        server.add("POST", "/api/app/show", app_show)
        server.add("POST", "/api/app/shortcut", app_shortcut)
        server.add("POST", "/api/update/check", update_check)
        server.add("POST", "/api/update/apply", update_apply)
        server.add("POST", "/api/pick", pick)
        server.add("POST", "/api/feed/connect", feed_connect)
        server.add("POST", "/api/feed/disconnect", feed_disconnect)
        server.add("POST", "/api/feed/say", feed_say)
        server.add("POST", "/api/hints/request", hint_request)
        server.add("GET", "/api/items/list", item_list)
        server.add("GET", "/api/history", history_all)
        server.add("GET", "/api/log", site_log)
        server.add("POST", "/api/log/refresh", site_refresh)
        server.add("POST", "/api/log/read", site_read)
        server.add("POST", "/api/settings", settings_set)
        server.add("GET", "/api/config", config_get)
        server.add("POST", "/api/config", config_set)
