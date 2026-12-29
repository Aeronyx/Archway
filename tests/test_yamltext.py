"""Tests for the yaml reader and writer. Expected values are PyYAML's."""
import math
import random
import time
import unittest

from archway.yamltext import YamlError, dump, load


def typed(value: object) -> object:
    """A form of value in which 1, 1.0 and True, and -0.0 and 0.0, differ."""
    if isinstance(value, dict):
        return "dict", [(typed(key), typed(item)) for key, item in value.items()]
    if isinstance(value, list):
        return "list", [typed(item) for item in value]
    return type(value).__name__, repr(value)


class YamlCase(unittest.TestCase):
    def same(self, actual: object, expected: object) -> None:
        self.assertEqual(typed(actual), typed(expected))

    def loads(self, cases: dict[str, object]) -> None:
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.same(load(text), expected)

    def rejects(self, *texts: str) -> None:
        for text in texts:
            with self.subTest(text=text[:60]), self.assertRaises(YamlError) as caught:
                load(text)
            message = str(caught.exception)
            self.assertRegex(message, r"\ALine \d+: .*\.\Z")


class ScalarTests(YamlCase):
    def test_booleans_and_null(self) -> None:
        for word in ("yes", "true", "on"):
            for text in (word, word.capitalize(), word.upper()):
                self.same(load(text), True)
        for word in ("no", "false", "off"):
            for text in (word, word.capitalize(), word.upper()):
                self.same(load(text), False)
        self.loads({"": None, "~": None, "null": None, "Null": None, "NULL": None,
                    "# only a comment": None, "a:": {"a": None}, "- ": [None]})
        for text in ("y", "n", "Y", "yEs", "tRue", "oN", "nUll", "none", "None"):
            self.same(load(text), text)

    def test_ints(self) -> None:
        self.loads({
            "0": 0, "-0": 0, "12": 12, "+12": 12, "-12": -12, "1_000": 1000, "010": 8, "-010": -8,
            "0_7": 7, "0x1F": 31, "-0x_f": -15, "0b101": 5, "1:30": 90, "-1:30": -90,
            "190:20:30": 685230,
        })

    def test_floats(self) -> None:
        self.loads({
            "1.5": 1.5, "1.": 1.0, ".5": 0.5, "-1.5": -1.5, "-0.0": -0.0, "1_0.2_5": 10.25,
            "1.0e+3": 1000.0, "1.5E-1": 0.15, "1:30.5": 90.5, ".inf": math.inf,
            "-.INF": -math.inf, "+.Inf": math.inf,
        })
        self.assertTrue(math.isnan(load(".NaN")))

    def test_number_lookalikes_are_text(self) -> None:
        for text in ("1e5", "1.5e3", "08", "0o7", "0.6.7", "1:60", "1,000", "0X1F", "-.5", "+.5",
                     "0xg", "1-2", "-a", "--", "._5", "-.nan", "12 a", "_1", "01:30", ".", "+"):
            self.same(load(text), text)

    def test_quoted_stays_text(self) -> None:
        self.loads({
            "'false'": "false", '"12"': "12", "''": "", '""': "", "'it''s'": "it's",
            "'a\\n'": "a\\n", "'say \"x\"'": 'say "x"', '"it\'s"': "it's",
            r'"\t\n\\\"\/\0\x41\u00e9\U0001F600\_"': "\t\n\\\"/\0A\u00e9\U0001f600\u00a0",
            "'2020-01-01'": "2020-01-01", "'<<'": "<<", "'a: b # c'": "a: b # c",
            "'a'#c": "a",
        })

    def test_plain_text(self) -> None:
        self.loads({
            "a b  c ": "a b  c", "a#b": "a#b", "a #b": "a", "a:b": "a:b", "http://x/y?z": "http://x/y?z",
            "it's": "it's", "a [b] {c}, d": "a [b] {c}, d", "a & b * c!": "a & b * c!",
            ":x": ":x", "?x": "?x", "-x": "-x", "\u00e9\U0001f600": "\u00e9\U0001f600",
        })

    def test_text_over_several_lines(self) -> None:
        self.loads({
            "a: b\n  c\n d": {"a": "b c d"}, "a: b\n\n\n  c": {"a": "b\n\nc"}, "a: 1\n  2": {"a": "1 2"},
            "a: b\n  - c": {"a": "b - c"}, "a:\n  b\n  c\nd: e": {"a": "b c", "d": "e"},
            "a: 'b \n  c'": {"a": "b c"}, "a: 'b\n\n  c\n  '": {"a": "b\nc "},
            'a: "b \\\n   c"': {"a": "b c"}, 'a: "b\\n\n  c"': {"a": "b\n c"}, "'a\nb'": "a b",
            "[a\n b, 'c\nd']": ["a b", "c d"],
        })

    def test_block_text(self) -> None:
        self.loads({
            "a: |\n  x\n   y\n\n  z\n\nb: 1": {"a": "x\n y\n\nz\n", "b": 1},
            "a: |-\n  x\n\n": {"a": "x"}, "a: |+\n  x\n\n": {"a": "x\n\n"}, "a: |\n  x": {"a": "x"},
            "a: >\n  x\n  y\n\n  z\n": {"a": "x y\nz\n"},
            "a: >\n  x\n    y\n  z\n": {"a": "x\n  y\nz\n"},
            "a: >-\n  x\n  y": {"a": "x y"}, "a: |2-\n   x\n  y\n": {"a": " x\ny"},
            "a: |-1\n  x\n": {"a": " x"}, "a: | # note\n  # text\n": {"a": "# text\n"},
            "a: |": {"a": ""}, "a: |2": {"a": ""}, "a: >+2": {"a": ""}, "a: |\nb: 1": {"a": "", "b": 1},
            "- |\n x\n- y": ["x\n", "y"], "a: |\n  x\t\n  \ty\n": {"a": "x\t\n\ty\n"},
            "--- |\n x\n": "x\n", "a: |\n\n  x\n # end\nb: 1": {"a": "\nx\n", "b": 1},
        })


