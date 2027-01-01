"""The Games page: every game Archway can help with, and what it takes to play one.

Three sources, best first:
  1. The games with a hand-made profile (data/profiles), which come with their own setup list.
  2. The games that come with Archipelago (data/recipes.json, made by tools/build_recipes.py).
  3. Any other game, from its world file: one the player opens, or the newest release of a game in
     data/catalog.json, which tools/build_catalog.py makes from the community's list of worlds.

For 2 and 3 the setup is worked out, by recipe(): the world file shows how the game is started and which
files it needs (worldfile.about), and its guide lists the programs and mods (guide.requirements). The result
is an ordinary profile, so everything else in Archway treats the game like any other. Nothing from
a world file is run, nothing is installed without the player pressing a button, and what cannot be
worked out is left to the guide, which the page shows.

The player's games are kept in archway-games/ next to the settings file:
  <id>.json                 the profile, where it came from, and the guide
  worlds/<folder>.apworld   the world file
  replaced/                 world files that were replaced in Archipelago
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import pkgutil
import re
import shutil
import time
import unicodedata
import urllib.error
import urllib.parse
from typing import Any, Optional

from . import guide, room as roomlib, worldfile
from .setup import world_version

log = logging.getLogger("archway")
MAX_WORLD = 96 * 1024 * 1024
MAX_GUIDE = 1024 * 1024
CORE_SOURCE = "https://github.com/ArchipelagoMW/Archipelago/blob/{version}/worlds/{name}"
_ROM = re.compile(r"\b(roms?|isos?|bios|z64|legally|dumped|cartridge|disc)\b", re.I)
_ARCHIPELAGO = re.compile(r"github\.com/ArchipelagoMW/Archipelago(/releases.*|/?|/blob/.*)$|://archipelago\.gg/", re.I)
_SYSTEM = re.compile(r"^(a )?(computer running |microsoft )?(windows|linux)\b[^,]{0,25}$|^a browser$|^windows os$", re.I)
_SIDE = re.compile(r"debug|prerelease|pre_hotfix|without|[-_.]old\b|[-_.]only\b", re.I)          # a file beside the one most people want
_SMALL = {"the", "of", "and", "a", "an", "s", "in", "to", "for"}


class LibraryProblem(Exception):
    """What went wrong, for the player. choices, if there are any, are world files to pick from."""

    def __init__(self, text: str, code: str = "library", choices: Optional[list] = None) -> None:
        super().__init__(text)
        self.code, self.choices = code, choices or []


def words(text: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return [word for word in re.findall(r"[a-z]+|\d+", re.sub(r"['\u2019]", "", plain)) if word not in _SMALL]


def slug(text: str) -> str:
    return "-".join(words(text)) or f"game-{hashlib.sha256(text.encode()).hexdigest()[:8]}"


def _data(name: str) -> Any:
    try:
        return json.loads((pkgutil.get_data(__package__, f"data/{name}") or b"null").decode("utf-8"))
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------- from facts to a profile
def _item(number: int, need: dict, files: list[dict], optional: bool) -> Optional[dict]:
    """A line of a guide as an item of the checklist; None for what is dealt with elsewhere."""
    text, found = re.sub(r"\s*\[[^\]]*\]", "", need["text"]).strip() or need["text"], [each for each in need["links"] if not re.search(r"youtu\.?be", each[1])]
    if need["links"] and not found:
        return None                                         # a video about it
    if re.match(r"(the )?(latest )?(github )?(releases?|download|here|link|this repository|setup guide)\b.{0,20}$", text, re.I):
        if not [each for each in found if not _ARCHIPELAGO.search(each[1])]:
            return None
        text = "Download from the game's page"
    whole = " ".join([text, *need["notes"]])
    optional = optional or bool(re.match(r"\W*optional\b|.{0,60}\(optional\b", text, re.I))
    others = [each for each in found if not _ARCHIPELAGO.search(each[1])]
    if re.search(r"ap ?world\b|\.apworld", text, re.I) and not re.search(r"client|\bmod\b", text, re.I):
        return None                                         # the world file has an item of its own
    if re.search(r"archipelago|arquipelago", text, re.I) and not others and not re.search(r"\bmod\b", text, re.I):
        return None                                         # so has Archipelago
    if re.search(r"\bbuilt-?in\b.*\bclient\b|^the zelda1client", text, re.I) or _SYSTEM.match(text):
        return None
    item: dict[str, Any] = {"id": f"need{number}", "label": guide.short(text, 64), "note": "", "optional": optional}
    more = [guide.short(note, 90) for note in need["notes"]]
    start = item["label"].rstrip("\u2026")
    if item["label"].endswith("\u2026") or not text.startswith(start):
        more.insert(0, text)
    elif len(text) > len(start) + 3:
        more.insert(0, text[len(start):].strip(" .:-\u2013"))
    item["note"] = guide.short(". ".join(more), 260) if more else ""
    steam = next((re.search(r"store\.steampowered\.com/app/(\d+)", link) for _t, link in others if "store.steampowered.com/app/" in link), None)
    emulator = re.search(r"bizhawk", whole, re.I)
    if steam:
        item["check"] = {"steam": int(steam.group(1))}
    elif re.search(r"poptracker", text, re.I) and not re.search(r"\bpack\b|map", text, re.I):
        return {"id": "poptracker", "label": "PopTracker", "check": {"tool": "poptracker"}, "optional": True, "link": "https://github.com/black-sliver/PopTracker/releases/latest", "note": "Unzip it, then choose poptracker.exe."}
    elif _ROM.search(text) and not emulator:
        wanted = [each for each in files if not each["exe"] and not each["folder"]]
        named = [each for each in wanted if ("bios" in each["key"]) == bool(re.search(r"\bbios\b", text, re.I))]
        if len(named) == 1:
            item["check"] = {"host": named[0]["key"]}
        item["note"] = (item["note"].rstrip(".") + ". " if item["note"] else "") + "Archipelago asks for the file the first time."
        if not files:
            item["note"] = item["note"].replace(" Archipelago asks for the file the first time.", "").replace("Archipelago asks for the file the first time.", "")
    elif emulator:
        item["check"] = {"host": "bizhawkclient_options.emuhawk_path"}
    loader = next((each for _t, each in others if re.match(r"https://github\.com/(BepInEx/BepInEx|LavaGang/MelonLoader)\b", each, re.I)), "")
    if loader and "check" not in item:
        item["check"] = {"files": ["{game}/BepInEx/core/BepInEx*.dll"] if "BepInEx" in loader else ["{game}/MelonLoader/net*/MelonLoader.dll"]}
    if others:
        order = sorted(others, key=lambda each: not guide._is_download(each[1]))
        item["link"] = order[0][1]
        item["link_text"] = "Steam page" if "store.steampowered.com" in order[0][1] else "Workshop page" if "steamcommunity.com" in order[0][1] \
            else "Download" if guide._is_download(order[0][1]) else "Open page"
        rest = {link: name for name, link in order[1:] if link != order[0][1]}
        item["links"] = [[guide.short(name, 30), link] for link, name in list(rest.items())[:3]]
    return item


def recipe(facts: dict, text: str, base: str, extra: list[list[str]], *, profile_id: str, source: str = "") -> dict:
    """The profile of a game: how it is started, and the checklist of what it needs.

    facts are worldfile.about()'s; text is the guide, base its address; extra are links of the catalog, [name, link]."""
    needed, optional, sure = guide.requirements(guide.parse(text, base))
    files = facts["files"]
    clients = [name for name in facts["clients"] if re.search("client", name, re.I)] or sorted((name for name in facts["clients"] if not re.search(r"patch|install|tracker|revert|setup", name, re.I)), reverse=True)
    if facts["patch"]:
        how = "patch"
    elif clients:
        how, client = "client", clients[0]
    elif facts["bizhawk"] or facts["sni"]:
        how, client = "client", "BizHawk Client" if facts["bizhawk"] else "SNI Client"
    else:
        how = "ingame"

    items: list[dict] = []
    if how != "ingame":
        items.append({"id": "archipelago", "label": "Archipelago", "check": {"archipelago": True}, "link": "https://github.com/ArchipelagoMW/Archipelago/releases/latest",
                      "note": "Install it, then choose its folder under Settings if Archway does not find it."})
    if source != "core":
        items.append({"id": "world", "label": f"World file ({facts['folder']}.apworld)", "check": {"world": facts["folder"], "newest": facts["version"]}, "action": "world", "optional": how == "ingame",
                      "note": "Archipelago needs it to start this game." if how != "ingame" else "Only whoever generates the multiworld needs it in Archipelago."})
    number, seen = 0, set()
    for wanted, group in ((False, needed), (True, optional)):
        for need in group:
            number += 1
            item = _item(number, need, files, wanted)
            if item and item["label"].lower() not in seen:
                seen.add(item["label"].lower())
                if item["id"] == "poptracker" and any(each["id"] == "poptracker" for each in items):
                    continue
                items.append(item)
    known = {item.get("link") for item in items} | {link for item in items for _name, link in item.get("links", [])}
    repositories = {_repository(link) for link in known if link} - {""}
    if not sure:
        items.append({"id": "guide", "label": "The rest of the guide", "note": "This guide has no list of what is needed, so read it once below, then tick this."} if text else
                     {"id": "guide", "label": "Set up by hand", "note": "There is no guide that Archway can read. The game's own page and links tell how, then tick this."})
    for name, link in extra:
        if re.search(r"client|patcher|workshop|gamebanana|mod\b", name, re.I) and link not in known and _repository(link) not in (repositories - {""}):
            number += 1
            items.append({"id": f"need{number}", "label": name if len(name) > 6 else f"{name} for {facts['game']}", "link": link, "note": "From the community's list of worlds.",
                          "link_text": "Workshop page" if "steamcommunity" in link else "Download"})
    asked = {(item.get("check") or {}).get("host") for item in items}
    roms = [each for each in files if not each["exe"] and not each["folder"] and re.search(r"(^|_)(rom|iso|bin|image)", each["key"].split(".")[-1]) or re.search(r"\b(ROM|ISO)\b", each["label"])]
    if roms and not any(_ROM.search(item["label"]) or str((item.get("check") or {}).get("host", "")).startswith(roms[0]["key"].split(".")[0]) for item in items):
        for each in roms:
            if each["key"] not in asked:
                number += 1
                items.append({"id": f"need{number}", "label": each["label"] or "Your copy of the game (ROM)", "check": {"host": each["key"]}, "note": "Archipelago asks for the file the first time."})
    if how == "patch":
        items.append({"id": "patch", "label": "Patch file for your slot", "check": {"setting": "patch"}, "note": "Archway downloads it from the room page."})
    packs = [link for name, link in extra if re.search("poptracker", name, re.I)]
    if packs:
        if not any(item["id"] == "poptracker" for item in items):
            items.append({"id": "poptracker", "label": "PopTracker", "check": {"tool": "poptracker"}, "optional": True, "link": "https://github.com/black-sliver/PopTracker/releases/latest", "note": "Unzip it, then choose poptracker.exe."})
        if not any("pack" in item["label"].lower() for item in items):
            items.append({"id": "pack", "label": "Tracker pack", "optional": True, "link": packs[0], "note": "Put the .zip in the packs folder next to poptracker.exe, without unzipping it."})

    steam = next((item["check"]["steam"] for item in items if "steam" in (item.get("check") or {}) and not item.get("optional")), 0)
    profile: dict[str, Any] = {"schema": 1, "id": profile_id, "name": facts["game"], "about": "Made by Archway from the game's world file and guide.", "ap_games": [facts["game"]],
                               "made": True, "setup": items, "controllers": {"pad": {"label": "Keyboard / controller"}}}
    exe = {"label": "Game to start", "kind": "file", "pattern": "*.exe"}
    if how == "patch":
        profile.update({"settings": {"patch": {"label": "Patch file", "kind": "file", "pattern": "*.ap*", "required": True}}, "address": {"via": "patch", "file": "{patch}"},
                        "steps": [{"start": "{ap_launcher}", "args": ["{patch}"], "cwd": "{patch:dir}", "role": "game"}],
                        "how": f"Play opens your patch file with Archipelago{', which starts BizHawk' if facts['bizhawk'] else ', which starts your SNES emulator' if facts['sni'] else ''}."})
    elif how == "client":
        ask = {} if client else {"component": {"label": "Client name", "hint": "as the Archipelago Launcher lists it", "kind": "text", "suggest": "clients", "required": True}}
        profile.update({"settings": {**ask, "game_exe": {**exe, "label": "Game to start with it"}}, "address": {"via": "prefill"},
                        "steps": [{"start": "{game_exe}", "cwd": "{game_exe:dir}", "optional": True, "role": "game"}, {"start": "{ap_launcher}", "args": [client or "{component}"], "cwd": "{ap_dir}"}],
                        "after": "Press Connect in the client", "how": f"Play starts {'the ' + client if 'client' in client.lower() else client or 'its client'} in Archipelago. Choose the game's program under Slot and paths to start it too."})
    else:
        start = {"start": "{game_exe}", "cwd": "{game_exe:dir}", "role": "game"}
        steps = [{"open": f"steam://rungameid/{steam}", "unless": "game_exe", "role": "game"}, {**start, "optional": True}] if steam else [start]
        profile.update({"settings": {"game_exe": {**exe, "required": not steam, "hint": "only if the game is not started through Steam" if steam else "the game, or its mod loader"}}, "address": {"via": "ingame"}, "steps": steps,
                        "after": "Enter the address and slot name in the game", "how": f"Play starts the game{' through Steam' if steam else ''}. You enter the address and slot name in it, or in its own client; Archway has both to copy."})
    return profile


