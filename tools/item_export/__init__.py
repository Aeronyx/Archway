"""Runs inside Archipelago, put there for a moment by tools/build_items.py: writes which items the
installed games have (every so-manyth of them, so that parts can run side by side), how important each is, and how many of it a world gets.

    ArchipelagoLauncher.exe "Archway Item Export" -- <output.json> <part>/<parts>

A world decides all of that while it generates, so each game is generated alone a few times: as its
default yaml says, and with options picked at random. How much hangs on an item is measured with the world's
own logic: the share of its locations out of reach with everything but that item. No item is placed and nothing is written.
"""
import json
import os
import random
import time
import traceback
from argparse import Namespace

from worlds.LauncherComponents import Component, Type, components

DEFAULTS, RANDOMS = 3, 24
SECONDS = 25                 # a slow world is not generated more often than fits in this
WEIGH_SECONDS = 40           # nor are its items weighed longer than this
STEPS = ("generate_early", "create_regions", "create_items", "set_rules", "connect_entrances", "generate_basic", "pre_fill")
MIXED = ("Range", "Toggle", "Choice")


def _options(cls, mixed):
    import Options
    args = Namespace()
    for name, option in cls.options_dataclass.type_hints.items():
        value = option.from_any(option.default)
        if mixed and any(issubclass(option, getattr(Options, kind)) for kind in MIXED) and name not in ("accessibility", "progression_balancing"):
            try:
                value = option.from_any("random")
            except Exception:
                pass
        setattr(args, name, {1: value})
    return args


def _generate(cls, seed, mixed):
    from BaseClasses import CollectionState, MultiWorld
    from worlds.AutoWorld import call_all
    random.seed(seed)
    multiworld = MultiWorld(1)
    multiworld.game = {1: cls.game}
    multiworld.player_name = {1: "Player1"}
    multiworld.set_seed(seed)
    multiworld.set_options(_options(cls, mixed))
    multiworld.state = CollectionState(multiworld)
    for step in STEPS:
        call_all(multiworld, step)
    return multiworld


def _pool(multiworld):
    """{item name: [flags, how many]} of one world."""
    placed = [location.item for location in multiworld.get_locations() if location.item and location.address is not None]
    pool = {}
    for item in [*multiworld.itempool, *placed, *multiworld.precollected_items[1]]:
        if item.code is None or item.player != 1:
            continue
        entry = pool.setdefault(item.name, [0, 0])
        entry[0] |= int(item.classification) & 7
        entry[1] += 1
    return pool


def _weigh(multiworld, weights, until):
    """Add {item name: [share of locations lost without it in percent, whether the goal is lost]} for new items."""
    from BaseClasses import CollectionState
    world = multiworld.worlds[1]
    locations = [location for location in multiworld.get_locations() if location.address is not None]
    items = [item for item in [*multiworld.itempool, *world.get_pre_fill_items()] if item.advancement]
    held = [location for location in multiworld.get_locations() if location.item and location.item.advancement]

    def reach(without):
        state = CollectionState(multiworld)
        for item in items:
            if item.name != without:
                state.collect(item, True)
        state.sweep_for_advancements([location for location in held if location.item.name != without])
        return sum(location.can_reach(state) for location in locations), bool(multiworld.completion_condition[1](state))

    everything, beaten = reach(None)
    if not everything:
        return
    for name in sorted({item.name for item in items if item.code is not None}):
        if name in weights:
            continue
        if time.monotonic() > until:
            return
        left, goal = reach(name)
        weights[name] = [round(100 * (everything - left) / everything, 1), beaten and not goal]


def _world(cls):
    result = {"version": cls.world_version.as_simple_string(), "defaults": [], "mixed": [], "weights": {}, "errors": []}
    started, weighing = time.monotonic(), WEIGH_SECONDS
    for index in range(DEFAULTS + RANDOMS):
        if index and time.monotonic() - started > SECONDS:
            break
        mixed = index >= DEFAULTS
        try:
            multiworld = _generate(cls, 1000 + index, mixed)
            result["mixed" if mixed else "defaults"].append(_pool(multiworld))
        except Exception:
            result["errors"].append(traceback.format_exc()[-600:])
            continue
        if weighing > 0:                                 # the default yaml first; later worlds add only items it lacked
            before = time.monotonic()
            try:
                _weigh(multiworld, result["weights"], before + weighing)
            except Exception:
                result["errors"].append("weigh: " + traceback.format_exc()[-600:])
            spent = time.monotonic() - before
            weighing -= spent
            started += spent
    return result


def export(target, part="1/1"):
    part, parts = map(int, part.split("/"))
    result = {"games": {}}
    try:
        import settings
        import Utils
        from worlds.AutoWorld import AutoWorldRegister
        # A world that misses its ROM would ask for it in a window. Here it just fails.
        for module in (Utils, settings):
            for name in ("open_filename", "open_directory", "messagebox"):
                if hasattr(module, name):
                    setattr(module, name, lambda *_args, **_kwargs: None)
        result["archipelago"] = Utils.__version__
        for game in sorted(name for name, cls in AutoWorldRegister.world_types.items() if not cls.hidden)[part - 1::parts]:
            result["games"][game] = _world(AutoWorldRegister.world_types[game])
    except Exception:
        result["error"] = traceback.format_exc()
    with open(target + ".tmp", "w", encoding="utf-8") as handle:
        json.dump(result, handle)
    os.replace(target + ".tmp", target)


components.append(Component("Archway Item Export", func=export, component_type=Type.HIDDEN))
