"""What happened in a room, kept on disk so it is still there after Archway was closed.

Up to three files per multiworld, in archway-history/ next to the settings file:

    <name>.jsonl   one feed entry per line: items, hints, chat, goals
    <name>.json    the last known state of the player's slots: found and remaining
                   locations by name, hints, received items
    <name>.log.json   what every player found, from the site (see sitelog.py)

The name is the multiworld's seed, so the history follows a room to another address.
A file that cannot be read or written only costs history, never the feed itself.
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from typing import Any

log = logging.getLogger("archway")

KEPT_ENTRIES = 20000                      # per room; the oldest go first
PASSING = ("Join", "Part", "Tutorial", "TagsChanged", "CommandResult", "AdminCommandResult", "Countdown")   # not worth keeping


class History:
    def __init__(self, folder: str, name: str) -> None:
        base = os.path.join(folder, re.sub(r"[^A-Za-z0-9_\-]", "_", name)[:100] or "room")
        self.name = name
        self.entries_path, self.state_path, self.log_path = base + ".jsonl", base + ".json", base + ".log.json"

    # ------------------------------------------------------------------ entries
    def entries(self, limit: int) -> list[dict]:
        """The newest entries, oldest first. A line cut short by a crash is skipped."""
        try:
            with open(self.entries_path, "r", encoding="utf-8", errors="replace") as handle:
                lines = handle.readlines()
        except OSError:
            return []
        if len(lines) > KEPT_ENTRIES * 1.2:
            lines = lines[-KEPT_ENTRIES:]
            self._write(self.entries_path, "".join(lines))
        found = []
        for line in lines[-limit:]:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and isinstance(entry.get("parts"), list):
                found.append(entry)
        return found

    def add(self, entry: dict) -> None:
        if entry.get("type") in PASSING:
            return
        try:
            os.makedirs(os.path.dirname(self.entries_path), exist_ok=True)
            with open(self.entries_path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError as exc:
            log.warning("could not keep the history: %s", exc)

    # ------------------------------------------------------------------ state
    @staticmethod
    def _read(path: str) -> dict:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def read_log(self) -> dict:
        return self._read(self.log_path)

    def write_log(self, data: dict) -> None:
        self._write(self.log_path, json.dumps(data, ensure_ascii=False, separators=(",", ":")))

    def state(self) -> dict[str, Any]:
        data = self._read(self.state_path)
        return {key: data[key] if isinstance(data.get(key), dict) else {} for key in ("progress", "hints", "items")}

    def save_state(self, state: dict) -> None:
        self._write(self.state_path, json.dumps(state, ensure_ascii=False))

    @staticmethod
    def _write(path: str, text: str) -> None:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            handle, temp = tempfile.mkstemp(prefix=".archway-", suffix=".tmp", dir=os.path.dirname(path))
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                out.write(text)
            os.replace(temp, path)
        except OSError as exc:
            log.warning("could not keep the history: %s", exc)