def _repository(link: str) -> str:
    found = re.match(r"https://github\.com/([^/]+/[^/?#]+)", link or "")
    return found.group(1).lower() if found else ""


# --------------------------------------------------------------------------- GitHub
def _get(url: str, limit: int, timeout: float = 30.0) -> bytes:
    try:
        body = roomlib._http_fetch(url, timeout, limit + 1)[0]
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            raise LibraryProblem("GitHub answers no more questions for now. Try again in an hour, or download the .apworld yourself and open it.") from exc
        raise LibraryProblem("That page is not there any more.", "gone") from exc
    except (OSError, ValueError) as exc:
        raise LibraryProblem("GitHub did not answer. Check your connection.") from exc
    if len(body) > limit:
        raise LibraryProblem("That file is too large.")
    return body


def choose(releases: list[dict], link: str, name: str) -> tuple[dict, dict]:
    """(release, its .apworld) for the game called name. LibraryProblem with choices if that is not clear.

    Many authors keep all their games in one place, so the link may hold a search (?q=) or a release."""
    offers = []
    for release in releases:
        for asset in release.get("assets") or []:
            if str(asset.get("name", "")).lower().endswith(".apworld") and not release.get("draft"):
                offers.append((release, asset))
    if not offers:
        raise LibraryProblem("There is no .apworld among those downloads. Open the page, get it by hand, then open it here.", "none")
    pinned = re.search(r"/releases/tag/([^/?#]+)", link)
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query).get("q", [""])[0]
    kinds = {asset["name"].lower() for _release, asset in offers}

    def about(offer: tuple[dict, dict]) -> list[str]:
        return words(" ".join([str(offer[0].get("tag_name", "")), str(offer[0].get("name") or ""), str(offer[1]["name"])]))

    def fits(offer: tuple[dict, dict], wanted: list[str]) -> bool:
        have = about(offer)
        return any(have[start:start + len(wanted)] == wanted and (start + len(wanted) == len(have) or not have[start + len(wanted)].isdigit() or wanted[-1].isdigit())
                   for start in range(len(have) - len(wanted) + 1))
    if len(kinds) > 1:
        initials = {"".join(word if word.isdigit() else word[0] for word in some) for some in (words(name), words(name.split(": ", 1)[-1])) if len(some) > 2}
        tag = [offer for offer in offers if pinned and str(offer[0].get("tag_name", "")).startswith(urllib.parse.unquote(pinned.group(1)))]
        after = words(name.split(": ", 1)[1]) if ": " in name else []
        tries = [tag] if tag else [[offer for offer in offers if wanted and fits(offer, wanted)] for wanted in (words(query), after, words(name), words(name.split(":")[0]))]
        telling = {word for word in words(f"{query} {name}") if len(word) > 4}
        tries.append([offer for offer in offers if telling & set(words(str(offer[1]["name"])))])
        tries.insert(1, [offer for offer in offers if _stem(str(offer[1]["name"])) in initials])                       # mmx.apworld
        narrowed = next((found for found in tries if found), [])
        if not narrowed and not query and len(releases[0].get("assets") or []) and "/releases/latest" in link:
            narrowed = [offer for offer in offers if offer[0] is offers[0][0]]          # one game, whose file was renamed
        final = [offer for offer in narrowed if not _SIDE.search(str(offer[1]["name"]))] or narrowed
        newest = [offer for offer in final if offer[0] is final[0][0]] if final else []
        if len({_stem(offer[1]["name"]) for offer in newest}) != 1:
            every: dict[str, tuple[dict, dict]] = {}
            for release, asset in offers:
                every.setdefault(asset["name"].lower(), (release, asset))
            raise LibraryProblem("Several games are published together there. Which one is it?", "choose",
                                 [{"file": asset["name"], "release": release.get("name") or release.get("tag_name")} for release, asset in every.values()])
        offers = final
    settled = [offer for offer in offers if not offer[0].get("prerelease")]
    return (settled or offers)[0]


