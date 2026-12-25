# Archway

One window for an [Archipelago](https://archipelago.gg) multiworld: your room, your games, their trackers, and the items and hints passing between you and your friends.

![The Play page: one card per slot](docs/images/play.jpg)

Archway does not replace Archipelago's launcher or clients. It starts them for you, in the right order, with the right address, and keeps that address right when the room moves or falls asleep.

## What it does

- **Play.** One card per slot. Pressing Play checks the room, finds it again if its port changed, wakes it if it is asleep, opens the tracker if you want it, starts a controller bridge if you chose one, and starts the game and its client with the address and slot filled in. "What will start?" shows the exact commands first.
- **Feed.** Who sent what to whom, hints and chat, live, in the colours Archipelago's clients use. Filter to what involves you, or see everything your slot has received.
- **Hints.** The hints for all of your slots in one table, your hint points, and a box to ask for a hint with the item names of that slot's game.
- **Games are data.** Each game is described by a small JSON profile. Three are built in (Super Mario 64 on sm64ex, Symphony of the Night on BizHawk, The Binding of Isaac: Repentance), plus two generic ones that cover any game started from a patch file or from a client in the Archipelago Launcher.

![The Feed page](docs/images/feed.jpg)

![The Hints page](docs/images/hints.jpg)

## Status

Version 0.1.0: a working foundation, not a finished product. The room logic, the feed and hints, the launch planning and the page are tested (see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#testing)). Launching the three built-in games for real through Archway has not been done yet; their launch plans match the scripts in `hub/`, which are what the original machine still plays with. Windows is the only platform tried.

## Running it

Archway uses the Python standard library only. Nothing needs installing besides Archipelago itself.

**Inside Archipelago** (its own Python, no other Python needed):

```
python tools/build_apworld.py
```

Put the resulting `build/archway.apworld` in Archipelago's `custom_worlds` folder (double-clicking the file does that). Then start "Archway" from the Archipelago Launcher, or make a shortcut to `ArchipelagoLauncher.exe "Archway"`.

**On its own**, from a checkout, with Python 3.10 or newer:

```
python -m archway
```

Either way a window opens. First use:

1. Press "Set room…" and paste the link to your room's page.
2. Open Settings, press "Find my slots", and add the ones that are yours.
3. On the Play page, open each card's Setup and fill in what that game asks for.

Archway exits a few seconds after you close its window.

A slot is only logged in when you connect the feed or send a command; the room sees that, exactly as when you open a text client. Checking the room reads the server's public greeting and logs nothing in.

## What is in this repository

| Path | What it is |
|---|---|
| `archway/` | The launcher. Also the folder that becomes `archway.apworld` |
| `archway/data/profiles/` | The built-in game profiles |
| `archway/data/ui/` | The page: plain HTML, CSS and JavaScript |
| `tests/` | 39 tests; `python -m unittest discover -s tests -t .` |
| `tools/build_apworld.py` | Packages `archway/` for Archipelago |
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
