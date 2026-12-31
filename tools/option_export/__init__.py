"""Runs inside Archipelago, put there for a moment by tools/build_options.py: writes the yaml
options of the asked-for games, or of every installed one, to a JSON file.

    ArchipelagoLauncher.exe "Archway Option Export" -- <output.json> [<game> ...]
"""
import inspect
import json
import os
import traceback

from worlds.LauncherComponents import Component, Type, components

KINDS = ("NamedRange", "Range", "Toggle", "TextChoice", "Choice", "FreeText",
         "OptionCounter", "OptionDict", "OptionSet", "OptionList")


def _plain(value):
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted((_plain(v) for v in value), key=str)
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return str(value)


def _option(cls, group):
    import Options
    kind = next((k for k in KINDS if hasattr(Options, k) and issubclass(cls, getattr(Options, k))), "other")
    text = inspect.cleandoc(cls.__doc__ or "").replace("**", "").replace("``", "")
    data = {"kind": kind, "label": getattr(cls, "display_name", cls.__name__), "help": text,
            "group": group, "default": _plain(cls.default)}
    if kind in ("Range", "NamedRange"):
        data["min"], data["max"] = cls.range_start, cls.range_end
        data["special"] = _plain(getattr(cls, "special_range_names", {}))
    if kind in ("Choice", "TextChoice"):
        data["choices"] = [[name, cls.get_option_name(value), value] for value, name in cls.name_lookup.items()]
        data["aliases"] = {name: cls.name_lookup[value] for name, value in cls.options.items() if name != cls.name_lookup[value]}
        if cls.default in cls.name_lookup:
            data["default"] = cls.name_lookup[cls.default]
    if kind == "Toggle":
        data["default"] = bool(cls.default) if not isinstance(cls.default, str) else cls.default
    if kind in ("OptionSet", "OptionList", "OptionCounter", "OptionDict"):
        keys = getattr(cls, "valid_keys", []) or []
        data["keys"] = _plain(keys if isinstance(keys, (set, frozenset)) else list(keys))
        data["names"] = "items" if getattr(cls, "verify_item_name", False) else \
            "locations" if getattr(cls, "verify_location_name", False) else ""
        for limit in ("min", "max"):
            if getattr(cls, limit, None) is not None:
                data[limit] = getattr(cls, limit)
    return data


def _world(cls):
    groups = {option: group.name for group in getattr(cls.web, "option_groups", []) for option in group.options}
    shown = {}
    for name, option in cls.options_dataclass.type_hints.items():
        if int(getattr(option, "visibility", 15)) & 6:           # shown on a simple or a complex options page
            shown[name] = _option(option, groups.get(option, "Game Options"))
    order = [group.name for group in getattr(cls.web, "option_groups", [])]
    return {
        "game": cls.game, "version": cls.world_version.as_simple_string(),
        "groups": ["Game Options", *[name for name in order if name != "Game Options"]],
        "options": shown, "presets": _plain(getattr(cls.web, "options_presets", {}) or {}),
        "items": sorted({*cls.item_name_to_id, *cls.item_name_groups}),
        "item_groups": sorted({*cls.item_name_groups} - {*cls.item_name_to_id}),       # not taken where items are counted
        "locations": sorted({*cls.location_name_to_id, *getattr(cls, "location_name_groups", {})}),
    }


def export(target, *games):
    result = {"games": {}, "problems": {}}
    try:
        import Utils
        from worlds.AutoWorld import AutoWorldRegister
        result["archipelago"] = Utils.__version__
        for game in games or [name for name, cls in AutoWorldRegister.world_types.items() if not cls.hidden]:
            try:
                result["games"][game] = _world(AutoWorldRegister.world_types[game])
            except Exception:
                result["problems"][game] = traceback.format_exc()
    except Exception:
        result["error"] = traceback.format_exc()
    with open(target + ".tmp", "w", encoding="utf-8") as handle:
        json.dump(result, handle)
    os.replace(target + ".tmp", target)


components.append(Component("Archway Option Export", func=export, component_type=Type.HIDDEN))
