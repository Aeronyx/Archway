"""The WebSocket client, the room probe and lookup, and the Archipelago session."""
from __future__ import annotations

import asyncio
import json
import os
import ssl
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import HTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import mock_site                                             # noqa: E402
from archway import room, tls                                # noqa: E402
from archway.apclient import ApSession, DataPackage          # noqa: E402
from archway.ws import ConnectionClosed, WebSocket           # noqa: E402
from tests.fakes import Conn, FakeApServer, FakeWsServer, closed_port   # noqa: E402


class QuietSite(mock_site.Handler):
    def log_message(self, fmt, *args) -> None:               # the stand-in site need not narrate the tests
        pass


class WebSocketTests(unittest.IsolatedAsyncioTestCase):
    async def test_text_fragments_compression_ping_and_close(self) -> None:
        big = "x" * 70000 + " snowman \u2603"
        seen: dict = {}

        async def handler(conn: Conn) -> None:
            await conn.send("plain", compress=False)
            await conn.send("squeezed")
            await conn.send(big, fragments=4)                    # compressed and split over four frames
            await conn.send_frame(0x9, b"are you there")         # ping, answered when the client next reads
            seen["text"] = await conn.recv_frame()
            seen["pong"] = await conn.recv_frame()
            await conn.send_frame(0x8, b"\x03\xe8bye")           # close 1000
            seen["close"] = await conn.recv_frame()

        async with FakeWsServer(handler, deflate=True) as server:
            ws = await WebSocket.connect(f"ws://127.0.0.1:{server.port}")
            self.assertTrue(ws.compressed)
            self.assertIn("permessage-deflate", server.offered_extensions)
            self.assertEqual(await ws.recv(), "plain")
            self.assertEqual(await ws.recv(), "squeezed")
            self.assertEqual(await ws.recv(), big)
            await ws.send("hello \u00e9")
            with self.assertRaises(ConnectionClosed) as closed:
                await ws.recv()
            self.assertEqual(closed.exception.code, 1000)
            await asyncio.sleep(0.05)
        self.assertEqual(seen["pong"], (0xA, b"are you there"))
        self.assertEqual(seen["text"], (0x1, "hello \u00e9".encode("utf-8")))
        self.assertEqual(seen["close"][0], 0x8)

    async def test_server_without_compression(self) -> None:
        async def handler(conn: Conn) -> None:
            await conn.send("hi")
            await conn.recv_frame()

        async with FakeWsServer(handler, deflate=False) as server:
            ws = await WebSocket.connect(f"ws://127.0.0.1:{server.port}")
            self.assertFalse(ws.compressed)
            self.assertEqual(await ws.recv(), "hi")
            await ws.close()

    async def test_refused(self) -> None:
        with self.assertRaises(OSError):
            await WebSocket.connect(f"ws://127.0.0.1:{closed_port()}", timeout=5)


class AddressTests(unittest.TestCase):
    def test_what_a_player_may_type(self) -> None:
        parse = room.parse_address_input
        self.assertEqual(parse("38281", "archipelago.gg"), "archipelago.gg:38281")
        self.assertEqual(parse(" /connect archipelago.gg:5 "), "archipelago.gg:5")
        self.assertEqual(parse("wss://host.example:123/"), "host.example:123")
        self.assertEqual(parse("Name:None@host.example:123"), "host.example:123")
        for bad in ("", "abc", "70000", "host:0", "host:99999"):
            self.assertIsNone(parse(bad), bad)

    def test_room_links(self) -> None:
        urls = room.parse_room_url("https://archipelago.gg/room/AbCdEfGhIjKlMnOpQrStUv")
        self.assertEqual(urls.api, "https://archipelago.gg/api/room_status/AbCdEfGhIjKlMnOpQrStUv")
        self.assertFalse(urls.local)
        self.assertIsNone(room.parse_room_url("http://archipelago.gg/room/AbCdEfGhIjKlMnOpQrStUv"))   # plain http
        self.assertTrue(room.parse_room_url("http://127.0.0.1:8765/room/UPxxxxxxxx").local)
        self.assertIsNone(room.parse_room_url("https://archipelago.gg/seed/AbCdEfGhIjKlMnOpQrStUv"))

    def test_verdicts(self) -> None:
        up = room.Probe("h:1", reachable=True, seed="A")
        self.assertEqual(room.verdict(up, "A"), room.OK)
        self.assertEqual(room.verdict(up, ""), room.OK)
        self.assertEqual(room.verdict(up, "B"), room.OTHER_ROOM)
        self.assertEqual(room.verdict(room.Probe("h:1", reachable=True), "A"), room.OK_UNVERIFIED)
        self.assertEqual(room.verdict(room.Probe("h:1"), "A"), room.UNREACHABLE)


