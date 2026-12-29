"""A small, strict YAML reader and writer for player yamls.

The reader follows the way PyYAML's SafeLoader works (tokens first, then
structure, YAML 1.1 value rules), so what it accepts has the same value there.
Everything it does not support raises YamlError instead of being guessed at.
"""
from __future__ import annotations

import math
import re
from typing import NamedTuple, NoReturn

_MAX_DEPTH = 100          # nested lists and mappings, reading and writing
_MAX_KEY_LENGTH = 1024    # PyYAML's limit for a "key:" on one line
_MAX_NUMBER_LENGTH = 4301  # a sign plus the most digits Python converts

_UNPRINTABLE = re.compile("[^\t\n\r\x20-\x7e\xa0-\u2027\u202a-\ud7ff\ue000-\ufefe\uff00-\ufffd\U00010000-\U0010ffff]")

_BOOL = re.compile(
    "yes|Yes|YES|no|No|NO|true|True|TRUE|false|False|FALSE|on|On|ON|off|Off|OFF")
_FLOAT = re.compile(
    r"[-+]?[0-9][0-9_]*\.[0-9_]*(?:[eE][-+][0-9]+)?"
    r"|\.[0-9][0-9_]*(?:[eE][-+][0-9]+)?"
    r"|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*"
    r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)")
_INT = re.compile(
    r"[-+]?0b[0-1_]+|[-+]?0[0-7_]+|[-+]?(?:0|[1-9][0-9_]*)"
    r"|[-+]?0x[0-9a-fA-F_]+|[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+")
_NULL = re.compile("~|null|Null|NULL|")
_DATE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"|[0-9]{4}-[0-9][0-9]?-[0-9][0-9]?(?:[Tt]|[ \t]+)[0-9][0-9]?:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]*)?(?:[ \t]*(?:Z|[-+][0-9][0-9]?(?::[0-9][0-9])?))?")

# The text ends in "\0" while it is being read, so "\0" below means the end.
_SPACES = re.compile(" *")
_TO_LINE_END = re.compile("[^\n\0]*")
_PLAIN_BLOCK = re.compile(r"(?:[^\0 \t\n:]+|:(?![\0 \t\n]))+")
_PLAIN_FLOW = re.compile(r"(?:[^\0 \t\n:,?\[\]{}]+|:(?![\0 \t\n,\[\]{}]))+")
_QUOTED_TEXT = re.compile("[^'\"\\\\\0 \t\n]+")
_QUOTED_BLANKS = re.compile("[ \t]*")
_DOCUMENT_MARK = re.compile(r"(?:---|\.\.\.)(?=[\0 \t\n])")
_YAML_LINE = re.compile(r"%YAML +1\.[12](?: +#[^\n\0]*| *)(?=[\n\0])")
_BLOCK_HEADER = re.compile(r"[|>](?:([-+])([1-9])?|([1-9])([-+])?)?(?: *| +#[^\n\0]*)(?=[\n\0])")

_ESCAPES = {
    "0": "\0", "a": "\a", "b": "\b", "t": "\t", "\t": "\t", "n": "\n", "v": "\v",
    "f": "\f", "r": "\r", "e": "\x1b", " ": " ", '"': '"', "\\": "\\", "/": "/",
    "N": "\x85", "_": "\xa0", "L": "\u2028", "P": "\u2029",
}
_ESCAPE_LENGTHS = {"x": 2, "u": 4, "U": 8}
_WRITE_ESCAPES = {
    "\0": "\\0", "\a": "\\a", "\b": "\\b", "\t": "\\t", "\n": "\\n", "\v": "\\v",
    "\f": "\\f", "\r": "\\r", "\x1b": "\\e", '"': '\\"', "\\": "\\\\",
}


class YamlError(Exception):
    """The yaml cannot be read or written; the message is meant for a player."""


def _fail(line: int, reason: str) -> NoReturn:
    """Raise a YamlError that points at a line (counted from 0)."""
    raise YamlError(f"Line {line + 1}: {reason}.")


