"""The whole multiworld's log, read from the web host's public trackers.

The host's own log is only shown to whoever owns the room. But the tracker API
anyone with the room link can read lists every item each slot has received, with
who found it and where, and that is every check done so far. Nobody is logged in
for this, so nothing shows up in the room.

What the site does not tell is when something was found. It is asked every now and
then, and an item carries the time at which it was first seen. After a gap that is
only "by then", and for what was there the first time it is unknown.

    /api/tracker/<id>          items received, locations done and hints per slot (the site refreshes it once a minute)
    /api/static_tracker/<id>   games, and the checksum of each game's names
    /api/datapackage/<sum>     the names of one game
    /generic_tracker/<id>/0/<slot>   a page with every location of one slot, ticked or not
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import time
import urllib.error
from typing import Any, Optional

from . import room as roomlib
from .apclient import DataPackage
from .history import History

log = logging.getLogger("archway")

GAP_SECONDS = 600.0             # seen this long after the look before: the time is only a "by"
KEPT_LOOKS = 5000
_CELLS = re.compile(r"<td[^>]*>(.*?)</td>", re.S)


def _site(urls: roomlib.RoomUrls) -> str:
    return urls.page[:-len(f"/room/{urls.room_id}")]


async def _json(url: str) -> dict:
    data = json.loads(await asyncio.to_thread(roomlib._http_get, url, 20.0))
    if not isinstance(data, dict):
        raise ValueError("not what was expected")
    return data


def slot_locations(page: str) -> Optional[tuple[list[str], list[str]]]:
    """(found, left) from a slot's tracker page, or None if it does not look as expected."""
    start = page.find('id="locations-table"')
    end = page.find("</table>", start)
    if start < 0 or end < 0:
        return None
    found, left = [], []
    for row in page[start:end].split("<tr")[1:]:
        cells = [html.unescape(re.sub(r"<[^>]*>", "", cell)).strip() for cell in _CELLS.findall(row)]
        if len(cells) >= 2 and cells[0]:
            (found if cells[1] else left).append(cells[0])
    return (found, left) if found or left else None


