"""The yaml maker: a game's options as data, and player yamls checked against them.

The options are in data/options/<id>.json, exported from Archipelago by tools/build_options.py,
so making a yaml needs neither Archipelago nor the game's world. A game that is not there can be
added from its world file (worldfile.py); those are kept in a folder of the player's.

A yaml that is opened keeps everything the form does not show: triggers, weights, plando.
Those options are "kept": listed for the player, and written back as they were unless replaced.
"""
from __future__ import annotations

import copy
import json
import os
import pkgutil
import re
import zlib
from typing import Any, Iterator, Mapping, Optional

from . import worldfile, yamltext

SHOWN = ("Toggle", "Choice", "TextChoice", "Range", "NamedRange", "FreeText", "OptionSet", "OptionCounter", "OptionList")
COMMON = ("progression_balancing", "accessibility", "local_items", "non_local_items", "start_inventory", "start_hints", "start_location_hints",
          "exclude_locations", "priority_locations", "item_links")                # what every game has
SINGLE = ("Toggle", "Choice", "TextChoice", "Range", "NamedRange")          # kinds a yaml may give weights for
ELSEWHERE = ("item_links", "plando_items", "plando_connections", "plando_texts", "plando_bosses", "triggers")      # for experts, in every game
COMMON_GROUP = "Item & Location Options"                                    # left out of the file while untouched
NAME_LIMIT = 16                                                             # Archipelago cuts slot names off there
_RANDOM_RANGE = re.compile(r"random(-low|-middle|-high|-range(-low|-middle|-high)?-\d+-\d+)?")
_OFF, _ON = ("off", "0", "false", "none", "null", "no"), ("on", "1", "true", "yes")


class YamlProblem(Exception):
    """Something the player has to know or fix; the text says what."""


def common_options() -> dict[str, dict]:
    """The options every game has, as one of ours has them."""
    data = json.loads((pkgutil.get_data(__package__, "data/options/sm64ex.json") or b"").decode("utf-8"))
    return {name: data["options"][name] for name in COMMON if name in data["options"]}


def _own_id(game: str) -> str:
    return "own_" + (re.sub(r"[^a-z0-9]+", "_", game.lower()).strip("_") or f"{zlib.crc32(game.encode('utf-8')):x}")


class Games(Mapping):
    """The games by id. Each is read when it is first needed: together they are several megabytes."""

    def __init__(self, folder: str) -> None:
        self.folder = folder
        self.index: dict[str, dict] = json.loads((pkgutil.get_data(__package__, "data/options/index.json") or b"{}").decode("utf-8"))
        self._read: dict[str, dict] = {}
        try:
            names = [name for name in os.listdir(folder) if re.fullmatch(r"own_[a-z0-9_]+\.json", name)] if folder else []
        except OSError:
            names = []
        for name in names:
            try:
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    data = json.load(handle)
                self._keep(name[:-5], data)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass                                     # a damaged file: the game can be added again

    def _keep(self, key: str, data: dict) -> None:
        self._read[key] = self._ready(data)
        self.index[key] = {"game": data["game"], "version": data["version"]}

    def __getitem__(self, key: str) -> dict:
        if key not in self._read:
            if key not in self.index:
                raise KeyError(key)
            self._read[key] = self._ready(json.loads((pkgutil.get_data(__package__, f"data/options/{key}.json") or b"").decode("utf-8")))
        return self._read[key]

    def __contains__(self, key: object) -> bool:
        return key in self.index

    def __iter__(self) -> Iterator[str]:
        return iter(self.index)

    def __len__(self) -> int:
        return len(self.index)

    @staticmethod
    def _ready(data: dict) -> dict:
        def shown(spec: dict) -> bool:
            return spec["kind"] in SHOWN and (spec["kind"] != "OptionList" or bool(spec["keys"]))
        by_hand = [name for name, spec in data["options"].items() if not shown(spec)] + list(data.get("by_hand", []))
        data["options"] = {key: spec for key, spec in data["options"].items() if shown(spec)}
        data["by_hand"] = [name for name in by_hand if name not in ELSEWHERE]
        data["presets"] = {title: OptionBook._preset(data, values) for title, values in data["presets"].items()}
        for spec in data["options"].values():
            if spec["group"] not in data["groups"]:
                data["groups"].append(spec["group"])
        return data


