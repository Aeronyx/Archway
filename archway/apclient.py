"""A text-only Archipelago client: just enough of the network protocol to follow a room.

It logs in to one slot with the "TextOnly" tag, the same way Archipelago's own
Text Client does, and turns what the server sends into plain dictionaries:

  * chat, item and hint messages (PrintJSON) with ids resolved to names,
  * the items the slot has received so far, and the locations it has found and not found,
  * the hint lists the server keeps in its data storage.

It never sends location checks. Protocol reference: docs/network protocol.md
in the Archipelago repository.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import ssl
import time
import uuid as _uuid
from typing import Any, Callable, Iterable, Optional

from .room import schemes_for, split_address
from .ws import ConnectionClosed, WebSocket, WebSocketError

PING_SECONDS = 20.0             # a ping this often; a healthy server answers each
SILENT_SECONDS = 50.0           # nothing heard for this long: the connection is dead, whatever Windows says

REFUSAL_TEXT = {
    "InvalidSlot": "there is no slot with that name in this room",
    "InvalidGame": "the slot exists but is for a different game",
    "IncompatibleVersion": "the server does not accept this client version",
    "InvalidPassword": "wrong or missing room password",
    "InvalidItemsHandling": "the server rejected the item settings",
}


def _safe_name(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "_", name)


class DataPackage:
    """Item and location names per game, kept on disk by checksum so each is fetched once."""

    def __init__(self, cache_dir: str, read_only_dirs: Iterable[str] = ()) -> None:
        self.cache_dir = cache_dir
        self.read_only_dirs = tuple(d for d in read_only_dirs if d)
        self._games: dict[str, dict[str, Any]] = {}

    def has(self, game: str, checksum: str) -> bool:
        loaded = self._games.get(game)
        if loaded and loaded["checksum"] == checksum:
            return True
        for base in (self.cache_dir, *self.read_only_dirs):
            path = os.path.join(base, _safe_name(game), f"{checksum}.json")
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and "item_name_to_id" in data:
                self._remember(game, checksum, data)
                return True
        return False

    def store(self, game: str, data: dict) -> None:
        checksum = str(data.get("checksum") or "")
        self._remember(game, checksum, data)
        if not checksum:
            return
        try:
            folder = os.path.join(self.cache_dir, _safe_name(game))
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, f"{checksum}.json"), "w", encoding="utf-8") as handle:
                json.dump(data, handle)
        except OSError:
            pass                                     # the cache is a convenience only

    def _remember(self, game: str, checksum: str, data: dict) -> None:
        items = {int(v): k for k, v in (data.get("item_name_to_id") or {}).items()}
        locations = {int(v): k for k, v in (data.get("location_name_to_id") or {}).items()}
        self._games[game] = {"checksum": checksum, "items": items, "locations": locations}

    def location_names(self, game: str) -> list[str]:
        return sorted(self._games.get(game, {}).get("locations", {}).values(), key=str.lower)

    def item_name(self, game: str, item_id: int) -> str:
        for g in (game, "Archipelago"):
            name = self._games.get(g, {}).get("items", {}).get(item_id)
            if name:
                return name
        return f"Item {item_id}"

    def location_name(self, game: str, location_id: int) -> str:
        for g in (game, "Archipelago"):
            name = self._games.get(g, {}).get("locations", {}).get(location_id)
            if name:
                return name
        return f"Location {location_id}"

    def item_names(self, game: str) -> list[str]:
        return sorted(self._games.get(game, {}).get("items", {}).values(), key=str.lower)


EventHandler = Callable[["ApSession", str, dict], None]


class ApSession:
    """One connection to the server, logged in as one slot."""

    def __init__(self, address: str, slot_name: str, password: str = "", *, datapackage: DataPackage,
                 on_event: Optional[EventHandler] = None, items_handling: int = 0b111,
                 tags: Iterable[str] = ("TextOnly",), client_uuid: str = "", game: str = "", seed: str = "",
                 want_settings: bool = False) -> None:
        self.address = address
        self.slot_name = slot_name
        self.password = password
        self.datapackage = datapackage
        self.on_event = on_event
        self.items_handling = items_handling
        self.tags = list(tags)
        self.game = game                      # empty for a text-only client: the server skips game validation
        self.slot_data: Optional[dict] = {} if want_settings else None      # what the game's own client is told
        self.seed = seed                      # the multiworld that must answer; "" for any
        self.client_uuid = client_uuid or _uuid.uuid4().hex

        self.state = "idle"                   # idle, connecting, connected, refused, error, closed
        self.error = ""
        self.room_info: dict = {}
        self.team = 0
        self.slot = 0
        self.slot_info: dict[int, dict] = {}  # slot number -> {"name", "game", "type"}
        self.aliases: dict[int, str] = {}
        self.hint_points: Optional[int] = None
        self.checked_ids: set[int] = set()    # this slot's locations: found, and still to find
        self.missing_ids: set[int] = set()
        self.items: list[dict] = []           # raw NetworkItem dicts, in the order the server lists them
        self.hints: dict[str, list] = {}      # data storage key -> raw hint list
        self.stored: dict[str, Any] = {}      # other data storage that was asked for with watch_keys
        self.connected = asyncio.Event()
        self.finished = asyncio.Event()

        self._ws: Optional[WebSocket] = None
        self._awaiting_package = False
        self._closing = False

    # ------------------------------------------------------------------ helpers
    def _emit(self, kind: str, payload: Optional[dict] = None) -> None:
        if self.on_event:
            try:
                self.on_event(self, kind, payload or {})
            except Exception:                  # a faulty listener must not take the connection down
                import logging
                logging.getLogger("archway").exception("event handler failed")

    def _set_state(self, state: str, error: str = "") -> None:
        self.state = state
        self.error = error
        self._emit("state", {"state": state, "error": error})

    def game_of(self, slot: int) -> str:
        return self.slot_info.get(slot, {}).get("game", "")

    def player_name(self, slot: int) -> str:
        if slot == 0:
            return "Archipelago"
        return self.aliases.get(slot) or self.slot_info.get(slot, {}).get("name") or f"Player {slot}"

    def slot_number(self, name: str) -> Optional[int]:
        for number, info in self.slot_info.items():
            if info.get("name") == name:
                return number
        return None

    def item_name(self, item_id: int, owner_slot: int) -> str:
        return self.datapackage.item_name(self.game_of(owner_slot), item_id)

    def location_name(self, location_id: int, owner_slot: int) -> str:
        return self.datapackage.location_name(self.game_of(owner_slot), location_id)

    @property
    def checked(self) -> int:
        return len(self.checked_ids)

    @property
    def total_locations(self) -> int:
        return len(self.checked_ids) + len(self.missing_ids)

    @property
    def hint_cost(self) -> Optional[int]:
        """Hint points one hint costs this slot, as the server computes it."""
        percent = self.room_info.get("hint_cost")
        if percent is None or not self.total_locations:
            return None
        return max(1, int(percent * 0.01 * self.total_locations)) if percent else 0

    # ------------------------------------------------------------------ sending
    async def send(self, packets: list[dict]) -> None:
        if not self._ws:
            raise ConnectionClosed(1006, "not connected")
        await self._ws.send(json.dumps(packets))

    async def say(self, text: str) -> None:
        await self.send([{"cmd": "Say", "text": text}])

    async def watch_hints(self, slots: Iterable[int]) -> None:
        """Fetch the hint lists of these slots and ask to be told when they change."""
        await self.watch_keys([f"_read_hints_{self.team}_{slot}" for slot in slots])

    async def watch_keys(self, keys: list[str]) -> None:
        if keys:
            try:
                await self.send([{"cmd": "Get", "keys": keys}, {"cmd": "SetNotify", "keys": keys}])
            except WebSocketError:
                pass                           # the connection ended first; the next one asks again

    async def close(self) -> None:
        self._closing = True
        if self._ws:
            await self._ws.close()

    # ------------------------------------------------------------------ main loop
    async def run(self) -> None:
        """Connect, log in, and process what the server sends until the connection ends."""
        self._set_state("connecting")
        parts = split_address(self.address)
        if not parts:
            self._set_state("error", "not a valid address")
            self.finished.set()
            return
        host, port = parts
        last: Optional[BaseException] = None
        for scheme in schemes_for(host):
            try:
                self._ws = await WebSocket.connect(f"{scheme}://{host}:{port}", timeout=10)
                break
            except (WebSocketError, OSError, ssl.SSLError, asyncio.TimeoutError) as exc:
                last = exc
        if not self._ws:
            self._set_state("error", f"could not connect to {self.address} ({last})")
            self.finished.set()
            return

        keepalive = asyncio.create_task(self._keepalive())
        try:
            while True:
                message = await self._ws.recv()
                if not isinstance(message, str):
                    continue
                for packet in json.loads(message):
                    if isinstance(packet, dict):
                        await self._handle(packet)
        except ConnectionClosed as exc:
            if self.state not in ("refused", "error"):
                self._set_state("closed", "" if self._closing or exc.code in (1000, 1001) else str(exc))
        except (WebSocketError, ValueError) as exc:
            self._set_state("error", str(exc))
        finally:
            keepalive.cancel()
            await self._ws.close()
            self._ws = None
            self.finished.set()

    async def _keepalive(self) -> None:
        while True:
            await asyncio.sleep(PING_SECONDS)
            if self._ws:
                if time.monotonic() - self._ws.heard > SILENT_SECONDS:
                    self._ws.abort()
                    return
                try:
                    await self._ws.ping()
                except WebSocketError:
                    return

    async def _send_connect(self) -> None:
        version = self.room_info.get("version") or {"major": 0, "minor": 6, "build": 0, "class": "Version"}
        await self.send([{
            "cmd": "Connect", "password": self.password or None, "name": self.slot_name, "game": self.game,
            "uuid": self.client_uuid, "version": version, "items_handling": self.items_handling,
            "tags": self.tags, "slot_data": self.slot_data is not None,
        }])

    async def _handle(self, packet: dict) -> None:
        cmd = packet.get("cmd")
        if cmd == "RoomInfo":
            self.room_info = packet
            if self.seed and packet.get("seed_name") not in (None, "", self.seed):
                self._set_state("error", "another room answers at that address now")     # do not log in there
                await self._ws.close()
                return
            checksums = packet.get("datapackage_checksums") or {}
            games = packet.get("games") or list(checksums)
            missing = [g for g in games if not self.datapackage.has(g, str(checksums.get(g, "")))]
            if missing:
                self._awaiting_package = True
                await self.send([{"cmd": "GetDataPackage", "games": missing}])
            else:
                await self._send_connect()
        elif cmd == "DataPackage":
            for game, data in ((packet.get("data") or {}).get("games") or {}).items():
                if isinstance(data, dict):
                    self.datapackage.store(game, data)
            if self._awaiting_package:
                self._awaiting_package = False
                await self._send_connect()
        elif cmd == "Connected":
            self.team = packet.get("team", 0)
            self.slot = packet.get("slot", 0)
            self.slot_info = {int(k): {"name": v.get("name", ""), "game": v.get("game", ""), "type": v.get("type", 1)}
                              for k, v in (packet.get("slot_info") or {}).items()}
            if self.slot_data is not None and isinstance(packet.get("slot_data"), dict):
                self.slot_data = packet["slot_data"]
            self._read_players(packet.get("players"))
            self.hint_points = packet.get("hint_points")
            self.checked_ids = {int(i) for i in packet.get("checked_locations") or []}
            self.missing_ids = {int(i) for i in packet.get("missing_locations") or []} - self.checked_ids
            self._set_state("connected")
            self.connected.set()
            self._emit("connected")
        elif cmd == "ConnectionRefused":
            errors = packet.get("errors") or []
            text = "; ".join(REFUSAL_TEXT.get(e, e) for e in errors) or "the server refused the connection"
            self._set_state("refused", text)
            self.connected.set()               # wake anyone waiting; they check .state
            await self.close()
        elif cmd == "ReceivedItems":
            index = packet.get("index", 0)
            items = [i for i in packet.get("items") or [] if isinstance(i, dict)]
            if index == 0:
                self.items = items
            elif index == len(self.items):
                self.items.extend(items)
            else:                              # out of step with the server: ask for the full list again
                await self.send([{"cmd": "Sync"}])
                return
            self._emit("items", {"new": len(items) if index else 0})
        elif cmd == "RoomUpdate":
            if "hint_points" in packet:
                self.hint_points = packet["hint_points"]
            if "players" in packet:
                self._read_players(packet["players"])
            if "checked_locations" in packet:
                found = {int(i) for i in packet["checked_locations"] or []}
                self.checked_ids |= found
                self.missing_ids -= found
            self._emit("info")
        elif cmd == "PrintJSON":
            self._emit("print", self.render(packet))
        elif cmd == "Retrieved":
            for key, value in (packet.get("keys") or {}).items():
                self._store_key(key, value)
        elif cmd == "SetReply":
            self._store_key(str(packet.get("key", "")), packet.get("value"))
        elif cmd == "InvalidPacket":
            self._emit("problem", {"text": str(packet.get("text", "the server rejected a packet"))})

    def _read_players(self, players: Any) -> None:
        for player in players or []:
            if isinstance(player, dict) and player.get("team") == self.team:
                self.aliases[int(player.get("slot", 0))] = player.get("alias") or player.get("name") or ""

    def _store_key(self, key: str, value: Any) -> None:
        if key.startswith("_read_hints_"):
            self.hints[key] = value if isinstance(value, list) else []
            try:
                slot = int(key.rsplit("_", 1)[1])
            except ValueError:
                return
            self._emit("hints", {"slot": slot, "hints": [self.normalize_hint(h) for h in self.hints[key]
                                                         if isinstance(h, dict)]})
        else:
            self.stored[key] = value
            self._emit("stored")

    # ------------------------------------------------------------------ turning packets into plain data
    def normalize_hint(self, hint: dict) -> dict:
        receiving = int(hint.get("receiving_player", 0))
        finding = int(hint.get("finding_player", 0))
        return {
            "receiving": receiving, "receiving_name": self.player_name(receiving),
            "finding": finding, "finding_name": self.player_name(finding),
            "item": self.item_name(int(hint.get("item", 0)), receiving),
            "location": self.location_name(int(hint.get("location", 0)), finding),
            "entrance": hint.get("entrance") or "",
            "found": bool(hint.get("found")),
            "flags": int(hint.get("item_flags", 0)),
            "status": int(hint.get("status", 0)),
        }

    def normalize_item(self, item: dict) -> dict:
        """One received item of this session's slot."""
        sender = int(item.get("player", 0))
        return {
            "item": self.item_name(int(item.get("item", 0)), self.slot),
            "flags": int(item.get("flags", 0)),
            "sender": sender, "sender_name": self.player_name(sender),
            "location": self.location_name(int(item.get("location", 0)), sender),
        }

    def render(self, packet: dict) -> dict:
        """A PrintJSON packet as {"type", "parts", "text", ...} with every id replaced by its name."""
        parts: list[dict] = []
        for part in packet.get("data") or []:
            if not isinstance(part, dict):
                continue
            kind = part.get("type") or "text"
            text = str(part.get("text", ""))
            owner = int(part.get("player") or 0)
            try:
                if kind == "player_id":
                    slot = int(text)
                    parts.append({"k": "player", "text": self.player_name(slot), "slot": slot})
                elif kind == "item_id":
                    parts.append({"k": "item", "text": self.item_name(int(text), owner),
                                  "flags": int(part.get("flags") or 0), "slot": owner})
                elif kind == "location_id":
                    parts.append({"k": "location", "text": self.location_name(int(text), owner), "slot": owner})
                elif kind == "player_name":
                    parts.append({"k": "player", "text": text})
                elif kind == "item_name":
                    parts.append({"k": "item", "text": text, "flags": int(part.get("flags") or 0)})
                elif kind == "location_name":
                    parts.append({"k": "location", "text": text})
                elif kind == "entrance_name":
                    parts.append({"k": "entrance", "text": text})
                elif kind == "hint_status":
                    parts.append({"k": "status", "text": text, "status": int(part.get("hint_status") or 0)})
                elif kind == "color":
                    parts.append({"k": "text", "text": text, "color": str(part.get("color") or "")})
                else:
                    parts.append({"k": "text", "text": text})
            except ValueError:
                parts.append({"k": "text", "text": text})

        entry: dict = {"type": packet.get("type") or "Text", "parts": parts,
                       "text": "".join(p["text"] for p in parts)}
        item = packet.get("item")
        if isinstance(item, dict) and "receiving" in packet:
            sender = int(item.get("player", 0))
            receiver = int(packet.get("receiving") or 0)
            entry.update({
                "sender": sender, "receiver": receiver, "flags": int(item.get("flags", 0)),
                "item": self.item_name(int(item.get("item", 0)), receiver),
                "location": self.location_name(int(item.get("location", 0)), sender),
            })
        if "found" in packet:
            entry["found"] = bool(packet["found"])
        if "slot" in packet:
            entry["slot"] = packet.get("slot")
        if "message" in packet:
            entry["message"] = packet.get("message")
        return entry
