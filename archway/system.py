"""What Archway asks of the operating system, kept in one place.

Windows is the platform this was built and tested on. Elsewhere the functions
fall back to something plain, or report that they cannot tell.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import webbrowser
from typing import Iterable, Optional

IS_WINDOWS = sys.platform == "win32"
_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0          # CREATE_NO_WINDOW: helper commands must not flash a console
GAMECUBE_ADAPTER_ID = r"USB\VID_057E&PID_0337"


def _output(args: list[str], timeout: float = 15.0) -> str:
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        return done.stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def image_running(image: str) -> bool:
    """Is a program with this executable name running (any instance)?"""
    if IS_WINDOWS:
        return f'"{image.lower()}"' in _output(["tasklist", "/FI", f"IMAGENAME eq {image}", "/FO", "CSV", "/NH"]).lower()
    return bool(_output(["pgrep", "-x", os.path.splitext(image)[0]]).strip())


def window_open(title_prefix: str) -> bool:
    """Is a window open whose title starts with this text? Windows only; False elsewhere."""
    if not IS_WINDOWS or not title_prefix:
        return False
    out = _output(["tasklist", "/FI", f"WINDOWTITLE eq {title_prefix}*", "/FO", "CSV", "/NH"])
    return out.lstrip().startswith('"')


def gamecube_adapter_present() -> Optional[bool]:
    """Is the official GameCube controller adapter plugged in? None where that cannot be told."""
    if not IS_WINDOWS:
        return None
    script = ("if (Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | "
              "Where-Object { $_.InstanceId -like '" + GAMECUBE_ADAPTER_ID + "*' }) { 'present' } else { 'absent' }")
    out = _output(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=25)
    if "present" in out:
        return True
    if "absent" in out:
        return False
    return None


def start(exe: str, args: Iterable[str] = (), cwd: str = "", path_prepend: Iterable[str] = ()) -> subprocess.Popen:
    """Start a program and leave it running on its own."""
    env = None
    extra = [p for p in path_prepend if p]
    if extra:
        env = dict(os.environ)
        env["PATH"] = os.pathsep.join([*extra, env.get("PATH", "")])
    return subprocess.Popen([exe, *args], cwd=cwd or None, env=env, close_fds=True,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if IS_WINDOWS else 0)


def open_url(url: str) -> None:
    """Hand a link such as steam://rungameid/... to whatever handles it."""
    if IS_WINDOWS:
        os.startfile(url)  # noqa: S606 - the link comes from a game profile
    else:
        webbrowser.open(url)


def find_app_browser() -> Optional[str]:
    """A Chromium-family browser that can show a page as a plain app window."""
    candidates: list[str] = []
    if IS_WINDOWS:
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                     os.environ.get("LOCALAPPDATA")):
            if base:
                candidates.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
                     os.environ.get("LOCALAPPDATA")):
            if base:
                candidates.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
    else:
        for name in ("microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
            found = shutil.which(name)
            if found:
                candidates.append(found)
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def open_window(url: str, width: int = 1180, height: int = 820) -> str:
    """Show the launcher page: as its own window when possible, else in the default browser.

    Returns "app" or "browser"."""
    browser = find_app_browser()
    if browser:
        try:
            subprocess.Popen([browser, f"--app={url}", f"--window-size={width},{height}"], close_fds=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "app"
        except OSError:
            pass
    webbrowser.open(url)
    return "browser"
