"""Setup guides: the Markdown file every Archipelago game has, read for people and for Archway.

parse()         the guide as simple blocks, for the page to show. No HTML gets through, and only https links.
requirements()  what the guide's "Required Software" section lists, as items for a setup checklist.

Guides are written by many people for other people. So this takes what is clearly there and leaves
the rest to the guide itself, which is always one click away.
"""
from __future__ import annotations

import html
import posixpath
import re
import urllib.parse
from typing import Iterator, Optional

MAX_TEXT = 400_000
_LINK = re.compile(r"(!?)\[((?:[^\[\]]|\[[^\]]*\])*)\]\(\s*<?([^()\s>]*(?:\([^()\s]*\)[^()\s>]*)*)>?(?:\s+[\"'][^)]*)?\)")
_REFERENCE = re.compile(r"(!?)\[([^\[\]]+)\](?:\[([^\[\]]*)\])?")
_DEFINITION = re.compile(r"^ {0,3}\[([^\]]+)\]:[ \t]*\n?[ \t]*<?(\S+?)>?[ \t]*$", re.M)
_BARE = re.compile(r"https://[^\s<>\"'`)\]]+[^\s<>\"'`)\].,;:!?]")
_MARKS = re.compile(r"(`+)(.+?)\1|\*\*(.+?)\*\*|__(.+?)__", re.S)
_ITEM = re.compile(r"^(\s*)(?:([-*+])|(\d{1,3})[.)])\s+(.*)$")
_NEEDED = re.compile(r"^(the )?(required|requirements?|prerequisites?|pre-requisites?|dependenc|software (required|needed)|what (you|you'll|you’ll) need|what do i need)|\brequired (software|mods|files)|\bother requirements", re.I)
_WANTED = re.compile(r"^(optional|recommended|highly recommended)\b.*(software|mods|tools|files)?", re.I)
_SETUP = re.compile(r"\b(set ?up|install(ation|ing)?|getting started|how to play)\b", re.I)
_NOT = re.compile(r"config|yaml|build|source|save data|linux|deck|mac\b", re.I)


# --------------------------------------------------------------------------- for people
def _absolute(link: str, base: str) -> str:
    """The link as an https address, "" if it is none. base is the guide's own address."""
    link = html.unescape(link.strip())
    if link.startswith("http://"):
        link = "https://" + link[7:]
    if not link.startswith("https://"):
        if not base or link.startswith(("#", "mailto:", "javascript:", "data:")) or ":" in link.split("/")[0]:
            return ""
        parts = urllib.parse.urlsplit(base)
        path = link if link.startswith("/") else posixpath.join(posixpath.dirname(parts.path), link)
        link = f"https://{parts.netloc}{posixpath.normpath(path)}"
    return link if re.fullmatch(r"https://[^\s\"'<>\\]+", link) else ""


def _inline(text: str, base: str, references: dict[str, str]) -> list[dict]:
    """[{"t": text, "u": link, "b": bold, "c": code}]"""
    parts: list[dict] = []

    def plain(chunk: str, link: str = "") -> None:
        end = 0
        for mark in _MARKS.finditer(chunk):
            add(chunk[end:mark.start()], link)
            add(mark.group(2) or mark.group(3) or mark.group(4), link, code=bool(mark.group(2)), bold=not mark.group(2))
            end = mark.end()
        add(chunk[end:], link)

    def add(chunk: str, link: str, code: bool = False, bold: bool = False) -> None:
        if not code:
            chunk = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|~])", r"\1", chunk)
            chunk = re.sub(r"(?<![\w*])[*_](?=\S)(.+?)(?<=\S)[*_](?![\w*])", r"\1", chunk).replace("~~", "")
        chunk = html.unescape(chunk)
        if not chunk:
            return
        if not link and not code:
            start = 0
            for bare in _BARE.finditer(chunk):
                push(chunk[start:bare.start()], "", code, bold)
                push(bare.group(), bare.group(), code, bold)
                start = bare.end()
            chunk = chunk[start:]
        push(chunk, link, code, bold)

    def push(chunk: str, link: str, code: bool, bold: bool) -> None:
        if chunk:
            parts.append({"t": chunk, **({"u": link} if link else {}), **({"c": 1} if code else {}), **({"b": 1} if bold else {})})

    def with_references(chunk: str) -> None:
        end = 0
        for found in _REFERENCE.finditer(chunk):
            link = references.get((found.group(3) or found.group(2)).strip().lower())
            if link is None:
                continue
            plain(chunk[end:found.start()])
            if not found.group(1):
                plain(found.group(2), _absolute(link, base))
            end = found.end()
        plain(chunk[end:])

    end = 0
    for found in _LINK.finditer(text):
        with_references(text[end:found.start()])
        if not found.group(1):                                  # an image is left out
            inner = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", found.group(2))
            if inner.strip():
                plain(inner, _absolute(found.group(3), base))
        end = found.end()
    with_references(text[end:])
    return parts


