"""Downloads and installs what a setup list names: PopTracker, its packs, mod loaders, mods and a game's own client.

It gets a file only from the page the setup item links to (a GitHub release, a GitHub repository, a Thunderstore package),
looks inside, and puts it where files of that kind belong:

    pack      a zip with PopTracker's manifest.json     the packs folder next to poptracker.exe
    root      a mod that brings its loader              the game's folder
    bepinex   the loader itself, or a plugin for it     the game's folder, or BepInEx/plugins in it
    melon     the same for MelonLoader                  the game's folder, or Mods in it
    folder    a mod of Noita or Sonic Adventure         mods in the game's folder
    everest   a mod of Celeste                          Mods in the game's folder, still zipped
    program   anything else with a program in it        archway-programs/, away from the game

What it does not recognise it leaves alone, and says so. Nothing that was downloaded is ever run.
A setup item may say more under "install": {"to": "Mods"} names a folder in the game, {"kind": "smapi"} is Stardew
Valley's loader, and {"source": true} takes the repository itself.

Every file is noted in archway-programs/installed.json, and one that was there before is kept, so all of it can be taken out.
"""
from __future__ import annotations

import glob
import hashlib
import io
import json
import logging
import os
import re
import shutil
import struct
import time
import urllib.parse
import zipfile
from typing import Any, Callable, Optional

from . import patches
from .library import LibraryProblem, _get, _repository, words

log = logging.getLogger("archway")
LARGEST = 512 * 1024 * 1024
UNPACKED = 4 * 1024 * 1024 * 1024
POPTRACKER = "https://github.com/black-sliver/PopTracker/releases/latest"
BEPINEX = "https://github.com/BepInEx/BepInEx/releases"
OTHER_SYSTEMS = re.compile(r"linux|mac(os)?[-_. \d]|osx|darwin|ubuntu|appimage|android|html5|arm64|aarch64|flatpak|[-_.]wii|switch|everdrive|source|debug|symbols|patcher_|netlauncher|[-_]unix|steam ?deck|yaml", re.I)
NOT_MODS = re.compile(r"emulat|bizhawk|dolphin|snes9x|retroarch|pcsx2|duckstation|cemu|\bsni\b|hardware or software|capable of|universal tracker|ap ?world|\br2modman|mod manager|save.?installer|xdelta|player models|\byaml|\.apdsr", re.I)
TOOLS = re.compile(r"install|setup|patch|generat|import|curl|convert|tracker", re.I)
NO_PROGRAM = re.compile(r"createdump|unins|crash|updater|unitycrashhandler|vc_?redist|dotnet", re.I)
PAPERS = re.compile(r"(^|/)(readme|license|changelog|changes|credits|copying|contributing|icon|manifest)[^/]*$|\.(md|txt|png|pdf|yaml|gitignore|editorconfig)$", re.I)


def _problem(text: str, code: str = "install", choices: Optional[list] = None) -> LibraryProblem:
    return LibraryProblem(text, code, choices)


# --------------------------------------------------------------------------- what can be installed
def _thunderstore(link: str) -> Optional[tuple[str, str]]:
    found = re.match(r"https://(?:[\w-]+\.)?thunderstore\.io/(?:c/[\w-]+/p|package)/([\w.-]+)/([\w.-]+)/?(?:[?#].*)?$", link or "")
    return (found[1], found[2]) if found and found[1] not in ("download", "ebkr") else None


