"""Runs inside Archipelago, put there for a moment by tools/build_recipes.py: writes how each game that
comes with Archipelago is set up and started, in the form of worldfile.about().

    ArchipelagoLauncher.exe "Archway Recipe Export" -- <output.json>
"""
import json
import os
import pkgutil
import sys
import traceback
import typing

from worlds.LauncherComponents import Component, Type, components


# clients that are part of Archipelago itself, not of their world
ELSEWHERE = {"OoT Client": "Ocarina of Time", "Zelda 1 Client": "The Legend of Zelda", "ChecksFinder Client": "ChecksFinder", "Zillion Client": "Zillion",
             "MMBN3 Client": "MegaMan Battle Network 3", "Adventure Client": "Adventure", "Undertale Client": "Undertale"}


def _files(cls):
    import settings
    found = []
    key = getattr(cls, "settings_key", "")
    annotation = next((each.__annotations__["settings"] for each in cls.__mro__ if "settings" in getattr(each, "__annotations__", {}) and each.__name__ != "World"), None)
    if isinstance(annotation, str):
        annotation = eval(annotation, {**vars(typing), **vars(sys.modules[cls.__module__])})
    group = next((each for each in (annotation, *typing.get_args(annotation)) if isinstance(each, type) and issubclass(each, settings.Group)), None)
    if not group:
        return found
    hints = typing.get_type_hints(group)
    for name, hint in hints.items():
        for each in (hint, *typing.get_args(hint)):
            if isinstance(each, type) and issubclass(each, settings.Path):
                found.append({"key": f"{key}.{name}", "label": str(getattr(each, "description", "") or ""), "exe": bool(getattr(each, "is_exe", False)),
                              "folder": issubclass(each, settings.FolderPath)})
                break
    return found


def _world(cls, endings, bizhawk, sni):
    package = cls.__module__.split(".")[1]
    guide = {}
    for tutorial in getattr(cls.web, "tutorials", []):
        if "nglish" in tutorial.language:
            try:
                raw = pkgutil.get_data(f"worlds.{package}", f"docs/{tutorial.file_name}")
            except Exception:
                raw = None
            if raw:
                guide = {"name": f"{package}/docs/{tutorial.file_name}", "text": raw.decode("utf-8-sig", "replace")}
                break
    clients = [c.display_name for c in components if c.type in (Type.CLIENT, getattr(Type, "FUNC", None)) and str(getattr(c.func, "__module__", "")).split(".")[:2] == ["worlds", package]]
    clients += [name for name, games in ELSEWHERE.items() if cls.game == games]
    return {"game": cls.game, "version": cls.world_version.as_simple_string(), "folder": package, "patch": endings.get(cls.game, []),
            "clients": clients, "files": _files(cls), "bizhawk": cls.game in bizhawk, "sni": cls.game in sni, "guide": guide}


def export(target):
    result = {"games": {}, "problems": {}}
    try:
        import Utils
        from worlds.AutoWorld import AutoWorldRegister
        from worlds.Files import AutoPatchRegister
        endings = {}
        for ending, handler in AutoPatchRegister.file_endings.items():
            endings.setdefault(handler.game, []).append(ending)
        bizhawk, sni = set(), set()
        try:
            from worlds._bizhawk.client import AutoBizHawkClientRegister
            bizhawk = {game for handlers in AutoBizHawkClientRegister.game_handlers.values() for game in handlers}
        except Exception:
            pass
        try:
            from worlds.AutoSNIClient import AutoSNIClientRegister
            sni = set(AutoSNIClientRegister.game_handlers)
        except Exception:
            pass
        result["archipelago"] = Utils.__version__
        result["launcher"] = [[c.display_name, str(c.type), str(getattr(c, "script_name", "") or ""), getattr(c.func, "__module__", "") or ""] for c in components]
        for name, cls in AutoWorldRegister.world_types.items():
            if cls.hidden:
                continue
            try:
                result["games"][name] = _world(cls, endings, bizhawk, sni)
            except Exception:
                result["problems"][name] = traceback.format_exc()
    except Exception:
        result["error"] = traceback.format_exc()
    with open(target, "w", encoding="utf-8") as handle:
        json.dump(result, handle)


components.append(Component("Archway Recipe Export", func=export, component_type=Type.HIDDEN))
