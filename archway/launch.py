"""Starting a game: a profile plus the player's choices become an ordered plan.

plan()     works out what would be started and why something is missing.
           It starts nothing, so the launcher page can show it as a dry run.
execute()  carries a plan out and then watches for the game to end, so that a
           controller bridge Archway started is closed again. Archway never
           closes a program it did not start.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import time
import zipfile
from dataclasses import asdict, dataclass, field
from typing import Callable, Optional

from . import mods, system
from .config import Config
from .profiles import Profiles
from .room import split_address

_VAR = re.compile(r"\{([a-z_][a-z0-9_]*)(?::(dir|fs|stem))?\}")
BRIDGE_SETTLE_SECONDS = 5.0       # a virtual pad needs a moment before a game looks for controllers
PREFILL_SETTLE_SECONDS = 15.0     # a client reads its address bar this soon after it starts; the next must not change it before
APPEAR_POLL_SECONDS = 3.0         # how often to look for a game that is still starting
GONE_POLL_SECONDS = 5.0           # how often to check that a running game is still there
PROGRESS_TEXT = {                 # what the status line says while each kind of action runs
    "tracker": "opening the tracker",
    "bridge": "starting the controller bridge",
    "patch": "updating the patch file",
    "loader": "getting the mods ready",
    "prefill": "filling in the client's address",
    "open": "starting the game",
    "start": "starting the game",
}


class LaunchError(Exception):
    pass


def expand(text: str, values: dict[str, str]) -> str:
    """Replace {name}, {name:dir}, {name:fs} and {name:stem} in a profile string."""
    def substitute(match: "re.Match[str]") -> str:
        name, modifier = match.group(1), match.group(2)
        if name not in values:
            raise LaunchError(f'the profile uses "{{{name}}}", which is not a value Archway knows')
        value = values[name] or ""
        if not value:
            return ""
        if modifier == "dir":
            return os.path.dirname(value)
        if modifier == "fs":
            return value.replace("\\", "/")
        if modifier == "stem":
            return os.path.splitext(os.path.basename(value))[0]
        return value
    return _VAR.sub(substitute, text)


# --------------------------------------------------------------------------- files that carry the address
def set_patch_server(path: str, address: str) -> bool:
    """Write the room address into a patch file's manifest. True if the file changed.

    A patch file is a zip whose archipelago.json has a "server" field; the
    client started from the patch connects there. Only that field is touched:
    the rewrite happens on a copy, every other entry is compared byte for byte,
    and only then is the file replaced. The first change leaves an untouched
    copy next to it as <name>.original."""
    with zipfile.ZipFile(path) as source:
        infos = source.infolist()
        contents = {info.filename: source.read(info.filename) for info in infos}
    manifest_name = next((i.filename for i in infos if i.filename.endswith("archipelago.json")), None)
    if not manifest_name:
        raise LaunchError(f"{os.path.basename(path)} has no archipelago.json: not a patch file")
    manifest = json.loads(contents[manifest_name].decode("utf-8"))
    if manifest.get("server") == address:
        return False
    manifest["server"] = address
    new_manifest = json.dumps(manifest).encode("utf-8")

    original = path + ".original"
    if not os.path.exists(original):
        shutil.copy2(path, original)
    temp = path + ".tmp"
    try:
        with zipfile.ZipFile(temp, "w") as target:
            for info in infos:
                data = new_manifest if info.filename == manifest_name else contents[info.filename]
                fresh = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                fresh.compress_type = info.compress_type
                fresh.external_attr = info.external_attr
                target.writestr(fresh, data)
        with zipfile.ZipFile(temp) as check:
            if check.testzip() is not None or {i.filename for i in check.infolist()} != set(contents):
                raise LaunchError("the rewritten patch file did not verify")
            for name, data in contents.items():
                expected = new_manifest if name == manifest_name else data
                if check.read(name) != expected:
                    raise LaunchError("the rewritten patch file did not verify")
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return True


def prefill_address(ap_dir: str, value: str, inside_archipelago: bool) -> None:
    """Put an address in the bar every Archipelago client opens with ("last server address")."""
    if inside_archipelago:
        try:
            import Utils  # type: ignore  # Archipelago's own module
            Utils.persistent_store("client", "last_server_address", value)
            return
        except Exception:
            pass
    path = os.path.join(ap_dir, "_persistent_storage.yaml")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except FileNotFoundError:
        text = ""
    line = f"  last_server_address: {value}"
    if re.search(r"(?m)^  last_server_address:.*$", text):
        text = re.sub(r"(?m)^  last_server_address:.*$", lambda _m: line, text, count=1)
    elif re.search(r"(?m)^client:\s*$", text):
        text = re.sub(r"(?m)^client:\s*$", lambda _m: "client:\n" + line, text, count=1)
    else:
        text = text.rstrip("\n") + ("\n" if text.strip() else "") + "client:\n" + line + "\n"
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


# --------------------------------------------------------------------------- plans
@dataclass
class Action:
    kind: str                 # tracker | bridge | patch | prefill | loader | start | open
    title: str
    exe: str = ""
    args: list = field(default_factory=list)
    cwd: str = ""
    path_prepend: list = field(default_factory=list)
    target: str = ""          # a link for "open", a file for "patch", the value for "prefill", the game's folder for "loader"
    role: str = ""
    skip: str = ""            # why this action will not run, if it will not


@dataclass
class Plan:
    game_id: str
    controller: str = ""
    problems: list = field(default_factory=list)   # stop the launch
    warnings: list = field(default_factory=list)   # shown, do not stop it
    actions: list = field(default_factory=list)
    watch: dict = field(default_factory=dict)
    address: str = ""

    def as_dict(self) -> dict:
        return {"game_id": self.game_id, "controller": self.controller, "problems": self.problems,
                "warnings": self.warnings, "address": self.address,
                "actions": [asdict(a) for a in self.actions]}


@dataclass
class Session:
    game_id: str
    started: float = field(default_factory=time.time)
    processes: list = field(default_factory=list)
    uses_bridge: bool = False
    running: bool = True
    note: str = ""
    pid: int = 0              # the game's process, for a game that Archway did not start but noticed


class Launcher:
    def __init__(self, config: Config, profiles: Profiles, *, ap_dir: str, inside_archipelago: bool = False,
                 on_change: Optional[Callable[[], None]] = None) -> None:
        self.config = config
        self.profiles = profiles
        self.ap_dir = ap_dir
        self.inside_archipelago = inside_archipelago
        self.on_change = on_change
        self.sessions: dict[str, Session] = {}
        self._bridge: Optional[object] = None          # the bridge process, if Archway started it
        self._tasks: set = set()
        self._trackers: dict[str, tuple] = {}          # window title -> (process, arguments) of trackers started here
        self._prefill_lock = asyncio.Lock()
        self._prefilled = float("-inf")                # when a client was last started on a filled-in address

    # ------------------------------------------------------------------ what a game needs
    @property
    def ap_launcher(self) -> str:
        return os.path.join(self.ap_dir, "ArchipelagoLauncher.exe" if system.IS_WINDOWS else "ArchipelagoLauncher")

    def values(self, game: dict, profile: dict, address: str, password: str) -> dict[str, str]:
        host, port = split_address(address) or ("", 0)
        values = {
            "slot": game["slot"], "address": address, "host": host, "port": str(port or ""),
            "password": password, "ap_dir": self.ap_dir, "ap_launcher": self.ap_launcher,
        }
        for name, spec in profile.get("settings", {}).items():
            value = str(game.get("settings", {}).get(name) or "")
            if spec.get("kind") == "choice" and value not in spec.get("choices", {}):
                value = str(spec.get("default", ""))
            values[name] = value
        return values

    def controller_options(self, profile: dict) -> list[dict]:
        controllers = profile.get("controllers", {})
        options = [{"id": key, "label": spec.get("label", key)} for key, spec in controllers.items()]
        if len(options) > 1:
            options.insert(0, {"id": "auto", "label": "Automatic"})
        return options

    def resolve_controller(self, game: dict, profile: dict, adapter_present: Optional[bool]) -> str:
        controllers = profile.get("controllers", {})
        wanted = game.get("controller") or "auto"
        if wanted in controllers:
            return wanted
        bridged = [k for k, spec in controllers.items() if spec.get("bridge")]
        plain = [k for k, spec in controllers.items() if not spec.get("bridge")]
        if adapter_present and bridged:
            return bridged[0]
        return (plain or bridged or [""])[0]

    def problems(self, game: dict, profile: Optional[dict]) -> list[str]:
        """What stops this game from starting, as far as the settings alone can tell."""
        if profile is None:
            return [f'no profile named "{game.get("profile")}" is installed']
        found: list[str] = []
        settings = game.get("settings", {})
        for name, spec in profile.get("settings", {}).items():
            value = str(settings.get(name) or "")
            label = spec.get("label", name)
            if not value:
                if spec.get("required"):
                    found.append(f"{label} is not set")
                continue
            missing = (spec.get("kind") == "file" and not os.path.isfile(value)) or \
                      (spec.get("kind") == "folder" and not os.path.isdir(value))
            if missing and spec.get("required"):
                found.append(f"{label} was not found: {value}")
        uses_launcher = any("{ap_launcher}" in str(step.get("start", "")) for step in profile.get("steps", []))
        if uses_launcher and not os.path.isfile(self.ap_launcher):
            found.append(f"Archipelago's launcher was not found in {self.ap_dir or '(folder not set)'}")
        if profile.get("mods") and not found:
            try:
                mods.find(profile["mods"], settings)
            except mods.ModsError as exc:
                found.append(str(exc))
        return found

    # ------------------------------------------------------------------ planning
    def _tracker_action(self, game: dict, profile: dict, values: dict, warnings: list) -> Optional[Action]:
        tracker = profile.get("tracker") or {}
        if tracker.get("kind") != "poptracker":
            return None
        pack = expand(str(tracker.get("pack", "")), values)
        if not pack:
            return None
        exe = str(game.get("settings", {}).get("tracker_exe") or self.config.tools.get("poptracker") or "")
        if not exe or not os.path.isfile(exe):
            warnings.append("The tracker is switched on, but PopTracker is not set or was not found")
            return None
        args = ["--load-pack", pack]
        variant = expand(str(tracker.get("variant", "")), values)
        if variant:
            args += ["--pack-variant", variant]
        args += ["--ap-host", values["address"], "--ap-slot", values["slot"]]
        if values["password"]:
            args += ["--ap-password", values["password"]]
        action = Action("tracker", "Open the tracker", exe=exe, args=args, cwd=os.path.dirname(exe))
        title = tracker.get("window_title", "")
        if title and system.window_open(title):
            action.skip = "already open"
            process, before = self._trackers.get(title, (None, args))
            if before != args and process.poll() is None:
                warnings.append("The open tracker still shows another room or slot. Close it, then choose Tracker only")
        return action

    def plan(self, game: dict, address: str, password: str = "", *,
             adapter_present: Optional[bool] = None, tracker_only: bool = False) -> Plan:
        plan = Plan(game_id=game["id"], address=address)
        profile = self.profiles.get(game.get("profile", ""))
        plan.problems = [] if tracker_only and profile else self.problems(game, profile)   # a tracker does not need the game
        if profile is None:
            return plan
        if not split_address(address):
            plan.problems.append("the room address is not set")
            return plan
        try:
            values = self.values(game, profile, address, password)

            if game.get("tracker", True) or tracker_only:
                tracker = self._tracker_action(game, profile, values, plan.warnings)
                if tracker:
                    plan.actions.append(tracker)
            if tracker_only:
                if not plan.actions and not plan.warnings:
                    plan.problems.append("this game has no separate tracker")
                return plan

            plan.controller = self.resolve_controller(game, profile, adapter_present)
            controller = profile.get("controllers", {}).get(plan.controller, {})
            if controller.get("bridge") == "delfinovin":
                bridge = str(self.config.tools.get("delfinovin") or "")
                if not bridge or not os.path.isfile(bridge):
                    plan.warnings.append("The GameCube bridge (Delfinovin) is not set or was not found; "
                                         "starting without it")
                else:
                    action = Action("bridge", "Start the GameCube controller bridge", exe=bridge,
                                    cwd=os.path.dirname(bridge))
                    if system.image_running(os.path.basename(bridge)):
                        action.skip = "already running"
                    plan.actions.append(action)
                    if adapter_present is False:
                        plan.warnings.append("The GameCube adapter does not seem to be plugged in")

            via = profile["address"].get("via")
            if via == "patch":
                patch = expand(str(profile["address"].get("file", "")), values)
                plan.actions.append(Action("patch", "Write the room address into the patch file", target=patch))
            elif via == "prefill":
                value = f"{values['slot']}:{values['password'] or 'None'}@{address}"
                plan.actions.append(Action("prefill", "Fill in the client's address bar", target=value))

            for step in profile.get("steps", []):
                if step.get("unless") and values.get(str(step["unless"])):
                    continue
                if "open" in step:
                    plan.actions.append(Action("open", "Start the game", target=expand(str(step["open"]), values),
                                               role=step.get("role", "")))
                    continue
                if step.get("modded"):
                    begin = mods.find(profile["mods"], game.get("settings", {}))
                    if mods.loader_missing(begin):
                        plan.actions.append(Action("loader", "Put the mod loader next to the game", cwd=begin.profile, target=begin.game))
                    plan.actions.append(Action("start", "Start the game with its mods", exe=begin.exe, args=begin.args,
                                               cwd=begin.cwd, role="game"))
                    continue
                exe = expand(str(step.get("start", "")), values)
                if not exe or not os.path.isfile(exe):
                    if step.get("optional"):
                        continue
                    plan.problems.append(f"nothing to start: {exe or step.get('start')} was not found")
                    continue
                args: list[str] = []
                for arg in step.get("args", []):
                    if isinstance(arg, dict):
                        if values.get(str(arg.get("if", ""))):
                            args += [expand(str(a), values) for a in arg.get("args", [])]
                    else:
                        args.append(expand(str(arg), values))
                if step.get("role") == "game":
                    args += [expand(str(a), values) for a in controller.get("args", [])]
                plan.actions.append(Action(
                    "start", "Start the game" if step.get("role") == "game" else "Start the client",
                    exe=exe, args=args, cwd=expand(str(step.get("cwd", "")), values),
                    path_prepend=[p for p in (expand(str(x), values) for x in step.get("path_prepend", [])) if p],
                    role=step.get("role", "")))
            plan.watch = dict(profile.get("watch") or {})
        except (LaunchError, mods.ModsError) as exc:
            if str(exc) not in plan.problems:
                plan.problems.append(str(exc))
        return plan

    def _profile_of(self, game_id: str) -> str:
        return next((g["profile"] for room in self.config.rooms for g in room["games"] if g["id"] == game_id), "")

    # ------------------------------------------------------------------ carrying a plan out
    async def execute(self, plan: Plan, progress: Optional[Callable[[str], None]] = None) -> Session:
        """Carry a plan out. progress, if given, is told what is happening, one short line at a time."""
        if plan.problems:
            raise LaunchError("; ".join(plan.problems))
        if not any(a.kind == "prefill" for a in plan.actions):
            return await self._carry_out(plan, progress)
        async with self._prefill_lock:                  # all clients share one saved address: one at a time
            wait = self._prefilled + PREFILL_SETTLE_SECONDS - time.monotonic()
            if wait > 0:
                if progress:
                    progress("waiting for the other client")
                await asyncio.sleep(wait)
            try:
                return await self._carry_out(plan, progress)
            finally:
                self._prefilled = time.monotonic()

    async def _carry_out(self, plan: Plan, progress: Optional[Callable[[str], None]]) -> Session:
        session = Session(game_id=plan.game_id)
        step_processes: list = []
        for action in plan.actions:
            if action.skip:
                continue
            if progress:
                progress("starting the client" if action.kind == "start" and action.role != "game"
                         else PROGRESS_TEXT.get(action.kind, action.kind))
            try:
                if action.kind == "tracker":
                    process = system.start(action.exe, action.args, action.cwd)
                    title = (self.profiles.get(self._profile_of(plan.game_id)) or {}).get("tracker", {}).get("window_title", "")
                    self._trackers[title] = (process, action.args)
                elif action.kind == "bridge":
                    self._bridge = system.start(action.exe, action.args, action.cwd)
                    await asyncio.sleep(BRIDGE_SETTLE_SECONDS)
                elif action.kind == "patch":
                    await asyncio.to_thread(set_patch_server, action.target, plan.address)
                elif action.kind == "prefill":
                    await asyncio.to_thread(prefill_address, self.ap_dir, action.target, self.inside_archipelago)
                elif action.kind == "loader":
                    await asyncio.to_thread(mods.place_loader, action.cwd, action.target)
                elif action.kind == "start":
                    process = system.start(action.exe, action.args, action.cwd, action.path_prepend)
                    step_processes.append(process)
                    session.processes.append(process)
                elif action.kind == "open":
                    system.open_url(action.target)
                    step_processes.append(None)
            except (OSError, zipfile.BadZipFile, ValueError) as exc:
                raise LaunchError(f"{action.title} failed: {exc}") from exc
        session.uses_bridge = any(a.kind == "bridge" for a in plan.actions)
        if any(a.kind in ("start", "open") for a in plan.actions):
            self.sessions[plan.game_id] = session
            task = asyncio.create_task(self._watch(session, plan.watch, step_processes))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        self._changed()
        return session

    async def _watch(self, session: Session, watch: dict, step_processes: list) -> None:
        """Wait until the game is gone, then tidy up."""
        try:
            if "step" in watch and 0 <= int(watch["step"]) < len(step_processes) \
                    and step_processes[int(watch["step"])] is not None:
                await asyncio.to_thread(step_processes[int(watch["step"])].wait)
            elif watch.get("image"):
                image = str(watch["image"])
                deadline = time.monotonic() + float(watch.get("appear_seconds", 120))
                appeared = False
                while time.monotonic() < deadline:
                    await asyncio.sleep(APPEAR_POLL_SECONDS)
                    if await asyncio.to_thread(system.image_running, image):
                        appeared = True
                        break
                while appeared:
                    await asyncio.sleep(GONE_POLL_SECONDS)
                    if not await asyncio.to_thread(system.image_running, image):
                        break
                if not appeared:
                    session.note = f"{image} never appeared"
            else:
                session.note = "started"          # nothing to watch: the session is over as far as Archway can tell
        finally:
            session.running = False
            if self.sessions.get(session.game_id) is session:     # not a newer start of the same game
                del self.sessions[session.game_id]
            self._release_bridge()
            self._changed()

    def _release_bridge(self) -> None:
        """Close the controller bridge if Archway started it and no running game still uses it."""
        if self._bridge is None or any(s.uses_bridge and s.running for s in self.sessions.values()):
            return
        try:
            self._bridge.terminate()               # type: ignore[attr-defined]
        except OSError:
            pass
        self._bridge = None

    # ------------------------------------------------------------------ games Archway did not start
    def _program(self, game: dict) -> str:
        """The program that is this game: a full path, or a file name, or "" if that cannot be told."""
        profile = self.profiles.get(game.get("profile", "")) or {}
        name = profile.get("running", (profile.get("mods") or {}).get("exe") or (profile.get("watch") or {}).get("image"))
        if name is not None:
            return str(name)
        for step in profile.get("steps", []):
            setting = _VAR.fullmatch(str(step.get("start", "")))
            if step.get("role") == "game" and setting and setting.group(1) in profile.get("settings", {}):
                return str(game.get("settings", {}).get(setting.group(1)) or "")
        return ""

    def notice(self, programs: dict[int, str], games: list[dict]) -> list[dict]:
        """Take note of games that were started elsewhere (from Steam, or before Archway was), and of
        those that have ended since. games are the ones to look for. Returns the newly found ones."""
        ended = [s for s in self.sessions.values() if s.pid and s.pid not in programs]
        for session in ended:
            session.running = False
            del self.sessions[session.game_id]
        # the same game may be in several rooms: a program that is known to be one of them is not another
        taken = {os.path.basename(self._program(game)).lower() for room in self.config.rooms for game in room["games"] if self.running(game["id"])}
        found = []
        for game in games:
            program = self._program(game)
            name = os.path.basename(program).lower()
            if not name or name in taken:
                continue
            for pid, running in programs.items():
                if running.lower() != name:
                    continue
                path = system.program_path(pid) if program != os.path.basename(program) else ""
                if path and os.path.normcase(os.path.abspath(path)) != os.path.normcase(os.path.abspath(program)):
                    continue                           # another program of that name
                self.sessions[game["id"]] = Session(game_id=game["id"], pid=pid)
                taken.add(name)
                found.append(game)
                break
        if ended or found:
            self._changed()
        return found

    def without_mods(self, game: dict, programs: dict[int, str]) -> tuple[int, str]:
        """(process id, what is wrong) if this game runs without the mods it needs, else (0, "")."""
        profile = self.profiles.get(game.get("profile", "")) or {}
        if not profile.get("mods_on"):
            return 0, ""
        name = profile["running"].lower()
        pid = next((pid for pid, running in programs.items() if running.lower() == name), 0)
        if not pid:
            return 0, ""
        values = self.values(game, profile, "", "")

        def fill(text: str) -> str:
            return "" if any(not values.get(match.group(1)) for match in _VAR.finditer(text)) else expand(text, values)
        wrong = mods.switched_off(profile["mods_on"], fill)
        return (pid, f"{wrong} {profile['mods_on']['fix']}") if wrong else (0, "")

    def running(self, game_id: str) -> bool:
        session = self.sessions.get(game_id)
        return bool(session and session.running)

    @property
    def busy(self) -> bool:
        """True while a game that Archway must tidy up after is still running."""
        return self._bridge is not None and any(s.uses_bridge and s.running for s in self.sessions.values())

    def shutdown(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        self.sessions.clear()
        self._release_bridge()

    def _changed(self) -> None:
        if self.on_change:
            self.on_change()