class RoomTests(unittest.IsolatedAsyncioTestCase):
    async def test_probe_reads_the_greeting_without_logging_in(self) -> None:
        async with FakeApServer(seed="seed-xyz") as server:
            result = await room.probe(f"127.0.0.1:{server.port}")
            await asyncio.sleep(0.05)
            self.assertTrue(result.reachable)
            self.assertEqual(result.seed, "seed-xyz")
            self.assertEqual(server.received, [])                 # nothing was sent: no Connect, no slot

    async def test_probe_of_a_dead_port(self) -> None:
        result = await room.probe(f"127.0.0.1:{closed_port()}")
        self.assertFalse(result.reachable)
        self.assertEqual(result.why, "connection refused")

    async def _site(self, live: int, dead: int) -> tuple[HTTPServer, str]:
        mock_site.LIVE_PORT, mock_site.DEAD_PORT = live, dead
        mock_site.state.clear()
        site = HTTPServer(("127.0.0.1", 0), QuietSite)
        threading.Thread(target=site.serve_forever, daemon=True).start()
        self.addCleanup(site.server_close)
        self.addCleanup(site.shutdown)
        return site, f"http://127.0.0.1:{site.server_address[1]}/room/"

    async def test_moved_port_is_found_through_the_site(self) -> None:
        async with FakeApServer() as server:
            dead = closed_port()
            _site, base = await self._site(server.port, dead)
            urls = room.parse_room_url(base + "UPxxxxxxxx")
            stages: list = []
            found = await room.find_room(urls, ap_host="127.0.0.1", expected_seed="seed-123",
                                         known_bad=f"127.0.0.1:{dead}", progress=lambda s, _t: stages.append(s))
            self.assertEqual(found.address, f"127.0.0.1:{server.port}")
            self.assertFalse(found.woken)
            self.assertEqual(stages, ["lookup"])

    async def test_sleeping_room_is_woken(self) -> None:
        async with FakeApServer() as server:
            dead = closed_port()
            _site, base = await self._site(server.port, dead)
            urls = room.parse_room_url(base + "SLEEPxxxxx")
            found = await room.find_room(urls, ap_host="127.0.0.1", expected_seed="seed-123",
                                         known_bad=f"127.0.0.1:{dead}", wake_seconds=20, poll_seconds=0.1)
            self.assertIsNotNone(found)
            self.assertTrue(found.woken)
            self.assertTrue(mock_site.state["SLEEPxxxxx"]["woken"])

    async def test_looking_a_room_up_never_wakes_it(self) -> None:
        async with FakeApServer() as server:
            dead = closed_port()
            _site, base = await self._site(server.port, dead)
            found, status = await room.locate(room.parse_room_url(base + "SLEEPxxxxx"), ap_host="127.0.0.1",
                                              expected_seed="seed-123", known_bad=f"127.0.0.1:{dead}")
            self.assertIsNone(found)
            self.assertTrue(status.answered)
            self.assertFalse(mock_site.state["SLEEPxxxxx"]["woken"])
            found, _status = await room.locate(room.parse_room_url(base + "UPxxxxxxxx"), ap_host="127.0.0.1",
                                               expected_seed="seed-123")
            self.assertEqual(found.address, f"127.0.0.1:{server.port}")

    async def test_someone_elses_room_on_the_port_is_not_accepted(self) -> None:
        async with FakeApServer(seed="another-multiworld") as server:
            _site, base = await self._site(server.port, closed_port())
            urls = room.parse_room_url(base + "UPxxxxxxxx")
            found = await room.find_room(urls, ap_host="127.0.0.1", expected_seed="seed-123",
                                         wake_seconds=0.5, poll_seconds=0.1)
            self.assertIsNone(found)

    async def test_site_down_gives_up_quickly(self) -> None:
        urls = room.parse_room_url(f"http://127.0.0.1:{closed_port()}/room/UPxxxxxxxx")
        found = await asyncio.wait_for(room.find_room(urls, ap_host="127.0.0.1", wake_seconds=30), 15)
        self.assertIsNone(found)


class Reply:
    """What urlopen hands back, as far as _http_get uses it."""

    def __enter__(self) -> "Reply":
        return self

    def __exit__(self, *_exc) -> bool:
        return False

    def read(self, _limit: int) -> bytes:
        return b'{"ok": true}'


class CertificateTests(unittest.TestCase):
    def test_checking_is_never_off(self) -> None:
        contexts = tls.contexts()
        self.assertTrue(contexts)
        for context in contexts:
            self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(context.check_hostname)

    def test_another_source_of_roots_is_tried_only_when_the_certificate_is_refused(self) -> None:
        first, second, calls = object(), object(), []

        def expired_on_first(_request, timeout=0, context=None):
            calls.append(context)
            if context is first:
                raise urllib.error.URLError(ssl.SSLCertVerificationError("certificate has expired"))
            return Reply()

        def site_down(_request, timeout=0, context=None):
            calls.append(context)
            raise urllib.error.URLError(OSError("nobody there"))

        with mock.patch.object(tls, "contexts", lambda: [first, second]), \
                mock.patch.object(tls, "worked", lambda context: calls.append(("worked", context))):
            with mock.patch.object(urllib.request, "urlopen", expired_on_first):
                self.assertEqual(room._http_get("https://example.invalid/x", 1), '{"ok": true}')
            self.assertEqual(calls, [first, second, ("worked", second)])
            calls.clear()
            with mock.patch.object(urllib.request, "urlopen", site_down), self.assertRaises(urllib.error.URLError):
                room._http_get("https://example.invalid/x", 1)
            self.assertEqual(calls, [first])                      # not a certificate problem: no second try


class SessionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.cache = tempfile.TemporaryDirectory()
        self.addCleanup(self.cache.cleanup)
        self.events: list = []

    def _session(self, server: FakeApServer, slot: str, **kwargs) -> ApSession:
        return ApSession(f"127.0.0.1:{server.port}", slot, datapackage=DataPackage(self.cache.name),
                         on_event=lambda _s, kind, payload: self.events.append((kind, payload)), **kwargs)

    async def test_login_names_items_hints_and_chat(self) -> None:
        async with FakeApServer() as server:
            server.hints["_read_hints_0_1"] = [{"receiving_player": 1, "finding_player": 2, "location": 11, "item": 2,
                                                "found": False, "entrance": "", "item_flags": 1, "status": 30,
                                                "class": "Hint"}]
            session = self._session(server, "Ann")
            task = asyncio.create_task(session.run())
            await asyncio.wait_for(session.connected.wait(), 5)
            self.assertEqual(session.state, "connected")
            self.assertEqual((session.slot, session.hint_points, session.total_locations), (1, 4, 2))
            self.assertEqual(session.hint_cost, 1)                     # 10% of 2 locations, never less than 1
            connect = next(p for p in server.received if p["cmd"] == "Connect")
            self.assertEqual((connect["game"], connect["tags"], connect["items_handling"]), ("", ["TextOnly"], 7))

            await asyncio.sleep(0.1)                                    # the item list sent along with Connected
            self.assertEqual(session.normalize_item(session.items[0]),
                             {"item": "Sword", "flags": 1, "sender": 2, "sender_name": "Ben", "location": "Shop"})

            await session.watch_hints([1])
            await server.broadcast([{"cmd": "PrintJSON", "type": "ItemSend", "receiving": 1,
                                     "item": {"item": 2, "location": 11, "player": 2, "flags": 2},
                                     "data": [{"text": "2", "type": "player_id"}, {"text": " sent "},
                                              {"text": "2", "type": "item_id", "player": 1, "flags": 2},
                                              {"text": " to "}, {"text": "1", "type": "player_id"}, {"text": " ("},
                                              {"text": "11", "type": "location_id", "player": 2}, {"text": ")"}]}])
            await session.say("hello")
            await asyncio.sleep(0.2)
            await session.close()
            await task

        prints = [payload for kind, payload in self.events if kind == "print"]
        self.assertEqual(prints[0]["text"], "Ben sent Shield to Ann (Roof)")       # names from two different games
        self.assertEqual((prints[0]["sender"], prints[0]["receiver"], prints[0]["item"], prints[0]["location"]),
                         (2, 1, "Shield", "Roof"))
        self.assertEqual([p["k"] for p in prints[0]["parts"]],
                         ["player", "text", "item", "text", "player", "text", "location", "text"])
        self.assertEqual(prints[1]["message"], "hello")
        hints = [payload for kind, payload in self.events if kind == "hints"]
        self.assertEqual(hints[0]["hints"][0]["item"], "Shield")
        self.assertEqual(hints[0]["hints"][0]["location"], "Roof")
        self.assertEqual(hints[0]["hints"][0]["finding_name"], "Ben")
        self.assertEqual(session.state, "closed")
        self.assertEqual(session.error, "")

    async def test_data_package_is_fetched_once(self) -> None:
        async with FakeApServer() as server:
            for _ in range(2):
                session = self._session(server, "Ann")
                task = asyncio.create_task(session.run())
                await asyncio.wait_for(session.connected.wait(), 5)
                await session.close()
                await task
            self.assertEqual(len([p for p in server.received if p["cmd"] == "GetDataPackage"]), 1)
        self.assertTrue(os.path.isfile(os.path.join(self.cache.name, "Alpha", "alpha-1.json")))

    async def test_refusals_are_explained(self) -> None:
        async with FakeApServer(password="secret") as server:
            wrong_name = self._session(server, "Nobody")
            await wrong_name.run()
            self.assertEqual(wrong_name.state, "refused")
            self.assertIn("no slot with that name", wrong_name.error)
            no_password = self._session(server, "Ann")
            await no_password.run()
            self.assertIn("password", no_password.error)
            right = ApSession(f"127.0.0.1:{server.port}", "Ann", "secret", datapackage=DataPackage(self.cache.name))
            task = asyncio.create_task(right.run())
            await asyncio.wait_for(right.connected.wait(), 5)
            self.assertEqual(right.state, "connected")
            await right.close()
            await task

    async def test_nothing_listening(self) -> None:
        session = ApSession(f"127.0.0.1:{closed_port()}", "Ann", datapackage=DataPackage(self.cache.name))
        await session.run()
        self.assertEqual(session.state, "error")
        self.assertIn("could not connect", session.error)


if __name__ == "__main__":
    unittest.main()