def source(item: dict) -> tuple[str, str]:
    """(kind, link) of what Archway can try to get for a setup item; ("", "") if it is the player's to do."""
    check = item.get("check") or {}
    if item["id"] == "poptracker" or check.get("tool") == "poptracker":
        return "poptracker", POPTRACKER
    if item.get("action") or item["id"] in ("archipelago", "world", "patch") or {"steam", "host", "setting", "world", "archipelago"} & set(check):
        return "", ""
    links = [str(link) for link in [item.get("link"), *(link for _name, link in item.get("links") or [])] if link]
    usable = [link for link in links if _thunderstore(link) or _repository(link) and "/pull/" not in link and _repository(link) != "archipelagomw/archipelago"]
    told = item.get("install", {})
    if told is False:                                          # the game has its own way, which is easier
        return "", ""
    if told:
        return (told.get("kind", "mod"), str(told.get("link") or next(iter(usable), ""))) if told.get("link") or usable else ("", "")
    if not usable:
        return "", ""
    label = item["label"]
    tracker = [link for link in usable if _repository(link) != "black-sliver/poptracker"]
    if item["id"] == "pack" or re.search(r"track", label, re.I) and not re.search(r"universal tracker", label, re.I):
        return ("pack", tracker[0]) if tracker else ("", "")
    link = usable[0]
    fork = re.match(r"[^/]+/archipelago(-.+)?$", _repository(link))                    # most of them have only the world file
    if fork and not (fork[1] and re.search(r"\b(mod|client|plugin)\b", label, re.I)) or NOT_MODS.search(label) or NOT_MODS.search(_repository(link)):
        return "", ""
    return "mod", link


# --------------------------------------------------------------------------- choosing the download
def _fits(name: str, bits: int) -> bool:
    low = name.lower()
    if OTHER_SYSTEMS.search(low) or not low.endswith((".zip", ".dll")):
        return False
    return not (re.search(r"x86(?!_64)|win32|[-_]386", low) and bits == 64 or re.search(r"x64|x86_64|win64|amd64", low) and bits == 32)


def _narrow(assets: list[dict], bits: int) -> list[dict]:
    fitting = [each for each in assets if _fits(str(each.get("name", "")), bits)] or [each for each in assets if _fits(str(each.get("name", "")), 0)]
    for better in (lambda name: name.endswith(".zip"), lambda name: re.search(r"win|x64", name), lambda name: not re.search(r"old|legacy|example|sprite|installer|double", name)):
        some = [each for each in fitting if better(each["name"].lower())]
        fitting = some or fitting
    return fitting


# --------------------------------------------------------------------------- the game's folder
def game_bits(folder: str) -> int:
    """64 or 32, from the game's program."""
    programs = glob.glob(os.path.join(glob.escape(folder), "*.exe"))
    unity = [os.path.splitext(data[:-5])[0] + ".exe" for data in glob.glob(os.path.join(glob.escape(folder), "*_Data"))]
    for path in [os.path.join(folder, "UnityPlayer.dll"), *(path for path in unity if os.path.isfile(path)), *programs]:
        try:
            with open(path, "rb") as handle:
                head = handle.read(4096)
            start = struct.unpack_from("<I", head, 0x3C)[0]
            machine = struct.unpack_from("<H", head, start + 4)[0]
            return 32 if machine == 0x14C else 64
        except (OSError, struct.error):
            continue
    return 64


def _unity(folder: str) -> str:
    """ "mono", "il2cpp", or "" for a game that is not made with Unity."""
    if os.path.isfile(os.path.join(folder, "GameAssembly.dll")):
        return "il2cpp"
    return "mono" if glob.glob(os.path.join(glob.escape(folder), "*_Data", "Managed")) else ""


def _has_bepinex(folder: str) -> bool:
    return bool(glob.glob(os.path.join(glob.escape(folder), "BepInEx", "core", "BepInEx*.dll")))


def _has_melon(folder: str) -> bool:
    return os.path.isdir(os.path.join(folder, "MelonLoader"))


