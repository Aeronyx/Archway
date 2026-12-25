"""Package the archway folder as archway.apworld.

    python tools/build_apworld.py [output file]

An .apworld is a zip holding one folder named like the file. Archipelago loads it
from its custom_worlds folder (double-clicking the file installs it). The manifest
gets the container version fields Archipelago expects in packaged worlds.
"""
from __future__ import annotations

import json
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, "archway")
CONTAINER_VERSION = 7          # worlds/Files.py, APContainer, in Archipelago 0.6.x


def build(output: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(output)), exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for folder, folders, files in os.walk(SOURCE):
            folders[:] = sorted(f for f in folders if f != "__pycache__")
            for name in sorted(files):
                if name.endswith(".pyc"):
                    continue
                path = os.path.join(folder, name)
                inside = "archway/" + os.path.relpath(path, SOURCE).replace(os.sep, "/")
                if inside == "archway/archipelago.json":
                    with open(path, "r", encoding="utf-8") as handle:
                        manifest = json.load(handle)
                    manifest["version"] = CONTAINER_VERSION
                    manifest["compatible_version"] = CONTAINER_VERSION
                    archive.writestr(inside, json.dumps(manifest, indent=4))
                else:
                    archive.write(path, inside)
    return output


if __name__ == "__main__":
    print(build(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "build", "archway.apworld")))
