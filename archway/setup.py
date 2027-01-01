"""The setup checklist of a game: what it needs on this computer, what is there, and where to get the rest.

The items are data, in data/setup/<profile id>.json (or under "setup" in a player's own profile):

    id, label     what the player needs
    note          one line on how, shown while the item is missing
    link          where to get it; link_text names the button
    links         more places, as [name, link]
    action        "world": Archway can put the game's world file in Archipelago itself
    install       more on how Archway installs what link leads to (installs.py); false if it should not
    optional      not counted towards "ready"
    use           {"setting": path}: offer this path for a setting when the file exists
    check         how Archway can tell (without one, only the player can):
                    {"archipelago": true}            its launcher is there
                    {"world": "sotn"}                a world is installed in Archipelago; with "newest", whether
                                                     it is the version Archway has
                    {"setting": "exe"}               a path of this game's profile is set and exists
                    {"tool": "poptracker"}           a program shared by all games is set and exists
                    {"host": "sotn_settings.rom_file"}  a file named in Archipelago's host.yaml exists
                    {"steam": 368340}                Steam has the game installed
                    {"pack": uid}                    PopTracker has this pack
                    {"files": [...], "version": "7."}  one of these files exists (its manifest's
                                                     version starting like this)
                    {"files": [...], "without": "disable.it"}  ... and no file of that name is
                                                     next to it (how a game marks a mod as off)

File patterns may use {game} (the game's folder, from Steam or from game_exe), {mods} (every folder
its mods may be in: the game's own and the mod managers', see mods.py), {setting:dir},
{setting:stem}, * and %VARIABLES%. Only reading happens here: nothing is installed or changed.
The player can tick an item Archway cannot find, for a game from another shop, say.
"""
from __future__ import annotations

import glob
import json
import os
import re
import zipfile
from typing import Any, Iterator, Optional

from . import mods, steam
from .launch import Launcher
from .steam import read_text, steam_game

SURE = ("archipelago", "world", "setting", "tool")        # no ticking these: Archway itself needs them
_NAME = re.compile(r"\{([a-z_]+)(?::(dir|stem))?\}")


# --------------------------------------------------------------------------- finding things
def host_value(text: str, name: str) -> str:
    """One value of Archipelago's host.yaml, by its dotted name. Enough YAML for "key: value" lines."""
    wanted, path = name.split("."), []                     # path: (indentation, key) of the lines we are inside
    for line in text.splitlines():
        found = re.match(r"^( *)([A-Za-z0-9_]+):\s*(.*?)\s*$", line)
        if not found:
            continue
        indent = len(found.group(1))
        path = [(i, key) for i, key in path if i < indent] + [(indent, found.group(2))]
        if [key for _i, key in path] == wanted:
            value = found.group(3)
            if value[:1] == '"' and value[-1:] == '"' and len(value) > 1:
                value = value[1:-1].replace("\\\\", "\\")
            elif value[:1] == "'" and value[-1:] == "'" and len(value) > 1:
                value = value[1:-1].replace("''", "'")
            return "" if value in ("None", "null", "~") else value
    return ""


def world_version(path: str) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            name = next((n for n in archive.namelist() if n.count("/") == 1 and n.endswith("/archipelago.json")), None)
            return str(json.loads(archive.read(name).decode("utf-8-sig")).get("world_version", "")) if name else ""
    except (OSError, ValueError, AttributeError, zipfile.BadZipFile):
        return ""


def _pack_uids(folder: str) -> Iterator[str]:
    """The ids of the PopTracker packs in a folder, zipped or not."""
    for path in glob.glob(os.path.join(glob.escape(folder), "*")):
        text = ""
        try:
            if os.path.isdir(path):
                text = read_text(os.path.join(path, "manifest.json"))
            elif path.lower().endswith(".zip"):
                with zipfile.ZipFile(path) as archive:
                    name = next((n for n in archive.namelist() if n.count("/") <= 1 and n.split("/")[-1] == "manifest.json"), None)
                    text = archive.read(name).decode("utf-8-sig", "replace") if name else ""
        except (OSError, zipfile.BadZipFile):
            continue
        found = re.search(r'"package_uid"\s*:\s*"([^"]+)"', text)
        if found:
            yield found.group(1)


