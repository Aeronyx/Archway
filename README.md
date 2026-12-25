# Archway

One window for an [Archipelago](https://archipelago.gg) multiworld: your room, your games, their trackers, and the items and hints passing between you and your friends.

![The Play page: one row per slot](docs/images/play.jpg)

Archway does not replace Archipelago's launcher or clients. It starts them for you, in the right order, with the right address, and keeps that address right when the room moves or falls asleep.

## What it does

- **Play.** One row per slot, with the two choices that change from day to day: open the tracker or not, and which controller. Play checks the room, finds it again if its port changed, wakes it if it is asleep, then starts the tracker, a controller bridge if one is needed, and the game and its client with the address and slot filled in.
- **Feed.** Who sent what to whom, hints and chat, live, in the colours Archipelago's clients use.
- **Hints.** The hints for all of your slots in one table, your hint points, and a box to ask for a hint with the item names of that slot's game.
- **Games are data.** Each game is a small JSON profile. Three are built in (Super Mario 64 on sm64ex, Symphony of the Night on BizHawk, The Binding of Isaac: Repentance), plus two generic ones that cover any game started from a patch file or from a client in the Archipelago Launcher.

![The Feed page](docs/images/feed.jpg)

![The Hints page](docs/images/hints.jpg)

## Status

Version 0.2.0. Installed on the machine it was built for, inside Archipelago 0.6.8, in place of that machine's desktop shortcuts. What has been tested and how is listed in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#testing); the short version:

- Tested for real: starting from a desktop shortcut and from the Archipelago Launcher, one copy at a time, the window and where it reopens, finding the room on the real Archipelago site, first-run setup, the file pickers, and the feed and hints against a real local server.
- Checked but not run: the launch commands for the three built-in games are the same as those of the scripts in `hub/`, which that machine played with until now. Pressing Play on them inside Archway had not been done at the time of writing.
- Not tried: Linux and macOS.

## Installing

1. Download `archway.apworld` from the [latest release](https://github.com/Aeronyx/Archway/releases/latest).
2. Double-click it, or put it in the `custom_worlds` folder of your Archipelago install.
3. Restart the Archipelago Launcher and open "Archway".

Nothing else needs installing: Archway runs on the Python that Archipelago brings with it. Settings has a button that puts a shortcut on the desktop; `ArchipelagoLauncher.exe "Archway"` is what it runs.

First use: paste the link to your room's page, add the slots that are yours from the list that appears, and fill in what each game asks for.

Archway exits a few seconds after you close its window. Starting it again while it runs brings its window forward.

A slot is only logged in when you connect the feed or send a command; the room sees that, exactly as when you open a text client. Checking the room reads the server's public greeting and logs nothing in.

### From a checkout

To build the package yourself (the result is `build/archway.apworld`):

```
python tools/build_apworld.py
```

To run Archway without Archipelago's launcher, with Python 3.10 or newer:

```
python -m archway
```

## What is in this repository

| Path | What it is |
|---|---|
| `archway/` | The launcher. Also the folder that becomes `archway.apworld` |
| `archway/data/profiles/` | The built-in game profiles |
| `archway/data/ui/` | The page: plain HTML, CSS and JavaScript |
| `tests/` | 47 tests; `python -m unittest discover -s tests -t .` |
| `tools/build_apworld.py` | Packages `archway/` for Archipelago |
| `tools/make_icons.ps1` | Rebuilds the icon files from `icon.svg` |
| `tools/try_session.py` | Follows a room from the command line |
| `tools/mock_site.py` | Stand-in for the Archipelago site, for testing "port moved" and "room asleep" |
| `examples/archway.example.json` | A filled-in settings file |
| `hub/` | The batch and PowerShell scripts Archway grew out of. They still work, and are the reference for what each launch must do |
| `docs/ARCHITECTURE.md` | How Archway is built, the profile format, what is tested |
| `docs/DESIGN.md` | What the scripts taught: why ports change, how to find and wake a room, where each program takes its address from, pitfalls |
| `docs/GAMES.md` | Per-game details for the three built-in games |

No ROMs, disc images, BIOS files, patch files, saves, game builds, emulators or trackers are included. You supply your own game files; everything else comes from its own project.

## Writing a profile for another game

Copy one from `archway/data/profiles/`, change it, and put it in a folder named `archway-profiles` next to your settings file. The format is described in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#profiles). If the game starts from a patch file or from a client in the Archipelago Launcher, the generic profiles may already be enough.

## Licence

MIT. See [LICENSE](LICENSE). It covers the code and documents in this repository, not the games, emulators, trackers or Archipelago worlds they start, which have their own licences.
