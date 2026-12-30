"""Archway.exe keeps itself up to date from the releases of its GitHub repository.

    look     ask GitHub for the latest release (test versions and drafts are never offered)
    stage    download its Archway.exe next to the running one, as <name>.update.exe. It is only
             kept if its SHA-256 is the one GitHub lists for the release, and if it starts and
             gives the version it should have
    swap     put it in place of the running program. That happens when Archway exits, never
             before: the running program still reads parts of itself from its file. The old one
             is kept as <name>.old.exe until the new one has started

Only the packaged program does this. From source there is git, and inside Archipelago the
.apworld is Archipelago's to load. Nothing about the player or the computer is sent.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import time
from typing import Callable, Optional

from . import __version__, room as roomlib, system

log = logging.getLogger("archway")

REPOSITORY = "Aeronyx/Archway"
FEED = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
FILES = f"https://github.com/{REPOSITORY}/releases/download/"
PAGE = f"https://github.com/{REPOSITORY}/releases/latest"
ASSET = "Archway.exe"
MAX_BYTES = 100 * 1024 * 1024
EVERY_SECONDS = 6 * 3600.0
RESUME = "ARCHWAY_RESUME"                       # "port:token" for the copy that takes over an open page


class UpdateError(Exception):
    pass


def number(version: str) -> tuple[int, ...]:
    """"v0.3.10" -> (0, 3, 10), so that it is newer than 0.3.9; () for anything else."""
    return tuple(int(part) for part in version.lstrip("v").split(".")) if re.fullmatch(r"v?\d+(\.\d+){1,3}", version) else ()


def clean_environment() -> dict:
    """For starting another Archway.exe: it must unpack itself, not use what this one unpacked."""
    env = {key: value for key, value in os.environ.items() if key != RESUME}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def reported_version(exe: str) -> str:
    """What a program says to --version, or "" if it does not start."""
    try:
        done = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=60, env=clean_environment(),
                              stdin=subprocess.DEVNULL, creationflags=0x08000000 if system.IS_WINDOWS else 0)
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("the new version did not start: %s", exc)
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


class Updater:
    def __init__(self, publish: Callable[[str, dict], None], *, exe: str = "", feed: str = "") -> None:
        self.publish = publish
        self.exe = exe                          # "" where Archway cannot replace itself
        self.feed = feed or FEED
        self.files = FILES if self.feed == FEED else self.feed.rsplit("/", 1)[0] + "/"     # another feed is for tests
        self.state = "idle" if exe else "off"   # off, idle, checking, downloading, latest, ready, blocked, failed
        self.version = ""                       # the newer one, once known
        self.detail = ""
        self.checked = 0.0
        self.restart = False                    # start the new version after the swap, for the page that is open
        self._lock = asyncio.Lock()
        base = os.path.splitext(exe)[0]
        self.staged, self.old = base + ".update.exe", base + ".old.exe"

    def view(self) -> dict:
        return {"state": self.state, "version": self.version, "detail": self.detail, "checked": self.checked, "page": PAGE}

    def _set(self, state: str, detail: str = "") -> None:
        self.state, self.detail = state, detail
        self.publish("update", {"update": self.view()})

    # ------------------------------------------------------------------ look and stage
    async def check(self) -> None:
        """Look for a newer version and get it ready. Does nothing if one is ready already."""
        if not self.exe or self.state == "ready" or self._lock.locked():
            return
        async with self._lock:
            self._set("checking")
            try:
                version, url, digest = await asyncio.to_thread(self._latest)
                self.checked = time.time()
                if number(version) <= number(__version__):
                    self.version = ""
                    self._set("latest")
                    return
                self.version = version
                self._set("downloading")
                await asyncio.to_thread(self._stage, version, url, digest)
                log.info("Archway %s is ready; it takes over when this one exits", version)
                self._set("ready")
            except PermissionError as exc:
                log.warning("cannot replace %s: %s", self.exe, exc)
                self._set("blocked", "Archway may not change the folder it is in. Download the new version yourself.")
            except UpdateError as exc:
                log.warning("update: %s", exc)
                self._set("failed", str(exc))
            except (OSError, ValueError) as exc:           # URLError is an OSError
                log.info("no answer about updates: %s", exc)
                self._set("failed", "GitHub did not answer.")

    def _latest(self) -> tuple[str, str, str]:
        """(version, address, sha-256) of the latest release."""
        release = json.loads(roomlib._http_get(self.feed, 20.0))
        try:
            version = str(release["tag_name"]).lstrip("v")
            asset = next((a for a in release["assets"] if a["name"] == ASSET), None)
            url, digest = (str(asset["browser_download_url"]), str(asset.get("digest") or "")) if asset else ("", "")
        except (KeyError, TypeError, AttributeError) as exc:
            raise UpdateError("The release page has changed.") from exc
        if not number(version) or release.get("prerelease") or release.get("draft"):
            return __version__, "", ""
        if number(version) > number(__version__):
            if not url.startswith(self.files):
                raise UpdateError(f"Version {version} has no {ASSET}.")
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                raise UpdateError(f"Version {version} cannot be checked, so it was not used.")
        return version, url, digest.partition(":")[2]

    def _stage(self, version: str, url: str, digest: str) -> None:
        if not self._is(self.staged, digest):              # else it is there from an earlier run
            with open(self.staged, "wb"):                  # is this folder ours to write in? ask before the download
                pass
            content = roomlib._http_fetch(url, 60.0, MAX_BYTES + 1)[0]
            if len(content) > MAX_BYTES or hashlib.sha256(content).hexdigest() != digest:
                self._drop(self.staged)
                raise UpdateError("The download was damaged. Archway tries again later.")
            with open(self.staged, "wb") as handle:
                handle.write(content)
        if reported_version(self.staged) != f"Archway {version}":
            self._drop(self.staged)
            raise UpdateError(f"Version {version} does not start on this computer, so it was not used.")

    @staticmethod
    def _is(path: str, digest: str) -> bool:
        try:
            with open(path, "rb") as handle:
                return hashlib.sha256(handle.read()).hexdigest() == digest
        except OSError:
            return False

    @staticmethod
    def _drop(path: str) -> bool:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        except OSError:
            return False
        return True

    # ------------------------------------------------------------------ swap
    def swap(self) -> bool:
        """The very last thing before exiting. True if the new version is in place."""
        if self.state != "ready":
            return False
        try:
            os.replace(self.exe, self.old)                 # Windows lets a running program be renamed, not overwritten
        except OSError as exc:
            log.warning("the update waits for the next time: %s", exc)
            return False
        try:
            os.replace(self.staged, self.exe)
        except OSError as exc:
            os.replace(self.old, self.exe)
            log.warning("the update waits for the next time: %s", exc)
            return False
        log.info("updated to Archway %s", self.version)
        return True

    def start_again(self, port: int, token: str) -> None:
        """Start whatever is in place now; it takes over the page that is still open."""
        env = {**clean_environment(), RESUME: f"{port}:{token}"}
        subprocess.Popen([self.exe, *sys.argv[1:]], env=env, close_fds=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    async def tidy(self) -> None:
        """After an update: remove the old version, as soon as it has ended."""
        for _ in range(20):
            if not self.exe or self._drop(self.old):
                return
            await asyncio.sleep(1)


def resumed() -> Optional[tuple[int, str]]:
    """(port, token) of the page to take over, if this copy was started by an update. Forgotten once read,
    so that no game started from here inherits it."""
    port, _, token = os.environ.pop(RESUME, "").partition(":")
    os.environ.pop("PYINSTALLER_RESET_ENVIRONMENT", None)
    return (int(port), token) if port.isdigit() and token else None
