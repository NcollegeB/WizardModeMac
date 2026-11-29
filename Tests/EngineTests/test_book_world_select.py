"""Offline tests for the quest book's World Select (Engine/quest_book.py, track_main_quest).

Live, 2026-11-29: with "side quests in one world only" off, the game had tracked a Wizard City
side quest again, and the main quest, in Krokotopia, was on no page of the book the engine
read: the book lists the quests of the world he is in. By hand it was World Select, the
world's option, then the main quest's goal line. The book below stands in for the game's
windows as the run thread read them (no game, no fake game client: only the book's windows).
"""
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import quest_book  # noqa: E402

BASE = quest_book.BOOK + ["wndQuestInfo{}", "questInfoWindow", "wndQuestInfo"]


def quest(name, main=False, finder=False, world=""):
    return {"name": name, "main": main, "finder": finder, "world": world}


class Win:
    """One of the book's windows: its name, text and children as the game would report them."""

    def __init__(self, name, text="", visible=lambda: True, kids=lambda: [], on_click=None):
        self._name, self._text, self._visible, self._kids, self.on_click = name, text, visible, kids, on_click

    async def name(self):
        return self._name

    async def is_visible(self):
        return self._visible()

    async def children(self):
        return self._kids()

    async def maybe_text(self):
        return self._text() if callable(self._text) else self._text

    async def maybe_read_type_name(self):
        raise RuntimeError("not read here")


class Book:
    """The quest book: it opens on the page of the world it showed last, as the game's does."""

    def __init__(self, here, quests, options, ignore_options=False):
        self.here, self.quests, self.options, self.ignore_options = here, quests, options, ignore_options
        self.open = self.picker = False
        self.shown, self.tracked, self.clicked = here, None, []

    # --- what is shown ---
    def page(self):
        if self.shown.lower() == "all worlds":
            return [q for world in self.quests for q in self.quests[world]]
        return self.quests.get(self.shown, [])

    def show(self, label):
        self.picker = False
        if not self.ignore_options:
            self.shown = label

    def window(self):
        title = Win("txtQuestTitle", lambda: f"<center><color;FFFFFFFF>{self.shown} Quests</color>")
        button = Win("SelectWorldButton", "<center><color;FF00FFFF>World Select",
                     on_click=lambda: setattr(self, "picker", True))
        current = Win("optCurrentWorld", self.here, on_click=lambda: self.show(self.here))
        current.on_click = lambda: (setattr(self, "picker", False), setattr(self, "shown", self.here))
        options = [Win(f"opt{i}", label, on_click=lambda label=label: self.show(label))
                   for i, label in enumerate(self.options)]
        select = Win("wndSelectWorldWindow", kids=lambda: [title, button])
        picker = Win("wndWorldSelectionWindow", "", visible=lambda: self.picker,
                     kids=lambda: [Win("txtCurrentWorldLabel", "Current World"), current] + options)
        return Win("wndQuestList", kids=lambda: [select, picker])

    # --- the paths quest_book reads and clicks ---
    def entry(self, path):
        for i, q in enumerate(self.page()):
            base = [part.format(i) for part in BASE]
            if path[:len(base)] == base:
                return q, path[len(base):]
        return None, None

    def visible(self, path):
        if path == quest_book.BOOK or path == quest_book.SORT_MAIN_AND_SIDE:
            return self.open
        if not self.open:
            return False
        q, rest = self.entry(path)
        if q is None:
            return False
        return {(): True, ("LeftMainline",): q["main"], ("imgActiveQuest",): q["name"] == self.tracked,
                ("txtQuestFinder",): q["finder"], ("txtGoal",): True}.get(tuple(rest), False)

    def text(self, path):
        q, rest = self.entry(path)
        if q is None:
            return None
        return {("txtName",): q["name"], ("txtWorld",): q["world"], ("txtZone",): "", ("txtGoal",): "Talk To"}.get(tuple(rest))


class Client:
    def __init__(self, book):
        self.book, self.root_window, self.mouse_handler = book, object(), self

    async def click_window(self, window):
        self.book.clicked.append(await window.name())
        if window.on_click:
            window.on_click()

    async def send_key(self, key, seconds=0):
        self.book.open, self.book.picker = not self.book.open, False


