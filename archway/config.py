"""The player's settings: one JSON file.

    room    where the multiworld is (page link, current address, password, seed)
    games   one entry per slot the player owns: which profile starts it, the slot
            name, the per-game choices (tracker on/off, controller) and the paths
            that profile asks for
    tools   programs shared by several games (controller bridge, a default tracker)

The file is rewritten whole and atomically, so a crash never leaves half a file.
"""
from __future__ import annotations

import copy
import json
import os
import re
import tempfile
from typing import Any, Optional

DEFAULTS: dict[str, Any] = {
    "version": 1,
    "archipelago_dir": "",
    "room": {"url": "", "address": "", "password": "", "seed": ""},
    "feed": {"auto_connect": False, "slots": "first"},      # "first" = follow the room as the first game's slot; "all"
    "tools": {"delfinovin": "", "poptracker": ""},
    "games": [],
}

GAME_DEFAULTS: dict[str, Any] = {"id": "", "profile": "", "slot": "", "tracker": True, "controller": "auto",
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
        self.data: dict[str, Any] = copy.deepcopy(DEFAULTS)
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
        self.exists = True
        return self

    def replace(self, raw: Any) -> None:
        """Take over a whole settings object (from the file or from the settings editor)."""
        if not isinstance(raw, dict):
            raise ConfigError("the settings must be a JSON object")
        data = _merge(DEFAULTS, raw)
        if not isinstance(data.get("games"), list):
            raise ConfigError('"games" must be a list')
        games, seen = [], set()
        for entry in data["games"]:
            if not isinstance(entry, dict):
                raise ConfigError("every game must be a JSON object")
            game = _merge(GAME_DEFAULTS, entry)
            if not game["profile"] or not game["slot"]:
                raise ConfigError('every game needs a "profile" and a "slot"')
            game["id"] = self._unique_id(game["id"] or game["slot"], seen)
            seen.add(game["id"])
            games.append(game)
        data["games"] = games
        self.data = data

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
    def room(self) -> dict:
        return self.data["room"]

    @property
    def games(self) -> list[dict]:
        return self.data["games"]

    @property
    def tools(self) -> dict:
        return self.data["tools"]

    def game(self, game_id: str) -> Optional[dict]:
        for game in self.games:
            if game["id"] == game_id:
                return game
        return None

    def add_game(self, profile: str, slot: str) -> dict:
        game = _merge(GAME_DEFAULTS, {"profile": profile, "slot": slot})
        game["id"] = self._unique_id(slot, {g["id"] for g in self.games})
        self.games.append(game)
        return game

    def remove_game(self, game_id: str) -> bool:
        before = len(self.games)
        self.data["games"] = [g for g in self.games if g["id"] != game_id]
        return len(self.games) != before

    def slot_names(self) -> list[str]:
        names: list[str] = []
        for game in self.games:
            if game["slot"] not in names:
                names.append(game["slot"])
        return names
