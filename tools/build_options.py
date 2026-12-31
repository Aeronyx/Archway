"""Refresh archway/data/options/: the yaml options of every game the yaml maker knows.

    python tools/build_options.py <Archipelago folder>

Takes every world in the folder. Games it does not have stay as they are. A small world is put in its custom_worlds
to read them, and taken out again. Best done on a copy, not on the one you play with.
Run it when a world is updated, or the yaml maker keeps offering the old options.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from archway.profiles import BUILTIN, Profiles          # noqa: E402


def main(folder: str) -> int:
    profiles = Profiles().load_builtin()
    games = {game: pid for pid in BUILTIN for game in profiles.all[pid]["ap_games"]}
    helper = os.path.join(folder, "custom_worlds", "option_export.apworld")
    if os.path.exists(helper):
        print(f"{helper} is already there; remove it first")
        return 1
    with tempfile.TemporaryDirectory() as temp:
        target = os.path.join(temp, "options.json")
        try:
            with zipfile.ZipFile(helper, "w") as archive:
                archive.write(os.path.join(ROOT, "tools", "option_export", "__init__.py"), "option_export/__init__.py")
            subprocess.run([os.path.join(folder, "ArchipelagoLauncher.exe"), "Archway Option Export", "--", target],
                           cwd=folder, timeout=150, check=False)
        finally:
            os.unlink(helper)
        with open(target, encoding="utf-8") as handle:
            result = json.load(handle)
    if result.get("error"):
        print(result["error"])
        return 1
    out = os.path.join(ROOT, "archway", "data", "options")
    os.makedirs(out, exist_ok=True)
    for game, problem in result["problems"].items():
        print(f"left out {game}: {problem.strip().splitlines()[-1]}")
    index_path = os.path.join(out, "index.json")
    index = {}
    if os.path.exists(index_path):
        with open(index_path, encoding="utf-8") as handle:
            index = json.load(handle)
    for game, data in result["games"].items():
        name = games.get(game) or re.sub(r"[^a-z0-9]+", "_", game.lower()).strip("_")
        index[name] = {"game": game, "version": data["version"]}
        path = os.path.join(out, name + ".json")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            json.dump({**data, "archipelago": result["archipelago"]}, handle, ensure_ascii=False, separators=(",", ":"))
            handle.write("\n")
    with open(index_path, "w", encoding="utf-8", newline="\n") as handle:
        lines = [f"{json.dumps(name)}:{json.dumps(index[name], ensure_ascii=False)}" for name in sorted(index)]
        handle.write("{\n" + ",\n".join(lines) + "\n}\n")
    print(f"{len(result['games'])} games, {len(index)} known")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(os.path.abspath(sys.argv[1])))
