"""Reads a game's yaml options out of a world file (.apworld), for games the yaml maker does not come with.

A world is a Python program, and one from the internet. Nothing of it is run or imported here: its text
is parsed, and only plain values are worked out: numbers, names, lists, and simple expressions of them.
An option whose definition needs more than that is named in "by_hand", so the player knows it exists.

The result has the form of data/options/<id>.json, which tools/build_options.py makes with Archipelago itself.
"""
from __future__ import annotations

import ast
import inspect
import json
import operator
import re
import time
import zipfile
from typing import Any, Iterator, Optional

MAX_FILE, MAX_TOTAL, MAX_FILES = 8 * 1024 * 1024, 64 * 1024 * 1024, 5000
MAX_STEPS = 400_000             # of the evaluator, for one attribute of a class
MAX_SECONDS = 15                # for the whole file
MAX_SIZE = 200_000              # entries in one list, letters in one text
KINDS = {"Toggle": "Toggle", "DefaultOnToggle": "Toggle", "Choice": "Choice", "TextChoice": "TextChoice", "Range": "Range",
         "NamedRange": "NamedRange", "SpecialRange": "NamedRange", "FreeText": "FreeText", "OptionSet": "OptionSet", "ItemSet": "OptionSet", "LocationSet": "OptionSet",
         "OptionList": "OptionList", "OptionDict": "OptionDict", "OptionCounter": "OptionCounter", "ItemDict": "OptionCounter",
         "DeathLink": "Toggle", "StartInventoryPool": "OptionCounter", "StartInventory": "OptionCounter", "PlandoConnections": "other",
         "PlandoTexts": "other", "PlandoItems": "other", "PlandoBosses": "TextChoice", "Removed": "Removed", "Option": "other", "NumericOption": "other",
         "ItemLinks": "other", "Accessibility": "Choice", "ItemsAccessibility": "Choice", "ProgressionBalancing": "NamedRange", "LocalItems": "OptionSet",
         "NonLocalItems": "OptionSet", "StartHints": "OptionSet", "StartLocationHints": "OptionSet", "ExcludeLocations": "OptionSet", "PriorityLocations": "OptionSet"}
DEFAULTS = {"Toggle": 0, "Choice": 0, "TextChoice": 0, "Range": 0, "NamedRange": 0, "FreeText": "", "OptionSet": (), "OptionList": [], "OptionDict": {}, "OptionCounter": {}}


ELSEWHERE = {"worlds.AutoWorld": ("World", "WebWorld"), "worlds.LauncherComponents": ("Component", "Type", "SuffixIdentifier", "components"),
             "settings": ("Group", "UserFilePath", "FilePath", "LocalFilePath", "OptionalUserFilePath", "UserFolderPath", "OptionalUserFolderPath", "FolderPath", "LocalFolderPath")}


class WorldProblem(Exception):
    """The file cannot be used; the text says why, for the player."""


class Unknown(Exception):
    """A value that cannot be told without running the program."""


class Library:
    """A name from Archipelago itself, or anything else that is not in the file."""

    def __init__(self, name: str) -> None:
        self.name = name


class Class:
    def __init__(self, module: "Module", node: ast.ClassDef) -> None:
        self.module, self.node, self.name = module, node, node.name


class Instance:
    """What calling a plain record class of the file gives: a NamedTuple or a dataclass with these fields."""

    def __init__(self, cls: "Class", fields: dict[str, Any]) -> None:
        self.cls, self.fields = cls, fields


class Group(tuple):
    """OptionGroup(name, options)."""


