"""Refresh archway/data/catalog.json from the community's list of Archipelago worlds.

    python tools/build_catalog.py

The list is a public spreadsheet kept by the Archipelago community. Taken from it: each game's name,
whether it is stable, and its links to downloads and guides. Left out: games marked 18+ (unless we picked them) or broken, and
links into Discord, which need an account. tools/catalog.json has what the list does not say: which
Archipelago game a line is, where the names differ, and the games our group picked.
"""
import html
import io
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from archway.library import words                          # noqa: E402

SHEET = "https://docs.google.com/spreadsheets/d/1iuzDTOAvdoNe8Ne8i461qGNucg5OuEoF-Ikqs8aUQZw"
TAB = "58422002"
NAME, STABILITY, STATUS, LINKS, GUIDES, NOTES = 0, 2, 3, 5, 6, 9          # columns of the web view; 1 is empty


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=90) as answer:
        return answer.read()


class Table(HTMLParser):
    """The rows of the sheet's web view, the only form that has every link of a cell."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: dict[int, list[dict]] = {}
        self.cells: list[dict] = []
        self.cell = self.link = None
        self.number, self.head = "", False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "tr":
            self.cells, self.number = [], ""
        elif tag == "th":
            self.head = True
        elif tag == "td":
            self.cell, self.span = {"text": "", "links": []}, int(attrs.get("colspan", 1))
        elif tag == "a" and self.cell is not None:
            address = html.unescape(attrs.get("href", ""))
            while re.match(r"https?://www\.google\.com/url\?", address):
                address = urllib.parse.parse_qs(urllib.parse.urlsplit(address).query).get("q", [""])[0]
            self.link = ["", address]
        elif tag == "br" and self.cell is not None:
            self.cell["text"] += " "

    def handle_endtag(self, tag):
        if tag == "th":
            self.head = False
        elif tag == "a" and self.link:
            self.cell["links"].append([" ".join(self.link[0].split()), self.link[1]])
            self.link = None
        elif tag == "td" and self.cell is not None:
            self.cells += [self.cell] + [{"text": "", "links": []}] * (self.span - 1)
            self.cell = None
        elif tag == "tr" and self.number.strip().isdigit():
            self.rows[int(self.number)] = self.cells

    def handle_data(self, data):
        if self.head:
            self.number += data
        elif self.cell is not None:
            self.cell["text"] += data
            if self.link:
                self.link[0] += data


def flagged() -> set[str]:
    """Names marked 18+: a tick box, which only the spreadsheet file shows."""
    space = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(fetch(f"{SHEET}/export?format=xlsx&gid={TAB}"))) as book:
        texts = ["".join(part.text or "" for part in entry.iter(f"{space}t")) for entry in ET.fromstring(book.read("xl/sharedStrings.xml"))]
        found = set()
        for sheet in [name for name in book.namelist() if name.startswith("xl/worksheets/sheet")]:
            names, ticked = {}, set()
            for cell in ET.fromstring(book.read(sheet)).iter(f"{space}c"):
                value = cell.find(f"{space}v")
                column, row = re.match(r"([A-Z]+)(\d+)", cell.get("r")).groups()
                if value is not None and column == "A" and cell.get("t") == "s":
                    names[row] = " ".join(texts[int(value.text)].split())
                elif value is not None and column == "D" and value.text == "1":
                    ticked.add(row)
            found |= {names[row] for row in ticked if row in names}
    return found


def main() -> int:
    with open(os.path.join(ROOT, "tools", "catalog.json"), encoding="utf-8") as handle:
        ours = json.load(handle)
    known = set()
    for name in ("options/index.json", "recipes.json", "items.json"):
        with open(os.path.join(ROOT, "archway", "data", name), encoding="utf-8") as handle:
            data = json.load(handle)
        known |= {entry["game"] for entry in data.values()} if name.startswith("options") else set(data["games"])
    by_words = {tuple(words(game)): game for game in known}
    table = Table()
    table.feed(fetch(f"{SHEET}/htmlview/sheet?headers=true&gid={TAB}").decode("utf-8"))
    adult, games, unused = flagged(), [], set(ours["same"])
    web = lambda cell: [[name, link.replace("http://", "https://")] for name, link in cell["links"]                    # noqa: E731
                        if re.match(r"https?://", link) and not re.match(r"https?://(www\.)?discord(app)?\.(com|gg)", link)]
    for number, cells in sorted(table.rows.items()):
        name = " ".join(cells[NAME]["text"].split()) if cells else ""
        if number < 3 or not name or (name in adult and name not in ours["picks"]) or cells[STABILITY]["text"].strip() not in ("Stable", "Unstable"):
            continue
        unused.discard(name)
        entry = {"name": name, "stable": cells[STABILITY]["text"].strip() == "Stable", "links": web(cells[LINKS]), "guide": [link for _name, link in web(cells[GUIDES])]}
        game = ours["same"].get(name) or by_words.get(tuple(words(name)))
        if game:
            entry["ap"] = game
        note = " ".join(cells[NOTES]["text"].split()) if len(cells) > NOTES else ""
        if note:
            entry["note"] = note[:300]
        if name in ours["picks"]:
            entry["pick"] = True
        games.append(entry)
    names = {entry["name"] for entry in games}
    print("not in the list any more:", sorted(unused | ({*ours["picks"]} - names)))
    print("Archipelago games without a line:", sorted(known - {entry.get("ap") for entry in games}))
    out = os.path.join(ROOT, "archway", "data", "catalog.json")
    with open(out, "w", encoding="utf-8", newline="\n") as handle:
        handle.write('{"games":[\n' + ",\n".join(json.dumps(entry, ensure_ascii=False, separators=(",", ":")) for entry in games) + "\n]}\n")
    print(f"{len(games)} games, {sum(entry['stable'] for entry in games)} stable, {len(adult)} left out as 18+, {os.path.getsize(out) // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
