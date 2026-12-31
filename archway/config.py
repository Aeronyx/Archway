"""The player's settings: one JSON file.

    rooms   one entry per multiworld: where it is (page link, current address,
            password, seed) and its games. A game is one slot the player owns:
            which profile starts it, the slot name, the per-game choices (tracker
            on/off, controller) and the paths that profile asks for
            name is what the player calls it, if anything
            yaml is the file the game was generated with, where the player had to say
    active  the id of the room the page is showing
    player  who the player said they are in the last multiworld they added
    tools   programs shared by several games (controller bridge, a default tracker)
    library what the player chose for a game on the Games page, before it was in a multiworld, by profile
    ticked  setup checklist items the player ticked by hand, by profile
    update  whether Archway.exe updates itself

A file from before version 2, with one "room" and one list of "games", is read as
one room. The file is rewritten whole and atomically, so a crash never leaves half a file.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import tempfile
from typing import Any, Optional

DEFAULTS: dict[str, Any] = {
    "version": 2,
    "archipelago_dir": "",
    "active": "",
    "player": "",
    "feed": {"auto_connect": False, "slots": "first"},      # "first" = follow the room as the first game's slot; "all"
    "tools": {"delfinovin": "", "poptracker": ""},
    "ticked": {},
    "library": {},
    "update": {"auto": True},
    "rooms": [],
}

ROOM_DEFAULTS: dict[str, Any] = {"id": "", "name": "", "url": "", "address": "", "password": "", "seed": "", "games": []}
GAME_DEFAULTS: dict[str, Any] = {"id": "", "profile": "", "slot": "", "ap_game": "", "tracker": True, "controller": "auto", "yaml": "",
                                 "settings": {}}


class ConfigError(Exception):
    pass


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


class Config:
    def __init__(self, path: str) -> None:
        self.path = path
        self.data: dict[str, Any] = {}
        self.replace({})
        self.exists = False

    # ------------------------------------------------------------------ file
    def load(self) -> "Config":
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except FileNotFoundError:
            return self
        except (OSError, ValueError) as exc:
            raise ConfigError(f"could not read {self.path}: {exc}") from exc
        self.replace(raw)
        if "rooms" not in raw and not os.path.exists(self.path + ".v1"):
            try:                                                # an older Archway cannot read what we will save
                shutil.copy2(self.path, self.path + ".v1")
            except OSError:
                pass
        self.exists = True
        return self

    def replace(self, raw: Any) -> None:
        """Take over a whole settings object (from the file or from the settings editor)."""
        if not isinstance(raw, dict):
            raise ConfigError("the settings must be a JSON object")
        raw = dict(raw)
        old_room, old_games = raw.pop("room", None), raw.pop("games", None)
        if "rooms" not in raw:                                  # version 1: one room, one list of games
            if not isinstance(old_room or {}, dict):
                raise ConfigError('"room" must be a JSON object')
            raw["rooms"] = [{**(old_room or {}), "games": [] if old_games is None else old_games}]
        data = _merge(DEFAULTS, raw)
        data["version"] = DEFAULTS["version"]
        if not isinstance(data["ticked"], dict) or not all(isinstance(v, list) for v in data["ticked"].values()):
            raise ConfigError('"ticked" must hold a list per game')
        if not isinstance(data["rooms"], list):
            raise ConfigError('"rooms" must be a list')
        rooms, room_ids, game_ids = [], set(), set()            # game ids are unique across all rooms
        for entry in data["rooms"] or [{}]:
            if not isinstance(entry, dict):
                raise ConfigError("every room must be a JSON object")
            room = _merge(ROOM_DEFAULTS, entry)
            room["id"] = self._unique_id(str(room["id"]) or "room", room_ids)
            room_ids.add(room["id"])
            room["games"] = self._read_games(room["games"], game_ids)
            rooms.append(room)
        data["rooms"] = rooms
        if data["active"] not in room_ids:
            data["active"] = rooms[0]["id"]
        self.data = data

    def _read_games(self, entries: Any, seen: set) -> list[dict]:
        if not isinstance(entries, list):
            raise ConfigError('"games" must be a list')
        games = []
        for entry in entries:
            if not isinstance(entry, dict):
                raise ConfigError("every game must be a JSON object")
            game = _merge(GAME_DEFAULTS, entry)
            if not game["profile"] or not game["slot"]:
                raise ConfigError('every game needs a "profile" and a "slot"')
            game["id"] = self._unique_id(game["id"] or game["slot"], seen)
            seen.add(game["id"])
            games.append(game)
        return games

    def save(self) -> None:
        folder = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(folder, exist_ok=True)
        handle, temp = tempfile.mkstemp(prefix=".archway-", suffix=".tmp", dir=folder)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(self.data, out, indent=2)
                out.write("\n")
            os.replace(temp, self.path)
        except BaseException:
            try:
                os.unlink(temp)
            except OSError:
                pass
            raise
        self.exists = True

    # ------------------------------------------------------------------ access
    @staticmethod
    def _unique_id(wanted: str, taken: set) -> str:
        base = re.sub(r"[^a-z0-9]+", "-", wanted.lower()).strip("-") or "game"
        candidate, n = base, 2
        while candidate in taken:
            candidate, n = f"{base}-{n}", n + 1
        return candidate

    @property
    def rooms(self) -> list[dict]:
        return self.data["rooms"]

    @property
    def room(self) -> dict:
        """The room the page is showing. There always is one, if only an empty one."""
        return self.find_room(self.data["active"]) or self.rooms[0]

    @property
    def games(self) -> list[dict]:
        return self.room["games"]

    def find_room(self, room_id: str) -> Optional[dict]:
        return next((room for room in self.rooms if room["id"] == room_id), None)

    def room_by_url(self, url: str) -> Optional[dict]:
        return next((room for room in self.rooms if url and room["url"] == url), None)

    def add_room(self, **values: str) -> dict:
        """A new room. An empty one is filled in rather than left lying around next to it."""
        room = next((r for r in self.rooms if not (r["url"] or r["address"] or r["games"])), None)
        if room is None:
            room = _merge(ROOM_DEFAULTS, {"id": self._unique_id("room", {r["id"] for r in self.rooms})})
            self.rooms.append(room)
        room.update(values)
        return room

    def remove_room(self, room_id: str) -> bool:
        before = len(self.rooms)
        self.data["rooms"] = [r for r in self.rooms if r["id"] != room_id]
        removed = len(self.rooms) != before
        if not self.rooms:
            self.add_room()
        if not self.find_room(self.data["active"]):
            self.data["active"] = self.rooms[0]["id"]
        return removed

    @property
    def tools(self) -> dict:
        return self.data["tools"]

    def game(self, game_id: str) -> Optional[dict]:
        for game in self.games:
            if game["id"] == game_id:
                return game
        return None

    def any_game(self, game_id: str) -> Optional[dict]:
        """A game of any room, not only of the one shown."""
        return next((game for room in self.rooms for game in room["games"] if game["id"] == game_id), None)

    def room_by_seed(self, seed: str) -> Optional[dict]:
        return next((room for room in self.rooms if seed and room["seed"] == seed), None)

    def add_game(self, profile: str, slot: str, ap_game: str = "") -> dict:
        game = _merge(GAME_DEFAULTS, {"profile": profile, "slot": slot, "ap_game": ap_game})
        others = [g for room in self.rooms for g in room["games"]]
        game["id"] = self._unique_id(slot, {g["id"] for g in others})
        # a game that was set up for another room is set up for this one too, but for its patch file
        same = next((g for g in reversed(others) if g["profile"] == profile and g["ap_game"] == ap_game), None)
        if same and (ap_game or not profile.startswith("ap_")):
            game["settings"] = {k: v for k, v in same["settings"].items() if k != "patch"}
            game["tracker"], game["controller"] = same["tracker"], same["controller"]
        elif isinstance(self.data["library"].get(profile), dict):
            game["settings"] = dict(self.data["library"][profile])
        self.games.append(game)
        return game

    def remove_game(self, game_id: str) -> bool:
        before = len(self.games)
        self.room["games"] = [g for g in self.games if g["id"] != game_id]
        return len(self.games) != before

    def slot_names(self) -> list[str]:
        names: list[str] = []
        for game in self.games:
            if game["slot"] not in names:
                names.append(game["slot"])
        return names
