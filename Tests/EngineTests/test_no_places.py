"""Nothing in the shipped engine names a place: places come from the game's data and from what the
engine has seen (Engine/places.py, door_map.py, worlds.py), so it works in the next world and for
another player's wizard.

The check reads every Engine/*.py and fails on, outside comments and docstrings:
- a zone path ("World/XX_Street", "Housing_X/Interior");
- a navigator display name with its world tag ("WC unicorn way");
- a short text (a value, a notice) naming a world or a place (a sample of names, below);
- coordinates: numbers given to XYZ, goto or teleport, or three numbers in a row of the size
  of a spot in a zone.
Comments and docstrings may tell where something was seen; code may not depend on it.

Probes and their places belong in Tools/Probes, which never ships. A literal that has to stay goes
in ALLOWED with the reason, and the list stays short.
"""
import ast
import os
import re
import unittest

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
ENGINE = os.path.join(ROOT, "Engine")

ZONE_PATH = re.compile(r"\b[A-Z][A-Za-z0-9]+/(?:[A-Za-z0-9]+/)*[A-Z]{2,4}_\w+|\bHousing_\w+/\w+")
DISPLAY_NAME = re.compile(r"^[A-Z]{2,3} [a-z]")
# A sample of world and place names, enough to catch a place written into a value or a notice.
# Long texts (descriptions of a limit, help) may mention where something was measured.
PLACE_NAMES = re.compile(
    r"\b(wizard ?city|ravenwood|the commons|unicorn way|triton avenue|firecat alley|olde ?town|haunted cave|"
    r"golem court|nightside|cyclops lane|colossus|shopping district|krokotopia|marleybone|mooshu|dragonspyre|"
    r"grizzleheim|celestia|wysteria|zafaria|avalon|azteca|khrysalis|polaris|mirage|empyrea|karamelle|lemuria|"
    r"bartleby|dorm room)\b", re.IGNORECASE)
SHORT_TEXT = 48
COORDINATE_CALLS = ("XYZ", "goto", "teleport", "write_position")
SPOT_SIZE = (500, 10_000_000)   # a spot in a zone; property hashes are larger, small tuples are timings

# (file name, the literal as written) -> why it stays.
ALLOWED = {}


def _docstrings(tree) -> set:
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                found.add(id(first.value))
    return found


def _number(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        inner = _number(node.operand)
        return None if inner is None else (-inner if isinstance(node.op, ast.USub) else inner)
    return None


def findings(source, name="<source>") -> list:
    """[(line, what, literal)] for every place literal in one file's source."""
    tree = ast.parse(source)
    docs = _docstrings(tree)
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            text = node.value
            if ZONE_PATH.search(text):
                out.append((node.lineno, "zone path", text))
            elif DISPLAY_NAME.search(text):
                out.append((node.lineno, "display name", text))
            elif len(text) <= SHORT_TEXT and PLACE_NAMES.search(text):
                out.append((node.lineno, "place name", text))
        elif isinstance(node, ast.Call):
            func = node.func
            called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            numbers = [n for n in (_number(arg) for arg in node.args) if n is not None]
            if called in COORDINATE_CALLS and len(numbers) >= 2:
                out.append((node.lineno, "coordinates", ast.unparse(node)))
        elif isinstance(node, (ast.Tuple, ast.List)) and len(node.elts) == 3:
            numbers = [_number(element) for element in node.elts]
            if None not in numbers and SPOT_SIZE[0] <= max(abs(n) for n in numbers) < SPOT_SIZE[1]:
                out.append((node.lineno, "coordinates", ast.unparse(node)))
    return [(line, what, text) for line, what, text in out if (name, text) not in ALLOWED]


class NoPlacesInTheEngine(unittest.TestCase):
    def test_engine_names_no_place(self):
        found = []
        for name in sorted(os.listdir(ENGINE)):
            if name.endswith(".py"):
                with open(os.path.join(ENGINE, name), encoding="utf-8") as f:
                    found += [f"Engine/{name}:{line}: {what} {text[:80]!r}" for line, what, text in findings(f.read(), name)]
        self.assertEqual(found, [], "read places from the game's data or learn them (places.py); probes go in Tools/Probes")

    def test_allowed_entries_are_still_needed(self):
        for name, text in ALLOWED:
            with open(os.path.join(ENGINE, name), encoding="utf-8") as f:
                self.assertIn(text, f.read(), f"{name}: allowed literal no longer there, take it off the list")


class TheCheckItself(unittest.TestCase):
    """The check finds what it is for, and leaves comments, docstrings and long texts alone."""

    def kinds(self, source):
        return [what for _line, what, _text in findings(source)]

    def test_catches_each_kind(self):
        self.assertEqual(self.kinds('HOME = "SomeWorld/SW_Housing_Dorm"'), ["zone path"])
        self.assertEqual(self.kinds('HOME = "Housing_XY_Room/Interior"'), ["zone path"])
        self.assertEqual(self.kinds('go("WC unicorn way")'), ["display name"])
        self.assertEqual(self.kinds('STREETS = ("unicorn way", "triton avenue")'), ["place name", "place name"])
        self.assertEqual(self.kinds('notify(f"Doing the Wizard City side quest {name}")'), ["place name"])
        self.assertEqual(self.kinds("await client.goto(70.15, 9.41)"), ["coordinates"])
        self.assertEqual(self.kinds("await client.teleport(XYZ(29.5, 4.1, 0.0))"), ["coordinates"])
        self.assertEqual(self.kinds('DOOR = {"door": (-37005, 3289, 59)}'), ["coordinates"])

    def test_leaves_the_rest_alone(self):
        source = '''
"""Seen in WizardCity/WC_Hub, the Commons."""
# In Triton Avenue at (-37005, 3289, 59).
V_X, V_Y, V_Z = 0x7DB3F828, 0x7DB3F829, 0x7DB3F82A
PAUSES = (0.5, 1.0, 2.0)
LIMIT = ("A jump this long was refused in the Commons and near the Nightside gate on the live client.")
def f():
    """Out of the dorm in Ravenwood."""
    return XYZ(here.x, here.y, 0.0), "Locale/en-US", ["WorldView", "windowHUD"]
'''
        self.assertEqual(findings(source), [])


if __name__ == "__main__":
    unittest.main()
