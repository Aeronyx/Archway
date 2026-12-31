"""A small asyncio WebSocket client (RFC 6455). Standard library only.

It does what an Archipelago client needs and no more:
  * ws:// and wss://
  * text messages in both directions
  * per-message compression (permessage-deflate) on everything it receives;
    its own messages are small and are sent uncompressed, which the extension allows
  * ping/pong and the closing handshake
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import ssl
import struct
import time
import zlib
from typing import Optional, Union
from urllib.parse import urlsplit

from . import tls

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_OP_CONT, _OP_TEXT, _OP_BINARY, _OP_CLOSE, _OP_PING, _OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA


class WebSocketError(Exception):
    """The connection could not be set up, or the peer broke the protocol."""


class ConnectionClosed(WebSocketError):
    def __init__(self, code: int = 1006, reason: str = "") -> None:
        super().__init__(f"connection closed ({code}{': ' + reason if reason else ''})")
        self.code = code
        self.reason = reason


def _mask(data: bytes, key: bytes) -> bytes:
    if not data:
        return data
    n = len(data)
    stretched = (key * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(stretched, "big")).to_bytes(n, "big")


class WebSocket:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, *,
                 compressed: bool, max_size: int) -> None:
        self._reader = reader
        self._writer = writer
        self._inflater = zlib.decompressobj(-zlib.MAX_WBITS) if compressed else None
        self._max_size = max_size
        self._send_lock = asyncio.Lock()
        self._closed = False
        self.heard = time.monotonic()         # when the peer last sent anything, a pong included
        self.compressed = compressed

    # ------------------------------------------------------------------ connect
    @classmethod
    async def connect(cls, url: str, *, timeout: float = 10.0,
                      ssl_context: Optional[ssl.SSLContext] = None,
                      max_size: int = 128 * 1024 * 1024) -> "WebSocket":
        parts = urlsplit(url)
        if parts.scheme not in ("ws", "wss"):
            raise WebSocketError(f"not a WebSocket address: {url}")
        host = parts.hostname or ""
        port = parts.port or (443 if parts.scheme == "wss" else 80)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        candidates: list = [None]
        if parts.scheme == "wss":
            candidates = [ssl_context] if ssl_context else tls.contexts()

        async def _open(ctx: Optional[ssl.SSLContext]) -> "WebSocket":
            reader, writer = await asyncio.open_connection(
                host, port, ssl=ctx, server_hostname=host if ctx else None)
            try:
                key = base64.b64encode(os.urandom(16)).decode()
                request = (
                    f"GET {path} HTTP/1.1\r\n"
                    f"Host: {host}:{port}\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Key: {key}\r\n"
                    "Sec-WebSocket-Version: 13\r\n"
                    "Sec-WebSocket-Extensions: permessage-deflate\r\n"
                    "User-Agent: Archway\r\n"
                    "\r\n"
                )
                writer.write(request.encode("ascii"))
                await writer.drain()
                head = await reader.readuntil(b"\r\n\r\n")
                lines = head.decode("latin-1").split("\r\n")
                status = lines[0].split(" ", 2)
                if len(status) < 2 or status[1] != "101":
                    raise WebSocketError(f"server did not switch to WebSocket: {lines[0]}")
                headers = {}
                for line in lines[1:]:
                    if ":" in line:
                        name, value = line.split(":", 1)
                        headers[name.strip().lower()] = value.strip()
                expected = base64.b64encode(hashlib.sha1((key + _GUID).encode()).digest()).decode()
                if headers.get("sec-websocket-accept") != expected:
                    raise WebSocketError("server sent a wrong Sec-WebSocket-Accept")
                compressed = "permessage-deflate" in headers.get("sec-websocket-extensions", "").lower()
                return cls(reader, writer, compressed=compressed, max_size=max_size)
            except BaseException:
                writer.close()
                raise

        refused: Optional[ssl.SSLCertVerificationError] = None
        for ctx in candidates:
            try:
                connection = await asyncio.wait_for(_open(ctx), timeout)
            except ssl.SSLCertVerificationError as exc:
                refused = exc                          # try the next source of trusted roots (see tls.py)
                continue
            except asyncio.IncompleteReadError as exc:
                raise WebSocketError("server closed the connection during the handshake") from exc
            except asyncio.LimitOverrunError as exc:
                raise WebSocketError("handshake reply too large") from exc
            if ctx is not None:
                tls.worked(ctx)
            return connection
        assert refused is not None
        raise refused

    # ------------------------------------------------------------------ receive
    async def _read_frame(self) -> tuple[bool, bool, int, bytes]:
        try:
            b1, b2 = await self._reader.readexactly(2)
            length = b2 & 0x7F
            if length == 126:
                (length,) = struct.unpack("!H", await self._reader.readexactly(2))
            elif length == 127:
                (length,) = struct.unpack("!Q", await self._reader.readexactly(8))
            if length > self._max_size:
                raise WebSocketError("frame larger than the allowed message size")
            key = await self._reader.readexactly(4) if b2 & 0x80 else b""
            payload = await self._reader.readexactly(length) if length else b""
            self.heard = time.monotonic()
        except (asyncio.IncompleteReadError, ConnectionError, ssl.SSLError, OSError) as exc:
            self._closed = True
            raise ConnectionClosed(1006, str(exc) or exc.__class__.__name__) from exc
        if key:
            payload = _mask(payload, key)
        return bool(b1 & 0x80), bool(b1 & 0x40), b1 & 0x0F, payload

    async def recv(self) -> Union[str, bytes]:
        """The next text (str) or binary (bytes) message. Raises ConnectionClosed when the peer goes away."""
        opcode = None
        compressed = False
        chunks: list[bytes] = []
        size = 0
        while True:
            fin, rsv1, op, payload = await self._read_frame()
            if op >= 0x8:  # control frames may arrive between the frames of a message
                if op == _OP_PING:
                    await self._send_frame(_OP_PONG, payload)
                elif op == _OP_CLOSE:
                    code = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else 1005
                    reason = payload[2:].decode("utf-8", "replace")
                    if not self._closed:
                        self._closed = True
                        try:
                            await self._send_frame(_OP_CLOSE, payload[:2], force=True)
                        except Exception:
                            pass
                    self._writer.close()
                    raise ConnectionClosed(code, reason)
                continue
            if op != _OP_CONT:
                opcode, compressed, chunks, size = op, rsv1, [], 0
            elif opcode is None:
                raise WebSocketError("continuation frame without a message")
            chunks.append(payload)
            size += len(payload)
            if size > self._max_size:
                raise WebSocketError("message larger than the allowed size")
            if not fin:
                continue
            data = b"".join(chunks)
            if compressed:
                if self._inflater is None:
                    raise WebSocketError("compressed message without a negotiated extension")
                data = self._inflater.decompress(data + b"\x00\x00\xff\xff")
            if opcode == _OP_TEXT:
                return data.decode("utf-8")
            return data

    # ------------------------------------------------------------------ send
    async def _send_frame(self, opcode: int, payload: bytes, *, force: bool = False) -> None:
        if self._closed and not force:
            raise ConnectionClosed(1006, "already closed")
        n = len(payload)
        head = bytes([0x80 | opcode])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack("!H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack("!Q", n)
        key = os.urandom(4)
        async with self._send_lock:
            try:
                self._writer.write(head + key + _mask(payload, key))
                await self._writer.drain()
            except (ConnectionError, ssl.SSLError, OSError) as exc:
                self._closed = True
                raise ConnectionClosed(1006, str(exc) or exc.__class__.__name__) from exc

    async def send(self, text: str) -> None:
        await self._send_frame(_OP_TEXT, text.encode("utf-8"))

    async def ping(self) -> None:
        await self._send_frame(_OP_PING, b"")

    async def close(self, code: int = 1000) -> None:
        if not self._closed:
            self._closed = True
            try:
                await asyncio.wait_for(self._send_frame(_OP_CLOSE, struct.pack("!H", code), force=True), 2)
            except Exception:
                pass
        try:
            self._writer.close()
        except Exception:
            pass

    def abort(self) -> None:
        """The peer is gone without saying so: drop the connection, so that recv() ends."""
        self._closed = True
        self._writer.transport.abort()

    @property
    def closed(self) -> bool:
        return self._closed
