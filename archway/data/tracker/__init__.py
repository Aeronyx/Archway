"""Runs inside Archipelago, for Archway: which checks a slot can reach now.

    ArchipelagoLauncher.exe "Archway Tracker" -- <port> <key>

The work is done by Universal Tracker (https://github.com/FarisTheAncient/Archipelago), a world of its own that has
to be installed too: it rebuilds the slot's game from its yaml and slot data, and asks the game's own logic.
This file only drives it without a window. It connects to Archway on this computer, proves it was started by it
with the key, and answers one JSON line per question. When Archway goes away the connection closes, and it exits.
"""
import json
import logging
import os
import socket
import sys
import traceback

from worlds.LauncherComponents import Component, Type, components

VERSION = 1
cores = {}


def _start(ask):
    from worlds.AutoWorld import AutoWorldRegister
    from worlds.tracker import DeferredEntranceMode, UT_VERSION
    from worlds.tracker.TrackerCore import TrackerCore
    world = AutoWorldRegister.world_types.get(ask["game"])
    if world is None:
        return {"problem": "world", "detail": "", "tracker": UT_VERSION}
    core = TrackerCore(logging.getLogger("Archway Tracker"), False, False)
    needs_yaml = not getattr(world, "ut_can_gen_without_yaml", False)
    if needs_yaml:
        if not ask.get("yamls"):
            return {"problem": "yaml", "detail": "", "tracker": UT_VERSION}
        core.run_generator(None, None, ask["yamls"])
        if core.launch_multiworld is None:
            return {"problem": "generate", "detail": core.gen_error[-1500:], "tracker": UT_VERSION}
    core.set_slot_params(ask["game"], ask["slot"], ask["name"], ask["team"])
    core.initalize_tracker_core(world, ask["slot_data"])
    if core.tracker_disabled:
        return {"problem": "refused", "detail": core.gen_error[-500:], "tracker": UT_VERSION}
    if core.multiworld is None or core.player_id is None:
        return {"problem": "generate", "detail": core.gen_error[-1500:], "tracker": UT_VERSION}
    core.hide_excluded = False
    cores[ask["id"]] = core
    keys = getattr(core.get_current_world(), "found_entrances_datastorage_key", None) or []
    if core.enforce_deferred_connections == DeferredEntranceMode.disabled or not callable(getattr(core.get_current_world(), "reconnect_found_entrances", None)):
        keys = []
    keys = [key.format(player=ask["slot"], team=ask["team"]) for key in ([keys] if isinstance(keys, str) else keys)]
    mine = world.get_data_package_data().get("checksum", "")
    return {"tracker": UT_VERSION, "version": world.world_version.as_simple_string(), "keys": keys, "needs_yaml": needs_yaml,
            "same_world": not ask.get("checksum") or mine == ask["checksum"]}


def _update(ask):
    from NetUtils import NetworkItem
    core = cores[ask["id"]]
    world = core.get_current_world()
    for key, value in (ask.get("stored") or {}).items():
        world.reconnect_found_entrances(key, value)
    core.set_missing_locations(set(ask["missing"]))
    core.set_items_received([NetworkItem(*item) for item in ask["items"]])
    core.set_hints({number: 0 for number in ask.get("hinted", [])})
    now = core.updateTracker()
    regions = {}
    for location in core.multiworld.get_locations(core.player_id):
        if isinstance(location.address, int):
            regions[location.address] = location.parent_region.name if location.parent_region is not None else ""
    return {"reach": [[number, regions[number]] for number in core.locations_available], "tricks": [[number, regions[number]] for number in core.glitched_locations],
            "goal": bool(now.state and core.multiworld.has_beaten_game(now.state, core.player_id)),
            "entrances": [entrance.name for entrance in now.unconnected_entrances],
            "unknown": len(set(ask["missing"]) - set(regions))}


def run(*args):
    port, key = int(args[0]), args[1]
    if sys.stdout is None or sys.stderr is None:                    # a program without a console has neither
        sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")
    import Utils
    for name in ("messagebox", "open_filename", "open_directory", "save_filename"):         # nobody is there to answer a window
        if hasattr(Utils, name):
            setattr(Utils, name, lambda *_args, **_kwargs: None)
    with socket.create_connection(("127.0.0.1", port), timeout=30) as connection:
        connection.settimeout(None)
        lines = connection.makefile("rw", encoding="utf-8", newline="\n")
        lines.write(json.dumps({"key": key, "version": VERSION}) + "\n")
        lines.flush()
        for line in lines:
            ask = json.loads(line)
            try:
                if ask["do"] == "start":
                    answer = _start(ask)
                elif ask["do"] == "update":
                    answer = _update(ask)
                else:
                    cores.pop(ask.get("id"), None)
                    answer = {}
            except ModuleNotFoundError as exc:
                answer = {"problem": "tracker" if "tracker" in str(exc) else "error", "detail": str(exc)}
            except BaseException:                                   # a world may do anything, even try to exit
                answer = {"problem": "error", "detail": traceback.format_exc()[-1500:]}
            lines.write(json.dumps({**answer, "n": ask["n"]}) + "\n")
            lines.flush()
    os._exit(0)                                                      # some worlds leave threads behind that would keep it open


components.append(Component("Archway Tracker", func=run, component_type=Type.HIDDEN))
