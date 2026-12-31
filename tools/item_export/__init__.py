"""Runs inside Archipelago, put there for a moment by tools/build_items.py: writes which items a
game has, or without a game which games are installed and how each groups its items, how important each is, and how many of it a world gets.

    ArchipelagoLauncher.exe "Archway Item Export" -- <output.json> [<game>]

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

DEFAULTS, RANDOMS = 3, 240
SECONDS = 40                 # a slow world is not generated more often than fits in this
WEIGH_SECONDS = 25           # nor are its items weighed longer than this
STEPS = ("generate_early", "create_regions", "create_items", "set_rules", "connect_entrances", "generate_basic", "pre_fill")
MIXED = ("Range", "Toggle", "Choice")


def _options(cls, mixed):
    """mixed is how likely each option is to be picked at random."""
    import Options
    args = Namespace()
    for name, option in cls.options_dataclass.type_hints.items():
        value = option.from_any(option.default)
        if random.random() < mixed and name not in ("accessibility", "progression_balancing"):
            try:
                if any(issubclass(option, getattr(Options, kind)) for kind in MIXED):
                    value = option.from_any("random")
                elif issubclass(option, Options.OptionSet) and option.valid_keys:
                    keys = sorted(option.valid_keys)
                    value = option.from_any(random.sample(keys, random.choice((0, 1, len(keys) // 2, len(keys)))))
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


def _slot_data(multiworld):
    """What the game's client is told. Some worlds look at where items ended up, so they are put anywhere."""
    pool = list(multiworld.itempool)
    for location in multiworld.get_locations():
        if location.item is None and pool:
            location.item = pool.pop()
            location.item.location = location
    try:
        return json.loads(json.dumps(multiworld.worlds[1].fill_slot_data() or {}, default=lambda value: sorted(value, key=str) if isinstance(value, (set, frozenset)) else str(value)))
    except Exception:
        return {}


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
    result = {"version": cls.world_version.as_simple_string(), "defaults": [], "mixed": [], "told": [], "weights": {}, "errors": []}
    started, weighing = time.monotonic(), WEIGH_SECONDS
    for index in range(DEFAULTS + RANDOMS):
        if index and time.monotonic() - started > SECONDS:
            break
        mixed = index >= DEFAULTS
        try:
            multiworld = _generate(cls, 1000 + index, (0.25 if index % 2 else 1) if mixed else 0)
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
        result["told"].append(_slot_data(multiworld))
    return result


def export(target, *games):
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
        if not games:
            result["installed"] = sorted(name for name, cls in AutoWorldRegister.world_types.items() if not cls.hidden)
            result["groups"] = {name: {group: sorted(items) for group, items in AutoWorldRegister.world_types[name].item_name_groups.items() if group != "Everything"}
                                for name in result["installed"]}
        for game in games:
            result["games"][game] = _world(AutoWorldRegister.world_types[game])
    except Exception:
        result["error"] = traceback.format_exc()
    with open(target + ".tmp", "w", encoding="utf-8") as handle:
        json.dump(result, handle)
    os.replace(target + ".tmp", target)


components.append(Component("Archway Item Export", func=export, component_type=Type.HIDDEN))
