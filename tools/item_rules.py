"""Finds out which settings decide how many of an item a world gets, from many generated worlds.

A rule is a small decision tree: [setting, op, value, if yes, if no], where a leaf is [fewest, most].
The settings are those the game's client is told (slot data), since a room's page has them for everybody.
A rule is made from two thirds of the worlds and kept only if it fits the rest.
"""
from archway.items import answer, settings

DEPTH, SMALLEST, FIT = 4, 4, 0.97


def _splits(worlds: list[dict]) -> list[tuple]:
    """Every yes/no question about one setting that tells the worlds apart: (setting, op, value, bits)."""
    out, seen = [], set()
    for name in sorted({name for world in worlds for name in world}):
        values = [world.get(name) for world in worlds]
        kinds = {type(value) for value in values}
        if len(set(map(repr, values))) < 2 or len(kinds) > 1:
            continue
        distinct = sorted(set(values))
        if kinds <= {int, float} and len(distinct) > 2:
            step = max(1, len(distinct) // 24)
            questions = [("<=", value) for value in distinct[:-1:step]] + ([("=", value) for value in distinct] if len(distinct) < 12 else [])
            if kinds == {int} and distinct[0] >= 0 and 15 < distinct[-1] < 1 << 32:            # maybe a row of switches in one number
                questions += [("&", 1 << bit) for bit in range(distinct[-1].bit_length())]
        else:
            questions = [("=", value) for value in distinct] if len(distinct) <= 20 else []
        for op, value in questions:
            bits = sum(1 << i for i, got in enumerate(values) if answer(got, op, value))
            if bits not in seen:
                seen.add(bits)
                out.append((name, op, value, bits))
    return out


def _gini(bits: int, classes: list[int]) -> float:
    total = bits.bit_count()
    return total - sum((bits & each).bit_count() ** 2 for each in classes) / total if total else 0.0


def _grow(bits: int, classes: list[int], splits: list[tuple], depth: int):
    now = _gini(bits, classes)
    if depth and now > 1e-9:
        best, gain = None, 0.02 * bits.bit_count()
        for name, op, value, mask in splits:
            yes, no = bits & mask, bits & ~mask
            if yes.bit_count() < SMALLEST or no.bit_count() < SMALLEST:
                continue
            better = now - _gini(yes, classes) - _gini(no, classes)
            if better > gain + 1e-9:
                best, gain = (name, op, value, yes, no), better
        if best:
            name, op, value, yes, no = best
            return [name, op, value, _grow(yes, classes, splits, depth - 1), _grow(no, classes, splits, depth - 1)]
    return bits


def _leaves(tree, bits, masks, counts):
    """The tree with, at each leaf, the fewest and the most of the worlds that end there."""
    if isinstance(tree, int):
        found = [count for i, count in enumerate(counts) if bits >> i & 1]
        return [min(found), max(found)] if found else [0, max(counts)]
    name, op, value, yes, no = tree
    mask = masks[name, op, repr(value)]
    yes, no = _leaves(yes, bits & mask, masks, counts), _leaves(no, bits & ~mask, masks, counts)
    return yes if yes == no else [name, op, value, yes, no]


def _fits(tree, world: dict, count: int) -> bool:
    while len(tree) > 2:
        name, op, value, yes, no = tree
        got = world.get(name)
        tree = yes if got is not None and answer(got, op, value) else no
    return tree[0] <= count <= tree[1]


def learn(told: list[dict], counts_of: dict[str, list[int]]) -> dict[str, list]:
    """{item: rule} for the items whose number the settings decide."""
    worlds = [settings(each) for each in told]
    if len(worlds) < 40 or not any(worlds):
        return {}
    splits = _splits(worlds)
    masks = {(name, op, repr(value)): bits for name, op, value, bits in splits}
    everyone = (1 << len(worlds)) - 1
    train = sum(1 << i for i in range(len(worlds)) if i % 3)
    known: dict[tuple, list] = {}
    rules = {}
    for item, counts in counts_of.items():
        key = tuple(counts)
        if key not in known:
            known[key] = []
            classes = [sum(1 << i for i, count in enumerate(counts) if count == each) for each in set(counts)]
            if len(classes) > 1:
                shape = _grow(train, classes, splits, DEPTH)
                tested = _leaves(shape, train, masks, counts)
                rest = [i for i in range(len(worlds)) if not i % 3]
                if len(tested) > 2 and sum(_fits(tested, worlds[i], counts[i]) for i in rest) >= FIT * len(rest):
                    rule = _leaves(shape, everyone, masks, counts)
                    known[key] = rule if len(rule) > 2 else []
        if known[key]:
            rules[item] = known[key]
    return rules