class StructureTests(YamlCase):
    def test_block(self) -> None:
        self.loads({
            "a: 1\nb:\n  c: x\n  d:\n    e: y\nf: 2": {"a": 1, "b": {"c": "x", "d": {"e": "y"}}, "f": 2},
            "a:\n- 1\n- 2\nb: 3": {"a": [1, 2], "b": 3}, "a:\n  - 1\n  - 2\nb: 3": {"a": [1, 2], "b": 3},
            "- a: 1\n  b: 2\n- c: 3": [{"a": 1, "b": 2}, {"c": 3}], "- - 1\n  - 2\n- 3": [[1, 2], 3],
            "-\n  a: 1\n-\n- 2": [{"a": 1}, None, 2], "- a:\n  - 1\n  b: 2": [{"a": [1], "b": 2}],
            "a:\nb:\n": {"a": None, "b": None}, "a:\n  -\n  - 1": {"a": [None, 1]},
            "'a: b' : 1\n\"c\": 2": {"a: b": 1, "c": 2}, "a b: 1": {"a b": 1},
            "  a: 1\n  b: 2": {"a": 1, "b": 2},
        })

    def test_flow(self) -> None:
        self.loads({
            "[]": [], "{}": {}, "[ ]": [], "[a, 'b', 3, yes, ]": ["a", "b", 3, True],
            "{a: 1, 'b': [x, {c: }], d}": {"a": 1, "b": ["x", {"c": None}], "d": None},
            '{"a":1,"b":"c"}': {"a": 1, "b": "c"}, "[a: 1, b]": [{"a": 1}, "b"], "{a:1}": {"a:1": None},
            "a: [\n  1, # one\n\n  2\n]\nb: {\nc: 3\n}": {"a": [1, 2], "b": {"c": 3}},
            "[http://x, -, -1]": ["http://x", "-", -1],
            "[a#b, c #d\n]": ["a#b", "c"],
        })

    def test_keys_keep_their_type(self) -> None:
        self.loads({"2: a\n'2': b\nyes: c\n~: d\n1.5: e\n0x10: f":
                    {2: "a", "2": "b", True: "c", None: "d", 1.5: "e", 16: "f"}})

    def test_document_frame(self) -> None:
        self.loads({
            "\ufeffa: 1\r\nb: |\r\n  x\r\n  y\r\nc: 'd\r\n  e'\r\n": {"a": 1, "b": "x\ny\n", "c": "d e"},
            "# hi\n---\na: 1\n": {"a": 1}, "%YAML 1.1\n---\na: 1\n...\n# end\n": {"a": 1},
            "\ufeff%YAML 1.2 # v\n--- [1]": [1], "---": None, "--- a": "a", "a: 1\r# x\rb: 2": {"a": 1, "b": 2},
            "a: 1 # x\n   # y\n\n  \nb: 2": {"a": 1, "b": 2}, "a\n...": "a", "a: ---": {"a": "---"},
            "a: 1\n---x: 2": {"a": 1, "---x": 2},
        })

    def test_player_yaml(self) -> None:
        text = ("name: Meat{NUMBER}\ndescription: 'Made: by hand'\ngame:\n  Skul: 50\n  'A: B': 0\n"
                "requires:\n  version: 0.6.7\nSkul:\n  death_link:\n    'true': 0\n    false: 50\n"
                "  range: random-range-1-5\n  start_inventory: {Sword: 1}\n  local_items: []\n")
        self.same(load(text), {
            "name": "Meat{NUMBER}", "description": "Made: by hand", "game": {"Skul": 50, "A: B": 0},
            "requires": {"version": "0.6.7"},
            "Skul": {"death_link": {"true": 0, False: 50}, "range": "random-range-1-5",
                     "start_inventory": {"Sword": 1}, "local_items": []}})


