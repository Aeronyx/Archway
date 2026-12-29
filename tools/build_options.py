"""Refresh archway/data/options/: the yaml options of every game with a built-in profile.

    python tools/build_options.py <Archipelago folder>

The folder needs the worlds of those games. A small world is put in its custom_worlds
to read them, and taken out again. Best done on a copy, not on the one you play with.
Run it when a world is updated, or the yaml maker keeps offering the old options.
"""
import json
import os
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
            subprocess.run([os.path.join(folder, "ArchipelagoLauncher.exe"), "Archway Option Export", "--", target, *games],
                           cwd=folder, timeout=90, check=False)
        finally:
            os.unlink(helper)
        with open(target, encoding="utf-8") as handle:
            result = json.load(handle)
    if result.get("error"):
        print(result["error"])
        return 1
    out = os.path.join(ROOT, "archway", "data", "options")
    os.makedirs(out, exist_ok=True)
    for game, data in result["games"].items():
        path = os.path.join(out, games[game] + ".json")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            json.dump({**data, "archipelago": result["archipelago"]}, handle, ensure_ascii=False, separators=(",", ":"))
            handle.write("\n")
        print(f"{game} {data['version']}: {len(data['options'])} options, {os.path.getsize(path) // 1024} KB")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(os.path.abspath(sys.argv[1])))
