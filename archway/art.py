"""Pictures of the games, for the page.

Archway ships none, only where they are. A cover and a wide one for the top of the page ("hero")
come from, in this order:

    the player's own picture (cover only), copied to archway-art/<game>.<type>
    Steam's library cache, which has every game in the player's library, installed or not
    Steam's public pictures, by the game's Steam number
    IGDB's, by the numbers in data/art.json, for games Steam does not have

The last two are downloaded once, to archway-art/fetched/. Neither needs a key or an account.
IGDB prefers that its pictures are stored and served from there (api-docs.igdb.com, FAQ).
"""
from __future__ import annotations

import glob
import json
import os
import pkgutil
from typing import Optional

from . import patches, room as roomlib

MAX_BYTES = 10 * 1024 * 1024
TYPES = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
STEAM_SITE = "https://shared.steamstatic.com/store_item_assets/steam/apps/{}/{}"
IGDB_SITE = "https://images.igdb.com/igdb/image/upload/t_{}/{}.jpg"
IGDB_SIZES = {"cover": "cover_big_2x", "hero": "1080p"}
STEAM_NAMES = {"cover": ("library_600x900.jpg", "library_capsule.jpg"), "hero": ("library_hero.jpg",)}


class ArtError(Exception):
    pass


def picture_type(content: bytes) -> str:
    """The file type its first bytes give it, or "" for anything a browser should not be shown."""
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if content.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "webp"
    return ""


def steam_picture(kind: str, app_ids: list[int], libraries: list[str]) -> str:
    """The picture in Steam's library cache. libraries are the steamapps folders; the cache is next to one."""
    for library in libraries:
        cache = os.path.join(os.path.dirname(library), "appcache", "librarycache")
        for app_id in app_ids:
            for name in STEAM_NAMES[kind]:
                here = os.path.join(glob.escape(cache), str(app_id))
                # Steam has moved these around: in the game's folder, one folder deeper, or all in one folder
                for pattern in (os.path.join(here, name), os.path.join(here, "*", name), f"{here}_{name}"):
                    found = next(glob.iglob(pattern), "")
                    if found:
                        return found
    return ""


def download(url: str) -> bytes:
    return roomlib._http_fetch(url, 20.0, MAX_BYTES + 1)[0]


class Art:
    def __init__(self, folder: str) -> None:
        self.folder = folder
        self.numbers: dict = json.loads(pkgutil.get_data(__package__, "data/art.json") or b"{}")

    def sources(self, kind: str, app_ids: list[int], profile: str) -> list[tuple[str, str]]:
        """(name of our copy, address) of the public pictures there may be."""
        found = [(f"steam-{app_id}-{kind}", STEAM_SITE.format(app_id, STEAM_NAMES[kind][0])) for app_id in app_ids]
        number = self.numbers.get(profile, {}).get(kind)
        return found + ([(f"igdb-{number}", IGDB_SITE.format(IGDB_SIZES[kind], number))] if number else [])

    def fetched(self, kind: str, app_ids: list[int], profile: str) -> str:
        for name, _url in self.sources(kind, app_ids, profile):
            for ending in TYPES:
                path = os.path.join(self.folder, "fetched", f"{name}.{ending}")
                if os.path.isfile(path):
                    return path
        return ""

    def fetch(self, kind: str, app_ids: list[int], profile: str) -> bool:
        """Download the first public picture that is there. False if none was."""
        for name, url in self.sources(kind, app_ids, profile):
            try:
                content = download(url)
                ending = picture_type(content)
                if ending and len(content) <= MAX_BYTES:
                    patches.save(os.path.join(self.folder, "fetched"), f"{name}.{ending}", content)
                    return True
            except (OSError, ValueError):                  # URLError is an OSError
                continue
        return False

    def _base(self, game: str) -> str:
        return patches.safe_name(game, "game")

    def own(self, game: str) -> str:
        for kind in TYPES:
            path = os.path.join(self.folder, f"{self._base(game)}.{kind}")
            if os.path.isfile(path):
                return path
        return ""

    def find(self, game: str, app_ids: list[int], libraries: list[str], profile: str = "") -> dict:
        own = self.own(game)
        public = {kind: steam_picture(kind, app_ids, libraries) or self.fetched(kind, app_ids, profile) for kind in STEAM_NAMES}
        return {"cover": own or public["cover"], "hero": public["hero"], "own": bool(own)}

    def choose(self, game: str, path: str) -> None:
        content, kind = self.read(path)
        old = self.own(game)
        name = f"{self._base(game)}.{kind}"
        try:
            patches.save(self.folder, name, content)
        except OSError as exc:
            raise ArtError(f"Could not keep the picture: {exc}") from exc
        if old and os.path.basename(old) != name:
            os.unlink(old)

    def forget(self, game: str) -> None:
        """Remove Archway's copy of the player's picture. The original is not touched."""
        path = self.own(game)
        if path:
            os.unlink(path)

    @staticmethod
    def read(path: str) -> tuple[bytes, str]:
        try:
            with open(path, "rb") as handle:
                content = handle.read(MAX_BYTES + 1)
        except OSError as exc:
            raise ArtError("That picture could not be opened.") from exc
        if len(content) > MAX_BYTES:
            raise ArtError("That picture is larger than 10 MB.")
        kind = picture_type(content)
        if not kind:
            raise ArtError("Choose a PNG, JPG, GIF or WebP picture.")
        return content, kind


def steam_ids(profile: Optional[dict]) -> list[int]:
    """The Steam games of a profile, from its setup checklist."""
    checks = [item.get("check") or {} for item in (profile or {}).get("setup") or []]
    return [int(check["steam"]) for check in checks if str(check.get("steam", "")).isdigit()]