# --------------------------------------------------------------------------- what is in a zip
class Zip:
    def __init__(self, content: bytes) -> None:
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(content))
        except zipfile.BadZipFile as exc:
            raise _problem("The download is not a zip, or it is damaged.") from exc
        self.entries = {info.filename.replace("\\", "/"): info for info in self.zip.infolist() if not info.is_dir()}
        if sum(info.file_size for info in self.entries.values()) > UNPACKED:
            raise _problem("The download is too large to unpack.")
        for name in self.entries:
            if name.startswith("/") or ":" in name or ".." in name.split("/"):
                raise _problem("The download has files with unsafe names, so Archway did not unpack it.")
        self.names = [name for name in self.entries if not re.search(r"(^|/)(\.git|__MACOSX)/", name)]

    def read(self, name: str) -> bytes:
        return self.zip.read(self.entries[name])

    def root(self) -> str:
        """The one folder everything is in, "x/", or ""."""
        tops = {name.split("/")[0] for name in self.names}
        one = tops.pop() if len(tops) == 1 and all("/" in name for name in self.names) else ""
        return one + "/" if one and one.lower() not in ("bepinex", "plugins", "patchers", "mods", "userlibs", "melonloader") else ""

    def under(self, prefix: str) -> list[tuple[str, str]]:
        return [(name, name[len(prefix):]) for name in self.names if name.startswith(prefix)]

    def manifest(self) -> Optional[dict]:
        """PopTracker's description of a pack."""
        name = next((name for name in ("manifest.json", self.root() + "manifest.json") if name in self.entries), "")
        try:
            # PopTracker allows comments and a comma too many
            text = re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', lambda found: found[1] or "", self.read(name).decode("utf-8-sig", "replace"), flags=re.S) if name else "null"
            found = json.loads(re.sub(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])', lambda found: found[1] or "", text), strict=False)
        except ValueError:
            return None
        return found if isinstance(found, dict) and found.get("package_uid") else None


def _mod_of(content: bytes) -> str:
    """Which loader a mod's .dll is made for."""
    if b"BSJB" not in content:
        return ""
    if b"MelonInfoAttribute" in content or b"MelonMod" in content:
        return "melon"
    if b"BepInPlugin" in content:
        return "bepinex6" if b"BepInEx.Core" in content or b"BepInEx.Unity" in content or b"BepInEx.IL2CPP" in content else "bepinex"
    return ""


def layout(archive: Zip, name: str) -> tuple[str, str, list[tuple[str, str]]]:
    """(kind, folder in the game, [(name in the zip, name in that folder)])"""
    root = archive.root()
    for prefix in dict.fromkeys((root, "")):
        inside = archive.under(prefix)
        tops = {name.split("/")[0].lower() for _full, name in inside if "/" in name}
        files = {name.lower() for _full, name in inside if "/" not in name}
        if "bepinex" in tops or "melonloader" in tops and files & {"version.dll", "winmm.dll", "winhttp.dll"}:
            return "root", "", inside
    if any("/bepinex/core/" in each.lower() for each in archive.names) or any(each.lower().endswith("installer.exe") for each in archive.names):
        return "program", "", archive.under(root)               # an installer that carries the loader along
    top = {short.lower() for _full, short in archive.under(root)}
    if {"mod.xml", "init.lua"} <= top or root and {"mod.ini"} <= top:                                              # Noita; Sonic Adventure
        return "folder", f"mods/{root.rstrip('/') or os.path.splitext(name)[0]}", archive.under(root)
    dlls = {each: _mod_of(archive.read(each)) for each in archive.names if each.lower().endswith(".dll") and archive.entries[each].file_size < 64 * 1024 * 1024}
    kinds = {kind for kind in dlls.values() if kind}
    if kinds and not [each for each in archive.names if each.lower().endswith(".exe")]:
        main = next(each for each, kind in dlls.items() if kind)
        inside = archive.under(root)
        tops = {short.split("/")[0].lower() for _full, short in inside if "/" in short}
        if "melon" in kinds:
            if tops & {"mods", "userlibs"}:
                return "melon", "", inside
            base = os.path.dirname(main) + "/" if "/" in main else ""
            return "melon", "Mods", [(full, short) for full, short in archive.under(base) if not PAPERS.search(short)]
        kind = "bepinex6" if "bepinex6" in kinds else "bepinex"
        if tops & {"plugins", "patchers"}:
            if tops - {"plugins", "patchers", "config", "core", "monomod"}:
                return "", "", []                              # plugins for a loader with folders of its own
            return kind, "BepInEx", [(full, short) for full, short in inside if "/" in short]
        return kind, f"BepInEx/plugins/{patches.safe_name(root.rstrip('/') or os.path.splitext(name)[0], 'mod')}", inside
    if any(each.lower().endswith(".exe") and not NO_PROGRAM.search(each.split("/")[-1]) for each in archive.names):
        return "program", "", archive.under(root)
    return "", "", []