def _plain_value(text: str) -> object:
    """The value of an unquoted scalar; ValueError when it is not supported."""
    if _NULL.fullmatch(text):
        return None
    if _BOOL.fullmatch(text):
        return text.lower() in ("yes", "true", "on")
    if text in ("<<", "="):
        raise ValueError(f"'{text}' has a special meaning in yaml, so put it in quotes")
    if text[0] not in "+-.0123456789":
        return text
    is_float = _FLOAT.fullmatch(text) is not None
    if is_float or _INT.fullmatch(text):
        try:
            if len(text) > _MAX_NUMBER_LENGTH:
                raise ValueError
            return _float(text) if is_float else _int(text)
        except (ValueError, OverflowError):
            raise ValueError("this number cannot be read") from None
    if _DATE.fullmatch(text):
        raise ValueError("this looks like a date, so put it in quotes")
    return text


def _split_sign(text: str) -> tuple[int, str]:
    """Take the underscores and the sign off a number."""
    text = text.replace("_", "")
    sign = -1 if text[0] == "-" else 1
    return sign, text[1:] if text[0] in "+-" else text


def _int(text: str) -> int:
    """Convert text that matched _INT."""
    sign, digits = _split_sign(text)
    if digits.startswith("0b"):
        return sign * int(digits[2:], 2)
    if digits.startswith("0x"):
        return sign * int(digits[2:], 16)
    if digits.startswith("0"):
        return sign * int(digits, 8)
    total = 0
    for part in digits.split(":"):  # 1:30 is base 60
        total = total * 60 + int(part)
    return sign * total


def _float(text: str) -> float:
    """Convert text that matched _FLOAT."""
    sign, digits = _split_sign(text.lower())
    if digits == ".inf":
        return sign * math.inf
    if digits == ".nan":
        return math.nan
    if ":" not in digits:
        return sign * float(digits)
    # Added up from the right like PyYAML, so the rounding is the same.
    total, base = 0.0, 1
    for part in reversed(digits.split(":")):
        total += float(part) * base
        base *= 60
    return sign * total


class _Token(NamedTuple):
    """kind is a one-character mark, "scalar", or one of the names below."""
    kind: str
    line: int
    text: str = ""
    plain: bool = False


# Token kinds that are not visible characters.
_MAP, _SEQ, _END, _KEY, _STOP = "map start", "list start", "block end", "key", "stop"


class _PossibleKey(NamedTuple):
    """A token that becomes a key if a ':' follows it on the same line."""
    index: int
    required: bool
    pos: int
    line: int
    column: int


