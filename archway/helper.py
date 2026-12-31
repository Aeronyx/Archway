"""Archipelago running hidden, with a small world of Archway's in it, to ask it things only it knows.

The world is data/tracker. It is put in custom_worlds, hidden from the launcher, and started like any client of the
launcher. It connects to a port on this computer, proves with a one-time key that Archway started it, and
then there is one JSON line per question. The Checks page asks which checks can be reached (tracker.py), the Host
page what is wrong with a yaml (host.py). It takes some seconds to load, so one is kept while it is needed;
it exits by itself once the connection closes.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import pkgutil
import secrets
import zipfile
from typing import Any, Callable, Optional

from . import system

log = logging.getLogger("archway")
START_SECONDS = 120.0            # Archipelago loads every installed world first
ANSWER_SECONDS = 180.0           # the slowest worlds take a while to be rebuilt
LINE_LIMIT = 64 * 1024 * 1024
HELPER = "archway_tracker"


class HelperProblem(Exception):
    """kind says what the page can offer: setup, world, yaml, refused, generate, error."""

    def __init__(self, kind: str, detail: str = "") -> None:
        super().__init__(detail or kind)
        self.kind, self.detail = kind, detail


class Helper:
    def __init__(self, launcher: Callable[[], str], start: Callable[..., Any] = system.start) -> None:
        self.launcher, self.start = launcher, start
        self.lock = asyncio.Lock()                         # one question at a time
        self.life = 0                                      # counts the starts: what an earlier one knew is gone
        self.process: Any = None
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._count = 0

    def worlds(self) -> str:
        return os.path.join(os.path.dirname(self.launcher()), "custom_worlds")

    def _place(self) -> None:
        """Archway's own world, written anew only when it differs from this version's."""
        made = io.BytesIO()
        with zipfile.ZipFile(made, "w") as archive:
            for name, content in (("__init__.py", pkgutil.get_data(__package__, "data/tracker/__init__.py") or b""),
                                  ("archipelago.json", b'{"game": "Archway Tracker", "version": 7, "compatible_version": 7, "world_version": "1.0.0"}')):
                archive.writestr(zipfile.ZipInfo(f"{HELPER}/{name}"), content)
        path = os.path.join(self.worlds(), HELPER + ".apworld")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            with open(path, "rb") as handle:
                if handle.read() == made.getvalue():
                    return
        except OSError:
            pass
        with open(path, "wb") as handle:
            handle.write(made.getvalue())

    async def ensure(self) -> None:
        if self._writer and not self._writer.is_closing() and not (self._reader and self._reader.at_eof()):
            return
        await self.drop()
        if not os.path.isfile(self.launcher()):
            raise HelperProblem("setup")
        try:
            await asyncio.to_thread(self._place)
        except OSError as exc:
            raise HelperProblem("error", f"Archway could not write into Archipelago's custom_worlds: {exc}") from exc
        key = secrets.token_hex(16)
        arrived: asyncio.Future = asyncio.get_running_loop().create_future()

        async def greet(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                hello = json.loads(await asyncio.wait_for(reader.readline(), 10))
                if secrets.compare_digest(str(hello.get("key")), key) and not arrived.done():
                    arrived.set_result((reader, writer))
                    return
            except (ValueError, OSError, AttributeError, asyncio.TimeoutError):
                pass
            writer.close()
        server = await asyncio.start_server(greet, "127.0.0.1", 0, limit=LINE_LIMIT)
        try:
            port = server.sockets[0].getsockname()[1]
            exe = self.launcher()
            self.process = self.start(exe, ["Archway Tracker", "--", str(port), key], os.path.dirname(exe))
            self._reader, self._writer = await asyncio.wait_for(arrived, START_SECONDS)
        except asyncio.TimeoutError:
            await self.drop()
            raise HelperProblem("error", "Archipelago did not start in time.") from None
        except OSError as exc:
            raise HelperProblem("error", f"Archipelago could not be started: {exc}") from exc
        finally:
            server.close()

    async def ask(self, **question: Any) -> dict:
        assert self._writer and self._reader
        self._count += 1
        try:
            self._writer.write((json.dumps({**question, "n": self._count}) + "\n").encode("utf-8"))
            await self._writer.drain()
            answer = None
            while True:
                line = await asyncio.wait_for(self._reader.readline(), ANSWER_SECONDS)
                answer = json.loads(line) if line else None
                if not answer or answer.get("n") == self._count:        # an older one is of a question nobody waits for any more
                    break
        except (OSError, ValueError, asyncio.TimeoutError, asyncio.LimitOverrunError) as exc:
            await self.drop()
            raise HelperProblem("error", "Archipelago took too long." if isinstance(exc, asyncio.TimeoutError) else "Archipelago stopped.") from exc
        if not answer:
            await self.drop()
            raise HelperProblem("error", "Archipelago stopped.")
        if answer.get("problem"):
            raise HelperProblem({"tracker": "setup"}.get(answer["problem"], answer["problem"]), str(answer.get("detail", "")))
        return answer

    async def drop(self) -> None:
        """End the helper: it exits by itself once its connection closes. Only the one started here is ever ended."""
        writer, process, self._reader, self._writer, self.process = self._writer, self.process, None, None, None
        self.life += 1
        if writer:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass
        elif process and process.poll() is None:
            process.terminate()