# --------------------------------------------------------------------------- the checklist
class Checker:
    """Looks one game's items up. Reads the disk, so call it outside the event loop."""

    def __init__(self, launcher: Launcher, game: dict, profile: dict, ticked: list, installs: Any = None) -> None:
        self.installs = installs
        self.launcher, self.game, self.profile, self.ticked = launcher, game, profile, ticked
        self.items = profile.get("setup") or []
        self.settings = game.get("settings", {})
        self.libraries = steam.steam_libraries()

    def _tool(self, name: str) -> str:
        own = self.settings.get("tracker_exe") if name == "poptracker" else ""
        return str(own or self.launcher.config.tools.get(name) or "")

    def _archipelago_folders(self) -> list[str]:
        folders = [self.launcher.ap_dir, os.path.join(os.path.expanduser("~"), "Archipelago")]   # as its Utils.user_path
        return [folder for folder in folders if folder]

    def _game_folders(self) -> list[str]:
        found = [steam_game(item["check"]["steam"], self.libraries) for item in self.items
                 if "steam" in (item.get("check") or {})]
        chosen = str(self.settings.get("game_exe") or "")
        if self.installs and chosen and self.installs.within(chosen):
            chosen = ""                                        # a client Archway keeps elsewhere, not the game
        return [folder for folder in [os.path.dirname(chosen), *found] if folder]

    def game_folder(self) -> str:
        """Where a mod is to be installed."""
        found = [mods.game_folder(self.profile["mods"], self.settings, self.libraries)] if "mods" in self.profile else self._game_folders()
        return next((folder for folder in found if folder and os.path.isdir(folder)), "")

    def poptracker(self) -> str:
        exe = self._tool("poptracker")
        return exe if os.path.isfile(exe) else ""

    def _patterns(self, pattern: str) -> Iterator[str]:
        """The pattern with its names filled in; none if a value it needs is not set yet."""
        folders = [""]
        if "{game}" in pattern:
            folders = self._game_folders()
        elif "{mods}" in pattern:
            folders = mods.places(self.profile["mods"], self.settings, self.libraries)
        for folder in folders:
            missing = False

            def value(match: "re.Match[str]", folder: str = folder) -> str:
                nonlocal missing
                text = folder if match.group(1) in ("game", "mods") else str(self.settings.get(match.group(1)) or "")
                if match.group(2) == "dir":
                    text = os.path.dirname(text)
                elif match.group(2) == "stem":
                    text = os.path.splitext(os.path.basename(text))[0]
                missing = missing or not text
                return glob.escape(text)
            text = _NAME.sub(value, pattern)
            text = re.sub(r"%([A-Z]+)%", lambda m: glob.escape(os.environ.get(m.group(1), "")), text)
            if not missing:
                yield text

    def _find(self, pattern: str) -> Iterator[str]:
        for filled in self._patterns(pattern):
            yield from glob.iglob(filled, recursive=True)

    def _check(self, check: dict) -> tuple[bool, str]:
        """(is it there, what to say about it)"""
        if "archipelago" in check:
            return os.path.isfile(self.launcher.ap_launcher), ""
        if "world" in check:
            for folder in self._archipelago_folders():
                for place in (os.path.join("custom_worlds"), os.path.join("lib", "worlds")):
                    path = os.path.join(folder, place, check["world"])
                    if os.path.isfile(path + ".apworld"):
                        version = world_version(path + ".apworld")
                        if version and check.get("newest") and version != check["newest"]:
                            return True, f"Version {version} is installed, Archway has {check['newest']}"
                        return True, f"Version {version}" if version else ""
                    if os.path.isdir(path):
                        return True, ""
            return False, ""
        if "setting" in check or "tool" in check:
            path = str(self.settings.get(check["setting"]) or "") if "setting" in check else self._tool(check["tool"])
            if path and not os.path.exists(path):
                return False, f"Not found: {path}"
            return bool(path), path
        if "host" in check:
            for folder in self._archipelago_folders():
                path = host_value(read_text(os.path.join(folder, "host.yaml")), check["host"])
                if path and os.path.exists(os.path.join(folder, path)):
                    return True, path
            return False, ""
        if "steam" in check:
            return bool(steam_game(check["steam"], self.libraries)), ""
        if "pack" in check:
            exe = self._tool("poptracker")
            home = os.path.expanduser("~")
            folders = [os.path.join(os.path.dirname(exe), "packs")] if exe else []
            folders += [os.path.join(home, "Documents", "PopTracker", "packs"), os.path.join(home, "PopTracker", "packs")]
            return any(check["pack"] in _pack_uids(folder) for folder in folders), ""
        wrong = ""
        for pattern in check.get("files", []):
            for path in self._find(pattern):
                beside = path if os.path.isdir(path) else os.path.dirname(path)
                if check.get("without") and os.path.exists(os.path.join(beside, check["without"])):
                    wrong = "Found, but switched off"
                    continue
                if not check.get("version"):
                    return True, ""
                found = re.search(r'"version"\s*:\s*"([^"]+)"', read_text(path), re.I)
                if found and found.group(1).startswith(check["version"]):
                    return True, f"Version {found.group(1)}"
                wrong = f"Version {found.group(1)} is installed, which does not fit" if found else wrong
        return False, wrong

    def run(self) -> list[dict]:
        rows = []
        for item in self.items:
            check = item.get("check") or {}
            found, detail = self._check(check) if check else (False, "")
            more = self.installs.rows(self.profile, item, found, self.settings) if self.installs else {"install": False, "installed": False, "folder": "", "program": "", "unfinished": False}
            if more["installed"] and not found and not check:
                found = not more["unfinished"]
                detail = "" if found else "Downloaded and unzipped. The guide says what to do with it; then tick this"
            can_tick = not any(kind in check for kind in SURE) and not any("{mods}" in p for p in check.get("files", []))
            row: dict[str, Any] = {
                "id": item["id"], "label": item["label"], "note": item.get("note", ""), "optional": bool(item.get("optional")),
                "link": item.get("link", ""), "link_text": item.get("link_text", "Download"),
                "found": found, "detail": detail, "can_tick": can_tick and not found,
                "ticked": can_tick and item["id"] in self.ticked, "setting": "", "tool": check.get("tool", ""), "use": "",
                "links": item.get("links", []), "action": item.get("action", ""),
                "room": check.get("setting") == "patch" or any("{patch" in pattern for pattern in check.get("files", [])),      # only a room has it
            }
            row.update(more)
            if more["install"] and item["id"] in ("poptracker", "pack"):
                row["note"] = ""                               # how to do it by hand
            row["done"] = row["found"] or row["ticked"]
            if check.get("setting") in self.profile.get("settings", {}):
                row["setting"] = check["setting"]
                if not found and item.get("use"):
                    found_path = next(self._find(item["use"]), "")
                    row["use"] = os.path.normpath(found_path) if found_path else ""
            rows.append(row)
        return rows


def count(rows: list[dict]) -> Optional[dict]:
    needed = [row for row in rows if not row["optional"]]
    tracker = [row["done"] for row in rows if row["id"] in ("poptracker", "pack")]
    return {"done": sum(row["done"] for row in needed), "total": len(needed), "tracker": all(tracker)} if rows else None
