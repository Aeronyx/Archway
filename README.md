# Archway

One-click launchers for playing in an [Archipelago](https://archipelago.gg) multiworld on Windows.
A working setup for three games, handed over as a starting point for a general launcher.

Clicking one launcher does all of this:

1. **Checks the room.** Is the server answering at the saved address, and is it still *our* multiworld?
2. **Finds the room if it moved.** Reads the room's current port from the Archipelago site; if the room is asleep, wakes it and waits. No typing. A small prompt for the port is the fallback.
3. **Saves the new address in one place**, so every game, tracker and client uses it from then on.
4. **Opens the tracker** (PopTracker) already connected to the right slot.
5. **Starts the game and its client** with address and slot filled in.
6. **Bridges a GameCube controller** when its adapter is plugged in, and closes the bridge when the game exits.

## What this is, and is not

This is the actual tooling from one player's machine: batch files plus one PowerShell 5.1 script, made relocatable and with personal values removed. It covers Super Mario 64 (sm64ex Archipelago build), Castlevania: Symphony of the Night (BizHawk) and The Binding of Isaac: Repentance.

It is not a product. The value for someone building a proper launcher is in [docs/DESIGN.md](docs/DESIGN.md): which Archipelago behaviours the automation relies on, where each program takes its server address from, what was tested, and what went wrong along the way.

## Layout

| Path | What it is |
|---|---|
| `hub/connection.cmd` | The single settings file: room address, room page, password, slot names. Template; fill in the lines marked EDIT. |
| `hub/launchers/room-check.ps1` | The room check, lookup, wake-up and prompt. The core of the idea. |
| `hub/launchers/room-check.cmd` | Wrapper every launcher calls first. |
| `hub/launchers/change-room.cmd` | Opens the prompt on demand. |
| `hub/launchers/*-play.cmd` | One per game: room check, tracker, controller bridge, game and client. |
| `hub/launchers/*-tracker.cmd`, `sm64-textclient.cmd` | The trackers and a text client on their own. |
| `hub/launchers/gc-bridge.cmd` | Starts the GameCube controller bridge when the adapter is present. |
| `hub/SM64/build-sm64.cmd`, `hub/SM64/scripts/build-sm64.sh` | Verifies a ROM and compiles the SM64 PC port. |
| `hub/README.txt` | End-user instructions for the finished hub. |
| `tools/mock_site.py` | Stand-in for the Archipelago site, for testing the "port moved" and "room asleep" paths. |
| `docs/DESIGN.md` | How it works and why, test results, pitfalls, ideas for generalising. |
| `docs/GAMES.md` | Per-game details: versions, launch commands, settings changed, quirks. |

## Not included

No ROMs, disc images, BIOS files, patch files, save files, game builds, emulators, trackers or tracker packs. You supply your own game files; the rest are downloads from their own projects, listed in [docs/GAMES.md](docs/GAMES.md). The launchers print a plain message when something they need is missing.

## Trying it

Requirements: Windows 10 or 11, Archipelago installed, PowerShell 5.1 (part of Windows).

1. Copy `hub/` anywhere. The scripts find their own location; paths with spaces and parentheses were tested.
2. Edit `hub/connection.cmd`: room address, room page link, slot names. Leave `AP_SEED` empty.
3. Run `hub\launchers\change-room.cmd`. It reports whether the room answers and lets you correct the address. This part needs nothing else installed.
4. To launch games, add what [docs/GAMES.md](docs/GAMES.md) lists for each game, then run the matching `*-play.cmd`.

Shortcuts: point a shortcut at a `.cmd` file and set it to run **minimised**, so only the game and tracker windows appear. The room check's windows compensate for being started that way (see pitfalls in the design notes).

## What was tested

| Path | How |
|---|---|
| Room up, right multiworld | Live room, repeatedly. Adds about one second to a launch. |
| Port refused, new port typed | Live room, real window driven by UI automation from a minimised shortcut. |
| Port answers with a different multiworld | Simulated by changing the expected seed. Not seen with a real foreign room. |
| Port moved, found through the site | Live site and live room. About four seconds, no window. |
| Room asleep, woken through the room page | `tools/mock_site.py` only. **Not yet seen against a really sleeping room.** |
| Site down, room never comes up | Mock; falls back to the prompt. |
| Games connecting on the saved address | SM64 and SOTN played live. Isaac launched, not yet connected. |
| Packaged (relocatable) scripts | Dry runs with the real starts replaced by echoes, on the original layout and in a scratch folder; build script with a stub compile. |

## Licence

MIT. See [LICENSE](LICENSE). It covers the scripts and documents in this repository, not the games, emulators, trackers or Archipelago worlds they start, which have their own licences.
