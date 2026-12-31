"""Refresh archway/data/items.json: which items each game has and which of them are important.

    python tools/build_items.py <Archipelago folder> [<game> ...]
    python tools/build_items.py <Archipelago folder> --groups          only sort the items into groups again; takes seconds

Takes every world in the folder, or only the games named. A small world is put in its custom_worlds to read them, and taken
out again; it generates each game alone many times, which takes some minutes. Use a copy, never the
Archipelago you play with. Run it when a world is updated. Games the folder does not have stay as they are.
"""
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tools")]

import item_groups                                     # noqa: E402
import item_rules                                      # noqa: E402

OUT = os.path.join(ROOT, "archway", "data", "items.json")


PARTS = 8                    # copies of Archipelago at work side by side, one game each
TIMEOUT = 150                # seconds for one game


def summary(runs: list, weights: dict) -> dict:
    """{item: [flags, fewest, most, percent of the checks behind it, 1 if the goal is]} over the generated worlds."""
    items = {}
    for name in sorted({name for pool in runs for name in pool}):
        counts = [pool.get(name, [0, 0])[1] for pool in runs]
        flags = 0
        for pool in runs:
            flags |= pool.get(name, [0, 0])[0]
        share, goal = weights.get(name, (0, False))
        items[name] = [flags, min(counts), max(counts), round(share), int(goal)]
    return items


def entry(data: dict) -> dict:
    """One game: its items, each with the number of its rule in the rules if the settings decide how many there are."""
    runs = data["defaults"] + data["mixed"]
    items = summary(runs, data["weights"])
    counts = {name: [pool.get(name, [0, 0])[1] for pool in runs] for name, row in items.items() if row[0] & 3 and row[1] != row[2]}
    rules: list = []
    for name, rule in item_rules.learn(data["told"], counts).items():
        if rule not in rules:
            rules.append(rule)
        items[name].append(rules.index(rule))
    return {"version": data["version"], "items": items, "rules": rules}


def main(folder: str, *only: str) -> int:
    helper = os.path.join(folder, "custom_worlds", "item_export.apworld")
    if os.path.exists(helper):
        print(f"{helper} is already there; remove it first")
        return 1
    launcher = os.path.join(folder, "ArchipelagoLauncher.exe")
    with tempfile.TemporaryDirectory() as temp:
        def ask(number: int, *game: str) -> dict:
            target = os.path.join(temp, f"{number}.json")
            try:
                subprocess.run([launcher, "Archway Item Export", "--", target, *game], cwd=folder, timeout=TIMEOUT, check=False)
                with open(target, encoding="utf-8") as handle:
                    return json.load(handle)
            except (subprocess.TimeoutExpired, OSError, ValueError) as exc:          # a world that waits for something
                return {"games": {}, "error": f"{type(exc).__name__}"}

        try:
            with zipfile.ZipFile(helper, "w") as archive:
                archive.write(os.path.join(ROOT, "tools", "item_export", "__init__.py"), "item_export/__init__.py")
            first = ask(0)
            wanted = [] if only == ("--groups",) else list(only) or first["installed"]
            with ThreadPoolExecutor(PARTS) as pool:
                answers = list(pool.map(ask, range(1, len(wanted) + 1), wanted))
        finally:
            os.unlink(helper)
    result: dict = {"games": {}}
    for game, answer in zip(wanted, answers):
        if answer.get("error"):
            print(f"left out {game}: {answer['error'].strip().splitlines()[-1]}")
        result["games"].update(answer["games"])
    return save(result, first["groups"])


def group(games: dict, worlds: dict) -> None:
    """Put each game's items in the groups of item_groups.json. A game that is not installed keeps the groups it had."""
    for game, rules in item_groups.load().items():
        if game not in games or game not in worlds:
            continue
        names = list(games[game]["items"])
        games[game]["groups"], idle = item_groups.sort(rules, names, worlds[game])
        placed = {number for numbers in games[game]["groups"].values() for number in numbers}
        left = [name for number, name in enumerate(names) if number not in placed and games[game]["items"][name][0] & 3]
        if idle or left:
            print(f"{game}: fits nothing: {', '.join(idle) or '-'}. In no group: {', '.join(left) or '-'}".encode("ascii", "replace").decode())


def save(result: dict, worlds: dict) -> int:
    games = {}
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as handle:
            games = json.load(handle)["games"]
    usable = {}
    for game, data in result["games"].items():
        runs = data["defaults"] + data["mixed"]
        if not data["defaults"] or len(runs) < 5:                  # too few to tell what is always there
            print(f"left out {game}: {len(runs)} worlds. {(data['errors'] or ['too slow'])[0].strip().splitlines()[-1]}")
            continue
        if not any(runs):
            print(f"left out {game}: no items in its worlds")
            continue
        usable[game] = data
    with ProcessPoolExecutor(PARTS) as workers:
        games.update(zip(usable, workers.map(entry, usable.values())))
    group(games, worlds)
    with open(OUT, "w", encoding="utf-8", newline="\n") as handle:       # a line per game, so a change can be read
        lines = [f"{json.dumps(game, ensure_ascii=False)}:{json.dumps(games[game], ensure_ascii=False, separators=(',', ':'))}"
                 for game in sorted(games, key=str.lower)]
        handle.write('{"games":{\n' + ",\n".join(lines) + "\n}}\n")
    print(f"{len(games)} games, {os.path.getsize(OUT) // 1024} KB")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    sys.exit(main(os.path.abspath(sys.argv[1]), *sys.argv[2:]))