class SiteLog:
    """One multiworld's log. Kept on disk next to its history."""

    def __init__(self, history: History, datapackage: DataPackage) -> None:
        self.datapackage = datapackage
        self.history = history
        self.tracker = ""
        self.players: list[list[str]] = []            # [name, game] in slot order
        self.checksums: dict[str, str] = {}
        self.items: dict[str, list] = {}              # receiving slot -> [item, location, finder, flags] in order
        self.looks: list[list] = []                   # [time of the look before, time, {receiving slot: how many}]
        self.checked = 0.0                            # when the site last answered
        self.done: dict[int, list[int]] = {}          # slot -> locations found
        self.raw_hints: dict[int, list] = {}          # slot -> [receiver, finder, location, item, found, entrance, flags, status]
        for key, value in history.read_log().items():
            if type(value) is type(getattr(self, key, None)) and key in ("tracker", "players", "checksums", "items", "looks", "checked"):
                setattr(self, key, value)
        self.since = self.checked                     # what is seen from now on is new to the player

    # ------------------------------------------------------------------ the site
    async def refresh(self, urls: roomlib.RoomUrls) -> bool:
        """Ask the site. False, with the log left as it was, if it did not answer as expected."""
        try:
            if not self.tracker or not self.players or not self.checksums:
                status = await roomlib.site_status(urls)
                if not status.tracker or not status.players:
                    return False
                fixed = await _json(f"{_site(urls)}/api/static_tracker/{status.tracker}")
                checksums = {str(game): str(entry.get("checksum", "")) for game, entry in fixed["datapackage"].items()}
                self.tracker, self.players, self.checksums = status.tracker, status.players, checksums
            for game in {game for _name, game in self.players}:
                checksum = self.checksums.get(game, "")
                if re.fullmatch(r"[0-9A-Za-z\-]{1,64}", checksum) and not self.datapackage.has(game, checksum):
                    self.datapackage.store(game, await _json(f"{_site(urls)}/api/datapackage/{checksum}"))
            self._take(await _json(f"{_site(urls)}/api/tracker/{self.tracker}"))
        except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log.info("the site's tracker did not help: %s", exc)
            return False
        return True

    def _take(self, data: dict) -> None:
        items = {str(int(entry["player"])): [[int(n) for n in item[:4]] for item in entry["items"]]
                 for entry in data["player_items_received"] if entry.get("team", 0) == 0}
        self.done = {int(entry["player"]): [int(n) for n in entry["locations"]]
                     for entry in data["player_checks_done"] if entry.get("team", 0) == 0}
        self.raw_hints = {int(entry["player"]): [hint for hint in entry["hints"] if isinstance(hint, list) and len(hint) >= 7]
                          for entry in data.get("hints") or [] if entry.get("team", 0) == 0}
        now = time.time()
        counts = {slot: len(received) for slot, received in items.items()}
        if not self.looks or counts != self.looks[-1][2]:
            self.looks.append([self.checked, now, counts])
            del self.looks[1:max(1, len(self.looks) - KEPT_LOOKS)]
        self.items, self.checked = items, now
        self.history.write_log({"tracker": self.tracker, "players": self.players, "checksums": self.checksums,
                                "items": self.items, "looks": self.looks, "checked": self.checked})

    async def locations(self, urls: roomlib.RoomUrls, slot_name: str) -> Optional[tuple[list[str], list[str]]]:
        """(found, left) of one slot, from its page on the site."""
        number = self.number(slot_name)
        if not self.tracker or not number:
            return None
        try:
            page = await asyncio.to_thread(roomlib._http_get, f"{_site(urls)}/generic_tracker/{self.tracker}/0/{number}", 20.0)
        except (urllib.error.URLError, OSError, ValueError):
            return None
        return slot_locations(page)

    # ------------------------------------------------------------------ what the page sees
    def number(self, slot_name: str) -> int:
        return next((n for n, (name, _game) in enumerate(self.players, 1) if name == slot_name), 0)

    def links(self, urls: Optional[roomlib.RoomUrls]) -> dict:
        if not urls or not self.tracker:
            return {"multiworld": "", "slots": {}}
        base = f"{_site(urls)}/tracker/{self.tracker}"
        return {"multiworld": base, "slots": {name: f"{base}/0/{n}" for n, (name, _game) in enumerate(self.players, 1)}}

    def found_names(self, slot_name: str) -> list[str]:
        number = self.number(slot_name)
        return [self.datapackage.location_name(self.players[number - 1][1], i) for i in self.done.get(number, [])] if number else []

    def _player(self, number: int) -> list[str]:
        return self.players[number - 1] if 0 < number <= len(self.players) else ["Archipelago", "Archipelago"]

    def hints(self, slot_name: str) -> list[dict]:
        """The hints of one slot, in the form the feed has them."""
        out = []
        for hint in self.raw_hints.get(self.number(slot_name), []):
            receiving, finding, location, item, found, entrance, flags = hint[:7]
            receiver, finder = self._player(int(receiving)), self._player(int(finding))
            out.append({"receiving": int(receiving), "receiving_name": receiver[0], "finding": int(finding), "finding_name": finder[0],
                        "item": self.datapackage.item_name(receiver[1], int(item)), "location": self.datapackage.location_name(finder[1], int(location)),
                        "entrance": str(entrance or ""), "found": bool(found), "flags": int(flags), "status": int(hint[7]) if len(hint) > 7 else 0})
        return out

    def _seen(self, slot: str) -> list[tuple[float, bool]]:
        """For each item of a slot, in order: when it was first seen (0 = already there at the first look), and
        whether that is only a "by"."""
        out: list[tuple[float, bool]] = []
        for index, (before, when, counts) in enumerate(self.looks):
            more = counts.get(slot, 0) - len(out)
            out += [(when if index else 0.0, when - before > GAP_SECONDS)] * max(0, more)
        return out

    def new_count(self) -> int:
        if not self.since:
            return 0
        return sum(1 for slot in self.items for when, _by in self._seen(slot) if when > self.since)

    def rows(self) -> list[dict]:
        """Everything found so far, newest first. Things first seen together are in order of who found them;
        "order" is the place of an item among those its receiver got, which the site does tell."""
        for game, checksum in self.checksums.items():
            self.datapackage.has(game, checksum)      # names from disk, for when the site is out of reach
        rows: list[dict[str, Any]] = []
        for slot, received in self.items.items():
            receiver = self._player(int(slot))
            for order, ((item, location, finder, flags), (when, by)) in enumerate(zip(received, self._seen(slot))):
                who = self._player(finder)
                rows.append({"time": when, "by": by, "order": order, "new": bool(self.since and when > self.since), "finder": who[0], "receiver": receiver[0],
                             "item": self.datapackage.item_name(receiver[1], item),
                             "location": self.datapackage.location_name(who[1], location), "flags": flags})
        rows.sort(key=lambda row: (-row["time"], row["finder"].lower()))
        return rows
