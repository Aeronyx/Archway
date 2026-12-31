"""Which slots belong to the same person, told from their names.

A slot is one player to Archipelago, so somebody with three games has three. Groups name those after
the person: ZoeKH2, ZoeSanctuary and ZoeSkul, or Ann-1 and Ann-2. This finds the part they share.
It is only a proposal: the page shows the slots before they are added, and lets anybody pick by hand.
"""
from __future__ import annotations

import os
import re
from typing import Iterable

SHORTEST = 3                    # letters two names without a clear first word must share
WORD = re.compile(r"[A-Z]?[^\W\d_A-Z]+(?=[A-Z\d])|[A-Z]{2,}(?=\d)")     # Zoe|KH2, zoe|KH2, ZOE|64
SPLIT = re.compile(r"[\s_\-.:|/]+")


def first_word(slot: str) -> str:
    """The person in a name such as Zoe_KH2, "Zoe KH2" or ZoeKH2; "" if it does not show."""
    parts = [part for part in SPLIT.split(slot.strip()) if part]
    if len(parts) > 1:
        return parts[0]
    found = WORD.match(parts[0]) if parts else None
    return found.group() if found and len(found.group()) > 1 else ""


def owners(slots: Iterable[str]) -> dict[str, str]:
    """{slot: person}. A slot that shares its beginning with no other is a person of its own."""
    slots = list(dict.fromkeys(slots))
    people: dict[str, list[str]] = {}
    for slot in slots:
        word = first_word(slot)
        if word:
            people.setdefault(word.casefold(), []).append(slot)
    names = {key: first_word(members[0]) for key, members in people.items() if len(members) > 1}
    result = {slot: names[key] for key, members in people.items() if key in names for slot in members}
    for slot in slots:                                       # zoekh2, beside ZoeSkul and ZoeSanctuary
        if slot not in result:
            key = max((key for key in names if len(key) >= SHORTEST and slot.casefold().startswith(key)), key=len, default="")
            if key:
                result[slot] = names[key]
    left = sorted((slot for slot in slots if slot not in result), key=str.casefold)
    while left:                                              # annkh2 and annskul: no word shows, but they begin alike
        slot = left.pop(0)
        shared = [other for other in left if len(os.path.commonprefix([slot.casefold(), other.casefold()])) >= SHORTEST]
        whole = os.path.commonprefix([each.casefold() for each in [slot, *shared]]) if shared else ""
        name = slot[:len(whole)].rstrip(" _-.:|/") or slot
        for each in [slot, *shared]:
            result[each] = name
        left = [other for other in left if other not in shared]
    return {slot: result[slot] for slot in slots}