def parse(text: str, base: str = "") -> list[dict]:
    """Blocks: {"k": "h", "level"}, {"k": "p"}, {"k": "li", "depth", "n"} with "parts", and {"k": "code", "text"}."""
    text = text[:MAX_TEXT].replace("\r\n", "\n").replace("\t", "    ")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"<h([1-6])[^>]*>(.*?)</h\1>", lambda m: "\n" + "#" * int(m.group(1)) + " " + m.group(2) + "\n", text, flags=re.S | re.I)
    text = re.sub(r"<a\s[^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", r"[\2](\1)", text, flags=re.S | re.I)
    text = re.sub(r"</?[A-Za-z][^<>\n]*>", lambda m: m.group() if m.group().lower().startswith("<http") else "", text)
    references = {name.strip().lower(): link for name, link in _DEFINITION.findall(text)}
    text = _DEFINITION.sub("", text)
    blocks: list[dict] = []
    code: Optional[list[str]] = None
    open_block: Optional[dict] = None
    depths: list[int] = []
    table: list[list[str]] = []

    def close() -> None:
        nonlocal open_block
        if open_block is not None:
            open_block["parts"] = _inline(" ".join(open_block.pop("raw")), base, references)
            if open_block["parts"]:
                blocks.append(open_block)
            open_block = None

    for line in text.split("\n"):
        if re.match(r"^\s*(```|~~~)", line):
            close()
            if code is None:
                code = []
            else:
                blocks.append({"k": "code", "text": "\n".join(code)})
                code = None
            continue
        if code is not None:
            code.append(line)
            continue
        if not line.strip():
            close()
            continue
        if line.lstrip().startswith("|"):                       # a table: a line of it is an entry
            close()
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if any(cells) and not all(re.fullmatch(r":?-*:?", cell) for cell in cells):
                table.append(cells)
                if len(table) > 1:
                    open_block = {"k": "li", "depth": 0, "n": "", "raw": [" \u2013 ".join(cell for cell in cells if cell)]}
            continue
        table = []
        heading = re.match(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$", line)
        item = _ITEM.match(line)
        line = re.sub(r"^ {0,3}> ?", "", line)
        if heading:
            close()
            depths = []
            open_block = {"k": "h", "level": len(heading.group(1)), "raw": [heading.group(2)]}
            close()
        elif re.match(r"^ {0,3}([-*_])( *\1){2,}\s*$", line):
            close()
        elif item:
            close()
            indent = len(item.group(1))
            while depths and depths[-1] > indent:
                depths.pop()
            if not depths or depths[-1] < indent:
                depths.append(indent)
            open_block = {"k": "li", "depth": len(depths) - 1, "n": item.group(3) or "", "raw": [item.group(4)]}
        elif open_block is not None:
            open_block["raw"].append(line.strip())
        else:
            if not line.startswith(" "):
                depths = []
            open_block = {"k": "p", "raw": [line.strip()]}
    close()
    if code:
        blocks.append({"k": "code", "text": "\n".join(code)})
    return blocks


def said(block: dict) -> str:
    return " ".join("".join(part["t"] for part in block.get("parts", [])).split())


def links(block: dict) -> list[list[str]]:
    return [[" ".join(part["t"].split()), part["u"]] for part in block.get("parts", []) if part.get("u")]


# --------------------------------------------------------------------------- for the checklist
def _title(block: dict) -> bool:
    """A heading, or a short bold line used as one."""
    if block["k"] == "h":
        return True
    parts = block.get("parts", [])
    return block["k"] == "p" and len(parts) == 1 and bool(parts[0].get("b")) and len(parts[0]["t"]) < 60


def _section(blocks: list[dict], wanted: "re.Pattern[str]") -> list[dict]:
    """What stands under the first heading of that kind, up to the next heading."""
    for start, block in enumerate(blocks):
        name = said(block).strip(" :*#")
        if _title(block) and wanted.search(name) and not name.endswith("?") and not _NOT.search(name):
            found = []
            for each in blocks[start + 1:]:
                if _title(each):
                    break
                found.append(each)
            if any(each["k"] == "li" or links(each) for each in found):
                return found
    return []


def _items(section: list[dict]) -> Iterator[tuple[str, list[str], list[list[str]]]]:
    """(what is needed, what is said about it, its links) for each thing in the section."""
    lists = [block for block in section if block["k"] == "li"]
    if not lists:
        for block in section:                               # no list: every paragraph that links to something
            if links(block):
                yield said(block), [], links(block)
        return
    current: Optional[tuple[str, list[str], list[list[str]]]] = None
    for block in section:
        if block["k"] == "li" and not block["depth"]:
            if current:
                yield current
            current = (said(block), [], links(block))
        elif current and block["k"] == "li":
            current[1].append(said(block))
            current[2].extend(links(block))
    if current:
        yield current


def short(text: str, limit: int) -> str:
    text = text.strip(" :.")
    if len(text) <= limit:
        return text
    first = re.split(r"(?<=[a-z0-9)])\. |; | - | \(", text)[0]
    if 3 < len(first) <= limit:
        return first
    return text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:(") + "\u2026"


def requirements(blocks: list[dict]) -> tuple[list[dict], list[dict], bool]:
    """(what is needed, what is optional, whether the guide has a section that says so).

    Each is {"text", "notes", "links"}. Without such a section, the programs and mods linked from the
    part about setting up stand in for it."""
    def read(section: list[dict]) -> list[dict]:
        return [{"text": text, "notes": notes, "links": found} for text, notes, found in _items(section) if text]
    needed = read(_section(blocks, _NEEDED))
    optional = read(_section(blocks, _WANTED))
    if needed:
        return needed, optional, True
    taken, stand_in = set(), []
    inside, level = False, 0
    for block in blocks:
        if block["k"] == "h":
            name = said(block)
            if _SETUP.search(name) and not _NOT.search(name):
                inside, level = True, block["level"] if not inside else level
            elif inside and block["level"] <= level:
                inside = False
            continue
        if inside:
            for text, link in links(block):
                if link not in taken and _is_download(link):
                    taken.add(link)
                    stand_in.append({"text": text, "notes": [], "links": [[text, link]]})
    return stand_in[:12], optional, False


def _is_download(link: str) -> bool:
    """A page to get a program, a mod or a game from, rather than something to read."""
    return bool(re.search(r"store\.steampowered\.com/app/|steamcommunity\.com/sharedfiles|thunderstore\.io/|nexusmods\.com/|gamebanana\.com/mods|"
                          r"/releases|/-/releases|overwolf\.com/app|tasvideos\.org/BizHawk|dolphin-emu\.org|pcsx2\.net|duckstation|curseforge\.com|modrinth\.com|ficsit\.app", link, re.I))
