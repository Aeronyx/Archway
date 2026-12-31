"""Games whose mods live in a mod manager, started with those mods and without opening it.

Thunderstore Mod Manager and r2modman keep each set of mods ("profile") in a folder of
their own, outside the game. To play, they put the mod loader's few files next to the game
and start it with the loader pointed at that folder. This does the same, from a game
profile's "mods":

    folder   the game's name in the managers' data folder, "SkulTheHeroSlayer". For any game it
             is "internalFolderName" in the managers' latest-ecosystem-schema.json
    needs    file name of the mod that must be there, "SkulAPMod.dll"
    exe      the game's program, "Skul.exe"
    steam    its Steam number

Only the BepInEx loader is known, which is what most of the managers' games use.
Mods unzipped into the game's own folder work too, and go first. A profile may offer
the settings game_exe (a copy that is not Steam's) and mod_profile (a set of mods kept
somewhere else).
"""
from __future__ import annotations

import filecmp
import glob
import os
import re
import shutil
from dataclasses import dataclass, field
from typing import Callable

from . import steam

MANAGERS = (("Thunderstore Mod Manager", "DataFolder"), ("r2modmanPlus-local",))
PRELOADERS = ("BepInEx.Unity.Mono.Preloader.dll", "BepInEx.Unity.IL2CPP.dll", "BepInEx.Preloader.dll", "BepInEx.IL2CPP.dll")
NOT_FOR_THE_GAME = ("bepinex", "_state", "mods.yml")      # the managers' own, and what stays in the profile


class ModsError(Exception):
    """Why the game cannot be started with its mods; the text is for the player."""


@dataclass
class Start:
    exe: str
    args: list = field(default_factory=list)
    cwd: str = ""
    profile: str = ""          # the mod manager's folder in use; "" when the mods are in the game's own
    game: str = ""


def game_folder(mods: dict, settings: dict, libraries: list[str]) -> str:
    """Where the game is: the copy the player chose, or Steam's."""
    chosen = str(settings.get("game_exe") or "")
    if chosen:
        return os.path.dirname(chosen) if os.path.isfile(chosen) else ""
    return steam.steam_game(mods["steam"], libraries) if mods.get("steam") else ""


def profiles(mods: dict, settings: dict) -> list[str]:
    """The sets of mods for this game, the one played last first."""
    chosen = str(settings.get("mod_profile") or "")
    if chosen:
        return [os.path.normpath(chosen)] if os.path.isdir(chosen) else []
    roaming = os.environ.get("APPDATA", "")
    found = []
    for manager in MANAGERS if roaming else ():
        base = os.path.join(roaming, *manager, mods["folder"], "profiles")
        found += [path for path in glob.glob(os.path.join(glob.escape(base), "*")) if os.path.isdir(path)]
    return sorted(found, key=_last_used, reverse=True)


def places(mods: dict, settings: dict, libraries: list[str]) -> list[str]:
    """Every folder this game's mods may be in."""
    game = game_folder(mods, settings, libraries)
    return ([game] if game else []) + profiles(mods, settings)


def _last_used(profile: str) -> float:
    times = [0.0]
    for name in (os.path.join("BepInEx", "LogOutput.log"), "mods.yml"):
        try:
            times.append(os.path.getmtime(os.path.join(profile, name)))
        except OSError:
            pass
    return max(times)


def _preloader(folder: str) -> str:
    paths = (os.path.join(folder, "BepInEx", "core", name) for name in PRELOADERS)
    return next((path for path in paths if os.path.isfile(path)), "")


def _has_mod(folder: str, name: str) -> bool:
    """Is the mod there and switched on? The managers rename the files of one that is off."""
    plugins = os.path.join(glob.escape(folder), "BepInEx", "plugins", "**", glob.escape(name))
    return next(glob.iglob(plugins, recursive=True), None) is not None


