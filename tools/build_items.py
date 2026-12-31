"""Refresh archway/data/items.json: which items each game has and which of them are important.

    python tools/build_items.py <Archipelago folder>

Takes every world in the folder. A small world is put in its custom_worlds to read them, and taken
out again; it generates each game alone many times, which takes some minutes. Use a copy, never the
Archipelago you play with. Run it when a world is updated. Games the folder does not have stay as they are.
"""
import json
import os
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "archway", "data", "items.json")


PARTS = 4                    # copies of Archipelago at work side by side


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


def main(folder: str) -> int:
    helper = os.path.join(folder, "custom_worlds", "item_export.apworld")
    if os.path.exists(helper):
        print(f"{helper} is already there; remove it first")
        return 1
    with tempfile.TemporaryDirectory() as temp:
        targets = [os.path.join(temp, f"items{part}.json") for part in range(1, PARTS + 1)]
        try:
            with zipfile.ZipFile(helper, "w") as archive:
                archive.write(os.path.join(ROOT, "tools", "item_export", "__init__.py"), "item_export/__init__.py")
            running = [subprocess.Popen([os.path.join(folder, "ArchipelagoLauncher.exe"), "Archway Item Export", "--", target, f"{part}/{PARTS}"], cwd=folder)
                       for part, target in enumerate(targets, 1)]
            for process in running:
                process.wait(3600)
        finally:
            os.unlink(helper)
        result: dict = {"games": {}}
        for target in targets:
            with open(target, encoding="utf-8") as handle:
                part_result = json.load(handle)
            result["error"] = result.get("error") or part_result.get("error")
            result["games"].update(part_result["games"])
    return save(result)


def save(result: dict) -> int:
    if result.get("error"):
        print(result["error"])
        return 1
    games = {}
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as handle:
            games = json.load(handle)["games"]
    for game, data in result["games"].items():
        runs = data["defaults"] + data["mixed"]
        if not data["defaults"] or len(runs) < 5:                  # too few to tell what is always there
            print(f"left out {game}: {len(runs)} worlds. {(data['errors'] or ['too slow'])[0].strip().splitlines()[-1]}")
            continue
        items = summary(runs, data["weights"])
        if not items:
            print(f"left out {game}: no items in its worlds")
            continue
        games[game] = {"version": data["version"], "items": items}
    with open(OUT, "w", encoding="utf-8", newline="\n") as handle:       # a line per game, so a change can be read
        lines = [f"{json.dumps(game, ensure_ascii=False)}:{json.dumps(games[game], ensure_ascii=False, separators=(',', ':'))}"
                 for game in sorted(games, key=str.lower)]
        handle.write('{"games":{\n' + ",\n".join(lines) + "\n}}\n")
    print(f"{len(games)} games, {os.path.getsize(OUT) // 1024} KB")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(os.path.abspath(sys.argv[1])))
