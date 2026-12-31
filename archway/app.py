"""Starting Archway: read the settings, start the local server, open the window.

Archway runs only while its window is open. When the page has been closed for a
short while (and no game still needs tidying up after), the process exits.

Only one Archway runs per settings file. Starting it again while it is running
brings the existing window forward, or opens a new window onto the running
copy, instead of starting a second one that would not know which games the
first has started.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import secrets
import shutil
import sys
import urllib.request
import webbrowser
from typing import Any, Optional

from . import __version__, system, update
from .config import Config, ConfigError
from .httpd import HttpServer
from .hub import Hub
from .profiles import Profiles

log = logging.getLogger("archway")

# Tried first, so that the page keeps one address from run to run: what it remembers in the
# browser (where the player left the window) belongs to that address. Any free port is used
# if this one is taken.
PREFERRED_PORT = 47823
RESUME_SECONDS = 20.0                 # after an update: how long to wait for the open page to come back


def _archipelago() -> Optional[Any]:
    """Archipelago's Utils module when Archway runs inside Archipelago, else None."""
    try:
        import Utils  # type: ignore
    except Exception:
        return None
    return Utils if hasattr(Utils, "local_path") and hasattr(Utils, "user_path") else None


def _archipelago_dirs() -> list[str]:
    """Where Archipelago is usually installed, and where it keeps a player's files when that is elsewhere."""
    return [os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Archipelago"),
            os.path.join(os.path.expanduser("~"), "Archipelago")]


def _default_archipelago_dir() -> str:
    for candidate in _archipelago_dirs():
        if os.path.isdir(candidate):
            return candidate
    return ""


def bring_settings(path: str) -> str:
    """Start from the settings of an Archway that ran inside Archipelago, if this one has none yet.

    That Archway kept archway.json in Archipelago's folder; on its own Archway keeps it in
    ~/.archway, so a player who moves from the one to the other would start with an empty
    window and set every game up again. The old file is copied, never moved or changed.
    Returns the file the settings came from, or "" if nothing was brought over.
    """
    if os.path.exists(path):
        return ""
    for folder in _archipelago_dirs():
        earlier = os.path.join(folder, "archway.json")
        if not os.path.isfile(earlier) or os.path.abspath(earlier) == os.path.abspath(path):
            continue
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            shutil.copyfile(earlier, path)
        except OSError as exc:
            log.warning("could not bring the settings over from %s: %s", earlier, exc)
            return ""
        return earlier
    return ""


