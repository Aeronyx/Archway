"""What items a game has, how important each is, and how many of it the player still misses.

Archipelago marks every item: progression (something may be locked behind it), useful, trap, or
nothing. The server only tells that of items somebody found or hinted, so the marks come from
data/items.json, exported from the worlds themselves by tools/build_items.py.

How many of an item a world gets, and whether it has it at all, can depend on the player's yaml. So
each item has the fewest and the most seen over many generated worlds, and where the yaml decides, a
rule: a small decision tree over the settings that the game's client is told (its slot data), which
the room's page and the server give out. See tools/item_rules.py.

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

    def _game(self, name: str) -> dict:
        if self._games is None:
            try:
                self._games = json.loads((pkgutil.get_data(__package__, "data/items.json") or b"{}").decode("utf-8"))["games"]
            except (OSError, ValueError, KeyError):
                self._games = {}
        return self._games.get(name, {})

    def game(self, name: str, told: Optional[Mapping] = None) -> dict[str, list[int]]:
        """{item: [flags, fewest, most, share, goal]}, empty for a game that is not known.
        told is the slot's settings, as settings() gives them."""
        game = self._game(name)
        amounts = [amount(rule, told or {}) for rule in game.get("rules", [])]
        return {item: [row[0], *(amounts[row[5]] if told and len(row) > 5 else row[1:3]), *row[3:5]] for item, row in game.get("items", {}).items()}

    def groups(self, name: str) -> dict[str, str]:
        """{item: its group}, in the order the groups are shown. Empty for a game that has none."""
        game = self._game(name)
        names = list(game.get("items", {}))
        return {names[number]: title for title, numbers in game.get("groups", {}).items() for number in numbers}

    def wanted(self, name: str) -> set[str]:
        """The settings the game's rules ask for."""
        found, open_rules = set(), list(self._game(name).get("rules", []))
        while open_rules:
            rule = open_rules.pop()
            if len(rule) > 2:
                found.add(rule[0])
                if "#" in rule[0]:
                    found.add(rule[0].split("#")[0] + "#")
                open_rules += rule[3:]
        return found


def listing(known: Mapping[str, list[int]], names: Iterable[str], got: Mapping[str, int], seen: Mapping[str, int],
            exact: Optional[Mapping[str, int]] = None) -> list[dict]:
    """Every item of a game, by name. names are those the room's version of the game has, if it told;
    got is how many the slot received; seen has the flags of items met in this room, which win;
    exact is how many the slot gets, if that is known for certain."""
    names = set(names)
    rows = []
    for name in sorted({*(name for name in known if not names or name in names), *names, *got}, key=str.lower):
        flags, fewest, most, share, goal = known.get(name, (0, 0, 0, 0, 0))
        if exact:
            fewest = most = exact.get(name, 0)
        rows.append({"name": name, "flags": seen.get(name, flags) | flags, "got": got.get(name, 0),
                     "min": fewest, "max": most, "share": share, "goal": bool(goal), "known": bool(exact) or name in known, "hints": []})
    return rows


def settings(told: object, path: str = "", depth: int = 0) -> dict[str, object]:
    """Slot data as {"name": value}. Inner tables become "outer.inner"; a list of names becomes one yes per name."""
    out: dict[str, object] = {}
    if isinstance(told, Mapping) and depth < 3:
        for key, value in told.items():
            out.update(settings(value, f"{path}.{key}" if path and path != "options" else str(key), depth + 1))
    elif isinstance(told, (list, tuple)):
        if len(told) <= 200 and all(isinstance(each, str) for each in told):
            out[f"{path}#"] = len(told)
            out.update({f"{path}#{each}": 1 for each in told})
    elif isinstance(told, bool):
        out[path] = int(told)
    elif isinstance(told, (int, float, str)):
        out[path] = told
    return out


def answer(got, op: str, value) -> bool:
    return bool(got <= value if op == "<=" else got & value if op == "&" else got == value)


def amount(rule: list, known: Mapping[str, object]) -> list[int]:
    """[fewest, most] of an item by its rule. A setting that nobody told leaves both answers open."""
    if len(rule) == 2:
        return rule
    name, op, value, yes, no = rule
    got = known.get(name)
    if got is None and "#" in name and f"{name.split('#')[0]}#" in known:
        got = 0                                      # the list is there, without this name
    if got is None or (op != "=" and not isinstance(got, int if op == "&" else (int, float))):
        a, b = amount(yes, known), amount(no, known)
        return [min(a[0], b[0]), max(a[1], b[1])]
    return amount(yes if answer(got, op, value) else no, known)