def _stem(name: str) -> str:
    return re.sub(r"[-_ ]?v?\d+([._]\d+)+.*$", "", name.lower().removesuffix(".apworld"))


def raw_guides(link: str) -> list[tuple[str, str]]:
    """[(address of the text, address for its links)] of a guide on GitHub."""
    link = link.split("#")[0]
    found = re.match(r"https://github\.com/([^/]+)/([^/]+)/(?:blob|tree|raw)/(.+\.md)$", link)
    if found:
        return [(f"https://raw.githubusercontent.com/{found[1]}/{found[2]}/{found[3]}", link)]
    found = re.match(r"https://github\.com/([^/]+)/([^/]+)/wiki/?([^/]*)$", link)
    if found:
        return [(f"https://raw.githubusercontent.com/wiki/{found[1]}/{found[2]}/{found[3] or 'Home'}.md", link)]
    found = re.match(r"https://github\.com/([^/]+)/([^/?#]+)", link)
    if found:
        return [(f"https://raw.githubusercontent.com/{found[1]}/{found[2]}/HEAD/{name}", f"https://github.com/{found[1]}/{found[2]}/blob/HEAD/{name}") for name in ("README.md", "readme.md")]
    return []


# --------------------------------------------------------------------------- the library
class Library:
    def __init__(self, folder: str, profiles: Any, *, get: Any = _get) -> None:
        self.folder, self.profiles, self.get = folder, profiles, get
        self.catalog: list[dict] = (_data("catalog.json") or {}).get("games", [])
        recipes = _data("recipes.json") or {}
        self.core: dict[str, dict] = recipes.get("games", {})
        self.core_version = recipes.get("archipelago", "main")
        self.own: dict[str, dict] = {}                      # profile id -> what is in its file
        self.checked: dict[str, tuple[float, str]] = {}     # profile id -> when a newer release was looked for, and its name
        by_game = {entry["ap"]: entry for entry in self.catalog if entry.get("ap")}
        for game, facts in self.core.items():
            if not profiles.match(game):
                extra = by_game.get(game, {}).get("links", [])
                profiles.add(recipe(facts, facts["guide"].get("text", ""), self._core_guide(facts), extra, profile_id="core_" + slug(game), source="core"))
        try:
            names = sorted(name for name in os.listdir(folder) if name.endswith(".json"))
        except OSError:
            names = []
        for name in names:
            try:
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    self._keep(json.load(handle))
            except Exception as exc:                        # one damaged file must not keep Archway from starting
                log.warning("could not read %s: %s", name, exc)

    def _core_guide(self, facts: dict) -> str:
        return CORE_SOURCE.format(version=self.core_version, name=facts["guide"].get("name", facts["folder"]))

    def _keep(self, entry: dict) -> None:
        profile = entry["profile"]
        ready = self.profiles.match(profile["ap_games"][0])
        if ready and not self.profiles.get(ready).get("made"):
            entry["ready"] = ready                          # a game with a hand-made profile keeps that
        else:
            for other in [each["id"] for each in self.profiles.all.values() if each.get("made") and each["ap_games"] == profile["ap_games"]]:
                del self.profiles.all[other]                # a newer world than the one that comes with Archipelago
            self.profiles.add(profile)
        self.own[profile["id"]] = entry

    # ------------------------------------------------------------------ what the page lists
    def _profile_for(self, game: str) -> Optional[dict]:
        found = self.profiles.match(game) if game else None
        return self.profiles.get(found) if found else None

    def list(self) -> list[dict]:
        rows, told = [], set()
        by_source = {entry["source"].get("catalog"): entry for entry in self.own.values() if entry["source"].get("catalog")}
        for entry in self.catalog:
            own = by_source.get(entry["name"])
            game = own["profile"]["ap_games"][0] if own else entry.get("ap", "")
            profile = self._profile_for(game)
            told.add(game)
            rows.append({"key": slug(entry["name"]), "name": entry["name"], "stable": entry["stable"], "pick": bool(entry.get("pick")), "state": self._state(profile, own)})
        for game in [*(name for profile in self.profiles.all.values() for name in profile["ap_games"])]:
            if game not in told:
                told.add(game)
                profile = self._profile_for(game)
                own = self.own.get(profile["id"]) if profile else None
                rows.append({"key": slug(game), "name": game, "stable": True, "pick": False, "state": self._state(profile, own)})
        return sorted(rows, key=lambda row: words(row["name"]))

    @staticmethod
    def _state(profile: Optional[dict], own: Optional[dict]) -> str:
        return "ready" if profile and not profile.get("made") else "added" if own else "core" if profile else "listed"

    def find(self, key: str) -> tuple[Optional[dict], Optional[dict], Optional[dict]]:
        """(its line in the catalog, its profile, what is kept of it)"""
        entry = next((each for each in self.catalog if slug(each["name"]) == key), None)
        own = next((each for each in self.own.values() if entry and each["source"].get("catalog") == entry["name"]), None)
        if own is None:
            own = next((each for each in self.own.values() if slug(each["profile"]["ap_games"][0]) == key), None)
        game = own["profile"]["ap_games"][0] if own else (entry or {}).get("ap", "")
        profile = self._profile_for(game)
        if entry is None and profile is None:
            profile = next((each for each in self.profiles.all.values() if each["ap_games"] and slug(each["ap_games"][0]) == key), None)
            if profile and own is None:
                own = next((each for each in self.own.values() if each["profile"]["ap_games"] == profile["ap_games"]), None)
        if entry is None and profile is None and own is None:
            raise LibraryProblem("That game is not in the list.", "gone")
        return entry, profile, own

    def view(self, key: str, ap_dir: str) -> dict:
        entry, profile, own = self.find(key)
        game = profile["ap_games"][0] if profile else (entry or {}).get("ap", "")
        facts = self.core.get(game)
        text, base, page = "", "", ""
        if own:
            text, base = own["guide"]["text"], own["guide"]["base"]
        elif facts and profile and profile.get("made"):
            text, base = facts["guide"].get("text", ""), self._core_guide(facts)
        page = base or next(iter((entry or {}).get("guide", [])), "")
        world = None
        if own:
            installed = self.installed(own["folder"], ap_dir)
            world = {"file": own["folder"] + ".apworld", "version": own["version"], "release": own["source"].get("release", ""), "page": own["source"].get("page", ""),
                     "installed": installed, "same": self._same(own, ap_dir), "newer": self.checked.get(own["profile"]["id"], (0, ""))[1]}
        return {"key": key, "name": (entry or {}).get("name") or game, "game": game, "state": self._state(profile, own), "stable": entry["stable"] if entry else True,
                "note": (entry or {}).get("note", ""), "links": (entry or {}).get("links", []), "can_get": bool(entry and self._sources(entry)),
                "how": (profile or {}).get("how", ""), "profile": profile["id"] if profile else "", "world": world, "guide_page": page, "guide": guide.parse(text, base) if text else []}

    # ------------------------------------------------------------------ getting a game
    @staticmethod
    def _sources(entry: dict) -> list[str]:
        """The pages that may have the world file, the likeliest first."""
        found = [(name, link) for name, link in entry["links"] if _repository(link) and "/pull/" not in link and not re.search(r"poptracker|tracker|injector|extension|dev branch|old github|game info|org\b", name, re.I)]
        return [link for _name, link in sorted(found, key=lambda each: not re.search("apworld", each[0], re.I))]

    def get_listed(self, key: str, file: str = "") -> dict:
        """Get a listed game's newest world file and guide, and work out its setup."""
        entry, _profile, own = self.find(key)
        links = self._sources(entry) if entry else [own["source"]["link"]] if own and own["source"].get("link") else []
        if not links:
            raise LibraryProblem("The list has no download for this game. If you have its .apworld, open that.", "none")
        problem: Optional[LibraryProblem] = None
        for link in links:
            try:
                return self.get_link(link, entry, file or (own or {}).get("source", {}).get("asset", ""))
            except LibraryProblem as exc:
                if exc.code not in ("none", "gone"):
                    raise
                problem = problem or exc
        assert problem is not None
        raise problem

    def newest(self, link: str, name: str, file: str = "") -> tuple[dict, dict]:
        repository = re.match(r"https://github\.com/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+)", link)
        if not repository:
            raise LibraryProblem("Paste the address of a page on github.com.", "input")
        releases: list[dict] = []
        for page in range(1, 5):
            try:
                more = json.loads(self.get(f"https://api.github.com/repos/{repository.group(1).removesuffix('.git')}/releases?per_page=100&page={page}", 24 * 1024 * 1024))
            except ValueError as exc:
                raise LibraryProblem("GitHub gave an answer that could not be read.") from exc
            releases += more
            some = [{**release, "assets": [asset for asset in release.get("assets") or [] if _stem(str(asset.get("name"))) == _stem(file)]} for release in releases] if file else []
            try:
                return choose(some if any(release["assets"] for release in some) else releases, link, name)
            except LibraryProblem:
                if len(more) < 100 or page == 4:            # an older release may have it
                    raise
        raise AssertionError

    def fetch(self, link: str, name: str, file: str) -> str:
        """The newest release of one file, for something that is not a game. Returns where it was put."""
        _release, asset = self.newest(link, name, file)
        path = os.path.join(self.folder, "worlds", ".new-" + file)
        self._download(asset, path)
        return path

    def _download(self, asset: dict, path: str) -> None:
        address = str(asset.get("browser_download_url", ""))
        if not address.startswith("https://github.com/"):
            raise LibraryProblem("That download is not on GitHub.")
        content = self.get(address, MAX_WORLD, 120.0)
        digest = str(asset.get("digest") or "")
        if digest.startswith("sha256:") and hashlib.sha256(content).hexdigest() != digest[7:]:
            raise LibraryProblem("The download was damaged. Try again.")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(content)

    def get_link(self, link: str, entry: Optional[dict] = None, file: str = "") -> dict:
        release, asset = self.newest(link, entry["name"] if entry else "", file)
        temp = os.path.join(self.folder, "worlds", ".new.apworld")
        self._download(asset, temp)
        try:
            return self.take(temp, entry, {"link": link, "asset": asset["name"], "release": str(release.get("name") or release.get("tag_name") or ""), "tag": str(release.get("tag_name") or ""), "page": str(release.get("html_url") or "")})
        finally:
            if os.path.exists(temp):
                os.unlink(temp)

    def take(self, path: str, entry: Optional[dict] = None, source: Optional[dict] = None) -> dict:
        """Work a world file out and keep it. The file is copied, never run."""
        try:
            facts = worldfile.about(path)
        except worldfile.WorldProblem as exc:
            raise LibraryProblem(str(exc), "file") from exc
        entry = entry or next((each for each in self.catalog if each.get("ap") == facts["game"]), None) or next((each for each in self.catalog if words(each["name"]) == words(facts["game"])), None)
        text, base = self._guide(entry, facts, (source or {}).get("link", ""))
        profile = recipe(facts, text, base, (entry or {}).get("links", []), profile_id="own_" + slug(facts["game"]))
        world = os.path.join(self.folder, "worlds", facts["folder"] + ".apworld")
        os.makedirs(os.path.dirname(world), exist_ok=True)
        if os.path.normcase(os.path.abspath(path)) != os.path.normcase(os.path.abspath(world)):
            shutil.copyfile(path, world + ".part")
            os.replace(world + ".part", world)
        kept = {"profile": profile, "folder": facts["folder"], "version": facts["version"], "guide": {"text": text, "base": base},
                "source": {**(source or {}), **({"catalog": entry["name"]} if entry else {})}}
        with open(os.path.join(self.folder, profile["id"] + ".json"), "w", encoding="utf-8", newline="\n") as handle:
            json.dump(kept, handle, ensure_ascii=False, indent=1)
        self._keep(kept)
        self.checked[profile["id"]] = (time.time(), "")
        return {"key": slug(entry["name"]) if entry else slug(facts["game"]), "game": facts["game"], "file": world}

    def _guide(self, entry: Optional[dict], facts: dict, link: str) -> tuple[str, str]:
        """The guide that says most: the one the list names, the world's own, or the front page of its repository."""
        found = []
        for address in (entry or {}).get("guide", []):
            found += self._read_guide(address)
        home = re.match(r"https://github\.com/[^/]+/[^/?#]+", link)
        for name, text in facts["guides"].items():
            found.append((text, f"{home.group()}/blob/HEAD/worlds/{name}" if home else ""))
        if not any(guide.requirements(guide.parse(*each))[2] for each in found) and home and not re.search(r"/Archipelago[^/]*$", home.group(), re.I):
            found += self._read_guide(home.group())
        best = [each for each in found if len(each[0]) > 300] or found
        return next((each for each in best if guide.requirements(guide.parse(*each))[2]), None) or next(iter(best), ("", ""))

    def _read_guide(self, address: str) -> list[tuple[str, str]]:
        for text, base in raw_guides(address):
            try:
                found = self.get(text, MAX_GUIDE).decode("utf-8-sig", "replace")
                return [] if "Archipelago provides a generic framework" in found else [(found, base)]          # a copy of Archipelago's own
            except LibraryProblem:
                continue
        return []

    def look_for_newer(self, key: str, every: float = 0.0) -> str:
        """The name of a newer release than the one kept, "" if there is none."""
        _entry, _profile, own = self.find(key)
        if not own or not own["source"].get("link"):
            return ""
        name = own["profile"]["id"]
        if every and time.time() - self.checked.get(name, (0.0, ""))[0] < every:
            return self.checked[name][1]
        release, _asset = self.newest(own["source"]["link"], own["source"].get("catalog", ""), own["source"].get("asset", ""))
        newer = "" if release.get("tag_name") == own["source"].get("tag") else str(release.get("name") or release.get("tag_name") or "")
        self.checked[name] = (time.time(), newer)
        return newer

    def remove(self, key: str) -> None:
        _entry, _profile, own = self.find(key)
        if not own:
            return
        name = own["profile"]["id"]
        os.unlink(os.path.join(self.folder, name + ".json"))
        world = os.path.join(self.folder, "worlds", own["folder"] + ".apworld")
        if os.path.isfile(world):
            os.unlink(world)
        self.own.pop(name)
        self.profiles.all.pop(name, None)
        game = own["profile"]["ap_games"][0]
        facts = self.core.get(game)
        if facts and not self.profiles.match(game):
            self.profiles.add(recipe(facts, facts["guide"].get("text", ""), self._core_guide(facts), [], profile_id="core_" + slug(game), source="core"))

    # ------------------------------------------------------------------ into Archipelago
    @staticmethod
    def installed(folder: str, ap_dir: str) -> Optional[str]:
        """The version in Archipelago's custom_worlds, "" if it does not say, None if there is none."""
        path = os.path.join(ap_dir, "custom_worlds", folder + ".apworld") if ap_dir else ""
        return world_version(path) if path and os.path.isfile(path) else None

    def _same(self, own: dict, ap_dir: str) -> bool:
        mine, there = os.path.join(self.folder, "worlds", own["folder"] + ".apworld"), os.path.join(ap_dir or "", "custom_worlds", own["folder"] + ".apworld")
        try:
            if os.path.getsize(mine) != os.path.getsize(there):
                return False
            with open(mine, "rb") as a, open(there, "rb") as b:
                return hashlib.sha256(a.read()).digest() == hashlib.sha256(b.read()).digest()
        except OSError:
            return False

    def install(self, own: dict, ap_dir: str, replace: bool = False) -> str:
        """Put the world file in Archipelago. One that is there already is only replaced if asked to, and kept."""
        if not ap_dir or not os.path.isdir(ap_dir):
            raise LibraryProblem("Archway does not know where Archipelago is. Choose its folder under Settings.", "setup")
        target = os.path.join(ap_dir, "custom_worlds", own["folder"] + ".apworld")
        mine = os.path.join(self.folder, "worlds", own["folder"] + ".apworld")
        if not os.path.isfile(mine):
            raise LibraryProblem("The world file is gone. Get the game again.", "gone")
        if self._same(own, ap_dir):
            return target
        if os.path.exists(target):
            if not replace:
                old = self.installed(own["folder"], ap_dir)
                raise LibraryProblem(f"Archipelago already has {'version ' + old if old else 'another version'} of this world. Replace it with {'version ' + own['version'] if own['version'] else 'this one'}? "
                                     "If you are in the middle of a multiworld with this game, keep the old one until it is over.", "exists")
            keep = os.path.join(self.folder, "replaced")
            os.makedirs(keep, exist_ok=True)
            shutil.copy2(target, os.path.join(keep, f"{own['folder']}-{time.strftime('%Y%m%d-%H%M%S')}.apworld"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(mine, target + ".part")
        os.replace(target + ".part", target)
        return target
