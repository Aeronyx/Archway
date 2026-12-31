"""Which checks a slot can reach now, worked out by Universal Tracker without its window.

Universal Tracker (https://github.com/FarisTheAncient/Archipelago) rebuilds a slot's game inside Archipelago and
asks the game's own logic. Archway starts Archipelago hidden with a small world of its own, data/tracker, that drives
it; the two talk over a connection on this computer, one JSON line per question. One such helper serves all
slots. It is started when the Checks page is first opened and ends when nothing is connected any more.

Rebuilding needs what the slot was generated with. Some games send all of it to their client; the
others need the player's yaml, which find_yaml() looks for. Where the yaml says "random", settled() puts in what
the game told its client, and names the options for which that is not known.
"""
from __future__ import annotations

import asyncio
import copy
import io
import json
import logging
import os
import pkgutil
import re
import secrets
import shutil
import time
import zipfile
from typing import Any, Callable, Optional

from . import system, yamls, yamltext

log = logging.getLogger("archway")
START_SECONDS = 120.0            # Archipelago loads every installed world first
ANSWER_SECONDS = 180.0           # the slowest worlds take a while to be rebuilt
SETTLE_SECONDS = 0.4             # items often come in a bunch
LINE_LIMIT = 64 * 1024 * 1024
SOURCE = "https://github.com/FarisTheAncient/Archipelago/releases?q=Tracker"
HELPER = "archway_tracker"


class TrackerProblem(Exception):
    """kind says what the page can offer: setup, world, yaml, refused, generate, error."""

    def __init__(self, kind: str, detail: str = "") -> None:
        super().__init__(detail or kind)
        self.kind, self.detail = kind, detail


# --------------------------------------------------------------------------- the player's yaml
def _documents(path: str) -> list[dict]:
    try:
        if os.path.getsize(path) > 1024 * 1024:
            return []
        with open(path, encoding="utf-8-sig") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError):
        return []
    found = []
    for part in re.split(r"(?m)^---[ \t]*(?:#.*)?$", text):
        if part.strip():
            try:
                document = yamltext.load(part)
            except yamltext.YamlError:
                continue
            if isinstance(document, dict):
                found.append(document)
    return found


def _fits(name: Any, slot: str) -> int:
    """2 for the very name, 1 for one with a number to be filled in, 0 for another."""
    if isinstance(name, dict):
        return max((_fits(each, slot) for each, weight in name.items() if weight), default=0)
    text = str(name).strip()
    if text[:16].strip() == slot:
        return 2
    pattern = "".join(r"\d*" if re.fullmatch(r"\{(number|player)\}", part, re.I) else re.escape(part) for part in re.split(r"(\{\w+\})", text))
    return 1 if "{" in text and re.fullmatch(pattern, slot) else 0


def find_yaml(places: list[str], slot: str, game: str) -> Optional[dict]:
    """The slot's yaml among these files and folders: the best fitting name, then the newest."""
    files = []
    for place in places:
        if os.path.isdir(place):
            files += [entry.path for entry in os.scandir(place) if entry.is_file() and entry.name.lower().endswith((".yaml", ".yml"))]
        elif os.path.isfile(place):
            files.append(place)
    best: tuple = (0, 0.0, None)
    for path in files:
        for document in _documents(path):
            played = document.get("game")
            if played == game or isinstance(played, dict) and played.get(game):
                fit = _fits(document.get("name", ""), slot)
                if fit and (fit, os.path.getmtime(path)) > best[:2]:
                    best = (fit, os.path.getmtime(path), document)
    return best[2]


def _open(value: Any, spec: Optional[dict]) -> bool:
    """Whether the yaml leaves this option to chance."""
    if isinstance(value, str):
        return bool(re.match(r"random($|-)", value.strip().lower())) and not (spec and value.strip().lower() in {choice[0] for choice in spec.get("choices", [])})
    if isinstance(value, dict) and spec and spec["kind"] in yamls.SINGLE:
        return len([weight for weight in value.values() if weight not in (0, "0", False)]) > 1
    return False


