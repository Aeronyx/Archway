"""The Host page: from everybody's yamls to a file for the website.

The yamls of the run being prepared are kept in archway-host/yamls. Each is checked twice: at once, for what Archway can
see itself, and by the player's Archipelago, which reads them the way its generator does (helper.py). Then its
own generator makes the multiworld. A generator places items at random and may paint itself into a corner; another
seed often works, so that is tried again. A mistake in a yaml fails every time, so that is not. If it keeps failing, each
slot is generated alone, which tells whose game it is.

The rules of the room (hint cost, release, collect) are chosen on the page and put in the finished file; those not chosen
are the ones in Archipelago's host.yaml, which is only read.

Nothing is uploaded: the player does that on the website, which this only opens.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from typing import Any, Callable, Optional

from . import multidata, patches, system, yamltext
from .helper import Helper, HelperProblem
from .setup import host_value
from .steam import read_text

log = logging.getLogger("archway")
TRIES = 10                       # seeds to try when items could not be placed
SAME = 3                         # the same other failure this often in a row will not go away
MINUTES = 30                     # for one try; big ones take a while
SIDE_BY_SIDE = 3                 # slots generated alone at the same time
IDLE_SECONDS = 120               # the hidden Archipelago is kept this long after a check
LARGEST = 1024 * 1024
MODES = ("disabled", "enabled", "auto", "auto-enabled", "goal")
RULES = {"hint_cost": range(0, 106), "release_mode": MODES, "collect_mode": MODES, "remaining_mode": ("disabled", "enabled", "goal")}       # a hint cost above 100%: none can be bought
USUAL = {"hint_cost": 10, "release_mode": "auto", "collect_mode": "auto", "remaining_mode": "goal"}                                       # Archipelago's, without a host.yaml
STAGES = (("Creating MultiWorld", "Creating the worlds"), ("Creating Items", "Creating the items"), ("Calculating Access Rules", "Working out the logic"), ("Running Item Plando", "Placing items"),
          ("Filling the multiworld", "Placing items"), ("Beginning output", "Writing the files"), ("Generating output", "Writing the files"), ("Creating final archive", "Writing the files"))


# --------------------------------------------------------------------------- what the generator says
def explain(output: str) -> tuple[str, bool, str]:
    """(what went wrong in a line or two, whether another seed may help, the end of the output)."""
    text = re.sub(r"Press enter to close\..*", "", output.replace("\r\n", "\n"), flags=re.S).rstrip()
    tail = text[-4000:]
    listed = re.search(r"ValueError: Encountered \d+ error\(s\) in player files\.[^\n]*\n+(.*)", text, re.S)
    if listed:
        return listed.group(1).strip()[:1500], False, tail
    last = [line for line in re.findall(r"(?m)^((?:[A-Za-z_][\w.]*)?(?:Error|Exception|Exit|Interrupt|Problem|Warning)\b[^\n]*(?:\n(?![ \t]|Traceback|\w+Error)[^\n]+){0,2})", text) if "Traceback" not in line]
    said = last[-1].strip() if last else (text.splitlines() or [""])[-1].strip()
    luck = bool(re.match(r"(Fill\.)?FillError|.*(unbeatable|could not (be )?(place|access)|failed to place|no more spots|ran out of)", said, re.I | re.S)) and "Not enough locations" not in said
    if re.search(r"No such file|FileNotFoundError|base ?rom|\bROM\b", said):
        return "A game needs its ROM on this computer to be generated, and Archipelago did not find it. " + said[:600], False, tail
    return said[:900], luck, tail


def _name(text: str) -> str:
    return " ".join(str(text).split())


class Host:
    def __init__(self, folder: str, helper: Helper, changed: Callable[[], None], *, launcher: Callable[[], str], run: Optional[Callable[..., Any]] = None) -> None:
        self.folder, self.helper, self.changed, self.launcher = folder, helper, changed, launcher
        self.run = run or self._run                        # another for the tests
        self.checked: dict[str, dict] = {}                 # file -> {"text", "slots"}, as Archipelago reads it
        self.archipelago = ""
        self.checking = False
        self.problem = ""                                  # why Archipelago could not be asked
        self.job: dict[str, Any] = {"state": "idle"}       # idle, running, failed, stopped, done
        self._task: Optional[asyncio.Task] = None
        self._check_task: Optional[asyncio.Task] = None
        self._idle: Optional[asyncio.TimerHandle] = None
        self._writing = asyncio.Lock()
        self.chosen: dict[str, Any] = {}                   # the room's rules set on the page
        try:
            with open(os.path.join(folder, "rules.json"), encoding="utf-8") as handle:
                self.chosen = {name: value for name, value in json.load(handle).items() if self._allowed(name, value)}
        except (OSError, ValueError, AttributeError):
            pass
        try:
            with open(os.path.join(folder, "last.json"), encoding="utf-8") as handle:
                last = json.load(handle)
            if os.path.isfile(last["path"]):
                self.job = {**last, "state": "done"}
        except (OSError, ValueError, KeyError, TypeError):
            pass

    @property
    def yamls(self) -> str:
        return os.path.join(self.folder, "yamls")

    # ------------------------------------------------------------------ the rules of the room
    @staticmethod
    def _allowed(name: str, value: Any) -> bool:
        return name in RULES and type(value) is type(USUAL[name]) and value in RULES[name]

    def rules(self) -> dict[str, Any]:
        """Those chosen here, else those of Archipelago's own settings."""
        text = read_text(os.path.join(os.path.dirname(self.launcher()), "host.yaml")) if self.launcher() else ""
        found = dict(USUAL)
        for name in RULES:
            value: Any = host_value(text, f"server_options.{name}") if text else ""
            value = int(value) if name == "hint_cost" and re.fullmatch(r"\d{1,6}", value) else value.lower().replace("_", "-")
            if name == "hint_cost" and isinstance(value, int):
                value = min(value, 105)
            if self._allowed(name, value):
                found[name] = value
        return {**found, **self.chosen}

    async def set_rules(self, chosen: Optional[dict], finished: bool) -> None:
        """Choose rules, or with None go back to Archipelago's. finished: also change the multiworld that is ready."""
        if self.job["state"] == "running":
            raise ValueError("Wait until the multiworld is made, or stop it.")
        for name, value in (chosen or {}).items():
            if not self._allowed(name, value):
                raise ValueError(f"{name} cannot be {value}.")
        self.chosen = {} if chosen is None else {**self.chosen, **chosen}
        os.makedirs(self.folder, exist_ok=True)
        with open(os.path.join(self.folder, "rules.json"), "w", encoding="utf-8") as handle:
            json.dump(self.chosen, handle)
        async with self._writing:                          # two quick changes: one after the other, each with the newest rules
            job, rules = self.job, self.rules()
            if finished and job["state"] == "done" and job.get("rules") != rules:
                try:
                    await asyncio.to_thread(multidata.set_rules, job["path"], rules)
                except Exception as exc:
                    log.warning("the rules could not be put in %s: %r", job["path"], exc)
                    raise ValueError("The rules are saved, but could not be put in the finished multiworld. Generate it again.") from exc
                job.update({"rules": rules, "changed": True})
                self._keep(job)
        self.changed()

    def _keep(self, job: dict) -> None:
        with open(os.path.join(self.folder, "last.json"), "w", encoding="utf-8") as handle:
            json.dump(job, handle)

    # ------------------------------------------------------------------ the yamls
    def files(self) -> list[str]:
        try:
            return sorted((entry.name for entry in os.scandir(self.yamls) if entry.is_file() and entry.name.lower().endswith((".yaml", ".yml"))), key=str.lower)
        except OSError:
            return []

    def _text(self, file: str) -> str:
        with open(os.path.join(self.yamls, file), encoding="utf-8-sig", errors="replace") as handle:
            return handle.read(LARGEST + 1)

    def add(self, name: str, text: str) -> str:
        """Take a yaml over. One of the same file name is replaced: that is how a corrected one comes back."""
        if len(text.encode("utf-8", "replace")) > LARGEST:
            raise ValueError(f"{name} is too large to be a yaml.")
        if not name.lower().endswith((".yaml", ".yml")):
            raise ValueError(f"{name} is not a .yaml file.")
        base = re.sub(r"( ?\(\d+\)| - Copy)+(?=\.ya?ml$)", "", patches.safe_name(name, "player.yaml"), flags=re.I)        # a browser's "Ann (1).yaml"
        patches.save(self.yamls, base, text.lstrip("\ufeff").encode("utf-8"))
        self._moved()
        return base

    def remove(self, file: str = "") -> None:
        for name in self.files():
            if not file or name == file:
                os.unlink(os.path.join(self.yamls, name))
        self._moved()

    def _moved(self) -> None:
        if self.job["state"] in ("failed", "stopped"):
            self.job = {"state": "idle"}

    @staticmethod
    def _glance(text: str) -> list[dict]:
        """The slots as Archway reads them by itself, before Archipelago has."""
        found = []
        for part in re.split(r"(?m)^---[ \t]*(?:#.*)?$", text):
            if not part.strip():
                continue
            try:
                document = yamltext.load(part)
            except yamltext.YamlError:
                document = None
            game = document.get("game", "") if isinstance(document, dict) else ""
            found.append({"name": _name(document.get("name", "")) if isinstance(document, dict) else "", "game": game if isinstance(game, str) else "", "problem": "", "version": "", "missing": False})
        return found

    def slots(self) -> list[dict]:
        """Every slot of the run with what is wrong with it."""
        rows = []
        for file in self.files():
            text = self._text(file)
            known = self.checked.get(file)
            sure = bool(known and known["text"] == text)
            for slot in known["slots"] if sure and known else self._glance(text):
                rows.append({**slot, "file": file, "checked": sure})
        names: dict[str, list[dict]] = {}
        for row in rows:
            if row["name"] and "{" not in row["name"]:
                names.setdefault(row["name"][:16].strip().lower(), []).append(row)
        for same in names.values():
            if len(same) > 1:
                for row in same:
                    row["problem"] = row["problem"] or f"{len(same)} slots are called {row['name']}. Every name must be different."
        for row in rows:
            if row["missing"]:
                row["problem"] = f"Your Archipelago does not have {row['game']}."
            elif row["checked"] and not row["problem"] and not row["name"]:
                row["problem"] = "It has no name."
        return rows

    def view(self) -> dict:
        ready = os.path.isfile(self.launcher())
        job = {name: value for name, value in self.job.items() if name != "tail" or self.job["state"] == "failed"}
        return {"ready": ready, "slots": self.slots(), "files": self.files(), "checking": self.checking, "problem": self.problem, "archipelago": self.archipelago, "job": job,
                "rules": self.rules(), "choices": {name: list(values) for name, values in RULES.items() if name != "hint_cost"}, "own_rules": bool(self.chosen)}

    # ------------------------------------------------------------------ asking Archipelago
    def check(self, again: bool = False) -> None:
        """Have the yamls read by Archipelago, unless it knows them already. The page is told when it is done."""
        if again:
            self.checked.clear()
        if not self._check_task or self._check_task.done():
            self._check_task = asyncio.create_task(self._check())

    async def _check(self) -> None:
        try:
            while True:
                files = {file: self._text(file) for file in self.files()}
                self.checked = {file: known for file, known in self.checked.items() if file in files}
                new = [file for file, text in files.items() if not self.checked.get(file) or self.checked[file]["text"] != text]
                if not new:
                    break
                self.checking, self.problem = True, ""
                self.changed()
                async with self.helper.lock:
                    await self.helper.ensure()
                    answer = await self.helper.ask(do="check", yamls=[files[file] for file in new])
                self.archipelago = answer["archipelago"]
                for file, slots in zip(new, answer["files"]):
                    self.checked[file] = {"text": files[file], "slots": [{"missing": False, "version": "", **slot} for slot in slots] or [{"name": "", "game": "", "problem": "This file is empty.", "version": "", "missing": False}]}
        except HelperProblem as exc:
            self.problem = exc.detail or "Archipelago could not be started."
            log.info("host page, checking: %s", exc.detail)
        finally:
            self.checking = False
            self.changed()
            self._rest()

    def _rest(self) -> None:
        if self._idle:
            self._idle.cancel()
        self._idle = asyncio.get_running_loop().call_later(IDLE_SECONDS, lambda: asyncio.ensure_future(self.helper.drop()))

    async def worlds_changed(self) -> None:
        """A world was put in Archipelago: one that is running does not see it."""
        await self.helper.drop()
        self.checked.clear()

    # ------------------------------------------------------------------ generating
    def generate(self, spoiler: bool = True) -> None:
        if self.job["state"] == "running":
            return
        self.job = {"state": "running", "try": 1, "of": TRIES, "stage": "Starting Archipelago", "failures": [], "since": time.time()}
        self._task = asyncio.create_task(self._generate(spoiler))
        self.changed()

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self.job = {"state": "stopped"}
            self.changed()

    async def shutdown(self) -> None:
        await self.stop()
        if self._check_task:
            self._check_task.cancel()
        if self._idle:
            self._idle.cancel()
        await self.helper.drop()

    def _stage(self, line: str) -> None:
        stage = next((label for start, label in STAGES if start in line), "")
        if stage and stage != self.job.get("stage"):
            self.job["stage"] = stage
            self.changed()

    async def _generate(self, spoiler: bool) -> None:
        slots = [{"name": slot["name"], "game": slot["game"], "version": slot["version"]} for slot in self.slots()]
        out = os.path.join(self.folder, "output")
        failures: list[str] = []
        said, luck, tail = "", False, ""
        try:
            for number in range(1, TRIES + 1):
                self.job.update({"try": number, "stage": "Starting Archipelago"})
                self.changed()
                os.makedirs(self.folder, exist_ok=True)
                with tempfile.TemporaryDirectory(dir=self.folder, prefix="try-", ignore_cleanup_errors=True) as temp:
                    code, output = await self.run([*self._arguments(self.yamls, temp), *([] if spoiler else ["--spoiler", "0"])], self._stage)
                    made = [name for name in os.listdir(temp) if re.fullmatch(r"AP_\w+\.zip", name)]
                    if made and zipfile.is_zipfile(os.path.join(temp, made[0])):
                        os.makedirs(out, exist_ok=True)
                        path = os.path.join(out, made[0])
                        rules = self.rules()
                        try:
                            await asyncio.to_thread(multidata.set_rules, os.path.join(temp, made[0]), rules)
                        except Exception as exc:            # a good multiworld all the same: the page says what it lacks
                            log.warning("the rules could not be put in %s: %r", made[0], exc)
                            rules = None
                        shutil.move(os.path.join(temp, made[0]), path)
                        self.job = {"state": "done", "path": path, "file": made[0], "seed": made[0][3:-4], "slots": slots, "tries": number, "time": time.time(), "archipelago": self.archipelago, "spoiler": spoiler, "rules": rules}
                        self._keep(self.job)
                        self.changed()
                        return
                said, luck, tail = explain(output) if output.strip() else (f"The generator ended without a word (code {code}).", False, "")
                log.info("generating, try %d: %s", number, said[:300])
                failures.append(said)
                self.job["failures"] = failures
                if "in player files" in tail or not luck and (len(failures) >= SAME and len({re.sub(r"\d+", "#", each)[:200] for each in failures[-SAME:]}) == 1 or said.startswith("A game needs its ROM")):
                    break
            alone = []
            if "in player files" not in tail and len(slots) > 1:
                alone = await self._alone()
            self.job = {"state": "failed", "said": said, "luck": luck, "tries": len(failures), "tail": tail, "alone": alone}
        except OSError as exc:
            self.job = {"state": "failed", "said": f"Archipelago's generator could not be used: {exc}", "luck": False, "tries": len(failures), "tail": "", "alone": []}
        self.changed()

    async def _alone(self) -> list[dict]:
        """Generate each slot by itself: [{"name", "game", "said"}] for those that fail even then."""
        jobs, gate, done = [], asyncio.Semaphore(SIDE_BY_SIDE), 0
        parts = [(file, number, part) for file in self.files() for number, part in enumerate(each for each in re.split(r"(?m)^---[ \t]*(?:#.*)?$", self._text(file)) if each.strip())]
        rows: dict[str, list[dict]] = {}
        for row in self.slots():
            rows.setdefault(row["file"], []).append(row)

        async def one(file: str, number: int, part: str) -> Optional[dict]:
            nonlocal done
            async with gate:
                with tempfile.TemporaryDirectory(dir=self.folder, prefix="one-", ignore_cleanup_errors=True) as temp:
                    os.makedirs(os.path.join(temp, "yamls"))
                    with open(os.path.join(temp, "yamls", "one.yaml"), "w", encoding="utf-8") as handle:
                        handle.write(part)
                    said = ""
                    for _again in range(2):                 # bad luck once is no proof
                        code, output = await self.run([*self._arguments(os.path.join(temp, "yamls"), temp), "--skip_output"], lambda _line: None)
                        said = explain(output)[0] if code or "Traceback" in output else ""
                        if not said:
                            break
            done += 1
            self.job["stage"] = f"Trying each game alone, {done} of {len(parts)}"
            self.changed()
            row = rows.get(file, [])[number] if number < len(rows.get(file, [])) else {"name": file, "game": ""}
            return {"name": row["name"], "game": row["game"], "said": said} if said else None
        self.job["stage"] = f"Trying each game alone, 0 of {len(parts)}"
        self.changed()
        jobs = [asyncio.create_task(one(*each)) for each in parts]
        try:
            return [found for found in await asyncio.gather(*jobs) if found]
        finally:
            for job in jobs:
                job.cancel()

    @staticmethod
    def _arguments(yamls: str, out: str) -> list[str]:
        return ["--player_files_path", yamls, "--outputpath", out]

    async def _run(self, arguments: list[str], heard: Callable[[str], None]) -> tuple[int, str]:
        """Archipelago's generator, without a window. Returns its exit code and what it said."""
        home = os.path.dirname(self.launcher())
        process = await asyncio.create_subprocess_exec(os.path.join(home, "ArchipelagoGenerate.exe" if system.IS_WINDOWS else "ArchipelagoGenerate"), *arguments, cwd=home,
                                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, limit=16 * 1024 * 1024, creationflags=subprocess.CREATE_NO_WINDOW if system.IS_WINDOWS else 0)
        lines: list[str] = []

        async def listen() -> None:
            assert process.stdout
            async for raw in process.stdout:
                line = raw.decode("utf-8", "replace")
                lines.append(line)
                heard(line)
        try:
            await asyncio.wait_for(listen(), MINUTES * 60)
            return await process.wait(), "".join(lines)[-400_000:]
        except asyncio.TimeoutError:
            return 1, f"RuntimeError: No result after {MINUTES} minutes."
        finally:
            if process.returncode is None:                  # stopped by the player, or too slow: end what was started here
                process.kill()
                await process.wait()
