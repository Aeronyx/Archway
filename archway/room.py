"""Finding the multiworld room: is it up, is it ours, and where did it go.

Rooms on the Archipelago web host fall asleep when nobody plays and may come
back on a different port. This module:

  * probes an address without logging in (TCP connect, then the RoomInfo
    greeting the server sends to every WebSocket client),
  * asks the web host for the room's current port (/api/room_status/<id>),
  * wakes a sleeping room by requesting its page, and waits for it,
  * reads the page's table for each slot's patch file (the API's own links do
    not work for games the site does not know, the page's do).

Nothing here sends a Connect packet, so no slot ever appears as joined.
"""
from __future__ import annotations

import asyncio
import html
import json
import re
import socket
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

from . import tls
from .ws import WebSocket, WebSocketError

USER_AGENT = "Archway (Archipelago launcher)"

OK = "ok"                        # port answers and the seed matches
OK_UNVERIFIED = "ok-unverified"  # port answers, greeting could not be read: never blocks a launch
OTHER_ROOM = "other-room"        # port answers with a different multiworld
UNREACHABLE = "unreachable"      # refused, timed out, name not found
ASLEEP = "asleep"                # nothing answers, but the web host knows the room: it wakes on request


# --------------------------------------------------------------------------- addresses
def split_address(address: str) -> Optional[tuple[str, int]]:
    m = re.fullmatch(r"([A-Za-z0-9.\-]+):(\d{1,5})", address or "")
    if not m:
        return None
    port = int(m.group(2))
    if not 1 <= port <= 65535:
        return None
    return m.group(1), port


def parse_address_input(text: str, current_host: str = "archipelago.gg") -> Optional[str]:
    """Accepts '38281', 'host:38281', '/connect host:38281', 'wss://host:38281', 'Name:pw@host:38281'."""
    t = (text or "").strip()
    t = re.sub(r"^/connect\s+", "", t)
    t = re.sub(r"^[A-Za-z]+://", "", t)
    t = re.sub(r"^.*@", "", t)
    t = re.sub(r"\s", "", t).rstrip("/")
    if re.fullmatch(r"\d{1,5}", t) and current_host:
        t = f"{current_host}:{t}"
    return t if split_address(t) else None


@dataclass
class RoomUrls:
    page: str
    api: str
    host: str
    room_id: str
    local: bool


def parse_room_url(text: str) -> Optional[RoomUrls]:
    """A room page link such as https://archipelago.gg/room/AbCdEfGhIjKlMnOpQrStUv.

    Plain http is accepted for a test server on this computer only."""
    m = re.match(r"^(https?)://([A-Za-z0-9.\-]+)(:\d+)?/room/([A-Za-z0-9_\-]{8,64})", (text or "").strip())
    if not m:
        return None
    scheme, host, port, room_id = m.group(1).lower(), m.group(2), m.group(3) or "", m.group(4)
    local = host in ("localhost", "127.0.0.1")
    if scheme == "http" and not local:
        return None
    base = f"{scheme}://{host}{port}"
    return RoomUrls(page=f"{base}/room/{room_id}", api=f"{base}/api/room_status/{room_id}",
                    host=host, room_id=room_id, local=local)


# --------------------------------------------------------------------------- probing
@dataclass
class Probe:
    address: str
    reachable: bool = False
    why: str = ""
    seed: Optional[str] = None
    info: Optional[dict] = None     # the RoomInfo packet, when it could be read


def schemes_for(host: str) -> tuple[str, str]:
    """Which to try first. Hosted rooms use TLS; a server on this computer or network rarely does."""
    local = host in ("localhost", "127.0.0.1", "::1") or host.startswith(("192.168.", "10.")) or "." not in host
    return ("ws", "wss") if local else ("wss", "ws")