def settled(document: dict, slot: str, game: str, told: dict, options: dict[str, dict]) -> tuple[dict, list[str]]:
    """(the yaml for exactly this slot, the options that were left to chance and stay unknown)."""
    section = copy.deepcopy(document.get(game) or {})
    unsure = []
    also = told.get("options") if isinstance(told.get("options"), dict) else {}
    for name, value in section.items():
        spec = options.get(name)
        if _open(value, spec):
            known = also.get(name, told.get(name))
            if isinstance(known, (int, str)) and not re.match(r"random($|-)", str(known)):
                section[name] = known
            else:
                unsure.append(spec["label"] if spec else str(name))
    return {"name": slot, "game": game, game: section}, unsure


# --------------------------------------------------------------------------- the helper
class Tracker:
    def __init__(self, folder: str, *, launcher: Callable[[], str], changed: Callable[[str], None], start: Callable[..., Any] = system.start) -> None:
        self.folder = folder                               # where the yamls for the helper are put
        self.launcher, self.changed, self.start = launcher, changed, start
        self.slots: dict[str, dict] = {}                   # slot -> what is known of it, see watch()
        self.version = ""
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._process: Any = None
        self._lock = asyncio.Lock()
        self._count = 0
        self._tasks: dict[str, asyncio.Task] = {}

    # ------------------------------------------------------------------ installed in Archipelago
    def _worlds(self) -> str:
        return os.path.join(os.path.dirname(self.launcher()), "custom_worlds")

    def installed(self) -> bool:
        base = os.path.dirname(self.launcher())
        return os.path.isfile(self.launcher()) and any(os.path.exists(os.path.join(base, *place, "tracker" + end)) for place in (("custom_worlds",), ("lib", "worlds")) for end in (".apworld", ""))

    def install(self, tracker: str) -> None:
        """Put Universal Tracker in Archipelago. One that is there already is left alone."""
        if not self.installed():
            os.makedirs(self._worlds(), exist_ok=True)
            shutil.copyfile(tracker, os.path.join(self._worlds(), "tracker.apworld"))

    def _place_helper(self) -> None:
        """Archway's own world, written anew only when it differs from this version's."""
        made = io.BytesIO()
        with zipfile.ZipFile(made, "w") as archive:
            for name, content in (("__init__.py", pkgutil.get_data(__package__, "data/tracker/__init__.py") or b""),
                                  ("archipelago.json", b'{"game": "Archway Tracker", "version": 7, "compatible_version": 7, "world_version": "1.0.0"}')):
                archive.writestr(zipfile.ZipInfo(f"{HELPER}/{name}"), content)
        path = os.path.join(self._worlds(), HELPER + ".apworld")
        try:
            with open(path, "rb") as handle:
                if handle.read() == made.getvalue():
                    return
        except OSError:
            pass
        with open(path, "wb") as handle:
            handle.write(made.getvalue())

    # ------------------------------------------------------------------ talking to it
    async def _ensure(self) -> None:
        if self._writer and not self._writer.is_closing() and not (self._reader and self._reader.at_eof()):
            return
        await self._drop()
        if not self.installed():
            raise TrackerProblem("setup")
        try:
            await asyncio.to_thread(self._place_helper)
        except OSError as exc:
            raise TrackerProblem("error", f"Archway could not write into Archipelago's custom_worlds: {exc}") from exc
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
            self._process = self.start(exe, ["Archway Tracker", "--", str(port), key], os.path.dirname(exe))
            self._reader, self._writer = await asyncio.wait_for(arrived, START_SECONDS)
        except asyncio.TimeoutError:
            await self._drop()
            raise TrackerProblem("error", "Archipelago did not start the tracker in time.") from None
        except OSError as exc:
            raise TrackerProblem("error", f"Archipelago could not be started: {exc}") from exc
        finally:
            server.close()

    async def _ask(self, **question: Any) -> dict:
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
            await self._drop()
            raise TrackerProblem("error", "The tracker took too long." if isinstance(exc, asyncio.TimeoutError) else "The tracker stopped.") from exc
        if not answer:
            await self._drop()
            raise TrackerProblem("error", "The tracker stopped.")
        self.version = answer.get("tracker") or self.version
        if answer.get("problem"):
            raise TrackerProblem({"tracker": "setup"}.get(answer["problem"], answer["problem"]), str(answer.get("detail", "")))
        return answer

    async def _drop(self) -> None:
        """End the helper: it exits by itself once its connection closes. Only the one started here is ever ended."""
        writer, process, self._reader, self._writer, self._process = self._writer, self._process, None, None, None
        for state in self.slots.values():
            state["ready"] = None
        if writer:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass
        elif process and process.poll() is None:
            process.terminate()

    # ------------------------------------------------------------------ slots
    def watch(self, slot: str, session: Any, prepare: Callable[[], dict]) -> dict:
        """Follow a slot. session is its live connection; prepare gives what start needs beyond that."""
        state = self.slots.setdefault(slot, {"state": "starting", "ready": None, "told": None})
        state.update({"session": session, "prepare": prepare})
        self.refresh(slot)
        return state

    def refresh(self, slot: str, wait: float = 0.0) -> None:
        """Something about the slot changed. Several changes in a row are answered once."""
        if slot in self.slots and (slot not in self._tasks or self._tasks[slot].done()):
            self._tasks[slot] = asyncio.create_task(self._update(slot, wait))
        elif slot in self.slots:
            self.slots[slot]["again"] = True

    async def _update(self, slot: str, wait: float) -> None:
        state = self.slots[slot]
        while True:
            await asyncio.sleep(wait)
            state["again"] = False
            try:
                async with self._lock:
                    await self._ensure()
                    await self._look(slot, state)
            except TrackerProblem as exc:
                log.info("tracker, %s: %s %s", slot, exc.kind, exc.detail)
                state.update({"state": "problem", "problem": exc.kind, "detail": exc.detail, "ready": None})
                self.changed(slot)
            except Exception as exc:                        # must not end silently: the page would wait for ever
                log.exception("tracker, %s", slot)
                state.update({"state": "problem", "problem": "error", "detail": repr(exc), "ready": None})
                self.changed(slot)
            if not state.get("again") or slot not in self.slots:
                return
            wait = SETTLE_SECONDS

    async def _look(self, slot: str, state: dict) -> None:
        session = state["session"]
        if not session or session.state != "connected":
            return
        if state["ready"] is not session:
            asked = await asyncio.to_thread(state["prepare"])
            answer = await self._ask(do="start", id=slot, slot=session.slot, name=slot, team=session.team, slot_data=session.slot_data or {}, **asked["question"])
            state.update({"ready": session, "unsure": asked["unsure"] if answer["needs_yaml"] else [], "same_world": answer["same_world"], "asked": None, "keys": answer["keys"]})
            if answer["keys"]:
                await session.watch_keys(answer["keys"])
        items = [[int(item.get("item", 0)), int(item.get("location", 0)), int(item.get("player", 0)), int(item.get("flags", 0))] for item in session.items]
        stored = {key: session.stored[key] for key in state["keys"] if key in session.stored}
        question = {"items": items, "missing": sorted(session.missing_ids), "stored": stored}
        if question == state["asked"] and state["state"] == "ready":
            return
        answer = await self._ask(do="update", id=slot, **question)
        state.update({"state": "ready", "asked": question, "problem": "", "detail": "", "time": time.time(),
                      **{name: answer[name] for name in ("reach", "tricks", "goal", "entrances", "unknown")}})
        self.changed(slot)

    def forget(self, slot: str = "") -> None:
        """Start a slot over, or all of them: another yaml, another version, another room."""
        for name in [slot] if slot else list(self.slots):
            self.slots.pop(name, None)
            task = self._tasks.pop(name, None)
            if task:
                task.cancel()

    async def stop(self) -> None:
        self.forget()
        await self._drop()

    def yaml_folder(self, slot: str) -> str:
        """An empty folder for the one yaml the helper is to read for this slot."""
        path = os.path.join(self.folder, re.sub(r"[^\w-]+", "_", slot) or "slot")
        shutil.rmtree(path, ignore_errors=True)
        os.makedirs(path, exist_ok=True)
        return path