# --------------------------------------------------------------------------- putting files in place
class Placer:
    """Writes files and remembers what was there, so that a failure or a change of mind leaves nothing behind."""

    def __init__(self, keep: str) -> None:
        self.keep, self.files = keep, []                       # [{"path", "sha", "old"}]
        self.folders: list[str] = []

    def put(self, folder: str, name: str, content: bytes) -> str:
        path = os.path.normpath(os.path.join(folder, *name.split("/")))
        if os.path.commonpath([os.path.abspath(folder), os.path.abspath(path)]) != os.path.abspath(folder):
            raise _problem("The download has files with unsafe names, so Archway did not unpack it.")
        missing, parent = [], os.path.dirname(path)
        while parent and not os.path.isdir(parent):
            missing.append(parent)
            parent = os.path.dirname(parent)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.folders += reversed(missing)
        old = ""
        if os.path.exists(path):
            with open(path, "rb") as handle:
                if handle.read() == content:
                    return path                                # the same already: not ours to take out later
            os.makedirs(self.keep, exist_ok=True)
            old = os.path.join(self.keep, f"{len(self.files)}-{os.path.basename(path)}")
            shutil.copy2(path, old)
        with open(path + ".archway-new", "wb") as handle:
            handle.write(content)
        try:
            os.replace(path + ".archway-new", path)
        except OSError:
            os.unlink(path + ".archway-new")
            raise
        self.files.append({"path": path, "sha": hashlib.sha256(content).hexdigest(), "old": old})
        return path

    def undo(self) -> None:
        take_out({"files": self.files, "folders": self.folders, "keep": self.keep})


def take_out(record: dict) -> int:
    """Remove what was installed and put back what was there. Files changed since then are left; returns how many."""
    left = 0
    for each in reversed(record["files"]):
        path = each["path"]
        try:
            with open(path, "rb") as handle:
                same = hashlib.sha256(handle.read()).hexdigest() == each["sha"]
        except FileNotFoundError:
            same = True
        if not same:
            left += 1
        elif each["old"] and os.path.isfile(each["old"]):
            os.replace(each["old"], path)
        elif os.path.exists(path):
            os.unlink(path)
    for folder in reversed(record["folders"]):
        try:
            os.rmdir(folder)
        except OSError:
            pass                                               # something else is in it
    if not left and record.get("keep"):
        shutil.rmtree(record["keep"], ignore_errors=True)
    return left