class _Scanner:
    """Turns text into tokens, with the same steps as PyYAML's scanner."""

    def __init__(self, text: str) -> None:
        self.text = text + "\0"
        self.pos = 0
        self.line = 0
        self.line_start = 0
        self.tokens: list[_Token] = []
        self.flow = 0
        self.indent = -1
        self.indents: list[int] = []
        self.key_allowed = True
        self.possible_keys: dict[int, _PossibleKey] = {}

    @property
    def column(self) -> int:
        return self.pos - self.line_start

    def _add(self, kind: str) -> None:
        self.tokens.append(_Token(kind, self.line))

    def _newline(self) -> None:
        """Step over one line break."""
        self.pos += 1
        self.line += 1
        self.line_start = self.pos

    def _skip_spaces(self) -> None:
        self.pos = _SPACES.match(self.text, self.pos).end()

    # Indentation and keys

    def _unwind(self, column: int) -> None:
        """Close the blocks that are indented deeper than column."""
        while not self.flow and self.indent > column:
            self.indent = self.indents.pop()
            self._add(_END)

    def _push_indent(self, column: int) -> bool:
        if self.indent >= column:
            return False
        self.indents.append(self.indent)
        self.indent = column
        return True

    def _drop_key(self, level: int) -> None:
        """Forget a possible key; an error where only a key could stand."""
        key = self.possible_keys.pop(level, None)
        if key and key.required:
            _fail(key.line, "expected 'name: value' here, but there is no ':' after the name")

    def _drop_stale_keys(self) -> None:
        for level, key in list(self.possible_keys.items()):
            if key.line != self.line or self.pos - key.pos > _MAX_KEY_LENGTH:
                self._drop_key(level)

    def _note_possible_key(self) -> None:
        if self.key_allowed:
            self._drop_key(self.flow)
            required = not self.flow and self.indent == self.column
            self.possible_keys[self.flow] = _PossibleKey(
                len(self.tokens), required, self.pos, self.line, self.column)

    # Main loop

    def scan(self) -> list[_Token]:
        """All tokens of the document, ending with a stop token."""
        self._scan_start()
        while True:
            self._skip_to_token()
            self._drop_stale_keys()
            self._unwind(self.column)
            if self.text[self.pos] == "\0":
                break
            if self.column == 0 and _DOCUMENT_MARK.match(self.text, self.pos):
                self._scan_document_end()
                break
            self._scan_token()
        if self.flow:
            _fail(self.line, "the file ends before a '[' or '{' is closed")
        self._unwind(-1)
        for level in list(self.possible_keys):
            self._drop_key(level)
        self._add(_STOP)
        return self.tokens

    def _scan_start(self) -> None:
        """Step over a %YAML line and the first '---'."""
        self._skip_to_token()
        directive = self.column == 0 and self.text[self.pos] == "%"
        if directive:
            match = _YAML_LINE.match(self.text, self.pos)
            if not match:
                _fail(self.line, "this '%' line is not supported")
            self.pos = match.end()
            self._skip_to_token()
        if self.column == 0 and self.text.startswith("---", self.pos) \
                and _DOCUMENT_MARK.match(self.text, self.pos):
            self.pos += 3
            self.key_allowed = False
        elif directive:
            _fail(self.line, "a '---' line has to follow the %YAML line")

    def _scan_document_end(self) -> None:
        """Allow a closing '...' but nothing after it."""
        if self.flow:
            _fail(self.line, "a '[' or '{' is not closed before this line")
        if self.text[self.pos] == "-":
            _fail(self.line, "only one player per file is supported, but a second '---' starts here")
        self.pos += 3
        self._skip_to_token()
        if self.text[self.pos] != "\0":
            _fail(self.line, "nothing may follow the closing '...'")

    def _skip_to_token(self) -> None:
        """Skip spaces, comments and line breaks."""
        while True:
            self._skip_spaces()
            char = self.text[self.pos]
            if char == "#":
                self.pos = _TO_LINE_END.match(self.text, self.pos).end()
                char = self.text[self.pos]
            if char == "\t":
                _fail(self.line, "there is a tab here; use spaces instead")
            if char != "\n":
                return
            self._newline()
            if not self.flow:
                self.key_allowed = True

    def _scan_token(self) -> None:
        char, after = self.text[self.pos], self.text[self.pos + 1:self.pos + 2]
        blank_after = after in "\0 \t\n"
        if char in "[{":
            self._note_possible_key()
            self.flow += 1
            if self.flow > _MAX_DEPTH:
                _fail(self.line, "too many brackets are nested here")
            self._mark(char, True)
        elif char in "]}":
            if not self.flow:
                _fail(self.line, f"there is a '{char}' without its opening bracket")
            self._drop_key(self.flow)
            self.flow -= 1
            self._mark(char, False)
        elif char == ",":
            self._drop_key(self.flow)
            self._mark(char, True)
        elif char == "-" and blank_after:
            self._scan_entry()
        elif char == "?" and (self.flow or blank_after):
            _fail(self.line, "a '?' here is not supported, so put the text in quotes")
        elif char == ":" and (self.flow or blank_after):
            self._scan_colon()
        elif char in "&*":
            _fail(self.line, f"'{char}' shortcuts are not supported; if it is text, put it in quotes")
        elif char == "!":
            _fail(self.line, "'!' tags are not supported; if it is text, put it in quotes")
        elif char in "|>" and not self.flow:
            self._scan_block_scalar()
        elif char in "'\"":
            self._scan_quoted()
        elif char in "%@`|>":
            _fail(self.line, f"text that starts with '{char}' needs quotes")
        else:
            self._scan_plain()

    def _mark(self, char: str, key_allowed: bool) -> None:
        """Add a one-character token."""
        self._add(char)
        self.key_allowed = key_allowed
        self.pos += 1

    def _scan_entry(self) -> None:
        """A '- ' list item."""
        if self.flow:
            _fail(self.line, "a '- ' list item cannot stand inside brackets")
        if not self.key_allowed:
            _fail(self.line, "a '- ' list item has to start on its own line")
        if self._push_indent(self.column):
            self._add(_SEQ)
        self._drop_key(self.flow)
        self._mark("-", True)

    def _scan_colon(self) -> None:
        """The ':' after a key: only now it is known that it was a key."""
        key = self.possible_keys.pop(self.flow, None)
        if key is None:
            _fail(self.line, "a ':' is not expected here; text with ': ' in it needs quotes")
        self.tokens.insert(key.index, _Token(_KEY, key.line))
        if not self.flow and self._push_indent(key.column):
            self.tokens.insert(key.index, _Token(_MAP, key.line))
        self._mark(":", False)

    # Scalars

    def _add_scalar(self, line: int, chunks: list[str], plain: bool = False) -> None:
        self.tokens.append(_Token("scalar", line, "".join(chunks), plain))

    def _scan_plain(self) -> None:
        """Unquoted text, which may go on over deeper indented lines."""
        self._note_possible_key()
        start_line, pattern = self.line, _PLAIN_FLOW if self.flow else _PLAIN_BLOCK
        chunks: list[str] = []
        spaces: list[str] = []
        while match := pattern.match(self.text, self.pos):
            chunks += spaces
            chunks.append(match.group())
            self.pos = match.end()
            self.key_allowed = False
            # PyYAML's Python and C readers disagree about these two.
            if self.flow and self.text[self.pos] == "?":
                _fail(self.line, "text with a '?' inside brackets needs quotes")
            if self.flow and self.text[self.pos] == ":" and self.text[self.pos + 1] in ",[]{}":
                _fail(self.line, "a space is missing after ':'")
            spaces = self._plain_spaces()
            if not spaces or self.text[self.pos] == "#" \
                    or (not self.flow and self.column <= self.indent):
                break
        self._add_scalar(start_line, chunks, True)

    def _plain_spaces(self) -> list[str]:
        """The folded white space after a piece of unquoted text."""
        start = self.pos
        self._skip_spaces()
        if self.text[self.pos] != "\n":
            return [self.text[start:self.pos]] if self.pos > start else []
        self._newline()
        self.key_allowed = True
        breaks: list[str] = []
        while True:
            if self.column == 0 and _DOCUMENT_MARK.match(self.text, self.pos):
                return []
            self._skip_spaces()
            if self.text[self.pos] != "\n":
                return breaks or [" "]
            self._newline()
            breaks.append("\n")

    def _scan_quoted(self) -> None:
        """Text in '...' or "...", which may go on over several lines."""
        self._note_possible_key()
        self.key_allowed = False
        start_line, quote = self.line, self.text[self.pos]
        self.pos += 1
        chunks: list[str] = []
        while True:
            if match := _QUOTED_TEXT.match(self.text, self.pos):
                chunks.append(match.group())
                self.pos = match.end()
            char = self.text[self.pos]
            if char == "\0":
                _fail(start_line, "the closing quote is missing for the text that starts here")
            elif char in " \t\n":
                chunks += self._quoted_spaces()
            elif char == "\\" and quote == '"':
                chunks += self._escape()
            elif char != quote:
                chunks.append(char)
                self.pos += 1
            elif quote == "'" and self.text[self.pos + 1] == "'":
                chunks.append("'")
                self.pos += 2
            else:
                self.pos += 1
                break
        self._add_scalar(start_line, chunks)

    def _quoted_spaces(self) -> list[str]:
        """White space inside quotes, folded when it holds a line break."""
        start = self.pos
        self.pos = _QUOTED_BLANKS.match(self.text, start).end()
        if self.text[self.pos] != "\n":
            return [self.text[start:self.pos]]
        self._newline()
        return self._quoted_breaks() or [" "]

    def _quoted_breaks(self) -> list[str]:
        """The empty lines, and the next line's indentation, inside quotes."""
        breaks: list[str] = []
        while True:
            if _DOCUMENT_MARK.match(self.text, self.pos):
                _fail(self.line, "a quoted text is not closed before this line")
            self.pos = _QUOTED_BLANKS.match(self.text, self.pos).end()
            if self.text[self.pos] != "\n":
                return breaks
            self._newline()
            breaks.append("\n")

    def _escape(self) -> list[str]:
        """One backslash sequence inside double quotes."""
        self.pos += 1
        char = self.text[self.pos]
        if char == "\n":
            self._newline()
            return self._quoted_breaks()
        self.pos += 1
        if char in _ESCAPES:
            return [_ESCAPES[char]]
        length = _ESCAPE_LENGTHS.get(char, 0)
        digits = self.text[self.pos:self.pos + length]
        if not length or not re.fullmatch(f"[0-9a-fA-F]{{{length}}}", digits):
            _fail(self.line, "there is an unknown '\\' code in double quotes; write '\\\\' for a backslash")
        code = int(digits, 16)
        if code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
            _fail(self.line, f"'\\{char}{digits}' is not a valid character")
        self.pos += length
        return [chr(code)]

    def _scan_block_scalar(self) -> None:
        """Literal '|' or folded '>' text."""
        self._drop_key(self.flow)
        self.key_allowed = True
        start_line, folded = self.line, self.text[self.pos] == ">"
        header = _BLOCK_HEADER.match(self.text, self.pos)
        if not header:
            _fail(self.line, "only an indentation number, '+' or '-' may follow '|' or '>'; "
                             "if it is text, put it in quotes")
        chomp = header[1] or header[4]
        number = header[2] or header[3]
        self.pos = header.end()
        if self.text[self.pos] == "\n":
            self._newline()
        lowest = max(self.indent + 1, 1)
        breaks: list[str] = []
        if number:
            indent = lowest + int(number) - 1
            breaks = self._block_breaks(indent)
        else:
            indent = lowest
            while True:
                self._skip_spaces()
                indent = max(indent, self.column)
                if self.text[self.pos] != "\n":
                    break
                self._newline()
                breaks.append("\n")
            if self.text[self.pos] == "\t":
                _fail(self.line, "there is a tab here; use spaces instead")
        chunks: list[str] = []
        line_break = ""
        while self.column == indent and self.text[self.pos] != "\0":
            chunks += breaks
            indented = self.text[self.pos] in " \t"
            match = _TO_LINE_END.match(self.text, self.pos)
            chunks.append(match.group())
            self.pos = match.end()
            line_break = ""
            if self.text[self.pos] == "\n":
                line_break = "\n"
                self._newline()
            breaks = self._block_breaks(indent)
            if self.column != indent or self.text[self.pos] == "\0":
                break
            if folded and line_break and not indented and self.text[self.pos] not in " \t":
                if not breaks:
                    chunks.append(" ")
            else:
                chunks.append(line_break)
        if chomp != "-":
            chunks.append(line_break)
        if chomp == "+":
            chunks += breaks
        self._add_scalar(start_line, chunks)

    def _block_breaks(self, indent: int) -> list[str]:
        """The empty lines before the next line of a block text."""
        breaks: list[str] = []
        while True:
            end = _SPACES.match(self.text, self.pos).end()
            self.pos = max(self.pos, min(end, self.line_start + indent))
            if self.text[self.pos] != "\n":
                return breaks
            self._newline()
            breaks.append("\n")