class Module:
    def __init__(self, reader: "Reader", path: str, tree: ast.Module) -> None:
        self.reader, self.path = reader, path
        self.names: dict[str, tuple] = {}
        self.changed: set[str] = set()                      # filled in by statements that are not followed
        self.known: dict[str, Any] = {}
        self.busy: set[str] = set()
        self.stars: list[tuple[int, str]] = []              # from ... import *
        self._collect(tree.body)

    def _collect(self, body: list) -> None:
        for node in body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self.names[target.id] = ("value", node.value, self.names.get(target.id))
                    elif isinstance(target, (ast.Subscript, ast.Attribute)):
                        self._touched(target)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
                self.names[node.target.id] = ("value", node.value, self.names.get(node.target.id))
            elif isinstance(node, ast.ClassDef):
                self.names[node.name] = ("class", node)
            elif isinstance(node, ast.ImportFrom):
                for each in node.names:
                    if each.name == "*":
                        self.stars.append((node.level, node.module or ""))
                    else:
                        self.names[each.asname or each.name] = ("import", node.level, node.module or "", each.name)
            elif isinstance(node, ast.Import):
                for each in node.names:
                    self.names[each.asname or each.name.split(".")[0]] = ("library", each.name)
            elif isinstance(node, (ast.If, ast.Try, ast.With)):
                for branch in (node.body, getattr(node, "orelse", [])):
                    before = {name for name, what in self.names.items() if what[0] == "value"}
                    self._collect(branch)
                    if isinstance(node, ast.If):            # set in more than one place: which one holds is not known
                        self.changed |= {target.id for each in branch if isinstance(each, ast.Assign) for target in each.targets
                                         if isinstance(target, ast.Name) and target.id in before}
            elif isinstance(node, ast.AugAssign):
                self._touched(node.target)
            elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                self._touched(node.value.func)
            elif isinstance(node, (ast.For, ast.While)):
                for inner in ast.walk(node):
                    if isinstance(inner, (ast.Assign, ast.AugAssign)):
                        for target in inner.targets if isinstance(inner, ast.Assign) else [inner.target]:
                            self._touched(target)
                    elif isinstance(inner, ast.Call):
                        self._touched(inner.func)

    def _touched(self, node: ast.AST) -> None:
        while isinstance(node, (ast.Attribute, ast.Subscript)):
            node = node.value
        if isinstance(node, ast.Name):
            self.changed.add(node.id)

    def _from_star(self, name: str) -> tuple:
        for level, source in reversed(self.stars):
            if level == 0 and name in ELSEWHERE.get(source, ()):
                return ("library", name)
            if level == 0 and not source.startswith("worlds"):
                if source == "Options" and (name in KINDS or name in ("PerGameCommonOptions", "CommonOptions", "DeathLinkMixin", "OptionGroup", "Visibility")):
                    return ("library", name)
                continue
            module = self.reader.module(self.reader.dotted(self, level, source))
            if module and (name in module.names or module.stars):
                try:
                    module.get(name)
                    return ("import", level, source, name)
                except Unknown:
                    pass
        if self.path.endswith("__init__.py") and self.reader.module(self.reader.dotted(self, 1, name)):
            return ("import", 1, "", name)                  # a module of this folder, imported somewhere
        raise Unknown(name)

    def get(self, name: str) -> Any:
        if name in self.known:
            return self.known[name]
        if name in self.changed or name in self.busy:
            raise Unknown(name)
        self.busy.add(name)
        try:
            what = self.names.get(name) or self._from_star(name)
            if what[0] == "class":
                value: Any = Class(self, what[1])
            elif what[0] == "library":
                value = Library(what[1])
            elif what[0] == "import":
                value = self.reader.imported(self, *what[1:])
            else:
                earlier = {}                                # NAMES = [*NAMES, "more"]
                if what[2] and what[2][0] == "value" and any(isinstance(node, ast.Name) and node.id == name for node in ast.walk(what[1])):
                    before = what[2][2]
                    if before is not None:
                        raise Unknown(name)
                    earlier[name] = self.reader.value(what[2][1], self, {})
                value = self.reader.value(what[1], self, earlier)
            self.known[name] = value
            return value
        finally:
            self.busy.discard(name)


BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.FloorDiv: operator.floordiv, ast.Div: operator.truediv,
          ast.Mod: operator.mod, ast.BitOr: operator.or_, ast.BitAnd: operator.and_, ast.LShift: operator.lshift}
COMPARE = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
           ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b, ast.Is: operator.is_, ast.IsNot: operator.is_not}
CALLS = {"frozenset": frozenset, "set": set, "list": list, "tuple": tuple, "dict": dict, "sorted": sorted, "len": len, "str": str, "int": int,
         "bool": bool, "min": min, "max": max, "sum": sum, "enumerate": lambda *a: list(enumerate(*a)), "zip": lambda *a: list(zip(*a)), "reversed": lambda a: list(reversed(a)),
         "abs": abs, "round": round}
METHODS = {dict: {"keys", "values", "items", "get", "copy"}, str: {"lower", "upper", "title", "replace", "strip", "split", "join", "startswith", "endswith", "capitalize"},
           set: {"union", "difference", "intersection", "copy"}, frozenset: {"union", "difference", "intersection", "copy"}, list: {"copy", "index", "count"}, tuple: {"index", "count"}}


