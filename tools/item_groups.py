"""Sorts a game's items into the groups the Items page shows, by the lists in item_groups.json.

Each game there has its groups in the order they are shown, and what belongs in them:
  "Fire Element"   that item
  "* Element"      every item that fits, * being anything
  "@Keyblade"      the items in the group of that name in the game's own world (what !hint accepts too)
An exact name wins over a pattern, a longer pattern over a shorter one, and any pattern over a world's
group. Between equals the group further up wins. What fits nowhere is shown as "Other".
"""
from __future__ import annotations

import json
import os
import re
from typing import Iterable, Mapping

RULES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "item_groups.json")


def load() -> dict:
    with open(RULES, encoding="utf-8") as handle:
        return json.load(handle)


def sort(rules: Mapping[str, list], names: Iterable[str], world: Mapping[str, Iterable[str]]) -> tuple[dict, list]:
    """({group: [the numbers of its items in names]}, the entries that fit nothing)."""
    names = list(names)
    best: dict[str, tuple] = {}
    idle = []
    for place, (title, entries) in enumerate(rules.items()):
        for entry in entries:
            if entry.startswith("@"):
                strength, found = (2, 0), set(world.get(entry[1:], ()))
            elif "*" in entry:
                pattern = re.compile(".*".join(map(re.escape, entry.split("*"))), re.DOTALL)
                strength, found = (1, -len(entry)), {name for name in names if pattern.fullmatch(name)}
            else:
                strength, found = (0, 0), {entry}
            fits = [name for name in names if name in found]
            if not fits:
                idle.append(f"{title}: {entry}")
            for name in fits:
                best[name] = min(best.get(name, ((9, 0), 0, "")), (strength, place, title))
    result: dict[str, list[int]] = {title: [] for title in rules}
    for number, name in enumerate(names):
        if name in best:
            result[best[name][2]].append(number)
    return {title: numbers for title, numbers in result.items() if numbers}, idle