class _Parser:
    """Builds the value from tokens; nesting is limited to _MAX_DEPTH."""

    def __init__(self, tokens: list[_Token]) -> None:
        self.tokens = tokens
        self.index = 0
        self.depth = 0

    @property
    def kind(self) -> str:
        return self.tokens[self.index].kind

    def _take(self) -> _Token:
        token = self.tokens[self.index]
        self.index += 1
        return token

    def document(self) -> object:
        """The whole document; an empty one is None."""
        value = self._optional((_STOP,))
        if self.kind != _STOP:
            self._unexpected()
        return value

    def _unexpected(self) -> NoReturn:
        token = self.tokens[self.index]
        if token.kind in (_MAP, _SEQ, _END, _KEY, _STOP, "-"):
            _fail(token.line, "the indentation does not line up with the lines above")
        what = "text" if token.kind == "scalar" else f"'{token.kind}'"
        _fail(token.line, f"there is {what} where it does not belong")

    def _optional(self, ends: tuple[str, ...], dash_list: bool = False) -> object:
        """A value, or None when one of ends comes straight away."""
        return None if self.kind in ends else self._node(dash_list)

    def _node(self, dash_list: bool = False) -> object:
        """One value; dash_list allows a list that is not indented further."""
        token, kind = self.tokens[self.index], self.kind
        if kind == "scalar":
            self.index += 1
            if not token.plain:
                return token.text
            try:
                return _plain_value(token.text)
            except ValueError as error:
                _fail(token.line, str(error))
        if kind not in (_MAP, _SEQ, "[", "{") and not (dash_list and kind == "-"):
            self._unexpected()
        self.depth += 1
        if self.depth > _MAX_DEPTH:
            _fail(token.line, "too many levels are nested here")
        if kind != "-":
            self.index += 1
        value: object
        if kind == _MAP:
            value = self._block_mapping()
        elif kind == "{":
            value = self._flow_mapping()
        elif kind == "[":
            value = self._flow_list()
        else:
            value = self._block_list(kind == _SEQ)
        self.depth -= 1
        return value

    def _close_block(self) -> None:
        if self.kind != _END:
            self._unexpected()
        self.index += 1

    def _block_list(self, indented: bool) -> list[object]:
        items: list[object] = []
        ends = ("-", _END) if indented else ("-", _KEY, ":", _END)
        while self.kind == "-":
            self.index += 1
            items.append(self._optional(ends))
        if indented:
            self._close_block()
        return items

    def _block_mapping(self) -> dict[object, object]:
        result: dict[object, object] = {}
        while self.kind == _KEY:
            self._pair(result, (_KEY, ":", _END), True)
        self._close_block()
        return result

    def _pair(self, result: dict[object, object], ends: tuple[str, ...], dash_list: bool) -> None:
        """Read 'key: value' (or a lone key inside {}) into result."""
        if self.kind == _KEY:
            self.index += 1
        line = self.tokens[self.index].line
        key = self._node()
        if isinstance(key, (dict, list)):
            _fail(line, "a list or mapping cannot be used as a name")
        if key in result:
            _fail(line, f"'{_shorten(str(key))}' is in here twice")
        result[key] = None
        if self.kind == ":":
            self.index += 1
            result[key] = self._optional(ends, dash_list)

    def _next_flow_item(self, close: str, first: bool) -> bool:
        """Step over ',' or the closing bracket; False at the end."""
        if not first and self.kind != close:
            if self.kind != ",":
                _fail(self.tokens[self.index].line, f"a ',' or '{close}' is missing")
            self.index += 1
        if self.kind == close:
            self.index += 1
            return False
        return True

    def _flow_list(self) -> list[object]:
        items: list[object] = []
        while self._next_flow_item("]", not items):
            if self.kind == _KEY:  # [a: 1] is a list with a one-entry mapping
                pair: dict[object, object] = {}
                self._pair(pair, (",", "]"), False)
                items.append(pair)
            else:
                items.append(self._node())
        return items

    def _flow_mapping(self) -> dict[object, object]:
        result: dict[object, object] = {}
        while self._next_flow_item("}", not result):
            self._pair(result, (",", "}"), False)
        return result