class RejectTests(YamlCase):
    def test_unsupported(self) -> None:
        self.rejects(
            "a: &x 1", "a: *x", "a: !!str 1", "!x a", "<<: {a: 1}", "a: <<", "=: 1", "a: =",
            "? a\n: 1", "[? a]", "[a?b]", "[what?]", "a: 2020-01-01", "a: 2020-1-1 10:00:00",
            "a: 1\n---\nb: 2", "---\n---", "a\n...\nb", "%TAG ! x\n---\na", "%YAML 2.0\n---\na", "%YAML 1.1\na: 1",
            "[a]: 1", "{a: 1}: 1", "{[a]: 1}", "0b_", "0x_", "1" * 5000, "1" + ":1" * 3000)

    def test_tabs(self) -> None:
        self.rejects("a:\n\tb: 1", "\ta: 1", "a:\t1", "a: 1\t", "-\ta", "a: b\tc", "[a,\tb]", "a: |\n\tx",
                     "a: |\n  \tx")

    def test_duplicates(self) -> None:
        self.rejects("a: 1\na: 2", "a: 1\n'a': 2", "{a: 1, a: 2}", "x:\n  1: a\n  0x1: b", "yes: 1\ntrue: 2")

    def test_broken(self) -> None:
        self.rejects(
            "a:\n    b: 1\n  c: 2", "a: 1\n b: 2", "  a: 1\nb: 2", "a: 1\n- b", "- a\nb: 1", "- a\nb", "a: 1\nb",
            "a: b: c", "a: - b", "- a\n - b\n  c: 1", "a: 'b", 'a: "b', "a: 'b' c", "a: 'b\n---\n'", r'"\q"', r'"\x4"',
            r'"\ud800"', r'"\U00110000"', "[a", "{a: 1", "[a]]", "]", "[a}", "[a b: 1", "[,]", "[a,,b]", "['a' b]",
            "{a: 1 b: 2}", "{a:}", "[- a]", "a: @b", "a: `b", "a: %b", "a: ,b", "a: |x\n  b", "a: |0\n  b", "[|]",
            ": a", "a\nb: 1", "a: \x00", "a: \x07", "a: \x85", "a: \u2028", "a: \ufeffb", "a: \ud800",
            "a" * 1100 + ": 1")

    def test_line_number_and_message(self) -> None:
        for text, start in {"a: 1\nb: *x": "Line 2:", "a: 1\n\n\ta: 2": "Line 3:",
                            "a: 1\r\nb: 2\r\na: 3": "Line 3: 'a' is in here twice.",
                            "a: 1\nb: 'c\nd: 1\n": "Line 2:", "a: 1\nfoo\nb: 1": "Line 2:"}.items():
            with self.subTest(text=text), self.assertRaises(YamlError) as caught:
                load(text)
            self.assertTrue(str(caught.exception).startswith(start), str(caught.exception))

    def test_hostile_input_ends_quickly(self) -> None:
        size = 20000
        start = time.perf_counter()
        self.rejects("[" * size, "{a: " * size, "- " * size, "[" * 90 + "a, " * size,
                     "\n".join(" " * n + "a:" for n in range(300)), "'" + "\n" * size, "a: |\n" + "\n" * size + "\tx")
        load("a: " + "b " * size)
        load("[" + "a, " * size + "]")
        load("a: 1" + ":1" * size + "x")
        self.assertLess(time.perf_counter() - start, 1.5)

    def test_depth_limit(self) -> None:
        self.same(load("[" * 100 + "]" * 100), load(dump(load("[" * 100 + "]" * 100))))
        self.rejects("[" * 101 + "]" * 101)