class BookCase(unittest.TestCase):
    def setUp(self):
        async def get_window_from_path(root, path):
            if path == quest_book.BOOK:
                return self.book.window() if self.book.open else None
            text = self.book.text(path) if self.book.open else None
            return None if text is None else Win(path[-1], text)

        async def is_visible_by_path(client, path):
            return self.book.visible(path)

        async def click_window_by_path(client, path):
            self.book.clicked.append(path[-1])
            q, rest = self.book.entry(path)
            if q is not None and rest == ["txtGoal"]:
                self.book.tracked = q["name"]

        async def sleep(_seconds):
            return None

        for name, value in (("get_window_from_path", get_window_from_path), ("is_visible_by_path", is_visible_by_path),
                            ("click_window_by_path", click_window_by_path), ("Keycode", types.SimpleNamespace(Q="Q")),
                            ("asyncio", types.SimpleNamespace(sleep=sleep))):
            patcher = mock.patch.object(quest_book, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def track(self, book, world="Krokotopia"):
        import asyncio
        self.book, self.options = book, []
        return asyncio.run(quest_book.track_main_quest(Client(book), world=world, options_out=self.options))


WIZARD_CITY = [quest("Fix the Gate", world="Wizard City"), quest("Find an available quest nearby", finder=True)]
MAIN = quest("Digging in the Dirt", main=True, world="Krokotopia")


class TheMainQuestInAnotherWorld(BookCase):
    def test_it_is_tracked_through_world_select_and_the_book_turned_back(self):
        book = Book("Wizard City", {"Wizard City": WIZARD_CITY, "Krokotopia": [MAIN]},
                    ["All Worlds", "Grizzleheim", "Krokotopia"])
        chosen = self.track(book)
        self.assertEqual(chosen["name"], "Digging in the Dirt")
        self.assertEqual(book.tracked, "Digging in the Dirt")
        self.assertIn("Krokotopia", self.options)
        self.assertIn("Wizard City", self.options, "the current world's option is read too")
        self.assertFalse(book.open, "the book is closed again")
        self.assertEqual(book.shown, "Wizard City", "the side quest picker reads the page the book opens on")

    def test_the_option_is_picked_by_its_text_not_its_place(self):
        book = Book("Wizard City", {"Wizard City": WIZARD_CITY, "Krokotopia": [MAIN]},
                    ["Krokotopia", "All Worlds", "Grizzleheim"])
        self.assertEqual(self.track(book)["name"], "Digging in the Dirt")
        picked = book.clicked[book.clicked.index("SelectWorldButton") + 1]
        self.assertEqual(picked, "opt0")

    def test_on_his_own_worlds_page_world_select_is_not_used(self):
        book = Book("Wizard City", {"Wizard City": WIZARD_CITY + [quest("A Main Step", main=True)]},
                    ["All Worlds", "Krokotopia"])
        self.assertEqual(self.track(book)["name"], "A Main Step")
        self.assertNotIn("SelectWorldButton", book.clicked)

    def test_a_world_with_no_option_of_its_own_is_found_on_all_worlds(self):
        book = Book("Wizard City", {"Wizard City": WIZARD_CITY, "Krokotopia": [MAIN]}, ["All Worlds", "Grizzleheim"])
        self.assertEqual(self.track(book)["name"], "Digging in the Dirt")
        self.assertEqual(book.shown, "Wizard City")

    def test_an_option_the_game_ignored_is_not_taken_for_a_switch(self):
        book = Book("Wizard City", {"Wizard City": WIZARD_CITY, "Krokotopia": [MAIN]},
                    ["All Worlds", "Krokotopia"], ignore_options=True)
        self.assertIsNone(self.track(book))
        self.assertIsNone(book.tracked, "no side quest was clicked instead")
        self.assertFalse(book.open)

    def test_the_quest_finder_is_never_taken_for_the_main_quest(self):
        book = Book("Wizard City", {"Wizard City": [quest("Find an available quest nearby", main=True, finder=True)]},
                    ["All Worlds"])
        self.assertIsNone(self.track(book, world=None))
        self.assertIsNone(book.tracked)


class TheBooksWords(unittest.TestCase):
    def test_a_title_in_a_colour_tag_is_read(self):
        self.assertEqual(quest_book.title_world("<center><color;FFFFFFFF>Wizard City Quests</color>"), "wizard city")
        self.assertEqual(quest_book.title_world("<center>Krokotopia Quests"), "krokotopia")
        self.assertEqual(quest_book.title_world(""), "")

    def test_labels_lose_their_tags(self):
        self.assertEqual(quest_book.plain("<center><color;FF00FFFF>World Select"), "World Select")

    def test_worlds_compare_by_their_letters(self):
        self.assertTrue(quest_book.same_world("Wizard City", "WizardCity"))
        self.assertTrue(quest_book.same_world("wizard city", "Wizard City"))
        self.assertFalse(quest_book.same_world("Grizzleheim", "Krokotopia"))
        self.assertFalse(quest_book.same_world("", ""))

    def test_pick_world_option(self):
        options = [(1, "optCurrentWorld", "Wizard City"), (2, "opt0", "All Worlds"), (3, "opt1", "Krokotopia")]
        self.assertEqual(quest_book.pick_world_option(options, "Krokotopia")[1], "opt1")
        self.assertIsNone(quest_book.pick_world_option(options, "Marleybone"))

    def test_the_world_option_names(self):
        for name in ("optCurrentWorld", "opt0", "opt12"):
            self.assertTrue(quest_book.WORLD_OPTION.match(name), name)
        self.assertFalse(quest_book.WORLD_OPTION.match("txtCurrentWorldLabel"))


if __name__ == "__main__":
    unittest.main()
