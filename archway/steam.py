"""What Steam has on this computer: its libraries, its games, and starting one. Only reads."""
from __future__ import annotations

import os
import re

from . import system


def read_text(path: str, limit: int = 2 * 1024 * 1024) -> str:
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as handle:
            return handle.read(limit)
    except OSError:
        return ""


def steam_folder() -> str:
    """Where Steam itself is installed, or ""."""
    if not system.IS_WINDOWS:
        return ""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            return os.path.normpath(str(winreg.QueryValueEx(key, "SteamPath")[0]))
    except OSError:
        return ""


def steam_libraries() -> list[str]:
    """The steamapps folder of every Steam library."""
    root = steam_folder()
    if not root:
        return []
    text = read_text(os.path.join(root, "steamapps", "libraryfolders.vdf"))
    folders = [root] + [path.replace("\\\\", "\\") for path in re.findall(r'"path"\s+"([^"]+)"', text)]
    unique = {os.path.normcase(os.path.normpath(folder)): os.path.normpath(folder) for folder in folders}
    return [os.path.join(folder, "steamapps") for folder in unique.values()]


def steam_game(app_id: int, libraries: list[str]) -> str:
    """The folder Steam installed a game in, or ""."""
    for library in libraries:
        found = re.search(r'"installdir"\s+"([^"]+)"', read_text(os.path.join(library, f"appmanifest_{app_id}.acf")))
        if found:
            folder = os.path.join(library, "common", found.group(1))
            if os.path.isdir(folder):
                return folder
    return ""
