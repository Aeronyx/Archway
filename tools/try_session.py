"""Developer aid: follow a room from the command line with Archway's protocol client.

    python tools/try_session.py HOST:PORT SLOT [--password PW] [--say TEXT] [--seconds N]
    python tools/try_session.py HOST:PORT --probe

Use it against a local test server. Logging a slot in to a live room is visible to
everyone in that room, exactly like opening a Text Client there.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from archway import room                                    # noqa: E402
from archway.apclient import ApSession, DataPackage         # noqa: E402


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("address")
    parser.add_argument("slot", nargs="?")
    parser.add_argument("--password", default="")
    parser.add_argument("--say", action="append", default=[])
    parser.add_argument("--seconds", type=float, default=5.0)
    parser.add_argument("--probe", action="store_true", help="only read the room's greeting; logs nothing in")
    args = parser.parse_args()

    if args.probe or not args.slot:
        result = await room.probe(args.address)
        print("reachable:", result.reachable, "| why:", result.why, "| seed:", result.seed)
        if result.info:
            print("games:", ", ".join(result.info.get("games", [])))
            print("version:", result.info.get("version"), "| password needed:", result.info.get("password"))
        return

    def on_event(session: ApSession, kind: str, payload: dict) -> None:
        if kind == "print":
            print(f"[{payload['type']}] {payload['text']}")
        elif kind == "hints":
            print(f"[hints for slot {payload['slot']}] {len(payload['hints'])}")
            for hint in payload["hints"]:
                print("   ", hint)
        elif kind == "items":
            print(f"[items] {len(session.items)} received so far")
        else:
            print(f"[{kind}] {payload}")

    cache = os.path.join(tempfile.gettempdir(), "archway-try-cache")
    session = ApSession(args.address, args.slot, args.password, datapackage=DataPackage(cache), on_event=on_event)
    task = asyncio.create_task(session.run())
    await asyncio.wait([asyncio.create_task(session.connected.wait()), task], return_when=asyncio.FIRST_COMPLETED)
    if session.state != "connected":
        print("not connected:", session.state, session.error)
        return
    print(f"connected as slot {session.slot} ({session.slot_name}), team {session.team}; "
          f"hint points {session.hint_points}, hint cost {session.hint_cost}; "
          f"players: {', '.join(session.player_name(s) + ' (' + session.game_of(s) + ')' for s in sorted(session.slot_info))}")
    await session.watch_hints(sorted(session.slot_info))
    for text in args.say:
        await asyncio.sleep(0.5)
        await session.say(text)
    await asyncio.sleep(args.seconds)
    for item in session.items:
        print("   received:", session.normalize_item(item))
    await session.close()
    await task


if __name__ == "__main__":
    asyncio.run(main())
