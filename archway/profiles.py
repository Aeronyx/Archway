"""Game profiles: everything Archway knows about starting one game, as data.

A profile is a JSON file. The built-in ones live in archway/data/profiles/; a folder
of the player's own profiles can be added next to the settings file. Adding
support for a game should mean writing a profile, not code.

    id, name, about      identification; "about" is one line for whoever reads the profile
    ap_games             Archipelago game names this profile fits (used when adding a slot)
    settings             the paths or values the profile needs from the player; each has a label, a
                         kind (file, folder, text, or choice with "choices" and a "default"; one called "patch" is filled in by
                         downloading the slot's file from the room), and may have: required, hint (shown as the
                         empty box's placeholder), pattern (file names the Browse dialog offers,
                         e.g. "*.exe"), suggest ("clients": offer the installed Archipelago clients)
    address              how the room address reaches the game:
                           {"via": "args"}                    through the command line of a step
                           {"via": "patch", "file": "{patch}"} the "server" field inside the patch file
                           {"via": "prefill"}                 the address bar of an Archipelago client
                           {"via": "ingame"}                  the player types it into the game; the page
                                                              offers the address and slot name to copy
    steps                what to start, in order: {"start": exe, "args": [...], "cwd": ...}
                         or {"open": "steam://..."}; "unless": a setting, to leave a step out when that is set
                         or {"modded": true}, the game with the mods described by "mods"
    mods                 for a game whose mods are in a mod manager, see mods.py:
                         {"folder": ..., "needs": ..., "exe": ..., "steam": ...}
    after                what is left for the player to do once it has started, in a few words
    watch                how to tell the game has ended: {"step": 0} or {"image": "EmuHawk.exe"}
    running              the game's program, to notice a game Archway did not start: "Game.exe". Only needed
                         where it is not the program of the "mods", the "watch" or the game's step;
                         "" for a program that plays other games too, such as an emulator
    mods_on              for a game started by its own mod manager: how to tell that the mods are on, so that
                         Archway can warn when it runs without them. "home" (folders to look in), "list" (the
                         file there that names the mods switched on), "needs" ({name in the list: name for the
                         player}, names may end in *), "built" (a file there that only a build with the mods
                         has), "fix" (what the player should do)
    tracker              {"kind": "poptracker", "pack": uid, "variant": name, "window_title": prefix}
                         or {"kind": "builtin", "label": "..."}
    setup                the checklist of what the game needs, see setup.py; a built-in profile has
                         it in data/setup/<id>.json
    controllers          named ways to play; one may ask for a controller bridge and add arguments

Text in steps may use {slot} {address} {host} {port} {password} {ap_dir}
{ap_launcher} and any setting by name, with :dir (containing folder),
:fs (forward slashes) or :stem (file name without extension) after the name.
"""
from __future__ import annotations

import json
import os
import pkgutil
from typing import Optional

BUILTIN = ("sm64ex", "sotn", "tboir", "metroidprime", "kh2", "monster_sanctuary", "skul", "crosscode", "stardew_valley",
           "ap_ingame", "ap_patch", "ap_component")
SCHEMA = 1


class ProfileError(Exception):
    pass