class OptionBook:
    """The options of every game the yaml maker knows. folder is where those of the player's own world files are kept."""

    def __init__(self, folder: str = "") -> None:
        self.folder = folder
        self.games = Games(folder)

    def add(self, path: str) -> dict:
        """Take over the options of a world file. {"id", "game", "known": it came with Archway already}."""
        common = common_options()
        try:
            data = worldfile.read(path, common, self.games["sm64ex"]["archipelago"])
        except worldfile.WorldProblem as exc:
            raise YamlProblem(str(exc)) from exc
        for name in [name for name, spec in data["options"].items() if name not in common and not self._fits(data, name, spec)]:
            del data["options"][name]
            data["by_hand"].append(name)
        same = next((key for key, entry in self.games.index.items() if entry["game"] == data["game"] and not key.startswith("own_")), None)
        if same and self.games.index[same]["version"] == data["version"]:
            mine = self.games[same]
            if {*mine["options"], *mine["by_hand"]} == {*data["options"], *data["by_hand"]} - {*ELSEWHERE}:
                return {"id": same, "game": data["game"], "known": True}
        key = _own_id(data["game"])
        os.makedirs(self.folder, exist_ok=True)
        with open(os.path.join(self.folder, key + ".json"), "w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, ensure_ascii=False, separators=(",", ":"))
        self.games._keep(key, data)
        return {"id": key, "game": data["game"], "known": False}

    @staticmethod
    def _fits(data: dict, name: str, spec: dict) -> bool:
        """Whether the form can show the option as it is by default. If not, something was read wrong."""
        if spec["kind"] not in SHOWN:
            return True
        try:
            return normal(data, name, spec["default"]) == spec["default"]
        except (ValueError, KeyError, TypeError):
            return False

    def remove(self, key: str) -> None:
        if key.startswith("own_") and key in self.games:
            os.unlink(os.path.join(self.folder, key + ".json"))
            self.games.index.pop(key)
            self.games._read.pop(key, None)

    @staticmethod
    def _preset(data: dict, values: dict) -> dict:
        out = {}
        for key, value in values.items():
            try:
                out[key] = normal(data, key, value)
            except (KeyError, ValueError):
                pass                                     # not on the form: the preset leaves it alone
        return out

    def catalog(self) -> list[dict]:
        index = self.games.index
        replaced = {entry["game"] for key, entry in index.items() if key.startswith("own_")}
        return sorted(({"id": key, **entry, "own": key.startswith("own_")} for key, entry in index.items() if key.startswith("own_") or entry["game"] not in replaced),
                      key=lambda entry: entry["game"].lower())

    def by_game(self, game: str) -> Optional[str]:
        return next((entry["id"] for entry in self.catalog() if entry["game"] == game), None)


# --------------------------------------------------------------------------- one option
def normal(data: dict, name: str, value: Any) -> Any:
    """The value the way the form holds it. ValueError, with the reason, if the form cannot show it."""
    spec = data["options"][name]
    kind = spec["kind"]
    if kind in SINGLE and isinstance(value, dict):
        used = [key for key, weight in value.items() if weight not in (0, "0", False)]
        if len(used) != 1:
            raise ValueError("picks between several values")
        value = used[0]                                  # a template: every choice listed, one switched on
    text = str(value).strip().lower()
    if kind in SINGLE and not isinstance(value, (str, int)):
        raise ValueError("is not a value this option can have")
    if kind in SINGLE and text == "random":
        return "random"
    if kind == "Toggle":
        if text in _ON or text in _OFF:
            return text in _ON
    elif kind in ("Choice", "TextChoice"):
        names = {choice[0]: choice[2] for choice in spec["choices"]}
        if isinstance(value, bool):                      # an unquoted on or off
            found = next((word for word in (_ON if value else _OFF) if word in names), None)
        elif isinstance(value, int) and value in names.values():
            found = next(key for key, number in names.items() if number == value)
        else:
            found = text if text in names else spec["aliases"].get(text)
        if found is not None:
            return found
    elif kind in ("Range", "NamedRange"):
        if text in spec["special"] or _RANDOM_RANGE.fullmatch(text):
            return text
        if not isinstance(value, bool) and re.fullmatch(r"[+-]?\d{1,12}", text):
            number = int(text)
            if spec["min"] <= number <= spec["max"] or number in spec["special"].values():
                return number
            raise ValueError(f"must be from {spec['min']} to {spec['max']}")
    elif kind == "FreeText":
        if isinstance(value, (str, int, float)):
            return str(value)
    elif kind == "OptionSet":
        if isinstance(value, list) and all(isinstance(entry, str) for entry in value):
            return [_known(data, spec, entry) for entry in dict.fromkeys(value)]
    elif kind == "OptionList":
        if isinstance(value, list) and all(isinstance(entry, str) for entry in value):
            return [_known(data, spec, entry) for entry in value]
    elif kind == "OptionCounter":
        if isinstance(value, dict) and all(isinstance(n, int) and not isinstance(n, bool) for n in value.values()):
            for entry, number in value.items():
                _known(data, spec, str(entry))
                if not spec.get("min", 0) <= number <= spec.get("max", 10 ** 9):
                    raise ValueError(f"has a number out of range for {entry}")
            return {str(entry): number for entry, number in value.items()}
    raise ValueError("is not a value this option can have")


def _known(data: dict, spec: dict, entry: str) -> str:
    allowed = spec["keys"] or (data[spec["names"]] if spec["names"] and not data.get("loose") else None)
    if allowed is not None and entry not in allowed or spec["kind"] == "OptionCounter" and not spec["keys"] and spec["names"] == "items" and entry in data.get("item_groups", ()):
        raise ValueError(f"does not know {entry}")
    return entry


# --------------------------------------------------------------------------- whole files
def parse(text: str) -> dict:
    try:
        document = yamltext.load(text)
    except yamltext.YamlError as exc:
        raise YamlProblem(f"This yaml could not be read: {exc}") from exc
    if not isinstance(document, dict) or "game" not in document:
        raise YamlProblem("This is not a player yaml: it names no game.")
    if not isinstance(document["game"], str):
        raise YamlProblem("This yaml picks between several games. The form only handles one.")
    if not isinstance(document.get(document["game"]) or {}, dict):
        raise YamlProblem("The options in this yaml are not written as a list of names and values.")
    return document


def opened(book: OptionBook, text: str) -> dict:
    """A player yaml as the form needs it."""
    document = parse(text)
    key = book.by_game(document["game"])
    if not key:
        raise YamlProblem(f"Archway does not know {document['game']}. Add its world file (.apworld) first.")
    data = book.games[key]
    values, kept = {}, {}
    section = document.get(document["game"]) or {}
    for name, value in section.items():
        if name not in data["options"]:
            kept[str(name)] = "not on this form"
            continue
        try:
            values[name] = normal(data, name, value)
        except ValueError as exc:
            kept[name] = str(exc)
    name = document.get("name", "")
    if isinstance(name, dict):
        raise YamlProblem("This yaml picks between several names. The form only handles one.")
    extra = [str(entry) for entry in document if entry not in ("name", "description", "game", "requires", document["game"])]
    return {"id": key, "game": document["game"], "name": "" if name is None else str(name),
            "description": str(document.get("description") or ""), "values": values, "kept": kept, "extra": extra}


def check_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise YamlProblem("Give the slot a name.")
    if len(name) > NAME_LIMIT and "{" not in name:
        raise YamlProblem(f"The name can have {NAME_LIMIT} characters at most; this one has {len(name)}.")
    if name.lower() in ("archipelago", "server"):
        raise YamlProblem("That name is taken by the server itself.")
    return name


def build(book: OptionBook, key: str, name: str, description: str, values: dict, source: Optional[dict] = None) -> str:
    """The text of the yaml. With source, the document it was opened from, all it has beyond the form is kept."""
    data = book.games[key]
    game = data["game"]
    if source is not None and source["game"] != game:
        raise YamlProblem("The opened yaml is for another game.")
    if source is None:
        requires: dict[str, Any] = {"version": data["archipelago"]}
        if data["version"] != "0.0.0":
            requires["game"] = {game: data["version"]}
        document: dict[Any, Any] = {"name": "", "description": "", "game": game, "requires": requires, game: {}}
    else:
        document = copy.deepcopy(source)
    document["name"] = check_name(name)
    if description.strip() or "description" in document:
        document["description"] = " ".join(description.split())
    section = document[game] = document.get(game) or {}
    for option, spec in data["options"].items():
        if option not in values:
            continue
        try:
            value = normal(data, option, values[option])
        except ValueError as exc:
            raise YamlProblem(f"{spec['label']} {exc}.") from exc
        if option in section:
            before = section[option]
            try:
                same = normal(data, option, before) == value
            except ValueError:
                same = False
            # written differently but meaning the same: leave it, except for an unquoted on/off, which is a mistake
            if same and not (isinstance(before, bool) and spec["kind"] != "Toggle"):
                continue
        elif spec["group"] == COMMON_GROUP and value == spec["default"]:
            continue
        section[option] = value
    problem = "This yaml could not be written safely. Nothing was saved."
    try:
        text = yamltext.dump(document)
        if yamltext.load(text) != document:              # never hand out a file that says something else
            raise YamlProblem(problem)
    except yamltext.YamlError as exc:
        raise YamlProblem(problem) from exc
    return text
