"""A very small HTTP server for the launcher page. Standard library only.

It serves one page to one browser on this computer, so it is deliberately
plain: one request per connection, JSON in and out, and one long-lived
event stream (server-sent events) for live updates.

Because the API can start programs, three checks protect it from other web
pages open on the same machine:

  * it listens on 127.0.0.1 only,
  * the Host header must name that address (stops DNS-rebinding tricks),
  * every /api/ call must carry the token made at start-up, and calls that
    change something must be JSON (a page from elsewhere cannot send either
    without the browser asking this server first, and it never says yes).
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import re
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import parse_qs, unquote, urlsplit

log = logging.getLogger("archway.http")

MAX_BODY = 4 * 1024 * 1024
REASONS = {200: "OK", 204: "No Content", 400: "Bad Request", 403: "Forbidden", 404: "Not Found",
           405: "Method Not Allowed", 409: "Conflict", 413: "Payload Too Large", 500: "Internal Server Error"}


class HttpError(Exception):
    def __init__(self, status: int, message: str, code: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


class Request:
    def __init__(self, method: str, target: str, headers: dict[str, str], body: bytes) -> None:
        self.method = method
        parts = urlsplit(target)
        self.path = unquote(parts.path)
        self.query = {k: v[-1] for k, v in parse_qs(parts.query).items()}
        self.headers = headers
        self.body = body
        self.params: tuple = ()

    def json(self) -> Any:
        if not self.body:
            return {}
        try:
            return json.loads(self.body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise HttpError(400, "the request body is not valid JSON") from exc


class Response:
    def __init__(self, body: bytes = b"", status: int = 200, content_type: str = "application/json") -> None:
        self.body = body
        self.status = status
        self.content_type = content_type


def json_response(data: Any, status: int = 200) -> Response:
    return Response(json.dumps(data).encode("utf-8"), status, "application/json; charset=utf-8")


class EventStream:
    """Returned by a handler to keep the connection open; `feed` is called with a send function."""

    def __init__(self, feed: Callable[[Callable[[Any], Awaitable[None]]], Awaitable[None]]) -> None:
        self.feed = feed


Handler = Callable[[Request], Awaitable[Any]]


class HttpServer:
    def __init__(self, token: str, host: str = "127.0.0.1", port: int = 0) -> None:
        self.token = token
        self.host = host
        self.port = port
        self._routes: list[tuple[str, "re.Pattern[str]", Handler]] = []
        self._server: Optional[asyncio.AbstractServer] = None

    def add(self, method: str, pattern: str, handler: Handler) -> None:
        self._routes.append((method, re.compile(pattern + r"\Z"), handler))

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._client, self.host, self.port)
        self.port = self._server.sockets[0].getsockname()[1]
        return self.port

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            try:
                await asyncio.wait_for(self._server.wait_closed(), 2)
            except asyncio.TimeoutError:
                pass

    # ------------------------------------------------------------------ one connection
    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request = await asyncio.wait_for(self._read(reader), 20)
            if request is None:
                return
            try:
                result = await self._dispatch(request)
            except HttpError as exc:
                result = json_response({"error": exc.message, "code": exc.code}, exc.status)
            except Exception:
                log.exception("request failed: %s %s", request.method, request.path)
                result = json_response({"error": "Archway hit an internal error; see its log"}, 500)
            if isinstance(result, EventStream):
                await self._stream(reader, writer, result)
            else:
                await self._write(writer, result)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, OSError):
            pass
        finally:
            try:
                writer.close()
            except Exception:
                pass

    async def _read(self, reader: asyncio.StreamReader) -> Optional[Request]:
        line = await reader.readline()
        if not line:
            return None
        try:
            method, target, _version = line.decode("latin-1").strip().split(" ", 2)
        except ValueError:
            return None
        headers: dict[str, str] = {}
        for _ in range(100):
            line = await reader.readline()
            if line in (b"\r\n", b"\n", b""):
                break
            name, _, value = line.decode("latin-1").partition(":")
            headers[name.strip().lower()] = value.strip()
        length = int(headers.get("content-length") or 0)
        if length > MAX_BODY:
            raise asyncio.IncompleteReadError(b"", length)
        body = await reader.readexactly(length) if length else b""
        return Request(method.upper(), target, headers, body)

    async def _dispatch(self, request: Request) -> Any:
        if request.headers.get("host", "") not in (f"127.0.0.1:{self.port}", f"localhost:{self.port}"):
            raise HttpError(403, "wrong Host header")
        if request.path.startswith("/api/"):
            supplied = request.headers.get("x-archway-token") or request.query.get("t") or ""
            if not hmac.compare_digest(supplied, self.token):
                raise HttpError(403, "missing or wrong token")
            if request.method not in ("GET", "HEAD") and \
                    not request.headers.get("content-type", "").startswith("application/json"):
                raise HttpError(400, "send JSON")
        path_known = False
        for method, pattern, handler in self._routes:
            match = pattern.match(request.path)
            if not match:
                continue
            path_known = True
            if method == request.method:
                request.params = match.groups()
                return await handler(request)
        raise HttpError(405 if path_known else 404, "no such thing here")

    async def _write(self, writer: asyncio.StreamWriter, response: Response) -> None:
        head = [
            f"HTTP/1.1 {response.status} {REASONS.get(response.status, 'OK')}",
            f"Content-Type: {response.content_type}",
            f"Content-Length: {len(response.body)}",
            "Cache-Control: no-store",
            "X-Content-Type-Options: nosniff",
            "Referrer-Policy: no-referrer",
            "Connection: close",
        ]
        if response.content_type.startswith("text/html"):
            head.append("Content-Security-Policy: default-src 'self'; img-src 'self' data:; "
                        "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        writer.write(("\r\n".join(head) + "\r\n\r\n").encode("latin-1") + response.body)
        await writer.drain()

    async def _stream(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                      stream: EventStream) -> None:
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-store\r\n"
                     b"X-Content-Type-Options: nosniff\r\nConnection: keep-alive\r\n\r\n")
        await writer.drain()

        async def send(data: Any) -> None:
            text = ": keep-alive\n\n" if data is None else "data: " + json.dumps(data) + "\n\n"
            writer.write(text.encode("utf-8"))
            await writer.drain()

        # The page sends nothing more on this connection, so a read that returns means it has gone
        # away. Watching for that ends the stream at once instead of at the next failed write.
        feeding = asyncio.create_task(stream.feed(send))
        gone = asyncio.create_task(reader.read(1))
        _done, pending = await asyncio.wait({feeding, gone}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in (feeding, gone):
            try:
                await task
            except (asyncio.CancelledError, ConnectionError, OSError):
                pass
