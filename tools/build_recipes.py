"""Refresh archway/data/recipes.json: how the games that come with Archipelago are set up and started.

    python tools/build_recipes.py <Archipelago folder>

Only the worlds in its lib/worlds are taken: any other game is worked out when a player picks it. A small
world is put in custom_worlds to read them, and taken out again. Use a copy, not the one you play with.
"""
import json
import os
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main(folder: str) -> int:
    helper = os.path.join(folder, "custom_worlds", "recipe_export.apworld")
    if os.path.exists(helper):
        print(f"{helper} is already there; remove it first")
        return 1
    with tempfile.TemporaryDirectory() as temp:
        target = os.path.join(temp, "recipes.json")
        try:
            with zipfile.ZipFile(helper, "w") as archive:
                archive.write(os.path.join(ROOT, "tools", "recipe_export", "__init__.py"), "recipe_export/__init__.py")
            subprocess.run([os.path.join(folder, "ArchipelagoLauncher.exe"), "Archway Recipe Export", "--", target], cwd=folder, timeout=150, check=False)
        finally:
            os.unlink(helper)
        with open(target, encoding="utf-8") as handle:
            result = json.load(handle)
    if result.get("error") or result["problems"]:
        print(result.get("error") or result["problems"])
        return 1
    core = {name.removesuffix(".apworld") for name in os.listdir(os.path.join(folder, "lib", "worlds"))}
    games = {game: facts for game, facts in result["games"].items() if facts["folder"] in core}
    out = os.path.join(ROOT, "archway", "data", "recipes.json")
    with open(out, "w", encoding="utf-8", newline="\n") as handle:
        lines = [f"{json.dumps(game, ensure_ascii=False)}:{json.dumps(games[game], ensure_ascii=False, separators=(',', ':'))}" for game in sorted(games, key=str.lower)]
        handle.write(f'{{"archipelago":{json.dumps(result["archipelago"])},"games":{{\n' + ",\n".join(lines) + "\n}}\n")
    print(f"{len(games)} games, {os.path.getsize(out) // 1024} KB")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(os.path.abspath(sys.argv[1])))
