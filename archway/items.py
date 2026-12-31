"""What items a game has, how important each is, and how many of it the player still misses.

Archipelago marks every item: progression (something may be locked behind it), useful, trap, or
nothing. The server only tells that of items somebody found or hinted, so the marks come from
data/items.json, exported from the worlds themselves by tools/build_items.py.

How many of an item a world gets, and whether it has it at all, can depend on the player's yaml,
which nobody tells a client. So each item has the fewest and the most seen over many generated worlds:
fewest 1 or more means it is in every world, fewest 0 that it depends on the options.

Progression alone says little: some games mark hundreds of items. So each also has its weight, taken
from the world's logic: the percentage of checks that stay out of reach without it, and whether the goal does.
"""
from __future__ import annotations

import json
import pkgutil
from typing import Iterable, Mapping, Optional

PROGRESSION, USEFUL, TRAP = 1, 2, 4


class ItemBook:
    def __init__(self, games: Optional[dict] = None) -> None:
        self._games = games

    def game(self, name: str) -> dict[str, list[int]]:
        """{item: [flags, fewest, most, share, goal]}, empty for a game that is not known."""
        if self._games is None:
            try:
                self._games = json.loads((pkgutil.get_data(__package__, "data/items.json") or b"{}").decode("utf-8"))["games"]
            except (OSError, ValueError, KeyError):
                self._games = {}
        return self._games.get(name, {}).get("items", {})


def listing(known: Mapping[str, list[int]], names: Iterable[str], got: Mapping[str, int], seen: Mapping[str, int]) -> list[dict]:
    """Every item of a game, by name. names are those the room's version of the game has, if it told;
    got is how many the slot received; seen has the flags of items met in this room, which win."""
    names = set(names)
    rows = []
    for name in sorted({*(name for name in known if not names or name in names), *names, *got}, key=str.lower):
        flags, fewest, most, share, goal = known.get(name, (0, 0, 0, 0, 0))
        rows.append({"name": name, "flags": seen.get(name, flags) | flags, "got": got.get(name, 0),
                     "min": fewest, "max": most, "share": share, "goal": bool(goal), "known": name in known, "hints": []})
    return rows
