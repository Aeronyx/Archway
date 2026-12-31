"""Stand-ins used by the tests: a WebSocket server and a tiny Archipelago server.

Both listen on 127.0.0.1 on a free port and speak just enough of the real
protocols to exercise Archway's client code, including per-message compression.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import socket
import struct
import zlib
from typing import Awaitable, Callable, Optional

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def closed_port() -> int:
    """A local port on which nothing is listening."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Conn:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, deflate: bool) -> None:
        self.reader, self.writer, self.deflate = reader, writer, deflate
        self._deflater = zlib.compressobj(zlib.Z_DEFAULT_COMPRESSION, zlib.DEFLATED, -15)

    async def send_frame(self, opcode: int, payload: bytes, *, fin: bool = True, rsv1: bool = False) -> None:
        head = bytes([(0x80 if fin else 0) | (0x40 if rsv1 else 0) | opcode])
        n = len(payload)
        if n < 126:
            head += bytes([n])
        elif n < 65536:
            head += bytes([126]) + struct.pack("!H", n)
        else:
            head += bytes([127]) + struct.pack("!Q", n)
        self.writer.write(head + payload)
        await self.writer.drain()

    async def send(self, text: str, *, fragments: int = 1, compress: Optional[bool] = None) -> None:
        data = text.encode("utf-8")
        compressed = self.deflate if compress is None else (compress and self.deflate)
        if compressed:
            data = self._deflater.compress(data) + self._deflater.flush(zlib.Z_SYNC_FLUSH)
            data = data[:-4]
        size = max(1, -(-len(data) // fragments))
        chunks = [data[i:i + size] for i in range(0, len(data), size)] or [b""]
        for index, chunk in enumerate(chunks):
            await self.send_frame(0x1 if index == 0 else 0x0, chunk, fin=index == len(chunks) - 1,
                                  rsv1=compressed and index == 0)

    async def send_json(self, packets: list, **kwargs) -> None:
        await self.send(json.dumps(packets), **kwargs)

    async def recv_frame(self) -> tuple[int, bytes]:
        b1, b2 = await self.reader.readexactly(2)
        length = b2 & 0x7F
        if length == 126:
            (length,) = struct.unpack("!H", await self.reader.readexactly(2))
        elif length == 127:
            (length,) = struct.unpack("!Q", await self.reader.readexactly(8))
        if not b2 & 0x80:
            raise AssertionError("client frames must be masked")
        key = await self.reader.readexactly(4)
        payload = bytes(b ^ key[i % 4] for i, b in enumerate(await self.reader.readexactly(length)))
        return b1 & 0x0F, payload

    async def recv_json(self) -> list:
        while True:
            opcode, payload = await self.recv_frame()
            if opcode == 0x1:
                return json.loads(payload.decode("utf-8"))
            if opcode == 0x9:
                await self.send_frame(0xA, payload)
            if opcode == 0x8:
                raise ConnectionError("client closed")


class FakeWsServer:
    def __init__(self, handler: Callable[[Conn], Awaitable[None]], *, deflate: bool = False) -> None:
        self.handler, self.deflate = handler, deflate
        self.port = 0
        self.offered_extensions = ""
        self._server: Optional[asyncio.AbstractServer] = None

    async def __aenter__(self) -> "FakeWsServer":
        self._server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_exc) -> None:
        self._server.close()

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            start = await reader.readexactly(4)
            if start != b"GET ":                       # e.g. the TLS hello of a wss:// attempt: hang up at once,
                return                                 # as a real server does
            head = (start + await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
            headers = {}
            for line in head.split("\r\n")[1:]:
                if ":" in line:
                    name, value = line.split(":", 1)
                    headers[name.strip().lower()] = value.strip()
            self.offered_extensions = headers.get("sec-websocket-extensions", "")
            accept = base64.b64encode(hashlib.sha1((headers["sec-websocket-key"] + GUID).encode()).digest()).decode()
            use_deflate = self.deflate and "permessage-deflate" in self.offered_extensions
            reply = ("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     f"Sec-WebSocket-Accept: {accept}\r\n")
            if use_deflate:
                reply += "Sec-WebSocket-Extensions: permessage-deflate\r\n"
            writer.write((reply + "\r\n").encode("latin-1"))
            await writer.drain()
            await self.handler(Conn(reader, writer, use_deflate))
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError, UnicodeDecodeError, KeyError):
            pass
        finally:
            writer.close()


GAMES = {
    "Alpha": {"item_name_to_id": {"Sword": 1, "Shield": 2, "Trap Door": 3},
              "location_name_to_id": {"Cave": 10, "Tower": 11}, "checksum": "alpha-1"},
    "Beta": {"item_name_to_id": {"Boots": 1, "Hat": 2},
             "location_name_to_id": {"Shop": 10, "Roof": 11}, "checksum": "beta-1"},
    "Archipelago": {"item_name_to_id": {"Nothing": -1},
                    "location_name_to_id": {"Cheat Console": -1, "Server": -2}, "checksum": "generic-1"},
}
SLOTS = {1: ("Ann", "Alpha"), 2: ("Ben", "Beta")}
VERSION = {"major": 0, "minor": 6, "build": 8, "class": "Version"}


class FakeApServer(FakeWsServer):
    """Greets with RoomInfo, serves the data package, accepts the two slots, answers Get and Say."""

    def __init__(self, *, seed: str = "seed-123", password: str = "", deflate: bool = True) -> None:
        super().__init__(self._serve, deflate=deflate)
        self.seed, self.password = seed, password
        self.received: list = []            # every packet any client sent
        self.connections: list[Conn] = []
        self.hints: dict[str, list] = {}
        self.checked: list = []             # locations found before anyone connects

    async def broadcast(self, packets: list) -> None:
        for conn in list(self.connections):
            await conn.send_json(packets)

    async def _serve(self, conn: Conn) -> None:
        await conn.send_json([{
            "cmd": "RoomInfo", "version": VERSION, "generator_version": VERSION, "tags": ["AP"],
            "password": bool(self.password), "permissions": {}, "hint_cost": 10, "location_check_points": 1,
            "games": list(GAMES), "datapackage_checksums": {g: d["checksum"] for g, d in GAMES.items()},
            "seed_name": self.seed, "time": 0.0}])
        try:
            while True:
                for packet in await conn.recv_json():
                    self.received.append(packet)
                    await self._answer(conn, packet)
        finally:
            if conn in self.connections:
                self.connections.remove(conn)

    async def _answer(self, conn: Conn, packet: dict) -> None:
        cmd = packet.get("cmd")
        if cmd == "GetDataPackage":
            wanted = packet.get("games") or list(GAMES)
            await conn.send_json([{"cmd": "DataPackage", "data": {"games": {g: GAMES[g] for g in wanted}}}],
                                 fragments=3)
        elif cmd == "Connect":
            number = next((n for n, (name, _game) in SLOTS.items() if name == packet.get("name")), None)
            if number is None:
                await conn.send_json([{"cmd": "ConnectionRefused", "errors": ["InvalidSlot"]}])
            elif self.password and packet.get("password") != self.password:
                await conn.send_json([{"cmd": "ConnectionRefused", "errors": ["InvalidPassword"]}])
            else:
                self.connections.append(conn)
                await conn.send_json([
                    {"cmd": "Connected", "team": 0, "slot": number,
                     "players": [{"team": 0, "slot": n, "alias": name, "name": name, "class": "NetworkPlayer"}
                                 for n, (name, _game) in SLOTS.items()],
                     "missing_locations": [i for i in (10, 11) if i not in self.checked],
                     "checked_locations": self.checked, "hint_points": 4,
                     "slot_info": {str(n): {"name": name, "game": game, "type": 1, "group_members": [],
                                            "class": "NetworkSlot"} for n, (name, game) in SLOTS.items()}},
                    {"cmd": "ReceivedItems", "index": 0,
                     "items": [{"item": 1, "location": 10, "player": 2, "flags": 1, "class": "NetworkItem"}]},
                ])
        elif cmd == "Get":
            await conn.send_json([{"cmd": "Retrieved", "keys": {k: self.hints.get(k) for k in packet.get("keys", [])}}])
        elif cmd == "Say":
            await self.broadcast([{"cmd": "PrintJSON", "type": "Chat", "team": 0, "slot": 1,
                                   "message": packet.get("text", ""),
                                   "data": [{"text": "Ann: " + packet.get("text", "")}]}])