class Reader:
    def __init__(self, sources: dict[str, str]) -> None:
        self.sources = sources                              # "folder/file.py" -> its text
        self.modules: dict[str, Optional[Module]] = {}
        self.steps, self.limit = 0, MAX_STEPS
        self.until = time.monotonic() + MAX_SECONDS
        self.depth = 0

    # ------------------------------------------------------------------ names
    def module(self, dotted: str) -> Optional[Module]:
        """The module of that dotted name inside the file, if there is one."""
        if dotted not in self.modules:
            path = dotted.replace(".", "/")
            found = next((name for name in (path + ".py", path + "/__init__.py") if name in self.sources), None)
            try:
                self.modules[dotted] = Module(self, found, ast.parse(self.sources[found])) if found else None
            except (SyntaxError, ValueError, RecursionError, MemoryError):
                self.modules[dotted] = None
        return self.modules[dotted]

    def dotted(self, where: Module, level: int, source: str) -> str:
        """The name inside the file of what an import statement names, "" for anything else."""
        if not level:
            return source[len("worlds."):] if source.startswith("worlds.") else ""
        folder = where.path.split("/")[:-1]
        folder = folder[:len(folder) - (level - 1)]
        return ".".join([*folder, *([source] if source else [])])

    def imported(self, where: Module, level: int, source: str, name: str) -> Any:
        dotted = self.dotted(where, level, source)
        if not dotted:
            return Library(name)
        inside = self.module(dotted)
        if inside and inside is not where and (name in inside.names or inside.stars):
            return inside.get(name)
        deeper = self.module(f"{dotted}.{name}")
        if deeper:
            return deeper
        if dotted.split(".")[0] in {path.split("/")[0] for path in self.sources}:
            raise Unknown(name)
        return Library(name)

    # ------------------------------------------------------------------ classes
    def bases(self, cls: Any) -> list:
        found = []
        for node in cls.node.bases:
            try:
                found.append(self.value(node, cls.module, {}))
            except Unknown:
                found.append(Library("?"))
        return found

    def line(self, cls: Any, seen: int = 0) -> Iterator[Any]:
        """The class and all it inherits from, nearest first."""
        yield cls
        if isinstance(cls, Class) and seen < 20:
            for base in self.bases(cls):
                yield from self.line(base, seen + 1)

    def own(self, cls: Class) -> dict[str, Any]:
        """The class's own attributes; one that cannot be told is Unknown itself."""
        cached = getattr(cls.node, "_own", None)
        if cached is not None:
            return cached
        found: dict[str, Any] = {}
        cls.node._own = found                               # type: ignore[attr-defined]
        for node in cls.node.body:
            if isinstance(node, ast.Assign):
                targets, value = [t for t in node.targets if isinstance(t, ast.Name)], node.value
            elif isinstance(node, ast.AnnAssign) and node.value and isinstance(node.target, ast.Name):
                targets, value = [node.target], node.value
            elif isinstance(node, (ast.For, ast.While, ast.If, ast.With)):       # makes attributes we cannot follow
                found["?"] = Unknown
                continue
            elif isinstance(node, ast.ClassDef):
                found[node.name] = Class(cls.module, node)
                continue
            else:
                self._changes(node, found)
                continue
            if not targets:
                self._changes(node, found, cls.module)
            for target in targets:
                self.limit = max(self.limit, self.steps + MAX_STEPS) if self.depth == 0 else self.limit
                self.depth += 1
                try:
                    found[target.id] = self.value(value, cls.module, dict(found))
                except Unknown:
                    found[target.id] = Unknown
                finally:
                    self.depth -= 1
        return found

    def _changes(self, node: ast.AST, found: dict, module: Optional[Module] = None) -> None:
        """A statement in a class that alters what an earlier one made, such as default["Key"] = 1."""
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Pass)):
            return
        target = node.targets[0] if isinstance(node, ast.Assign) else None
        if module and isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name) and isinstance(found.get(target.value.id), dict):
            try:
                found[target.value.id] = {**found[target.value.id], self.value(target.slice, module, dict(found)): self.value(node.value, module, dict(found))}
                return
            except (Unknown, TypeError):
                pass
        for inner in ast.walk(node):
            if isinstance(inner, ast.Name) and inner.id in found:
                found[inner.id] = Unknown

    def attribute(self, cls: Any, name: str) -> Any:
        for each in self.line(cls):
            if isinstance(each, Class):
                own = self.own(each)
                if name in own:
                    if own[name] is Unknown:
                        raise Unknown(name)
                    return own[name]
        raise Unknown(name)

    # ------------------------------------------------------------------ values
    def value(self, node: ast.AST, module: Module, local: dict) -> Any:
        try:
            result = self._value(node, module, local)
            if result is Unknown:
                raise Unknown("value")
        except Unknown:
            raise
        except (RecursionError, MemoryError, ArithmeticError, TypeError, ValueError, KeyError, IndexError, AttributeError) as exc:
            raise Unknown(type(exc).__name__) from exc
        if isinstance(result, (str, bytes, list, tuple, dict, set, frozenset)) and len(result) > MAX_SIZE:
            raise Unknown("too large")
        if isinstance(result, int) and result.bit_length() > 256:
            raise Unknown("too large")
        return result

    def _value(self, node: ast.AST, module: Module, local: dict) -> Any:
        self.steps += 1
        if self.steps > self.limit or self.steps % 1000 == 0 and time.monotonic() > self.until:
            raise Unknown("too long")
        again = lambda each: self.value(each, module, local)                        # noqa: E731
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in local:
                if local[node.id] is Unknown:
                    raise Unknown(node.id)
                return local[node.id]
            if node.id not in module.names and (node.id in CALLS or node.id == "range"):
                return Library(node.id)
            return module.get(node.id)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            entries: list = []
            for each in node.elts:
                if isinstance(each, ast.Starred):
                    entries += list(again(each.value))
                else:
                    entries.append(again(each))
            return entries if isinstance(node, ast.List) else tuple(entries) if isinstance(node, ast.Tuple) else set(entries)
        if isinstance(node, ast.Dict):
            table: dict = {}
            for key, each in zip(node.keys, node.values):
                if key is None:
                    table.update(again(each))
                else:
                    try:
                        table[again(key)] = again(each)
                    except Unknown:
                        table[again(key)] = Unknown             # often only the names matter
            return table
        if isinstance(node, ast.JoinedStr):
            return "".join(str(again(part.value)) if isinstance(part, ast.FormattedValue) else part.value for part in node.values)
        if isinstance(node, ast.UnaryOp):
            inner = again(node.operand)
            return -inner if isinstance(node.op, ast.USub) else not inner if isinstance(node.op, ast.Not) else +inner
        if isinstance(node, ast.BinOp) and type(node.op) in BINARY:
            left, right = again(node.left), again(node.right)
            if isinstance(node.op, (ast.Mult, ast.LShift)):
                sizes = [len(each) if hasattr(each, "__len__") else 1 for each in (left, right)]
                if max(sizes) * max([each for each in (left, right) if isinstance(each, int)] or [1]) > MAX_SIZE and max(sizes) > 1 or isinstance(node.op, ast.LShift) and right > 200:
                    raise Unknown("too large")
            if isinstance(node.op, ast.Mod) and isinstance(left, str):
                raise Unknown("format")
            return BINARY[type(node.op)](left, right)
        if isinstance(node, ast.BoolOp):
            result = None
            for each in node.values:
                result = again(each)
                if bool(result) == isinstance(node.op, ast.Or):
                    break
            return result
        if isinstance(node, ast.Compare):
            left = again(node.left)
            for op, each in zip(node.ops, node.comparators):
                right = again(each)
                if any(isinstance(side, (Instance, Library)) or side is Unknown for side in (left, right)):
                    raise Unknown("compare")
                if not COMPARE[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            return again(node.body if again(node.test) else node.orelse)
        if isinstance(node, ast.Subscript):
            whole = again(node.value)
            if isinstance(whole, (Library, Class, Module)):
                raise Unknown("subscript")
            if isinstance(node.slice, ast.Slice):
                return whole[slice(*(again(part) if part else None for part in (node.slice.lower, node.slice.upper, node.slice.step)))]
            return whole[again(node.slice)]
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            made: list = []
            self._loop(node.generators, module, dict(local), lambda names: made.append(
                (self.value(node.key, module, names), self._perhaps(node.value, module, names)) if isinstance(node, ast.DictComp) else self.value(node.elt, module, names)))
            return dict(made) if isinstance(node, ast.DictComp) else set(made) if isinstance(node, ast.SetComp) else made
        if isinstance(node, ast.Attribute):
            whole = again(node.value)
            if isinstance(whole, Module):
                return whole.get(node.attr)
            if isinstance(whole, Class):
                return whole.name if node.attr == "__name__" else self.attribute(whole, node.attr)
            if isinstance(whole, Library):
                return Library(node.attr)
            if isinstance(whole, Instance):
                if whole.fields.get(node.attr, Unknown) is Unknown:
                    raise Unknown(node.attr)
                return whole.fields[node.attr]
            if node.attr == "value" and isinstance(whole, (int, str)):              # of an enum's member
                return whole
            raise Unknown(node.attr)
        if isinstance(node, ast.Call):
            return self._call(node, module, local)
        raise Unknown(type(node).__name__)

    def _loop(self, generators: list, module: Module, names: dict, done: Any) -> None:
        if not generators:
            done(names)
            return
        first = generators[0]
        source = self.value(first.iter, module, names)
        if not isinstance(source, (str, list, tuple, dict, set, frozenset, range, type({}.keys()), type({}.values()), type({}.items()))):
            raise Unknown("loop")
        for entry in source:
            inner = dict(names)
            self._bind(first.target, entry, inner)
            if all(self.value(test, module, inner) for test in first.ifs):
                self._loop(generators[1:], module, inner, done)

    def _bind(self, target: ast.AST, entry: Any, names: dict) -> None:
        if isinstance(target, ast.Name):
            names[target.id] = entry
        elif isinstance(target, (ast.Tuple, ast.List)):
            parts = list(entry)
            if len(parts) != len(target.elts):
                raise Unknown("unpack")
            for each, part in zip(target.elts, parts):
                self._bind(each, part, names)
        else:
            raise Unknown("target")

    def _perhaps(self, node: ast.AST, module: Module, local: dict) -> Any:
        try:
            return self.value(node, module, local)
        except Unknown:
            return Unknown

    def _names_a_class(self, node: ast.AST, module: Module, local: dict) -> bool:
        return isinstance(node, (ast.Name, ast.Attribute)) and isinstance(self._perhaps(node, module, local), Class)

    def _record(self, cls: Class, arguments: list, named: dict) -> Instance:
        """A record, if the class is one: anything with an __init__ or __new__ of its own may do as it likes."""
        fields: dict[str, Any] = {}
        for each in reversed(list(self.line(cls))):
            if isinstance(each, Class):
                if any(isinstance(node, ast.FunctionDef) and node.name in ("__init__", "__new__", "__post_init__") for node in each.node.body):
                    raise Unknown("made by a function")
                own = self.own(each)
                fields.update({node.target.id: own.get(node.target.id, Unknown) for node in each.node.body
                               if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)})
        if len(arguments) > len(fields):
            raise Unknown("record")
        return Instance(cls, {**fields, **dict(zip(fields, arguments)), **named})

    def _call(self, node: ast.Call, module: Module, local: dict) -> Any:
        arguments = []
        record = self._names_a_class(node.func, module, local)
        for each in node.args:
            if isinstance(each, ast.Starred):
                arguments += list(self.value(each.value, module, local))
            else:
                arguments.append(self._perhaps(each, module, local) if record else self.value(each, module, local))
        named = {each.arg: self._perhaps(each.value, module, local) if record else self.value(each.value, module, local) for each in node.keywords if each.arg}
        if isinstance(node.func, ast.Attribute):
            whole = self.value(node.func.value, module, local)
            if type(whole) in METHODS and node.func.attr in METHODS[type(whole)] and not named:
                if node.func.attr == "replace" and len(whole) * len(str(arguments[1])) > MAX_SIZE:
                    raise Unknown("too large")
                result = getattr(whole, node.func.attr)(*arguments)
                return list(result) if node.func.attr in ("keys", "values", "items") else result
            if node.func.attr == "fromkeys" and isinstance(whole, Library) and whole.name == "dict":
                return dict.fromkeys(*arguments)
        function = self.value(node.func, module, local)
        if isinstance(function, Class):
            return self._record(function, arguments, named)
        if not isinstance(function, Library):
            raise Unknown("call")
        if function.name == "OptionGroup":
            both = [*arguments, *(named[key] for key in ("name", "options") if key in named)]
            return Group((both[0], list(both[1])))
        if function.name == "range":
            made = range(*arguments)
            if len(made) > MAX_SIZE:
                raise Unknown("too large")
            return made
        if function.name in ("Counter", "OrderedDict", "MappingProxyType"):
            return dict(arguments[0]) if arguments and isinstance(arguments[0], dict) else dict(named)
        if function.name in CALLS and set(named) <= {"reverse"}:
            return CALLS[function.name](*arguments, **named) if function.name == "sorted" or not named else dict(*arguments, **named)
        if function.name == "dict":
            return dict(*arguments, **named)
        raise Unknown(function.name)