# --------------------------------------------------------------------------- installing
class Installs:
    def __init__(self, folder: str, *, get: Callable[..., bytes] = _get) -> None:
        self.folder, self.get = folder, get
        self.records: dict[str, dict] = {}
        try:
            with open(os.path.join(folder, "installed.json"), encoding="utf-8") as handle:
                self.records = {key: value for key, value in json.load(handle).items() if isinstance(value.get("files"), list)}
        except (OSError, ValueError, AttributeError):
            pass

    def _save(self) -> None:
        os.makedirs(self.folder, exist_ok=True)
        path = os.path.join(self.folder, "installed.json")
        with open(path + ".new", "w", encoding="utf-8", newline="\n") as handle:
            json.dump(self.records, handle, ensure_ascii=False, indent=1)
        os.replace(path + ".new", path)

    def record(self, profile_id: str, item_id: str) -> Optional[dict]:
        """What Archway installed for this item, if it is still there."""
        found = self.records.get(f"{profile_id}/{item_id}")
        return found if found and all(os.path.exists(each["path"]) for each in found["files"][:1]) else None

    def trackers(self) -> dict[str, dict]:
        """{profile id: how to open the pack installed for it}"""
        return {key.split("/")[0]: {"kind": "poptracker", "pack": each["pack"], "variant": each["variant"], "window_title": f"PopTracker - {each['title']}" if each.get("title") else ""}
                for key, each in self.records.items() if each.get("pack")}

    def within(self, path: str) -> bool:
        return os.path.normcase(os.path.abspath(path)).startswith(os.path.normcase(os.path.abspath(self.folder)) + os.sep)

    # ------------------------------------------------------------------ getting files
    def _json(self, address: str) -> Any:
        try:
            return json.loads(self.get(address, 24 * 1024 * 1024))
        except ValueError as exc:
            raise _problem("The site gave an answer that could not be read.") from exc

    def _releases(self, link: str) -> list[dict]:
        repository = re.match(r"https://github\.com/([^/]+/[^/?#]+)", link)
        assert repository
        name = repository[1].removesuffix(".git")
        tag = re.search(r"/releases/(?:tag|download)/([^/?#]+)", link)
        if tag:
            return [self._json(f"https://api.github.com/repos/{name}/releases/tags/{tag[1]}")]
        found = [each for each in self._json(f"https://api.github.com/repos/{name}/releases?per_page=40") if not each.get("draft")]
        query = words(urllib.parse.parse_qs(urllib.parse.urlsplit(link).query).get("q", [""])[0].replace("tag:", ""))
        if query:
            found = [each for each in found if set(query) <= set(words(f"{each.get('tag_name')} {each.get('name') or ''}"))] or found
        return sorted(found, key=lambda each: bool(each.get("prerelease")))

    def _download(self, asset: dict) -> bytes:
        address = str(asset.get("browser_download_url", ""))
        if not address.startswith("https://github.com/"):
            raise _problem("That download is not on GitHub.")
        content = self.get(address, LARGEST, 300.0)
        digest = str(asset.get("digest") or "")
        if digest.startswith("sha256:") and hashlib.sha256(content).hexdigest() != digest[7:]:
            raise _problem("The download was damaged. Try again.")
        return content

    def _asset(self, link: str, bits: int, file: str = "", only: str = "") -> tuple[dict, dict]:
        """(release, asset) to take from a page of releases. only is a pattern its name must have."""
        exact = file or urllib.parse.unquote((re.search(r"/releases/(?:latest/download|download/[^/]+)/([^/?#]+)", link) or ["", ""])[1])
        for release in self._releases(link):
            assets = release.get("assets") or []
            named = [each for each in assets if each.get("name") == exact]
            found = named or ([each for each in assets if re.search(only, each["name"], re.I)] if only else _narrow(assets, bits))
            if len(found) > 1:
                raise _problem("There are several downloads on that page. Which one is it?", "choose", [{"file": each["name"], "release": release.get("name") or release.get("tag_name")} for each in found])
            if found:
                return release, found[0]
            if not only and any(re.search(r"\.(exe|msi|7z|rar|pak)$", each["name"], re.I) and not OTHER_SYSTEMS.search(each["name"]) for each in assets):
                break                                          # the newest comes in a way that is the player's to do; an older one will not fit
        raise _problem("That page has no download that Archway can install. Open it and follow the guide.", "none")

    # ------------------------------------------------------------------ installing one item
    def install(self, profile: dict, item: dict, game: str, poptracker: str, file: str = "") -> dict:
        """Install what the item names. game is the game's folder, "" if not known. Returns the record."""
        kind, link = source(item)
        if not kind:
            raise _problem("Archway cannot install this by itself. Open its page and follow the guide.", "none")
        key = f"{profile['id']}/{item['id']}"
        if self.record(profile["id"], item["id"]):
            raise _problem("Archway installed this already. Take it out first to install it anew.", "exists")
        placer = Placer(os.path.join(self.folder, "before", f"{patches.safe_name(key.replace('/', '-'), 'item')}-{int(time.time())}"))
        try:
            if kind == "poptracker":
                record = self._poptracker(placer)
            elif kind == "pack":
                if not poptracker:
                    raise _problem("PopTracker is needed first.", "poptracker")
                record = self._pack(placer, link, os.path.dirname(poptracker), file)
            elif kind == "smapi":
                record = self._smapi(placer, self._game(game))
            elif _thunderstore(link):
                record = self._package(placer, link, self._game(game))
            else:
                record = self._mod(placer, link, game, item.get("install") or {}, file)
        except PermissionError as exc:
            placer.undo()
            raise _problem(f"Windows did not let Archway write {os.path.basename(exc.filename or 'a file')}. Close the game and PopTracker, then try again.") from exc
        except BaseException:
            placer.undo()
            raise
        if not placer.files:
            raise _problem("Those files are there already.")
        record.update({"files": placer.files, "folders": placer.folders, "keep": placer.keep, "time": int(time.time()), "link": link})
        self.records[key] = record
        self._save()
        log.info("installed %s: %s %s, %d files", key, record["kind"], record["version"], len(placer.files))
        return record

    def remove(self, profile_id: str, item_id: str) -> int:
        record = self.records.get(f"{profile_id}/{item_id}")
        if not record:
            return 0
        try:
            left = take_out(record)
        except PermissionError as exc:
            raise _problem("A file is in use. Close the game and PopTracker, then try again.") from exc
        del self.records[f"{profile_id}/{item_id}"]
        self._save()
        return left

    @staticmethod
    def _game(game: str) -> str:
        if not game:
            raise _problem("Archway has to know where the game is first. Install it, or choose its program in this list.", "game")
        return game

    @staticmethod
    def _unpack(placer: Placer, archive: Zip, files: list[tuple[str, str]], target: str) -> list[str]:
        return [placer.put(target, short, archive.read(full)) for full, short in files]

    @staticmethod
    def _version(release: dict) -> str:
        return str(release.get("tag_name") or "")

    def _poptracker(self, placer: Placer) -> dict:
        release, asset = self._asset(POPTRACKER, 64, only=r"win64\.zip$")
        archive = Zip(self._download(asset))
        paths = self._unpack(placer, archive, archive.under(archive.root()), os.path.join(self.folder, "poptracker"))
        exe = next((path for path in paths if os.path.basename(path).lower() == "poptracker.exe"), "")
        if not exe:
            raise _problem("There is no poptracker.exe in that download.")
        return {"kind": "poptracker", "version": self._version(release), "exes": [exe]}

    def _pack(self, placer: Placer, link: str, home: str, file: str) -> dict:
        found, several = None, None
        try:
            release, asset = self._asset(link, 64, file)
            found = (asset["name"], self._version(release), self._download(asset))
        except LibraryProblem as exc:
            if exc.code == "choose":
                several = exc
            elif exc.code not in ("none", "gone"):
                raise
        manifest = Zip(found[2]).manifest() if found and found[0].lower().endswith(".zip") else None
        if several and not manifest:
            raise several
        if not manifest:                                       # no release, or one without the pack: the repository is the pack
            owner, name = re.match(r"https://github\.com/([^/]+)/([^/?#]+)", link).groups()     # type: ignore[union-attr]
            name = name.removesuffix(".git")
            branch = (re.search(r"/tree/([^/?#]+)", link) or ["", "HEAD"])[1]
            found = (f"{name}.zip", "", self.get(f"https://codeload.github.com/{owner}/{name}/zip/{branch}", LARGEST, 300.0))
            manifest = Zip(found[2]).manifest()
        if not manifest or not found:
            raise _problem("There is no PopTracker pack on that page.", "none")
        variants = manifest.get("variants") if isinstance(manifest.get("variants"), dict) else {}
        flagged = [name for name, each in variants.items() if isinstance(each, dict) and "ap" in (each.get("flags") or [])]
        placer.put(os.path.join(home, "packs"), patches.safe_name(found[0], "pack.zip"), found[2])
        return {"kind": "pack", "version": str(manifest.get("package_version") or found[1]), "pack": str(manifest["package_uid"]),
                "variant": next((name for name in flagged if not re.search(r"item", name, re.I)), next(iter(flagged or variants), "")), "title": str(manifest.get("game_name") or manifest.get("name") or "")}

    def _loader(self, placer: Placer, game: str, link: str) -> str:
        """BepInEx for this game: the version the link names, else the newest finished one."""
        engine, bits = _unity(game), game_bits(game)
        if not engine:
            raise _problem("BepInEx is for games made with Unity, and this folder does not look like one.")
        six = "/v6" in link
        if engine == "il2cpp" and not six:
            raise _problem("This game needs a special version of BepInEx. Follow the guide for that one.")
        kind = ("IL2CPP" if engine == "il2cpp" else "Mono") if six else ""
        wanted = rf"^BepInEx[_-]Unity\.?{kind}[_-](win-)?x{'64' if bits == 64 else '86'}[_-]" if six else rf"^BepInEx_(win_)?x{'64' if bits == 64 else '86'}_5"
        release, asset = self._asset(link, bits, only=wanted)
        archive = Zip(self._download(asset))
        self._unpack(placer, archive, archive.under(""), game)
        return self._version(release)

    def _mod(self, placer: Placer, link: str, game: str, told: dict, file: str) -> dict:
        owner = _repository(link)
        if owner == "bepinex/bepinex":
            return {"kind": "bepinex", "version": self._loader(placer, self._game(game), link)}
        bits = game_bits(game) if game else 64
        if owner == "lavagang/melonloader":
            release, asset = self._asset(link, bits, only=rf"^MelonLoader\.x{'64' if bits == 64 else '86'}\.zip$")
            archive = Zip(self._download(asset))
            self._unpack(placer, archive, archive.under(""), self._game(game))
            return {"kind": "melon", "version": self._version(release)}
        if told.get("source"):
            content, name, version = self.get(f"https://codeload.github.com/{owner}/zip/HEAD", LARGEST, 300.0), owner.split("/")[1] + ".zip", ""
        else:
            release, asset = self._asset(link, bits, file)
            content, name, version = self._download(asset), str(asset["name"]), self._version(release)
        if name.lower().endswith(".dll"):
            loader = _mod_of(content)
            if not loader:
                raise _problem("Archway cannot tell where that file belongs, so nothing was changed. Open the page and follow the guide.", "unknown")
            self._need(placer, loader, self._game(game))
            placer.put(os.path.join(game, "Mods" if loader == "melon" else "BepInEx/plugins"), patches.safe_name(name, "mod.dll"), content)
            return {"kind": loader, "version": version}
        archive = Zip(content)
        if told.get("source") or "to" in told:
            files = archive.under(archive.root() if told.get("source") else "")
            self._unpack(placer, archive, files, os.path.join(self._game(game), *str(told.get("to", "")).split("/")))
            return {"kind": "root", "version": version}
        if any(each.lower() in ("everest.yaml", "everest.yml") for each in archive.names):
            placer.put(os.path.join(self._game(game), "Mods"), patches.safe_name(name, "mod.zip"), content)      # Celeste's loader reads the zip itself
            return {"kind": "everest", "version": version}
        kind, place, files = layout(archive, name)
        if not kind:
            raise _problem("Archway cannot tell where those files belong, so nothing was changed. Open the page and follow the guide.", "unknown")
        if kind == "program":
            home = os.path.join(self.folder, patches.safe_name(owner.replace("/", "-"), "program"))
            paths = self._unpack(placer, archive, files, home)
            exes = sorted((path for path in paths if path.lower().endswith(".exe") and not NO_PROGRAM.search(os.path.basename(path))), key=lambda path: (path.count(os.sep), -os.path.getsize(path)))
            return {"kind": "program", "version": version, "exes": exes[:6], "folder": home}
        self._game(game)
        if kind not in ("root", "folder"):
            self._need(placer, kind, game)
        self._unpack(placer, archive, files, os.path.join(game, *place.split("/")) if place else game)
        return {"kind": kind, "version": version}

    def _need(self, placer: Placer, kind: str, game: str) -> None:
        """A mod is no use without its loader: see that it is there."""
        if kind == "melon":
            if not _has_melon(game):
                raise _problem("This mod needs MelonLoader in the game first.", "loader")
        elif not _has_bepinex(game):
            if kind == "bepinex6":
                raise _problem("This mod needs BepInEx 6 in the game first.", "loader")
            self._loader(placer, game, BEPINEX)

    def _smapi(self, placer: Placer, game: str) -> dict:
        """What SMAPI's installer does, by its own instructions for installing it by hand."""
        release, asset = self._asset("https://github.com/Pathoschild/SMAPI/releases/latest", 64, only=r"^SMAPI-[\d.]+-installer\.zip$")
        outer = Zip(self._download(asset))
        inner = next((name for name in outer.names if name.endswith("internal/windows/install.dat")), "")
        settings = os.path.join(game, "Stardew Valley.deps.json")
        if not inner or not os.path.isfile(settings):
            raise _problem("SMAPI or the game is not laid out as expected. Use SMAPI's own installer.")
        archive = Zip(outer.read(inner))
        self._unpack(placer, archive, archive.under(""), game)
        with open(settings, "rb") as handle:
            placer.put(game, "StardewModdingAPI.deps.json", handle.read())
        return {"kind": "smapi", "version": self._version(release)}

    # ------------------------------------------------------------------ Thunderstore
    def _package(self, placer: Placer, link: str, game: str) -> dict:
        """A Thunderstore package and those it needs, laid out as the mod managers do."""
        first = _thunderstore(link)
        assert first
        waiting, seen, version = [first], set(), ""
        packages: list[tuple[str, Zip]] = []
        while waiting:
            owner, name = waiting.pop(0)
            if (owner, name) in seen:
                continue
            seen.add((owner, name))
            if len(seen) > 30:
                raise _problem("That mod needs more than 30 others. Use its mod manager.")
            latest = self._json(f"https://thunderstore.io/api/experimental/package/{owner}/{name}/").get("latest") or {}
            version = version or str(latest.get("version_number", ""))
            for need in latest.get("dependencies") or []:
                parts = str(need).split("-")
                if len(parts) == 3 and parts[1] != "r2modman":
                    waiting.append((parts[0], parts[1]))
            if name.lower().startswith("bepinexpack") and _has_bepinex(game):
                continue
            address = str(latest.get("download_url", ""))
            if not address.startswith("https://thunderstore.io/package/download/"):
                raise _problem("That mod is not on Thunderstore any more.", "gone")
            packages.append((f"{owner}-{name}", Zip(self.get(address, LARGEST, 300.0))))
        loader = _has_bepinex(game)
        for name, archive in reversed(packages):               # what is needed goes first
            pack = next((each[:-len("winhttp.dll")] for each in archive.names if each.lower().endswith("winhttp.dll")), None)
            if pack is not None:
                loader = True
                self._unpack(placer, archive, archive.under(pack), game)
                continue
            for full in archive.names:
                parts = full.split("/")
                if parts[0].lower() == "bepinex" and len(parts) > 1:
                    parts = parts[1:]
                folder = parts[0].lower()
                if len(parts) == 1 and PAPERS.search(full):
                    continue
                if folder == "config" and len(parts) > 1:
                    target = ["config", *parts[1:]]
                elif folder in ("plugins", "patchers", "core", "monomod") and len(parts) > 1:
                    target = [folder, name, *parts[1:]]
                else:
                    target = ["plugins", name, *parts]
                placer.put(os.path.join(game, "BepInEx"), "/".join(target), archive.read(full))
        if not loader:
            raise _problem("That mod is for a loader Archway does not know. Use its mod manager.", "unknown")
        return {"kind": "bepinex", "version": version}


    def rows(self, profile: dict, item: dict, found: bool, settings: dict) -> dict:
        """What a line of the checklist says about installing."""
        record = self.record(profile["id"], item["id"])
        program, unfinished = "", bool(record) and record["kind"] == "program"      # type: ignore[index]
        if record and unfinished:
            if os.path.normcase(str(settings.get("game_exe") or "")).startswith(os.path.normcase(record["folder"]) + os.sep):
                unfinished = False                             # Play starts it already
            elif "game_exe" in profile.get("settings", {}) and len(record["exes"]) == 1 and not TOOLS.search(os.path.basename(record["exes"][0])):
                program = record["exes"][0]
        return {"unfinished": unfinished, "install": not found and not record and bool(source(item)[0]), "installed": bool(record), "folder": str((record or {}).get("folder", "")), "program": program}