def _switches(profile: str, preloader: str) -> list[str]:
    """What tells the loader where the mods are. Its fourth version renamed them."""
    target = preloader.replace("\\", "/")
    version = re.match(r"\s*(\d+)", steam.read_text(os.path.join(profile, ".doorstop_version")))
    if version and int(version.group(1)) >= 4:
        return ["--doorstop-enabled", "true", "--doorstop-target-assembly", target]
    return ["--doorstop-enable", "true", "--doorstop-target", target]


def find(mods: dict, settings: dict) -> Start:
    """How to start the game with its mods. Raises ModsError with what is missing. Changes nothing."""
    libraries = steam.steam_libraries()
    game = game_folder(mods, settings, libraries)
    exe = str(settings.get("game_exe") or "") or os.path.join(game, mods["exe"])
    if not game or not os.path.isfile(exe):
        raise ModsError(f"{mods['exe']} was not found. If the game is not from Steam, choose it under Slot and paths")
    own = _preloader(game) if _has_mod(game, mods["needs"]) else ""
    profile = "" if own else next((p for p in profiles(mods, settings) if _preloader(p) and _has_mod(p, mods["needs"])), None)
    if profile is None:
        raise ModsError(f"No set of mods has both the mod loader and {mods['needs']}, switched on")
    args = _switches(profile, _preloader(profile)) if profile else []
    client = os.path.join(steam.steam_folder(), "steam.exe")
    steams = game_folder(mods, {}, libraries)
    if steams and os.path.normcase(os.path.normpath(steams)) == os.path.normcase(os.path.normpath(game)) and os.path.isfile(client):
        # through Steam, as the managers do: started directly, a game may have Steam start it again without the switches
        return Start(client, ["-applaunch", str(mods["steam"]), *args], os.path.dirname(client), profile, game)
    return Start(exe, args, game, profile, game)


def _files(start: Start) -> list[tuple[str, str]]:
    """(from, to) of the loader files that are not next to the game yet, or are another version."""
    if not start.profile:
        return []
    wanted = []
    for name in sorted(os.listdir(start.profile)):
        if name.lower() in NOT_FOR_THE_GAME:
            continue
        source = os.path.join(start.profile, name)
        if os.path.isfile(source):
            wanted.append((source, os.path.join(start.game, name)))
        for folder, _folders, names in os.walk(source):
            wanted += [(os.path.join(folder, n), os.path.join(start.game, os.path.relpath(os.path.join(folder, n), start.profile)))
                       for n in names]
    return [(a, b) for a, b in wanted if not os.path.isfile(b) or not filecmp.cmp(a, b)]


def loader_missing(start: Start) -> bool:
    return bool(_files(start))


def place_loader(profile: str, game: str) -> None:
    """Put the mod loader next to the game, as the managers do before every start."""
    for source, target in _files(Start("", profile=profile, game=game)):
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copy2(source, target)


def switched_off(mods_on: dict, fill: Callable[[str], str]) -> str:
    """For a game whose own mod manager starts it: what is wrong with the mods it has now, "" if
    nothing is or if it cannot be told. fill puts the player's settings into a text, and gives ""
    when one of them is not set."""
    for home in filter(None, map(fill, mods_on["home"])):
        try:
            with open(os.path.join(home, mods_on["list"]), "r", encoding="utf-8-sig", errors="replace") as handle:
                on = [line.strip().replace("\\", "/").lower() for line in handle if line.strip()]
        except OSError:
            continue
        needs = [(fill(name).lower(), label) for name, label in mods_on["needs"].items()]
        off = [label for name, label in needs if name and not any(_named(mod, name) for mod in on)]
        if off:
            return "Switched off: " + ", ".join(off) + "."
        built = mods_on.get("built")
        if built and os.path.isdir(os.path.join(home, built.split("/")[0])) and not glob.glob(os.path.join(glob.escape(home), built)):
            return "The mods are ticked, but not built."
        return ""
    return ""


def _named(mod: str, name: str) -> bool:
    return mod.startswith(name[:-1]) if name.endswith("*") else mod == name
