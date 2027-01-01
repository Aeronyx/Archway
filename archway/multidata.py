"""The file the host generated, AP_<seed>.zip.

Whoever generated the multiworld still has it in Archipelago's output folder. counts() reads how many of each item every
slot gets: only the numbers, not where anything is. set_rules() puts the room's rules (hint cost, release and so on) in
one made on the Host page; the website takes them from there.
"""
from __future__ import annotations

import collections
import io
import logging
import os
import pickle
import pickletools
import re
import struct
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


# --------------------------------------------------------------------------- the room's rules
def _unpack(raw: bytes) -> bytes:
    """The pickle inside an .archipelago file, whose first byte is the format's number."""
    unpacked = zlib.decompressobj()
    data = unpacked.decompress(raw[1:], LARGEST)
    if not unpacked.eof:
        raise ValueError("The multiworld is damaged or too large.")
    return data


def _with_rules(data: bytes, rules: dict[str, int | str]) -> bytes:
    """The same pickle with these server options. They are set once more right after the generator's own, so the last one
    counts and nothing else has to be understood or written anew."""
    frames, place, state = [], 0, ""
    kept, known = 0, set()                                    # a word met before is only referred to, by its number
    for opcode, value, position in pickletools.genops(data):
        if opcode.name == "FRAME":                            # only says how much to read at once, which would be wrong now
            frames.append(position)
        if state == "over":
            continue
        if state == "after":                                  # more of the same: set by this before
            state = "inside" if opcode.name == "MARK" else "over"
        elif state == "inside":
            if opcode.name in ("SETITEMS", "SETITEM"):
                place, state = position + 1, "after"
        elif opcode.name in ("MEMOIZE", "BINPUT", "LONG_BINPUT"):
            if state == "named":
                known.add(kept if opcode.name == "MEMOIZE" else value)
            kept += 1
        elif value == "server_options" and "UNICODE" in opcode.name or opcode.name in ("BINGET", "LONG_BINGET") and value in known:
            state = "named"
        elif state == "named" and opcode.name == "EMPTY_DICT":
            state = "inside"
        elif opcode.name != "FRAME":
            state = ""
    if not place:
        raise ValueError("The multiworld has no place for the room's rules.")
    extra = b"("
    for name, value in rules.items():
        for each in (name, value):
            if isinstance(each, int):
                extra += b"J" + struct.pack("<i", each)
            else:
                text = each.encode("utf-8")
                extra += b"X" + struct.pack("<I", len(text)) + text
    pieces, start = [], 0
    for cut in sorted([*frames, place]):
        pieces.append(data[start:cut])
        start = cut if cut == place else cut + 9
        if cut == place:
            pieces.append(extra + b"u")
    return b"".join([*pieces, data[start:]])


def rules_in(path: str) -> dict:
    """The server options in a generated file."""
    with zipfile.ZipFile(path) as archive:
        name = next(name for name in archive.namelist() if name.endswith(".archipelago"))
        return dict(_Reader(io.BytesIO(_unpack(archive.read(name)))).load()["server_options"])


def set_rules(path: str, rules: dict[str, int | str]) -> None:
    """Put the room's rules in a generated file. It is left as it was if that does not work out."""
    fresh = path + ".new"
    try:
        with zipfile.ZipFile(path) as archive, zipfile.ZipFile(fresh, "w") as made:
            for info in archive.infolist():
                content = archive.read(info)
                if info.filename.endswith(".archipelago"):
                    before = _unpack(content)
                    after = _with_rules(before, rules)
                    old, new = (_Reader(io.BytesIO(each)).load() for each in (before, after))
                    if new != {**old, "server_options": {**old["server_options"], **rules}}:
                        raise ValueError("The room's rules could not be put in the multiworld.")
                    content = content[:1] + zlib.compress(after, 9)
                made.writestr(info, content)
        os.replace(fresh, path)
    finally:
        if os.path.exists(fresh):
            os.unlink(fresh)
