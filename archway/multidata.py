"""How many of each item every slot gets, from the file the host generated.

Whoever generated the multiworld still has it in Archipelago's output folder, as AP_<seed>.zip. It is
only read, and only the numbers are taken from it: not where anything is.
"""
from __future__ import annotations

import collections
import io
import logging
import os
import pickle
import re
import zipfile
import zlib

log = logging.getLogger("archway")

LARGEST = 256 * 1024 * 1024


class _Thing(tuple):
    """Stands in for Archipelago's own classes, which are named tuples and numbers."""
    def __new__(cls, *values):
        return tuple.__new__(cls, values)


class _Reader(pickle.Unpickler):
    """Reads plain data. A pickle can name any class or function to call; here none is ever looked up."""
    SAFE = {("builtins", "set"): set, ("builtins", "frozenset"): frozenset, ("collections", "OrderedDict"): collections.OrderedDict,
            ("collections", "Counter"): collections.Counter}

    def find_class(self, module, name):
        return self.SAFE.get((module, name), _Thing)


def counts(folder: str, seed: str) -> dict[int, dict[int, int]]:
    """{slot number: {item id: how many}}, or {} if this computer does not have the multiworld."""
    if not re.fullmatch(r"\w{1,64}", seed or ""):
        return {}
    try:
        with zipfile.ZipFile(os.path.join(folder, f"AP_{seed}.zip")) as archive:
            name = next(name for name in archive.namelist() if name.endswith(".archipelago"))
            if archive.getinfo(name).file_size > LARGEST:
                return {}
            raw = archive.read(name)
        unpacked = zlib.decompressobj()
        data = _Reader(io.BytesIO(unpacked.decompress(raw[1:], LARGEST))).load()          # the first byte is the format's number
        if str(data["seed_name"]) != seed:
            return {}
        found: dict[int, dict[int, int]] = {}
        placed = [(owner, item) for places in data["locations"].values() for item, owner, _flags in places.values()]
        given = [(slot, item) for slot, items in data["precollected_items"].items() for item in items]
        for slot, item in [*placed, *given]:
            mine = found.setdefault(int(slot), {})
            mine[int(item)] = mine.get(int(item), 0) + 1
        return found
    except FileNotFoundError:
        return {}
    except Exception as exc:                                  # a damaged file or a format of another version
        log.info("the generated multiworld could not be read: %r", exc)
        return {}