async def read_room_info(host: str, port: int, timeout: float = 6.0) -> Optional[dict]:
    """The RoomInfo packet the server sends on connect, or None. Tries both wss and ws."""
    for scheme in schemes_for(host):
        ws = None
        try:
            ws = await WebSocket.connect(f"{scheme}://{host}:{port}", timeout=timeout, max_size=4 * 1024 * 1024)
            message = await asyncio.wait_for(ws.recv(), timeout)
            packets = json.loads(message)
            for packet in packets if isinstance(packets, list) else []:
                if isinstance(packet, dict) and packet.get("cmd") == "RoomInfo":
                    return packet
        except (WebSocketError, OSError, ssl.SSLError, asyncio.TimeoutError, ValueError):
            pass
        finally:
            if ws is not None:
                await ws.close()
    return None


async def probe(address: str, timeout: float = 5.0) -> Probe:
    result = Probe(address=address)
    parts = split_address(address)
    if not parts:
        result.why = "not a valid address"
        return result
    host, port = parts
    try:
        _reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
        writer.close()
        result.reachable = True
    except asyncio.TimeoutError:
        result.why = "no answer"
        return result
    except socket.gaierror:
        result.why = "name not found - is the internet connection down?"
        return result
    except ConnectionRefusedError:
        result.why = "connection refused"
        return result
    except OSError as exc:
        result.why = "connection refused" if getattr(exc, "winerror", None) == 1225 else "connection failed"
        return result
    result.info = await read_room_info(host, port)
    if result.info:
        result.seed = result.info.get("seed_name")
    return result


def verdict(result: Probe, expected_seed: str = "") -> str:
    if not result.reachable:
        return UNREACHABLE
    if expected_seed and result.seed and result.seed != expected_seed:
        return OTHER_ROOM
    return OK if result.seed else OK_UNVERIFIED


# --------------------------------------------------------------------------- the web host
def _http_get(url: str, timeout: float) -> str:
    return _http_fetch(url, timeout)[0].decode("utf-8", "replace")


def _http_fetch(url: str, timeout: float, limit: int = 4 * 1024 * 1024) -> tuple[bytes, str]:
    """(body, Content-Disposition header). Longer answers than limit are cut off there."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json, text/html"})
    if not url.lower().startswith("https:"):
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - scheme checked by parse_room_url
            return response.read(limit), _disposition(response)
    refused: Optional[urllib.error.URLError] = None
    for context in tls.contexts():
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=context) as response:  # noqa: S310
                body, name = response.read(limit), _disposition(response)
        except urllib.error.URLError as exc:
            if not isinstance(exc.reason, ssl.SSLCertVerificationError):
                raise
            refused = exc                                  # try the next source of trusted roots (see tls.py)
            continue
        tls.worked(context)
        return body, name
    assert refused is not None
    raise refused


def _disposition(response: object) -> str:
    headers = getattr(response, "headers", None)
    return (headers.get("Content-Disposition") or "") if headers else ""


@dataclass
class SiteStatus:
    answered: bool = False          # the site replied at all
    port: Optional[int] = None      # the room's last known port, if it is a usable one
    players: list = field(default_factory=list)   # [[slot name, game], ...] in slot order
    timeout: Optional[int] = None   # seconds of inactivity before the room sleeps
    with_file: set = field(default_factory=set)   # slot numbers the room has a file for
    tracker: str = ""               # id of the multiworld's public tracker


async def site_status(urls: RoomUrls, timeout: float = 8.0) -> SiteStatus:
    status = SiteStatus()
    try:
        data = json.loads(await asyncio.to_thread(_http_get, urls.api, timeout))
    except (urllib.error.URLError, OSError, ValueError):
        return status
    if not isinstance(data, dict):
        return status
    status.answered = True
    port = data.get("last_port")
    if isinstance(port, int) and 1 <= port <= 65535:
        status.port = port
    players = data.get("players")
    if isinstance(players, list):
        status.players = [list(p)[:2] for p in players if isinstance(p, (list, tuple)) and len(p) >= 2]
    if isinstance(data.get("timeout"), int):
        status.timeout = data["timeout"]
    if re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", str(data.get("tracker") or "")):
        status.tracker = str(data["tracker"])
    downloads = data.get("downloads")
    if isinstance(downloads, list):
        status.with_file = {d["slot"] for d in downloads if isinstance(d, dict) and isinstance(d.get("slot"), int)}
    return status


PATCH_LIMIT = 256 * 1024 * 1024
_ROW = re.compile(r"<tr>\s*<td>(\d+)</td>(.*?)</tr>", re.S)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S)


def patch_links(page: str, urls: RoomUrls) -> dict[str, str]:
    """Slot name -> link of its file, from the room page's table. Only links into this same room count."""
    base = urls.page[:-len(f"/room/{urls.room_id}")]
    link = re.compile(r'href="(/(?:dl_patch|slot_file)/' + re.escape(urls.room_id) + r'/\d+)"')
    links: dict[str, str] = {}
    for _number, row in _ROW.findall(page):
        cells, found = _CELL.findall(row), link.search(row)
        if cells and found:
            links[html.unescape(re.sub(r"<[^>]*>", "", cells[0])).strip()] = base + found.group(1)
    return links


