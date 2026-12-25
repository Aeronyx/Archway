"""Starting Archway: read the settings, start the local server, open the window.

Archway runs only while its window is open. When the page has been closed for a
short while (and no game still needs tidying up after), the process exits.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import secrets
import sys
import webbrowser
from typing import Any, Optional

from . import __version__, system
from .config import Config, ConfigError
from .httpd import HttpServer
from .hub import Hub
from .profiles import Profiles

log = logging.getLogger("archway")


def _archipelago() -> Optional[Any]:
    """Archipelago's Utils module when Archway runs inside Archipelago, else None."""
    try:
        import Utils  # type: ignore
    except Exception:
        return None
    return Utils if hasattr(Utils, "local_path") and hasattr(Utils, "user_path") else None


def _default_archipelago_dir() -> str:
    for candidate in (os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Archipelago"),
                      os.path.expanduser("~/Archipelago")):
        if os.path.isdir(candidate):
            return candidate
    return ""


def parse_args(argv: Optional[list[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="archway", description="One window for an Archipelago multiworld.")
    parser.add_argument("--config", help="settings file (default: archway.json in Archipelago's folder, "
                                         "or ~/.archway/archway.json when run on its own)")
    parser.add_argument("--port", type=int, default=0, help="local port for the page (default: any free one)")
    parser.add_argument("--no-window", action="store_true", help="do not open a window; print the address instead")
    parser.add_argument("--browser", action="store_true", help="open in the default browser, not an app window")
    parser.add_argument("--keep-running", action="store_true", help="do not exit when the page is closed")
    parser.add_argument("--idle-seconds", type=float, default=25.0,
                        help="how long after the page is closed Archway exits")
    parser.add_argument("--wake-seconds", type=float, default=50.0, help="how long to wait for a sleeping room")
    parser.add_argument("--token", help=argparse.SUPPRESS)       # fixed token, for automated tests
    parser.add_argument("--version", action="version", version=f"Archway {__version__}")
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> None:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    utils = _archipelago()
    inside = utils is not None

    if inside:
        try:
            utils.init_logging("Archway")
        except Exception:
            logging.basicConfig(level=logging.INFO)
    else:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")

    path = args.config or os.environ.get("ARCHWAY_CONFIG") or (
        utils.user_path("archway.json") if inside else os.path.join(os.path.expanduser("~"), ".archway", "archway.json"))
    path = os.path.abspath(path)
    config = Config(path)
    try:
        config.load()
    except ConfigError as exc:
        log.error("%s - starting with empty settings; the file is left untouched until you save", exc)

    ap_dir = config.data.get("archipelago_dir") or (utils.local_path() if inside else _default_archipelago_dir())
    base = os.path.dirname(path)
    cache_dir = utils.cache_path("archway") if inside and hasattr(utils, "cache_path") else os.path.join(base, "archway-cache")
    shared = ""
    if inside and hasattr(utils, "cache_path"):
        shared = utils.cache_path("datapackage")
    elif system.IS_WINDOWS and os.environ.get("LOCALAPPDATA"):
        shared = os.path.join(os.environ["LOCALAPPDATA"], "Archipelago", "Cache", "datapackage")

    profiles = Profiles().load_builtin().load_folder(os.path.join(base, "archway-profiles"))
    for problem in profiles.problems:
        log.warning("profile problem: %s", problem)

    try:
        asyncio.run(_serve(args, config, profiles, ap_dir, inside, cache_dir, shared))
    except KeyboardInterrupt:
        pass


async def _serve(args: argparse.Namespace, config: Config, profiles: Profiles, ap_dir: str, inside: bool,
                 cache_dir: str, shared_datapackage: str) -> None:
    token = args.token or secrets.token_urlsafe(24)
    server = HttpServer(token, port=args.port)
    hub = Hub(config, profiles, ap_dir=ap_dir, inside_archipelago=inside, cache_dir=cache_dir,
              shared_datapackage_dir=shared_datapackage, wake_seconds=args.wake_seconds)
    hub.register(server)
    port = await server.start()
    url = f"http://127.0.0.1:{port}/?t={token}"
    log.info("Archway %s is running; settings: %s", __version__, config.path)
    print(f"Archway is running at {url}", flush=True)

    if not args.no_window:
        if args.browser:
            webbrowser.open(url)
        else:
            system.open_window(url)

    await hub.startup()
    try:
        while not hub.stop.is_set():
            await asyncio.sleep(1)
            if not args.keep_running and hub.idle(args.idle_seconds):
                log.info("the page is closed: exiting")
                break
    finally:
        hub.stop.set()
        await hub.shutdown()
        await server.stop()
