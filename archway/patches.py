"""Putting a slot's file from the room page on disk.

Files are kept per room in archway-files/<room id>/ next to the settings file.
What the site sends is checked before it is written: it has to be a zip whose
manifest names this slot, which every patch file Archipelago makes is.
"""
from __future__ import annotations

import io
import json
import os
import re
import tempfile
import zipfile


class PatchError(Exception):
    pass


def safe_name(suggested: str, fallback: str) -> str:
    """A plain file name: no folders, no characters Windows refuses."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", suggested or fallback).strip(" .")
    return name[-150:] or "patch"


def check(content: bytes, slot: str) -> None:
    """Raise PatchError unless this is a patch file for this slot."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            name = next((n for n in archive.namelist() if n.split("/")[-1] == "archipelago.json"), None)
            manifest = json.loads(archive.read(name).decode("utf-8")) if name else None
    except (zipfile.BadZipFile, ValueError, KeyError, OSError) as exc:
        raise PatchError("the site did not send a patch file") from exc
    if not isinstance(manifest, dict):
        raise PatchError("the site did not send a patch file")
    if manifest.get("player_name") not in (None, slot):
        raise PatchError(f"the site sent the file of {manifest['player_name']}")


def save(folder: str, name: str, content: bytes) -> str:
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    handle, temp = tempfile.mkstemp(prefix=".archway-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(content)
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise
    return path