async def slot_files(urls: RoomUrls, timeout: float = 15.0) -> Optional[dict[str, str]]:
    """The room's files by slot name, or None if the page did not answer. Opening the page wakes the room."""
    try:
        return patch_links(await asyncio.to_thread(_http_get, urls.page, timeout), urls)
    except (urllib.error.URLError, OSError, ValueError):
        return None


async def download(url: str, timeout: float = 60.0) -> tuple[bytes, str]:
    """(content, file name the site suggests)."""
    body, disposition = await asyncio.to_thread(_http_fetch, url, timeout, PATCH_LIMIT + 1)
    if len(body) > PATCH_LIMIT:
        raise ValueError("the file is larger than a patch file can be")
    name = re.search(r'filename="?([^";]+)"?', disposition)
    return body, name.group(1).strip() if name else ""


async def wake(urls: RoomUrls, timeout: float = 12.0) -> bool:
    """Requesting the room page is what makes the web host start a sleeping room."""
    try:
        await asyncio.to_thread(_http_get, urls.page, timeout)
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


@dataclass
class Found:
    address: str
    probe: Probe
    woken: bool


Progress = Callable[[str, str], Optional[Awaitable[None]]]


async def locate(urls: RoomUrls, *, ap_host: str, expected_seed: str = "",
                 known_bad: str = "") -> tuple[Optional[Found], SiteStatus]:
    """Ask the web host where the room is and test that port. This never wakes a sleeping room.

    Returns (the room if it answers, what the site said). known_bad is an address
    that has just failed and need not be tried again."""
    host = ap_host if urls.local else urls.host
    status = await site_status(urls)
    if status.port:
        address = f"{host}:{status.port}"
        if address != known_bad:
            result = await probe(address)
            if verdict(result, expected_seed) in (OK, OK_UNVERIFIED):
                return Found(address, result, woken=False), status
    return None, status


async def find_room(urls: RoomUrls, *, ap_host: str, expected_seed: str = "", known_bad: str = "",
                    wake_seconds: float = 50.0, poll_seconds: float = 2.5,
                    progress: Optional[Progress] = None) -> Optional[Found]:
    """Find the room's current address through its page, waking it if need be. None if it cannot be found.

    known_bad is an address that has just failed and need not be tried again."""
    async def tell(stage: str, text: str) -> None:
        if progress:
            outcome = progress(stage, text)
            if asyncio.iscoroutine(outcome):
                await outcome

    host = ap_host if urls.local else urls.host

    await tell("lookup", "Looking up the port")
    found, status = await locate(urls, ap_host=ap_host, expected_seed=expected_seed, known_bad=known_bad)
    if found:
        return found

    if status.answered:
        await tell("waking", "Waking the room")
    else:
        await tell("lookup", "The Archipelago site did not answer; trying once more")
    woke = await wake(urls)
    if not woke and not status.answered:
        return None                                 # the site itself is not reachable
    if not status.answered:
        await tell("waking", "Waking the room")

    deadline = time.monotonic() + wake_seconds
    while time.monotonic() < deadline:
        await asyncio.sleep(poll_seconds)
        status = await site_status(urls)
        if not status.port:
            continue
        address = f"{host}:{status.port}"
        result = await probe(address)
        if verdict(result, expected_seed) in (OK, OK_UNVERIFIED):
            return Found(address, result, woken=True)
    return None
