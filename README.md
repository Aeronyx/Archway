# Archway

A Windows app that sets up your [Archipelago](https://archipelago.gg) games the first time, and makes them easy to start after that.

![A game's page the first time: what it still needs, with a button for each](docs/images/setup.jpg)

Archway works beside Archipelago's clients, PopTracker and the website; it does not replace them. It starts them for you, in the right order, with the right address, and keeps that address right when the room moves or falls asleep.

## What it does

- **Setup.** Add a multiworld by pasting the link to its room and choosing which player you are: all your games in it are added, however many there are. You can have several multiworlds and switch between them. Each game then lists what it needs on your computer, ticks off what it finds, and links to the rest. Your patch file is downloaded from the room. Install downloads PopTracker, tracker packs, mod loaders and many mods, and puts them in place, and Take out undoes it.
- **Play.** The button appears once everything on the game's list is there. It checks the room, finds it again if its port changed and wakes it if it is asleep. Then it starts your tracker, the game and its client. Where a game wants the address typed in, it is on the page, and Play has already copied it.
- **Archipelago.** Log, Items, Checks and Hints. Checks lists what you can do right now, and what others need from you there, for nearly any game. It uses [Universal Tracker](https://github.com/FarisTheAncient/Archipelago), which Archway puts in your Archipelago when you ask it to and runs without a window. Items lists what matters in your game in the game's own groups, such as magic, keyblades and abilities, the most important first: what you miss, where a hinted item is, your hint points, and a button to ask for the next one. It follows your yaml. Item and check names fill in as you type a hint. "«" hides the games, so the log has the window to itself. Log and Hints are as in the text client. The log also has what everyone found while you were away, without the host having to share it, and without logging you in.
- **Host.** For whoever generates: collect everybody's yamls, and your Archipelago checks each one and says what is wrong with it. Then it generates the multiworld, tries again by itself when it was bad luck, and tells whose yaml is the cause when it was not. Hint cost, release and collect are set there too. You upload the file; Archway opens the page for it and writes the message for your group.
- **Games.** Pick a game before you play it: one of about 830 from the community's list of worlds, any `.apworld` file, or a link to a GitHub page. Archway gets the world file, reads the official setup guide, and makes the setup list from them: what to install, which ROM or Steam game it needs, and how Play starts it. It puts the world file in Archipelago when you ask it to, and tells you when a newer version is out.
- **Yamls.** Fill in a form to make your player yaml, or open one you have. It knows about 100 games, and needs neither Archipelago nor the game's world for them. For any other game, get it under Games: Archway reads the options out of its world file without running it.

![Once a game is set up: Play, and the few things to choose](docs/images/play.jpg)

![The log, with a line where the news begins](docs/images/log.jpg)

![The hints](docs/images/hints.jpg)

## Games

| Game | How it starts | Tracker |
|---|---|---|
| Super Mario 64 (sm64ex) | Joins by itself | PopTracker |
| Castlevania: Symphony of the Night | Patch file, BizHawk and its client | PopTracker |
| Metroid Prime | Patch file, Dolphin and its client | PopTracker |
| Kingdom Hearts 2 | Opens OpenKH Mod Manager, where you run the game, and its client. Warns if the game runs without its mods | PopTracker |
| The Binding of Isaac: Repentance | The game and its client | In the client |
| Monster Sanctuary | You type the address in the game | PopTracker |
| CrossCode | You type the address in the game | PopTracker |
| Stardew Valley | You type the address in the game | Web tracker |
| Skul: The Hero Slayer | With the mods from your mod manager, without opening it; you type the address in the game | Web tracker |

The web tracker is there for every game in a room on archipelago.gg. Other games come from the Games page, with a setup list made from their own guide. That list is as good as the guide: nobody has tried each of them, and the guide is always there to read.

Games are data: each one is a small JSON profile. Their covers come from Steam and [IGDB](https://www.igdb.com), are downloaded once to your computer, and can be replaced by a picture of your own.

## Status

In development, and made for a small group of friends. What has been tested and how is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#testing); the short version:

- Played for real from Archway, in a real room: Monster Sanctuary and Kingdom Hearts 2.
- Super Mario 64 starts with the same commands as the scripts Archway grew out of, which have been played with for a whole multiworld.
- Tested up to the point where the game itself is needed: the clients of Metroid Prime, Symphony of the Night and Isaac, and all six PopTracker packs, against a local server.
- Not tried yet: this version inside the Archipelago Launcher, Linux and macOS.

## Installing

1. Download `Archway.exe` from the [latest release](https://github.com/Aeronyx/Archway/releases/latest) and open it. There is nothing to install.
2. If Windows warns that it does not know the app, click "More info", then "Run anyway".

From version 0.4.0 on, Archway keeps itself up to date: it downloads a new release in the background and puts it in place when you close it, or right away with the button that appears. Settings has a switch for this.

You need Windows. Symphony of the Night, Metroid Prime, Kingdom Hearts 2 and Isaac also need [Archipelago](https://github.com/ArchipelagoMW/Archipelago/releases) itself.

First use: paste the link to your room's page, choose which player you are, and work down each game's list.

Archway exits a few seconds after you close its window. Starting it again while it runs brings its window forward.

A slot is only logged in when you press Play or Connect, send a message or a command, or ask for a hint; the room sees that, exactly as when you open a text client. Play connects the log as the game's slot, so it is live while you play, and so does a game that Archway finds already running; a game, client or tracker that it starts logs in as it always does. Without a connection the log is read from the room's page once a minute. Checking the room and reading its log or hints logs nothing in.

### From a checkout

With Python 3.10 or newer, and nothing else to install:

```
python -m archway
```

To build `dist/Archway.exe`, which runs without Python (`pip install pyinstaller` first):

```
python tools/build_exe.py
```

To build `build/archway.apworld`, which runs inside the Archipelago Launcher:

```
python tools/build_apworld.py
```

## What is in this repository

| Path | What it is |
|---|---|
| `archway/` | The launcher. Also the folder that becomes `archway.apworld` |
| `archway/data/profiles/` | The built-in game profiles |
| `archway/data/setup/` | What each game needs: the setup lists |
| `archway/data/items.json` | Each game's items: how important, and how many a world gets |
| `archway/data/recipes.json` | How the games that come with Archipelago are set up and started, with their guides |
| `archway/data/catalog.json` | The games on the community's [list of worlds](https://docs.google.com/spreadsheets/d/1iuzDTOAvdoNe8Ne8i461qGNucg5OuEoF-Ikqs8aUQZw), with their links |
| `archway/data/options/` | Each game's options, for the yaml maker |
| `archway/data/tracker/` | The small Archipelago world that runs Universal Tracker for the Checks page, and reads yamls for the Host page |
| `archway/data/ui/` | The page: plain HTML, CSS and JavaScript |
| `tests/` | 208 tests; `python -m unittest discover -s tests -t .` |
| `tools/build_exe.py` | Builds `Archway.exe` |
| `tools/build_apworld.py` | Packages `archway/` for Archipelago |
| `tools/build_items.py`, `tools/item_rules.py` | Exports the games' items from a copy of Archipelago, and which settings decide them |
| `tools/item_groups.json` | The groups the Items page shows for each game; edit it and run `build_items.py <folder> --groups` |
| `tools/build_recipes.py`, `tools/build_catalog.py` | Refresh those two |
| `tools/build_options.py` | Exports the games' options from an Archipelago install |
| `tools/make_icons.ps1` | Rebuilds the icon files from `icon.svg` |
| `tools/try_session.py` | Follows a room from the command line |
| `tools/mock_site.py` | Stand-in for the Archipelago site, for testing "port moved" and "room asleep" |
| `hub/SM64/` | The script that builds the Super Mario 64 port; see `docs/GAMES.md` |
| `docs/ARCHITECTURE.md` | How Archway is built, the profile format, what is tested |
| `docs/GAMES.md` | Details for Super Mario 64, Symphony of the Night and Isaac |
| `docs/PLAN.md` | What is decided and what comes next |

No ROMs, disc images, BIOS files, patch files, saves, game builds, emulators or trackers are included. You supply your own game files; everything else comes from its own project.

## Writing a profile for another game

Copy one from `archway/data/profiles/`, change it, and put it in a folder named `archway-profiles` next to your settings file. The format is described in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#profiles). If the game starts from a patch file or from a client in the Archipelago Launcher, the generic profiles may already be enough.

## Licence

MIT. See [LICENSE](LICENSE). It covers the code and documents in this repository, not the games, emulators, trackers or Archipelago worlds they start, which have their own licences.
