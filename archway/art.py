"""Pictures of the games, for the page.

Archway ships none. It shows what is already on the computer:

    cover   the player's own picture if they chose one, else the cover Steam keeps for its library
    hero    the wide picture Steam keeps for the top of its library page

Steam keeps these for every game in the player's library, installed or not. The player's
own picture is copied to archway-art/<game>.<type>, so the original may move or go.
"""
from __future__ import annotations

import glob
import os
from typing import Optional

from . import patches

MAX_BYTES = 10 * 1024 * 1024
TYPES = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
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


class Art:
    def __init__(self, folder: str) -> None:
        self.folder = folder

    def _base(self, game: str) -> str:
        return patches.safe_name(game, "game")

    def own(self, game: str) -> str:
        for kind in TYPES:
            path = os.path.join(self.folder, f"{self._base(game)}.{kind}")
            if os.path.isfile(path):
                return path
        return ""

    def find(self, game: str, app_ids: list[int], libraries: list[str]) -> dict:
        own = self.own(game)
        return {"cover": own or steam_picture("cover", app_ids, libraries),
                "hero": steam_picture("hero", app_ids, libraries), "own": bool(own)}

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
