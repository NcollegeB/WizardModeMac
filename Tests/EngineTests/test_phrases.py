"""The one table of English phrases (Engine/phrases.py): the engine reads its words from there
only, the app's screen watchdog reads the same words as the table lists for it, and the
string ids are written the same way.
"""
import ast
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
ENGINE = os.path.join(ROOT, "Engine")
APP_WATCHDOG = os.path.join(ROOT, "Sources", "WizardModeCore", "ScreenWatchdog.swift")
sys.path.insert(0, ENGINE)
import phrases  # noqa: E402
import window_policy  # noqa: E402
import worlds  # noqa: E402

ID = re.compile(r"^\w+\.lang \w+$")


def _source(module):
    with open(os.path.join(ENGINE, module + ".py"), encoding="utf-8") as f:
        return f.read()


def _strings(source):
    """Every string constant in a module, docstrings left out."""
    tree = ast.parse(source)
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docs.add(id(first.value))
    return [node.value for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs]


class TheTable(unittest.TestCase):
    def test_names_are_unique_on_each_side(self):
        for side in (phrases.ENGINE, phrases.APP):
            names = [entry.name for entry in phrases.TABLE if entry.side == side]
            self.assertEqual(len(names), len(set(names)), side)

    def test_every_entry_says_what_it_finds_and_who_reads_it(self):
        for entry in phrases.TABLE:
            self.assertTrue(entry.words and entry.finds and entry.read_by, entry.name)
            self.assertIsInstance(entry.words, tuple, entry.name)

    def test_words_are_lower_case(self):
        for entry in phrases.TABLE:
            for word in entry.words:
                self.assertEqual(word, word.lower(), entry.name)

    def test_string_ids_are_given_per_word_as_file_and_key(self):
        for entry in phrases.TABLE:
            self.assertIsInstance(entry.ids, dict, entry.name)
            for word, string_ids in entry.ids.items():
                self.assertIn(word, entry.words, entry.name)
                self.assertIsInstance(string_ids, tuple, entry.name)
                for string_id in string_ids:
                    self.assertRegex(string_id, ID, entry.name)

    def test_the_same_word_has_the_same_ids_everywhere(self):
        seen = {}
        for entry in phrases.TABLE:
            for word, string_ids in entry.ids.items():
                for other in seen.get(word.strip(), ()):
                    self.assertTrue(set(string_ids) & set(other), f"{entry.name}: {word!r}")
                seen.setdefault(word.strip(), []).append(string_ids)

    def test_patterns_compile(self):
        for entry in phrases.TABLE:
            if entry.pattern:
                for word in entry.words:
                    re.compile(word)


class TheEngineReadsTheTable(unittest.TestCase):
    def test_each_engine_entry_has_its_constant(self):
        for name, entry in phrases.BY_NAME.items():
            value = getattr(phrases, name)
            if isinstance(value, re.Pattern):
                self.assertTrue(all(word in value.pattern for word in entry.words), name)
            elif isinstance(value, str):
                self.assertEqual(entry.words, (value,), name)
            else:
                self.assertEqual(value, entry.words, name)

    def test_each_reader_reads_it_from_the_table(self):
        for name, entry in phrases.BY_NAME.items():
            for module in entry.read_by:
                source = _source(module)
                imported = re.search(r"from phrases import \(?[^)]*\b%s\b" % name, source)
                self.assertTrue(f"phrases.{name}" in source or imported, f"{module} does not read phrases.{name}")

    def test_old_names_are_the_table(self):
        # Other closers and the tests read these under the names they had.
        for name in ("NEVER_PRESS", "QUEST_OFFER_MAY_PRESS", "MONEY_WORDS", "CLOSE_LABELS", "OK_LABELS",
                     "ACCEPT_LABELS", "RECONNECT_TEXT", "ERROR_TEXT", "SOCIAL_TEXT", "CHALLENGE_TEXT",
                     "TEAM_UP_TEXT", "QUEST_TEXT"):
            self.assertIs(getattr(window_policy, name), getattr(phrases, name), name)
        self.assertIs(worlds.WALL_PHRASES, phrases.WALL_PHRASES)

    def test_no_module_keeps_a_phrase_of_its_own(self):
        # Phrases of two words or more are distinctive enough to find anywhere: none may be
        # written in another module of the engine (comments and docstrings may quote them).
        long_phrases = {word.strip() for entry in phrases.TABLE if entry.side == phrases.ENGINE and not entry.pattern
                        for word in entry.words if " " in word.strip()}
        found = []
        for name in sorted(os.listdir(ENGINE)):
            if name.endswith(".py") and name != "phrases.py":
                with open(os.path.join(ENGINE, name), encoding="utf-8") as f:
                    found += [f"{name}: {text!r}" for text in _strings(f.read())
                              if text.strip().lower() in long_phrases]
        self.assertEqual(found, [], "put the game's English in Engine/phrases.py")

    def test_behaviour_kept(self):
        self.assertTrue(worlds.is_wall_text("To play here you will need to either Pay by Zone OR upgrade"))
        self.assertEqual(worlds.wall_place("To play in the Pyramid of the Sun you will need to either Pay by Zone"),
                         "the Pyramid of the Sun")
        self.assertTrue(phrases.TEAM_UP_TEXT.search("join a team up"))
        self.assertFalse(phrases.QUEST_TEXT.search("a friend request"))
        self.assertTrue(phrases.TRAINER_ENTRY.search("Train Spells"))
        self.assertEqual(phrases.TUTORIAL_APPROACH.search("approach the puppet, and we shall begin").group(1), "puppet")

    def test_a_request_needs_the_words_of_one(self):
        # "Friend" alone is not a player's request (a tutorial said "my friend", 2026-11-26).
        for text in ("new friend request from a wizard", "a wizard has invited you to join their group.",
                     "would like to ask a wizard to be your friend?", "cannot add friend. friends list is full."):
            self.assertTrue(phrases.SOCIAL_TEXT.search(text), text)
        for text in ("welcome back, my friend.", "a friend of the headmaster", "your friend is busy right now."):
            self.assertFalse(phrases.SOCIAL_TEXT.search(text), text)


class TheAppReadsTheSameWords(unittest.TestCase):
    """The app keeps its own copy in Swift (ScreenWatchdog.swift, PopupClassifier); the table
    lists it, and the two must agree both ways."""

    @classmethod
    def setUpClass(cls):
        with open(APP_WATCHDOG, encoding="utf-8") as f:
            cls.swift = f.read()
        start = cls.swift.index("public enum PopupClassifier")
        end = cls.swift.index("static func fingerprint", start)
        body = cls.swift[start:end]
        # Not phrases: comments, the kind a pop-up is given, the fingerprint's prefix, a label
        # used when none was read, and separators (no letters in them).
        body = re.sub(r"//[^\n]*", "", body)
        body = re.sub(r'kind(?::|\s*=)\s*"[^"]*"', "", body)
        body = re.sub(r'fingerprint\("[^"]*"', "", body)
        body = re.sub(r'\?\?\s*"[^"]*"', "", body)
        cls.classifier_words = {word for word in re.findall(r'"([^"\\]*)"', body) if re.search("[a-z]", word)}
        cls.app_words = {word for entry in phrases.TABLE if entry.side == phrases.APP for word in entry.words}

    def test_every_word_the_app_reads_is_in_the_table(self):
        self.assertEqual(sorted(self.classifier_words - self.app_words), [])

    def test_every_app_word_in_the_table_is_in_the_app(self):
        missing = sorted(word for word in self.app_words if f'"{word}"' not in self.swift)
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
