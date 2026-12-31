"""Runs inside Archipelago, for Archway: which checks a slot can reach now, and what is wrong with a yaml.

    ArchipelagoLauncher.exe "Archway Tracker" -- <port> <key>

The checks are the work of Universal Tracker (https://github.com/FarisTheAncient/Archipelago), a world of its own that has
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


def _check(ask):
    """Read each yaml the way the generator does: what each slot in it is, or why it would be refused."""
    import Generate
    import Utils
    from collections import Counter
    from worlds.AutoWorld import AutoWorldRegister
    counter, files, number = Counter(), [], 0
    sys.argv = sys.argv[:1]                                          # the generator reads its own arguments there
    plando = Generate.mystery_argparse().plando
    for text in ask["yamls"]:
        slots = []
        try:
            documents = [each for each in Utils.parse_yamls(text) if each is not None]
        except Exception as exc:
            files.append([{"name": "", "game": "", "problem": str(exc)[:600]}])
            continue
        for document in documents:
            number += 1
            slot = {"name": str(document.get("name", "")) if isinstance(document, dict) else "", "game": "", "problem": ""}
            try:
                rolled = Generate.roll_settings(document, plando)
                slot["game"] = str(rolled.game)
                slot["name"] = Generate.handle_name(str(rolled.name), number, counter)
            except Exception as exc:
                game = document.get("game", "") if isinstance(document, dict) else ""
                slot["game"] = game if isinstance(game, str) else ""
                causes = [exc]
                while causes[-1].__cause__ is not None:
                    causes.append(causes[-1].__cause__)
                slot["problem"] = " ".join(str(each).strip("'\"") for each in causes)[:900]
            world = AutoWorldRegister.world_types.get(slot["game"])
            slot["version"] = world.world_version.as_simple_string() if world else ""
            slot["missing"] = bool(slot["game"]) and world is None
            slots.append(slot)
        files.append(slots)
    return {"files": files, "archipelago": Utils.__version__}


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
                elif ask["do"] == "check":
                    answer = _check(ask)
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