def _shorten(text: str) -> str:
    """Keep a name in an error message short and on one line."""
    text = " ".join(text.split())
    return text if len(text) <= 60 else text[:57] + "..."


def load(text: str) -> object:
    """Read one yaml document, or raise YamlError."""
    text = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    bad = _UNPRINTABLE.search(text)
    if bad:
        _fail(text.count("\n", 0, bad.start()),
              f"there is an invisible or broken character (U+{ord(bad.group()):04X})")
    return _Parser(_Scanner(text).scan()).document()


def dump(value: object) -> str:
    """Write a value as block style yaml that load() and PyYAML read back."""
    lines: list[str] = []
    _write(value, 0, 1, lines)
    return "\n".join(lines) + "\n"


def _write(value: object, indent: int, depth: int, lines: list[str]) -> None:
    """Append the lines of one value."""
    pad = " " * indent
    if not isinstance(value, (dict, list)) or not value:
        lines.append(pad + _inline(value))
        return
    if depth > _MAX_DEPTH:
        raise YamlError("There are too many nested levels to save this.")
    if isinstance(value, list):
        for item in value:
            first = len(lines)
            _write(item, indent + 2, depth + 1, lines)
            lines[first] = f"{pad}- {lines[first][indent + 2:]}"
        return
    for key, item in value.items():
        if isinstance(key, (dict, list)):
            raise YamlError("A list or mapping cannot be used as a name.")
        name = _inline(key)
        if len(name) > _MAX_KEY_LENGTH:
            raise YamlError(f"The name '{_shorten(name)}' is too long to save.")
        if isinstance(item, (dict, list)) and item:
            lines.append(f"{pad}{name}:")
            _write(item, indent + 2, depth + 1, lines)
        else:
            lines.append(f"{pad}{name}: {_inline(item)}")


