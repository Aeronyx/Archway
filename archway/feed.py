"""The room feed: who sent what to whom, hints, chat - for the launcher page.

One text-only session follows the room as one of the player's slots (or one
session per slot, if the player asks for that). Hint lists for all of the
player's slots come from the server's data storage over that same session.

A command for a slot that has no open session (for example "!hint" for the
second game) is sent over a short-lived session for that slot.

Logging a slot in is visible to the rest of the room, exactly like opening
Archipelago's Text Client, so nothing here connects until the player asks.
"""
from __future__ import annotations

import asyncio
import time
from collections import deque
from typing import Callable, Optional

from .apclient import ApSession, DataPackage
from .history import History

SAVE_SECONDS = 3.0            # changes to the slots' state are written together, this long after the first
RETRY_SECONDS = (2, 5, 10, 20, 30, 60)      # waits between attempts to get a lost connection back
RECEIVED_SHOWN = 150          # newest received items sent to the page per slot


class FeedError(Exception):
    pass


class FeedService:
    def __init__(self, *, datapackage: DataPackage, publish: Callable[[str, dict], None], client_uuid: str,
                 my_slots: Callable[[], list[str]], max_entries: int = 400,
                 on_lost: Optional[Callable[[], None]] = None, on_change: Optional[Callable[[str], None]] = None) -> None:
        self.datapackage = datapackage
        self.publish = publish
        self.client_uuid = client_uuid
        self.my_slots = my_slots
        self.on_lost = on_lost                       # called when the room stays away: it may have moved
        self.on_change = on_change                   # called with a slot whose items or checks changed
        self._linked: set[str] = set()               # slots that were connected: these are never given up
        self.sessions: dict[str, ApSession] = {}
        self._runners: dict[str, asyncio.Task] = {}
        self._lingering: set = set()
        self.entries: deque = deque(maxlen=max_entries)
        self._seq = 0
        self._recent: deque = deque(maxlen=64)       # (fingerprint, session, time) to drop cross-session duplicates
        self.hints: dict[str, list] = {}             # slot name -> hints
        self.items: dict[str, dict] = {}             # slot name -> {"count", "recent"}
        self.points: dict[str, dict] = {}            # slot name -> hint points and their price, as last told
        self.history: Optional[History] = None
        self._saving: Optional[asyncio.TimerHandle] = None
        self.wanted = False
        self.address = ""
        self.password = ""
        self.primary: Optional[str] = None

    # ------------------------------------------------------------------ connect / disconnect
    async def connect(self, address: str, password: str, slot_names: list[str]) -> None:
        await self.disconnect()
        if not slot_names:
            raise FeedError("add a game first: the feed follows the room as one of your slots")
        self.wanted = True
        self.address, self.password = address, password
        self.primary = slot_names[0]
        self._linked.clear()
        for name in slot_names:
            self._runners[name] = asyncio.create_task(self._run_slot(name))
        self._publish_state()

    async def disconnect(self) -> None:
        self.wanted = False
        runners, self._runners = self._runners, {}
        for session in list(self.sessions.values()):
            await session.close()
        for task in runners.values():
            task.cancel()
        self.sessions.clear()
        self.primary = None
        self.save()
        self._publish_state()

    async def forget(self) -> None:
        """Another room is being shown: nothing of this one may be left on the page."""
        await self.disconnect()
        self.entries.clear()
        self._recent.clear()
        self.hints, self.items, self.points = {}, {}, {}
        self.history = None

    # ------------------------------------------------------------------ history
    def open_history(self, history: History) -> None:
        """Continue where this multiworld's history left off. Nothing happens if it is open already."""
        if self.history and self.history.name == history.name:
            return
        self.history = history
        old = history.entries(self.entries.maxlen or 400)
        now = list(self.entries)
        self.entries.clear()
        self.entries.extend([*old, *now])
        for self._seq, entry in enumerate(self.entries, 1):
            entry["id"] = self._seq
        state = history.state()
        self.hints = {**state["hints"], **self.hints}
        self.items = {**state["items"], **self.items}

    def _changed(self) -> None:
        if self.history and not self._saving:
            self._saving = asyncio.get_running_loop().call_later(SAVE_SECONDS, self.save)

    def save(self) -> None:
        if self._saving:
            self._saving.cancel()
            self._saving = None
            if self.history:
                self.history.save_state({"hints": self.hints, "items": self.items})

    def set_hints(self, hints: dict[str, list]) -> None:
        """Hint lists as read from the site. A connected session knows them better."""
        if self.view()["state"] != "connected" and any(self.hints.get(name) != found for name, found in hints.items()):
            self.hints.update(hints)
            self._changed()
            self.publish("hints", {"hints": self.hints})

    async def set_address(self, address: str, password: str) -> None:
        """The room moved: follow it."""
        if self.wanted and (address, password) != (self.address, self.password):
            await self.connect(address, password, list(self._runners) or self.my_slots()[:1])

    async def _run_slot(self, name: str) -> None:
        failures = 0
        while self.wanted:
            session = ApSession(self.address, name, self.password, datapackage=self.datapackage, on_event=self._on_event,
                                client_uuid=self.client_uuid, want_settings=True, seed=self.history.name if self.history else "")
            self.sessions[name] = session
            await session.run()
            if not self.wanted or session.state == "refused":
                return
            failures = 0 if session.connected.is_set() else failures + 1
            if failures >= 3 and name not in self._linked:
                return
            if failures % 3 == 2 and self.on_lost:
                self.on_lost()
            await asyncio.sleep(RETRY_SECONDS[min(failures, len(RETRY_SECONDS) - 1)])

    # ------------------------------------------------------------------ events from the sessions
    def _my_numbers(self, session: ApSession) -> set[int]:
        numbers = (session.slot_number(name) for name in self.my_slots())
        return {n for n in numbers if n is not None}

    def _on_event(self, session: ApSession, kind: str, payload: dict) -> None:
        self._note_points(session)
        if self.on_change and kind in ("connected", "items", "info", "stored"):
            self.on_change(session.slot_name)
        if kind in ("state", "info"):
            self._publish_state()
        elif kind == "connected":
            self._linked.add(session.slot_name)
            if session.slot_name == self.primary or self.primary not in self.sessions:
                task = asyncio.create_task(session.watch_hints(sorted(self._my_numbers(session))))
                self._lingering.add(task)
                task.add_done_callback(self._lingering.discard)
            self._publish_state()
        elif kind == "print":
            self._add_entry(session, payload)
        elif kind == "hints":
            name = session.slot_info.get(payload["slot"], {}).get("name")
            if name in self.my_slots():
                self.hints[name] = payload["hints"]
                self._changed()
                self.publish("hints", {"hints": self.hints})
        elif kind == "items":
            normal = [session.normalize_item(i) for i in session.items[-RECEIVED_SHOWN:]]
            self.items[session.slot_name] = {"count": len(session.items), "recent": normal}
            self._changed()
            self.publish("items", {"items": self.items})
        elif kind == "problem":
            self.publish("toast", {"level": "warn", "text": payload.get("text", "")})

    def _on_side_event(self, session: ApSession, kind: str, payload: dict) -> None:
        """Short-lived sessions only contribute what the server prints, and the slot's hint points."""
        if self._note_points(session):
            self._publish_state()
        if kind == "print":
            self._add_entry(session, payload)

    def _note_points(self, session: ApSession) -> bool:
        if session.state != "connected" or session.hint_points is None:
            return False
        now = {"points": session.hint_points, "cost": session.hint_cost,
               "per_check": session.room_info.get("location_check_points")}
        changed = self.points.get(session.slot_name) != now
        self.points[session.slot_name] = now
        return changed

    def _add_entry(self, session: ApSession, payload: dict) -> None:
        now = time.monotonic()
        fingerprint = (payload.get("type"), payload.get("text"))
        for seen, owner, when in self._recent:
            if seen == fingerprint and owner is not session and now - when < 3.0:
                return                               # the same broadcast, heard on another of our sessions
        self._recent.append((fingerprint, session, now))

        mine = self._my_numbers(session)
        entry = dict(payload)
        for part in entry.get("parts", []):
            if part.get("k") == "player" and part.get("slot") in mine:
                part["me"] = True
        involved = {entry.get("sender"), entry.get("receiver"), entry.get("slot")}
        entry["mine"] = bool(involved & mine)
        if "sender" in entry:
            entry["sender_name"] = session.player_name(entry["sender"])
            entry["receiver_name"] = session.player_name(entry["receiver"])
        self._append(entry)

    def _append(self, entry: dict) -> None:
        self._seq += 1
        entry["id"] = self._seq
        entry["time"] = time.time()
        self.entries.append(entry)
        if self.history:
            self.history.add(entry)
        self.publish("feed_entry", {"entry": entry})

    # ------------------------------------------------------------------ talking to the server
    async def say(self, slot_name: str, text: str, address: str, password: str) -> str:
        """Send chat or a !command as one of the player's slots. Returns how it was sent."""
        text = text.strip()
        if not text:
            raise FeedError("nothing to send")
        session = self.sessions.get(slot_name)
        if session and session.state == "connected":
            await session.say(text)
            return "sent"
        side, task = await self._side_session(slot_name, address, password)
        await side.say(text)
        linger = asyncio.create_task(self._linger(side, task))
        self._lingering.add(linger)
        linger.add_done_callback(self._lingering.discard)
        return "sent over a short-lived connection"

    async def _side_session(self, slot_name: str, address: str, password: str) -> tuple[ApSession, asyncio.Task]:
        """Log a slot in for a moment. The caller closes it."""
        side = ApSession(address, slot_name, password, datapackage=self.datapackage,
                         on_event=self._on_side_event, items_handling=0, client_uuid=self.client_uuid)
        task = asyncio.create_task(side.run())
        try:
            await asyncio.wait_for(side.connected.wait(), 20)
        except asyncio.TimeoutError:
            pass
        if side.state != "connected":
            await side.close()
            raise FeedError(f"could not log in as {slot_name}: {side.error or 'no answer from the room'}")
        return side, task

    @staticmethod
    async def _linger(session: ApSession, task: asyncio.Task, seconds: float = 6.0) -> None:
        """Keep a short-lived session open long enough to hear the server's answer."""
        await asyncio.sleep(seconds)
        await session.close()
        await task

    def item_names(self, slot_name: str) -> list[str]:
        """Item names of a slot's game, for the hint box. Empty until a session knows the room."""
        for session in self.sessions.values():
            number = session.slot_number(slot_name)
            if number is not None:
                return self.datapackage.item_names(session.game_of(number))
        return []

    def who(self, slot_name: str) -> tuple[int, str]:
        """Number and game of a slot, (0, "") until a session knows the room."""
        for session in self.sessions.values():
            number = session.slot_number(slot_name)
            if number is not None:
                return number, session.game_of(number)
        return 0, ""

    def received(self, slot_name: str) -> list[tuple[str, int]]:
        """Name and flags of everything a slot received, if it has a session."""
        session = self.sessions.get(slot_name)
        if not session or not session.slot:
            return []
        return [(session.item_name(int(item.get("item", 0)), session.slot), int(item.get("flags", 0))) for item in session.items]

    def told(self, slot_name: str) -> dict:
        session = self.sessions.get(slot_name)
        return (session.slot_data or {}) if session else {}

    def open_checks(self, slot_name: str) -> Optional[list[str]]:
        """The checks a slot has still to do, if it has a session."""
        session = self.sessions.get(slot_name)
        if not session or not session.slot:
            return None
        return sorted((session.location_name(number, session.slot) for number in session.missing_ids), key=str.lower)

    # ------------------------------------------------------------------ what the page sees
    def view(self) -> dict:
        slots = []
        for name, session in self.sessions.items():
            slots.append({
                "name": name, "state": session.state, "error": session.error,
                "game": session.game_of(session.slot) if session.slot else "",
                "hint_points": session.hint_points, "hint_cost": session.hint_cost,
                "checked": session.checked, "total": session.total_locations,
            })
        if not self.wanted:
            state = "off"
        elif any(s["state"] == "connected" for s in slots):
            state = "connected"
        elif not slots or any(s["state"] in ("connecting", "idle") or s["name"] in self._linked and s["state"] != "refused" for s in slots):
            state = "connecting"
        else:
            state = "failed"
        return {"state": state, "primary": self.primary, "slots": slots, "points": self.points}

    def _publish_state(self) -> None:
        self.publish("feed", {"feed": self.view()})

    async def shutdown(self) -> None:
        await self.disconnect()
        for task in list(self._lingering):
            task.cancel()