class DumpTests(YamlCase):
    def round_trip(self, value: object) -> None:
        with self.subTest(value=value):
            self.same(load(dump(value)), value)

    def test_layout(self) -> None:
        self.assertEqual(
            dump({"name": "Meat", "game": "Skul: The Hero Slayer",
                  "x": {"on": True, "list": ["a", {"b": 1, "c": [None]}, [1, 2]], "e": [], "f": {}}, 5: 1.5}),
            "name: Meat\ngame: 'Skul: The Hero Slayer'\nx:\n  'on': true\n  list:\n    - a\n    - b: 1\n"
            "      c:\n        - null\n    - - 1\n      - 2\n  e: []\n  f: {}\n5: 1.5\n")

    def test_strings(self) -> None:
        plain = ("a", "Beast's Claw", "random-range-1-5", "1e5", "a:b", "a#b", "\u00e9\U0001f600", "0o7", "a, [b]")
        for text in plain:
            self.assertEqual(dump(text), text + "\n")
        quoted = (
            "", " ", " a", "a ", "false", "off", "Yes", "NO", "null", "~", "12", "-1", "010", "1_0", "0x1", "1:30", "1.5",
            ".inf", ".nan", "0.6.7", "2020-01-01", "<<", "=", "#", "#a", "a #b", "a: b", "a:", ":", "-", "- a", "---",
            "...", "? a", "&a", "*a", "!a", "|", ">", "'", '"', "''", "%a", "@a", "`a", "[a]", "{a}", ",a", "a\n", "\na",
            "a\n\n b", "a\tb", "\t", "a\r\nb", "\\", "\\n", "\0", "\x07", "\x7f", "\x85", "\xa0", "\u2028", "\u2029",
            "\ufeff", "\ufffe", "Skul: The Hero Slayer", "it's: \"x\"")
        for text in plain + quoted:
            self.round_trip(text)
            self.round_trip({text: text})
            self.round_trip([text, [text], {"k": {text: [text]}}])

    def test_other_scalars(self) -> None:
        for value in (None, True, False, 0, -5, 10 ** 30, 0.0, -0.0, 1.5, 1e16, 1e-7, 1.5e300, -2.5e-9, math.inf,
                      -math.inf):
            self.round_trip(value)
            self.round_trip({"k": value})
            self.round_trip({value: [value]})
        self.assertTrue(math.isnan(load(dump(math.nan))))

    def test_cannot_be_saved(self) -> None:
        endless: list[object] = []
        endless.append(endless)
        for value in ((1, 2), {1}, b"a", {(1, 2): 3}, "\ud800", endless, {"a" * 1100: 1}, 10 ** 5000):
            with self.assertRaises(YamlError):
                dump(value)

    def test_random_values(self) -> None:
        rng = random.Random(7)
        pieces = ["a", "B", " ", "  ", ":", "#", "-", "'", '"', "\n", "\t", "\\", "1", "0", ".", "_", "yes", "no", "e",
                  "[", "]", "{", "}", ",", "?", "!", "&", "*", "|", ">", "%", "@", "\u00e9", "\u2028", "=", "<", "~"]

        def scalar() -> object:
            if rng.random() < 0.2:
                return rng.choice([None, True, False, rng.randint(-99, 99), rng.uniform(-1, 1)])
            return "".join(rng.choices(pieces, k=rng.randint(0, 6)))

        def value(depth: int) -> object:
            kind = rng.random()
            if depth == 0 or kind < 0.4:
                return scalar()
            if kind < 0.7:
                return [value(depth - 1) for _ in range(rng.randint(0, 3))]
            return {scalar(): value(depth - 1) for _ in range(rng.randint(0, 3))}

        for _ in range(1500):
            item = value(4)
            if typed(load(dump(item))) != typed(item):
                self.fail(f"{item!r} was written as {dump(item)!r}")


if __name__ == "__main__":
    unittest.main()