def _inline(value: object) -> str:
    """A scalar or an empty list or mapping, on one line."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return _quote(str.__str__(value))
    if isinstance(value, int):
        try:
            return int.__repr__(value)
        except ValueError:
            raise YamlError("There is a number that is too long to save.") from None
    if isinstance(value, float):
        if math.isnan(value):
            return ".nan"
        if math.isinf(value):
            return ".inf" if value > 0 else "-.inf"
        text = float.__repr__(value)
        # 1e+16 without a dot would be read back as text.
        return text if "." in text else text.replace("e", ".0e")
    if isinstance(value, (dict, list)):
        return "{}" if isinstance(value, dict) else "[]"
    raise YamlError(f"A value of type '{type(value).__name__}' cannot be saved.")


def _quote(text: str) -> str:
    """Text as it is when that is safe, otherwise in quotes."""
    if _UNPRINTABLE.search(text) or re.search("[\t\n\r]", text):
        return '"' + "".join(_escape_char(char) for char in text) + '"'
    return text if _is_plain(text) else "'" + text.replace("'", "''") + "'"


def _escape_char(char: str) -> str:
    """One character for use inside double quotes."""
    if char in _WRITE_ESCAPES:
        return _WRITE_ESCAPES[char]
    if not _UNPRINTABLE.match(char):
        return char
    code = ord(char)
    if 0xD800 <= code <= 0xDFFF:
        raise YamlError("There is a broken character in the text, so it cannot be saved.")
    return f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}"


def _is_plain(text: str) -> bool:
    """Whether printable one-line text reads back as itself without quotes."""
    if not text or text[0] in " -?:,[]{}#&*!|>'\"%@`" or text[-1] in " :":
        return False
    if ": " in text or " #" in text or text.startswith("..."):
        return False
    try:
        return _plain_value(text) == text
    except ValueError:
        return False