def parse_args(argv: Optional[list[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="archway", description="One window for an Archipelago multiworld.")
    parser.add_argument("--config", help="settings file (default: archway.json in Archipelago's folder, "
                                         "or ~/.archway/archway.json when run on its own)")
    parser.add_argument("--port", type=int, default=0,
                        help=f"local port for the page (default: {PREFERRED_PORT}, or any free one if that is taken)")
    parser.add_argument("--no-window", action="store_true", help="do not open a window; print the address instead")
    parser.add_argument("--browser", action="store_true", help="open in the default browser, not an app window")
    parser.add_argument("--keep-running", action="store_true", help="do not exit when the page is closed")
    parser.add_argument("--new-instance", action="store_true",
                        help="start even if Archway is already running with these settings")
    parser.add_argument("--make-shortcut", action="store_true",
                        help="put a shortcut to Archway on the desktop and exit (Windows)")
    parser.add_argument("--idle-seconds", type=float, default=25.0,
                        help="how long after the page is closed Archway exits")
    parser.add_argument("--wake-seconds", type=float, default=50.0, help="how long to wait for a sleeping room")
    parser.add_argument("--token", help=argparse.SUPPRESS)       # fixed token, for automated tests
    parser.add_argument("--update-feed", default="", help=argparse.SUPPRESS)      # another release feed, for tests
    parser.add_argument("--version", action="version", version=f"Archway {__version__}")
    return parser.parse_args(argv)


# --------------------------------------------------------------------------- one copy at a time
def instance_file(cache_dir: str, config_path: str) -> str:
    """Where the running copy for this settings file notes its address."""
    key = os.path.normcase(os.path.abspath(config_path)).encode("utf-8")
    return os.path.join(cache_dir, f"running-{hashlib.sha256(key).hexdigest()[:16]}.json")


def _ask_running_copy(port: int, token: str, timeout: float = 3.0) -> Optional[dict]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # this computer: never via a proxy
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/app/show", data=b"{}", method="POST",
        headers={"X-Archway-Token": token, "Content-Type": "application/json"})
    try:
        with opener.open(request, timeout=timeout) as response:
            answer = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    return answer if isinstance(answer, dict) and answer.get("app") == "archway" else None


def hand_over(path: str, show_window: bool = True) -> Optional[str]:
    """If Archway already runs for this settings file, show it and return its address; else None."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            info = json.load(handle)
        port, token = int(info["port"]), str(info["token"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    answer = _ask_running_copy(port, token)
    if answer is None:
        return None                                   # a note left behind by a copy that is gone
    url = f"http://127.0.0.1:{port}/?t={token}"
    if show_window and not (answer.get("pages_open") and system.raise_window()):
        system.open_window(url)
    return url


def _note_instance(path: str, port: int, token: str) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"pid": os.getpid(), "port": port, "token": token}, handle)
    except OSError:
        pass                                          # without the note a second start is simply a second copy


def _forget_instance(path: str) -> None:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            mine = json.load(handle).get("pid") == os.getpid()
        if mine:
            os.unlink(path)
    except (OSError, ValueError, AttributeError):
        pass


# --------------------------------------------------------------------------- start
def main(argv: Optional[list[str]] = None) -> None:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    resumed = update.resumed()
    utils = _archipelago()
    inside = utils is not None

    path = args.config or os.environ.get("ARCHWAY_CONFIG") or (
        utils.user_path("archway.json") if inside else os.path.join(os.path.expanduser("~"), ".archway", "archway.json"))
    path = os.path.abspath(path)
    base = os.path.dirname(path)
    cache_dir = utils.cache_path("archway") if inside and hasattr(utils, "cache_path") else os.path.join(base, "archway-cache")
    running_note = instance_file(cache_dir, path)

    if not args.new_instance and not args.make_shortcut:
        url = hand_over(running_note, show_window=not args.no_window)
        if url:
            print(f"Archway is already running at {url}", flush=True)
            return

    if inside:
        try:
            utils.init_logging("Archway")
        except Exception:
            logging.basicConfig(level=logging.INFO)
    elif getattr(sys, "frozen", False):               # Archway.exe has no console: keep a log next to the settings
        os.makedirs(base, exist_ok=True)
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", filemode="w",
                            filename=os.path.join(base, "archway.log"), encoding="utf-8")
    else:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")

    if not inside and not args.config and not os.environ.get("ARCHWAY_CONFIG"):
        earlier = bring_settings(path)
        if earlier:
            log.info("no settings yet: started from %s, which is left as it is", earlier)

    config = Config(path)
    try:
        config.load()
    except ConfigError as exc:
        log.error("%s - starting with empty settings; the file is left untouched until you save", exc)

    ap_dir = config.data.get("archipelago_dir") or (utils.local_path() if inside else _default_archipelago_dir())
    shared = ""
    if inside and hasattr(utils, "cache_path"):
        shared = utils.cache_path("datapackage")
    elif system.IS_WINDOWS and os.environ.get("LOCALAPPDATA"):
        shared = os.path.join(os.environ["LOCALAPPDATA"], "Archipelago", "Cache", "datapackage")

    profiles = Profiles().load_builtin().load_folder(os.path.join(base, "archway-profiles"))
    for problem in profiles.problems:
        log.warning("profile problem: %s", problem)

    # what a shortcut has to repeat so that it starts Archway with these same settings
    restart_args = ("--config", path) if (args.config or os.environ.get("ARCHWAY_CONFIG")) else ()
    hub_options = dict(ap_dir=ap_dir, inside_archipelago=inside, cache_dir=cache_dir,
                       shared_datapackage_dir=shared, wake_seconds=args.wake_seconds, restart_args=restart_args,
                       update_feed=args.update_feed)

    try:
        if args.make_shortcut:
            print(asyncio.run(_make_shortcut(config, profiles, hub_options)), flush=True)
        else:
            asyncio.run(_serve(args, config, profiles, hub_options, running_note, resumed))
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        log.error("%s", exc)
        raise SystemExit(1) from exc


async def _make_shortcut(config: Config, profiles: Profiles, hub_options: dict) -> str:
    return Hub(config, profiles, **hub_options).make_shortcut()


async def _serve(args: argparse.Namespace, config: Config, profiles: Profiles, hub_options: dict,
                 running_note: str, resumed: Optional[tuple[int, str]] = None) -> None:
    token = args.token or (resumed[1] if resumed else secrets.token_urlsafe(24))
    hub = Hub(config, profiles, **hub_options)
    server = HttpServer(token, port=args.port or (resumed[0] if resumed else PREFERRED_PORT))
    hub.register(server)
    try:
        port = await server.start()
    except OSError:
        if args.port:
            raise                                     # the player asked for this port and it is taken
        server.port = 0
        port = await server.start()
    url = f"http://127.0.0.1:{port}/?t={token}"
    _note_instance(running_note, port, token)
    log.info("Archway %s is running; settings: %s", __version__, config.path)
    print(f"Archway is running at {url}", flush=True)

    def open_page() -> None:
        if args.no_window:
            return
        if args.browser:
            webbrowser.open(url)
        else:
            system.open_window(url)

    if not resumed:                                   # else the page is there and finds this copy by itself
        open_page()
    started = asyncio.get_running_loop().time()

    await hub.startup()
    try:
        while not hub.stop.is_set():
            await asyncio.sleep(1)
            if resumed and (hub.had_subscriber or asyncio.get_running_loop().time() - started > RESUME_SECONDS):
                if not hub.had_subscriber:
                    open_page()                       # the page was closed meanwhile, or is on another port
                resumed = None
            if not args.keep_running and hub.idle(args.idle_seconds):
                log.info("the page is closed: exiting")
                break
    finally:
        hub.stop.set()
        _forget_instance(running_note)
        await hub.shutdown()
        await server.stop()
        hub.updater.swap()
        if hub.updater.restart:                       # the new version, or this one again if the swap did not work
            hub.updater.start_again(port, token)