# --------------------------------------------------------------------------- options
def _plain(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _plain(each) for key, each in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted((_plain(each) for each in value), key=str)
    if isinstance(value, (list, tuple, range)):
        return [_plain(each) for each in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    raise Unknown("value")


class Options:
    def __init__(self, reader: Reader, common: dict[str, dict]) -> None:
        self.reader, self.common = reader, common

    def get(self, cls: Any, name: str, otherwise: Any) -> Any:
        """An attribute, or otherwise if nothing in the file sets it. Unknown if it is set but cannot be told."""
        for each in self.reader.line(cls):
            if isinstance(each, Class):
                own = self.reader.own(each)
                if name in own:
                    return self.reader.attribute(each, name)
        return otherwise

    def one(self, cls: Any, group: str) -> dict:
        line = list(self.reader.line(cls))
        library = next((each.name for each in line if isinstance(each, Library) and each.name in KINDS), "")
        kind = KINDS.get(library, "")
        if not kind or kind in ("other",):
            raise Unknown("kind")
        for each in line:
            if isinstance(each, Class) and "?" in self.reader.own(each):
                raise Unknown("made by a loop")
        base = next((spec for name, spec in self.common.items() if name.replace("_", "") == library.lower().replace("startinventorypool", "startinventory")
                     .replace("itemsaccessibility", "accessibility")), None)
        if isinstance(cls, Library) and base:
            return {**(base if library != "ItemsAccessibility" else self.with_items(base)), "group": group, **({"label": "Start Inventory from Pool"} if library == "StartInventoryPool" else {})}
        if isinstance(cls, Library) and library != "DeathLink":
            raise Unknown("kind")
        if base and library == "ItemsAccessibility":
            base = self.with_items(base)
        text = next((ast.get_docstring(each.node) for each in line if isinstance(each, Class) and ast.get_docstring(each.node)), "") or \
            ("When you die, everyone who enabled death link dies. Of course, the reverse is true too." if library == "DeathLink" else "")
        label = self.get(cls, "display_name", "Death Link" if library == "DeathLink" else (base or {}).get("label", cls.name))
        default = self.get(cls, "default", 1 if library == "DefaultOnToggle" else (base or {}).get("default", DEFAULTS.get(kind, 0)))
        spec = {"kind": kind, "label": str(label), "help": inspect.cleandoc(text).replace("**", "").replace("``", ""), "group": group, "default": _plain(default)}
        if kind in ("Range", "NamedRange"):
            spec["min"], spec["max"] = self.get(cls, "range_start", (base or {}).get("min", 0)), self.get(cls, "range_end", (base or {}).get("max", 1))
            spec["special"] = _plain(self.get(cls, "special_range_names", (base or {}).get("special", {})) if kind == "NamedRange" else {})
            if not isinstance(spec["min"], int) or not isinstance(spec["max"], int):
                raise Unknown("range")
        elif kind in ("Choice", "TextChoice"):
            options, lookup = self.choices(line, base)
            if not lookup:
                raise Unknown("choices")
            spec["choices"] = [[name, name.replace("_", " ").title(), value] for value, name in lookup.items()]
            for word, switch in (("off", "false"), ("on", "true")):         # Archipelago takes these for each other
                if word in options:
                    options.setdefault(switch, options[word])
            spec["aliases"] = {name: lookup[value] for name, value in options.items() if value in lookup and name != lookup[value]}
            if isinstance(default, (int, str)) and default in lookup:
                spec["default"] = lookup[default]
        elif kind == "Toggle":
            spec["default"] = bool(default) if not isinstance(default, str) else default
        elif kind in ("OptionSet", "OptionList", "OptionCounter", "OptionDict"):
            try:
                if any(isinstance(node, ast.FunctionDef) and node.name == "__init_subclass__" for each in line if isinstance(each, Class) for node in each.node.body):
                    raise Unknown("keys")                   # it may add names of its own
                spec["keys"] = [str(each) for each in _plain(self.get(cls, "valid_keys", []) or [])]
            except Unknown:                                 # the form then takes any name, unchecked
                spec["keys"], spec["open"] = [], True
            items = self.get(cls, "verify_item_name", library in ("ItemSet", "ItemDict", "StartInventoryPool", "StartInventory", "LocalItems", "NonLocalItems", "StartHints"))
            places = self.get(cls, "verify_location_name", library in ("LocationSet", "ExcludeLocations", "PriorityLocations", "StartLocationHints"))
            spec["names"] = "" if spec.get("open") else "items" if items else "locations" if places else ""
            for limit in ("min", "max"):
                found = self.get(cls, limit, 0 if limit == "min" and library == "ItemDict" else None)
                if found is not None:
                    spec[limit] = found
        return spec

    @staticmethod
    def with_items(base: dict) -> dict:
        """The accessibility of games that can also promise every item."""
        return {**base, "default": "items", "choices": [*base["choices"], ["items", "Items", 1]], "aliases": {name: to for name, to in base["aliases"].items() if name != "items"}}

    def choices(self, line: list, base: Optional[dict]) -> tuple[dict, dict]:
        options: dict[str, Any] = {}
        lookup: dict[Any, str] = {}
        if base and base["kind"] == "Choice":
            lookup = {number: name for name, _label, number in base["choices"]}
            options = {**{name: number for number, name in lookup.items()}, **{alias: next(n for n, name in lookup.items() if name == to) for alias, to in base["aliases"].items()}}
        for each in reversed(line):
            if isinstance(each, Class):
                own = self.reader.own(each)
                found = {name[7:].lower(): value for name, value in own.items() if name.startswith("option_")}
                if Unknown in found.values():
                    raise Unknown("choices")
                lookup.update({value: name for name, value in found.items()})
                options.update(found)
                options.update({name[6:].lower(): value for name, value in own.items() if name.startswith("alias_") and value is not Unknown})
        return options, lookup

    def fields(self, cls: Any) -> dict[str, Any]:
        """{yaml name: its class, or Unknown} of the world's options dataclass."""
        found: dict[str, Any] = {}
        if isinstance(cls, Library):
            if cls.name == "DeathLinkMixin":
                found["death_link"] = Library("DeathLink")
            elif cls.name not in ("PerGameCommonOptions", "CommonOptions", "object", "Protocol"):
                raise Unknown("options")
            return found
        for base in reversed(self.reader.bases(cls)):
            found.update(self.fields(base))
        for node in cls.node.body:
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                try:
                    kind = node.annotation
                    if isinstance(kind, ast.Constant) and isinstance(kind.value, str):
                        kind = ast.parse(kind.value, mode="eval").body
                    found[node.target.id] = self.reader.value(kind, cls.module, {})
                except (Unknown, SyntaxError):
                    found[node.target.id] = Unknown
        return found


# --------------------------------------------------------------------------- the file
def _sources(path: str) -> tuple[dict[str, str], dict, bool]:
    """(the program's texts by path, the manifest, whether it is there only compiled)."""
    sources, manifest, total, compiled = {}, {}, 0, False
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_FILES:
                raise WorldProblem("This file is too large to be read here.")
            for entry in entries:
                name = entry.filename.replace("\\", "/")
                compiled = compiled or name.endswith(".pyc")
                if not name.endswith((".py", "archipelago.json")) or "/test/" in name or "/tests/" in name:
                    continue
                total += entry.file_size
                if entry.file_size > MAX_FILE or total > MAX_TOTAL:
                    raise WorldProblem("This file is too large to be read here.")
                with archive.open(entry) as handle:
                    raw = handle.read(MAX_FILE + 1)
                if name.endswith(".py"):
                    sources[name] = raw.decode("utf-8-sig", "replace")
                elif name.count("/") <= 1:
                    try:
                        found = json.loads(raw.decode("utf-8-sig"))
                        manifest = found if isinstance(found, dict) else {}
                    except ValueError:
                        pass
    except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError) as exc:
        raise WorldProblem("That is not a world file that can be opened.") from exc
    return sources, manifest, compiled and not sources


def _worlds(reader: Reader) -> Iterator[Class]:
    """The classes that are worlds: they name their game and derive from World."""
    for name in sorted(reader.sources, key=lambda path: (path.count("/"), not path.endswith("__init__.py"), path)):
        if "World" not in reader.sources[name]:
            continue
        module = reader.module(name[:-3].removesuffix("/__init__").replace("/", "."))
        for cls in [each for each in (module.names if module else {}) if module.names[each][0] == "class"]:
            found = module.get(cls)
            if "game" in reader.own(found) and any(isinstance(each, Library) and each.name.endswith("World") and not each.name.endswith("WebWorld") for each in reader.line(found)):
                yield found


def read(path: str, common: dict[str, dict], archipelago: str) -> dict:
    """The options of the game in a world file. common are the options every game has."""
    sources, manifest, compiled = _sources(path)
    if compiled:
        raise WorldProblem("This world file holds only compiled code, which cannot be read here. Use the .apworld from the game's own download page.")
    reader = Reader(sources)
    options = Options(reader, common)
    world = next(_worlds(reader), None)
    if world is None:
        raise WorldProblem("No Archipelago game was found in that file.")
    try:
        game = str(manifest.get("game") or reader.attribute(world, "game"))
    except Unknown:
        raise WorldProblem("The name of the game in that file could not be read.") from None
    try:
        fields = options.fields(reader.attribute(world, "options_dataclass"))
    except Unknown:
        raise WorldProblem(f"The options of {game} are put together in a way that cannot be read here.") from None

    try:
        web = reader.attribute(world, "web")
        web = web.cls if isinstance(web, Instance) else web
    except Unknown:                                         # web = SomeWebWorld()
        web = next((_called(reader, world.module, node) for node in world.node.body if isinstance(node, (ast.Assign, ast.AnnAssign))
                    and any(isinstance(t, ast.Name) and t.id == "web" for t in (node.targets if isinstance(node, ast.Assign) else [node.target]))), None)
    groups, presets = [], {}
    if isinstance(web, Class):
        for name in ("option_groups", "options_presets"):
            try:
                value = reader.attribute(web, name)
            except Unknown:
                continue
            if name == "option_groups":
                groups = [group for group in value if isinstance(group, Group)]
            elif isinstance(value, dict):
                presets = value
    group_of = {id(cls.node): name for name, members in groups for cls in members if isinstance(cls, Class)}
    group_of_library = {cls.name: name for name, members in groups for cls in members if isinstance(cls, Library)}

    shown, by_hand = {**common}, []
    for name, cls in fields.items():
        group = group_of.get(id(cls.node), "Game Options") if isinstance(cls, Class) else group_of_library.get(getattr(cls, "name", ""), "Game Options")
        if group == "Game Options" and (name in common or name == "start_inventory_from_pool"):
            group = common.get(name, {}).get("group", "Item & Location Options")
        try:
            if cls is Unknown:
                raise Unknown(name)
            if any(isinstance(each, Library) and each.name == "Removed" for each in reader.line(cls)):
                continue
            visible = options.get(cls, "visibility", 15)
            if isinstance(visible, Library):
                visible = {"none": 0, "template": 1, "simple_ui": 2, "complex_ui": 4, "spoiler": 8, "all": 15}.get(visible.name, 15)
            if not int(visible) & 6:
                continue
            shown[name] = options.one(cls, group)
            json.dumps(shown[name])
        except (Unknown, TypeError, ValueError, RecursionError):
            shown.pop(name, None)
            by_hand.append(name)
    names = {}
    for kind, attribute in (("items", "item_name"), ("locations", "location_name")):
        try:
            names[kind] = sorted({*map(str, reader.attribute(world, f"{attribute}_to_id"))})
        except (Unknown, TypeError):
            names[kind] = []
    made = {}
    for title, values in presets.items():
        made[str(title)] = {}
        for name, value in (values.items() if isinstance(values, dict) else ()):
            try:
                made[str(title)][str(name)] = _plain(value)
            except Unknown:
                pass
    order = list(dict.fromkeys(["Game Options", *(str(name) for name, _members in groups), "Item & Location Options"]))
    version = str(manifest.get("world_version") or "")
    if not version:
        try:
            version = str(reader.attribute(world, "world_version"))
        except Unknown:
            pass
    version = ".".join(str(int(part)) for part in version.split(".")) if re.fullmatch(r"\d{1,6}\.\d{1,6}\.\d{1,6}", version) else "0.0.0"
    return {"game": game, "version": version, "groups": order, "options": shown,
            "presets": made, **names, "archipelago": archipelago, "by_hand": by_hand, "loose": True}


def _called(reader: Reader, module: Module, node: ast.AST) -> Any:
    """The class in an assignment such as web = SomeWebWorld()."""
    value = node.value                                      # type: ignore[attr-defined]
    try:
        return reader.value(value.func, module, {}) if isinstance(value, ast.Call) else None
    except Unknown:
        return None


# --------------------------------------------------------------------------- how the game is started
PATHS = ("UserFilePath", "FilePath", "LocalFilePath", "OptionalUserFilePath", "SNESRomPath", "UserFolderPath", "OptionalUserFolderPath", "FolderPath", "LocalFolderPath")


def about(path: str) -> dict:
    """What a world file shows of how its game is set up and started.

    {"game", "version", "folder", "patch": [file endings], "clients": [names in the Archipelago Launcher, "" for one that cannot be read],
     "files": [{"key": its name in host.yaml, "label", "exe", "folder"}], "bizhawk", "sni", "guides": {name: text}}"""
    sources, manifest, compiled = _sources(path)
    if compiled:
        raise WorldProblem("This world file holds only compiled code, which cannot be read here. Use the .apworld from the game's own download page.")
    reader = Reader(sources)
    world = next(_worlds(reader), None)
    if world is None:
        raise WorldProblem("No Archipelago game was found in that file.")
    try:
        game = str(manifest.get("game") or reader.attribute(world, "game"))
    except Unknown:
        raise WorldProblem("The name of the game in that file could not be read.") from None
    folder = world.module.path.split("/")[0]
    version = str(manifest.get("world_version") or "")
    if not version:
        try:
            version = str(reader.attribute(world, "world_version"))
        except Unknown:
            pass
    patch, clients, files = [], [], []
    settings_key = f"{folder}_options"
    try:
        settings_key = str(reader.attribute(world, "settings_key"))
    except Unknown:
        pass
    whole = "\n".join(sources.values())
    for name in sorted(sources):
        if not re.search(r"patch_file_ending|Component\(|Group\)", sources[name]):
            continue
        module = reader.module(name[:-3].removesuffix("/__init__").replace("/", "."))
        if not module:
            continue
        for cls in [each for each, what in module.names.items() if what[0] == "class"]:
            try:
                found = module.get(cls)
                own = reader.own(found)
                if isinstance(own.get("patch_file_ending"), str):
                    patch.append(own["patch_file_ending"])
                if any(isinstance(each, Library) and each.name == "Group" for each in reader.line(found)):
                    files += _files(reader, found, settings_key)
            except Unknown:
                continue
        for node in ast.walk(ast.parse(sources[name])):
            if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "Component":
                label = node.args[0] if node.args else next((each.value for each in node.keywords if each.arg == "display_name"), None)
                kind = ast.unparse(node)
                try:
                    text = str(reader.value(label, module, {})) if label is not None else ""
                except Unknown:
                    if "Type.CLIENT" in kind:
                        clients.append("")                  # there is one, but its name is not clear
                    continue
                if text and ("Type.CLIENT" in kind or re.search("client", text, re.I) and not re.search(r"Type\.(TOOL|ADJUSTER|MISC|HIDDEN)\b", kind)):
                    clients.append(text)
    return {"game": game, "version": version, "folder": folder, "patch": sorted(set(patch)), "clients": list(dict.fromkeys(clients)), "files": files,
            "bizhawk": "BizHawkClient" in whole, "sni": "SNIClient" in whole, "guides": _guides(path)}


def _files(reader: Reader, group: Class, settings_key: str) -> list[dict]:
    """The files a world asks for, from its settings class."""
    found = []
    for node in group.node.body:
        if not isinstance(node, ast.AnnAssign) or not isinstance(node.target, ast.Name):
            continue
        kinds = [node.annotation] if not isinstance(node.annotation, (ast.Subscript, ast.BinOp)) else list(ast.walk(node.annotation))
        for kind in kinds:
            if not isinstance(kind, (ast.Name, ast.Attribute)):
                continue
            try:                                            # the class may be inside the settings class
                inner = next((each for each in group.node.body if isinstance(each, ast.ClassDef) and each.name == getattr(kind, "id", "")), None)
                cls = Class(group.module, inner) if inner else reader.value(kind, group.module, {})
                line = list(reader.line(cls))
                base = next((each.name for each in line if isinstance(each, Library) and each.name in PATHS), "")
                if not base:
                    continue
                own = {name: value for each in reversed(line) if isinstance(each, Class) for name, value in reader.own(each).items()}
            except Unknown:
                continue
            label = own.get("description")
            found.append({"key": f"{settings_key}.{node.target.id}", "label": label if isinstance(label, str) else "", "exe": own.get("is_exe") is True, "folder": "Folder" in base})
            break
    return found


def _guides(path: str) -> dict[str, str]:
    """The world's own guides in English, by file name."""
    found = {}
    with zipfile.ZipFile(path) as archive:
        for entry in archive.infolist():
            name = entry.filename.replace("\\", "/")
            if "/docs/" in name and name.endswith(".md") and entry.file_size < 1024 * 1024 and re.search(r"setup|guide|install|_en\.md$", name.rsplit("/", 1)[1], re.I) \
                    and not re.search(r"(^|[_/])(de|es|fr|it|pl|pt|br|ptbr|ru|sv|tr|ja|zh|nl|cs|fi|hu)(\.md$|_)", name.rsplit("/", 1)[1], re.I):
                found[name] = archive.read(entry).decode("utf-8-sig", "replace")
    return found
