"""Which checks a slot can reach now, worked out by Universal Tracker without its window.

Universal Tracker (https://github.com/FarisTheAncient/Archipelago) rebuilds a slot's game inside Archipelago and
asks the game's own logic. helper.py runs it hidden. One helper serves all slots. It is started when the Checks
page is first opened and ends when nothing is connected any more.

Rebuilding needs what the slot was generated with. Some games send all of it to their client; the
others need the player's yaml, which find_yaml() looks for. Where the yaml says "random", settled() puts in what
the game told its client, and names the options for which that is not known.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import os
import re
import shutil
import time
from typing import Any, Callable, Optional

from . import yamls, yamltext
from .helper import Helper, HelperProblem

log = logging.getLogger("archway")
SETTLE_SECONDS = 0.4             # items often come in a bunch
SOURCE = "https://github.com/FarisTheAncient/Archipelago/releases?q=Tracker"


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


# --------------------------------------------------------------------------- the slots
class Tracker:
    def __init__(self, folder: str, helper: Helper, changed: Callable[[str], None]) -> None:
        self.folder, self.helper, self.changed = folder, helper, changed       # the folder is where the yamls for the helper are put
        self.slots: dict[str, dict] = {}                   # slot -> what is known of it, see watch()
        self.version = ""
        self._tasks: dict[str, asyncio.Task] = {}

    # ------------------------------------------------------------------ installed in Archipelago
    def installed(self) -> bool:
        base = os.path.dirname(self.helper.launcher())
        return os.path.isfile(self.helper.launcher()) and any(os.path.exists(os.path.join(base, *place, "tracker" + end)) for place in (("custom_worlds",), ("lib", "worlds")) for end in (".apworld", ""))

    def install(self, tracker: str) -> None:
        """Put Universal Tracker in Archipelago. One that is there already is left alone."""
        if not self.installed():
            os.makedirs(self.helper.worlds(), exist_ok=True)
            shutil.copyfile(tracker, os.path.join(self.helper.worlds(), "tracker.apworld"))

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
                async with self.helper.lock:
                    if not self.installed():
                        raise HelperProblem("setup")
                    await self.helper.ensure()
                    await self._look(slot, state)
            except HelperProblem as exc:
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

    async def _ask(self, **question: Any) -> dict:
        answer = await self.helper.ask(**question)
        self.version = answer.get("tracker") or self.version
        return answer

    async def _look(self, slot: str, state: dict) -> None:
        session = state["session"]
        if not session or session.state != "connected":
            return
        if state["ready"] != (session, self.helper.life):
            asked = await asyncio.to_thread(state["prepare"])
            answer = await self._ask(do="start", id=slot, slot=session.slot, name=slot, team=session.team, slot_data=session.slot_data or {}, **asked["question"])
            state.update({"ready": (session, self.helper.life), "unsure": asked["unsure"] if answer["needs_yaml"] else [], "same_world": answer["same_world"], "asked": None, "keys": answer["keys"]})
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
        await self.helper.drop()

    def yaml_folder(self, slot: str) -> str:
        """An empty folder for the one yaml the helper is to read for this slot."""
        path = os.path.join(self.folder, re.sub(r"[^\w-]+", "_", slot) or "slot")
        shutil.rmtree(path, ignore_errors=True)
        os.makedirs(path, exist_ok=True)
        return path