def _check(profile: dict, origin: str) -> dict:
    if not isinstance(profile, dict):
        raise ProfileError(f"{origin}: a profile must be a JSON object")
    for key in ("id", "name", "steps"):
        if not profile.get(key):
            raise ProfileError(f'{origin}: missing "{key}"')
    if profile.get("schema", SCHEMA) > SCHEMA:
        raise ProfileError(f"{origin}: written for a newer Archway (schema {profile['schema']})")
    profile.setdefault("about", "")
    profile.setdefault("after", "")
    profile.setdefault("ap_games", [])
    profile.setdefault("settings", {})
    profile.setdefault("address", {"via": "prefill"})
    profile.setdefault("controllers", {"pad": {"label": "Keyboard or controller"}})
    if profile["address"].get("via") not in ("args", "patch", "prefill", "ingame"):
        raise ProfileError(f'{origin}: unknown address method "{profile["address"].get("via")}"')
    if "mods" in profile and not (isinstance(profile["mods"], dict) and all(profile["mods"].get(k) for k in ("folder", "needs", "exe"))):
        raise ProfileError(f'{origin}: "mods" needs "folder", "needs" and "exe"')
    if "mods" not in profile and any(step.get("modded") for step in profile["steps"]):
        raise ProfileError(f'{origin}: a "modded" step needs "mods"')
    if "mods_on" in profile and not (isinstance(profile["mods_on"], dict) and profile.get("running")
                                     and all(profile["mods_on"].get(k) for k in ("home", "list", "needs", "fix"))):
        raise ProfileError(f'{origin}: "mods_on" needs "home", "list", "needs" and "fix", and the profile "running"')
    for item in profile.setdefault("setup", []):
        if not isinstance(item, dict) or not item.get("id") or not item.get("label"):
            raise ProfileError(f'{origin}: every setup item needs an "id" and a "label"')
        if not str(item.get("link") or "https://").startswith("https://"):
            raise ProfileError(f'{origin}: setup links must start with https://')
        if not all(str(link).startswith("https://") for _name, link in item.get("links") or []):
            raise ProfileError(f'{origin}: setup links must start with https://')
    return profile


class Profiles:
    def __init__(self) -> None:
        self.all: dict[str, dict] = {}
        self.trackers: dict[str, dict] = {}                 # for made profiles: packs Archway installed (installs.py)
        self.problems: list[str] = []

    def load_builtin(self) -> "Profiles":
        for name in BUILTIN:
            raw = pkgutil.get_data(__package__, f"data/profiles/{name}.json")
            if raw is None:
                self.problems.append(f"built-in profile {name} is missing")
                continue
            try:
                profile = json.loads(raw.decode("utf-8"))
                try:
                    profile["setup"] = json.loads(pkgutil.get_data(__package__, f"data/setup/{name}.json") or b"[]")
                except OSError:
                    pass                                        # the generic ones have no checklist
                profile = _check(profile, f"data/profiles/{name}.json")
            except (ValueError, ProfileError) as exc:
                self.problems.append(str(exc))
                continue
            self.all[profile["id"]] = profile
        return self

    def load_folder(self, folder: str) -> "Profiles":
        """The player's own profiles; one with a built-in id replaces the built-in."""
        try:
            names = sorted(n for n in os.listdir(folder) if n.lower().endswith(".json"))
        except OSError:
            return self
        for name in names:
            path = os.path.join(folder, name)
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    profile = _check(json.load(handle), path)
            except (OSError, ValueError, ProfileError) as exc:
                self.problems.append(str(exc))
                continue
            profile["custom"] = True
            self.all[profile["id"]] = profile
        return self

    def add(self, profile: dict) -> dict:
        """One made while Archway runs, from a game's world file and guide (library.py)."""
        self.all[profile["id"]] = _check(profile, profile.get("id", "profile"))
        return self.all[profile["id"]]

    def get(self, profile_id: str) -> Optional[dict]:
        profile = self.all.get(profile_id)
        if profile and profile.get("made"):                     # its tracker is the pack Archway installed, if it did
            if profile_id in self.trackers:
                profile["tracker"] = self.trackers[profile_id]
            else:
                profile.pop("tracker", None)
        return profile

    def match(self, ap_game: str) -> Optional[str]:
        """The profile written for this Archipelago game, if there is one."""
        for profile in self.all.values():
            if ap_game in profile.get("ap_games", []):
                return profile["id"]
        return None

    def summary(self) -> list[dict]:
        return [{"id": p["id"], "name": p["name"], "about": p["about"], "ap_games": p["ap_games"],
                 "generic": not p["ap_games"]}
                for p in self.all.values() if not p.get("made")]
