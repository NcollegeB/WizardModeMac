"""Tutorials, tips and help pages, and the quests the engine does not play (user, 2026-11-29).

A tutorial sat on screen with nothing pressing it: the game's TutorialWindow was left alone as
dialogue, and only the NPC hunt ever stepped through one. The user: "either hit next and then
close", for every one of them, not that one only. Each press is checked with a fresh look.

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import asyncio
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "Engine"))
import fakes  # noqa: E402
import stuck_doctor  # noqa: E402
import window_policy as wp  # noqa: E402


def tree(name, *children):
    return {"name": name, "children": [{"name": n, "text": t} if t else {"name": n} for n, t in children]}


class Kinds(unittest.TestCase):
    def test_lessons_tips_and_help_pages_by_name(self):
        for name in ("TutorialWindow", "TipWindow", "HelpQuestingTips", "HintWindow", "GardeningHelp01", "wndLesson"):
            self.assertEqual(wp.classify(wp.Window(name=name)), wp.TUTORIAL, name)

    def test_names_that_only_look_like_one(self):
        # A tooltip is part of the screen, a quest helper is the HUD's, a "multiple" holds "tip".
        self.assertEqual(wp.classify(wp.Window(name="ToolTipContainer")), wp.SCREEN)
        self.assertEqual(wp.classify(wp.Window(name="QuestHelperHud")), wp.SCREEN)
        self.assertNotEqual(wp.classify(wp.Window(name="MultipleChoice")), wp.TUTORIAL)
        self.assertNotEqual(wp.classify(wp.Window(name="wndHelper")), wp.TUTORIAL)

    def test_an_unnamed_page_with_a_next_button(self):
        page = wp.read_tree(tree("", ("txt", "Plant seeds in your garden."), ("btnNext", "")))
        self.assertEqual(wp.classify(page), wp.TUTORIAL)

    def test_a_next_button_does_not_take_a_window_from_its_own_rule(self):
        shop = wp.read_tree(tree("shopGUI", ("btnNextPage", ""), ("exit", "")))
        self.assertEqual(wp.classify(shop), wp.SHOP)
        box = wp.read_tree(tree("MessageBoxModalWindow", ("txt", "Are you sure?"), ("btnNext", "Next")))
        self.assertEqual(wp.classify(box), wp.BOX)
        dialogue = wp.read_tree(tree("wndDialogMain", ("txt", "Hello!"), ("NextButton", "Next")))
        self.assertEqual(wp.classify(dialogue), wp.DIALOGUE)


class Buttons(unittest.TestCase):
    def test_next_by_label_or_by_an_unlabelled_name(self):
        self.assertEqual(wp.next_button([("Close_Button", ""), ("NextButton", "NEXT")]), 1)
        self.assertEqual(wp.next_button([("btnNext", "")]), 0)
        self.assertEqual(wp.next_button([("Button1", "Continue")]), 0)
        self.assertIsNone(wp.next_button([("NextButton", "Buy Next Pack")]))

    def test_skip_is_never_a_way_out(self):
        for name, label in (("SkipButton", "SKIP TUTORIAL"), ("SkipButton", ""), ("Button", "Skip"),
                            ("btnSkipTutorial", "")):
            self.assertIsNone(wp.tutorial_close_button([(name, label)]), (name, label))
            self.assertIsNone(wp.next_button([(name, label)]), (name, label))
        self.assertTrue(wp.never_press("Button", "SKIP TUTORIAL"))

    def test_close_exit_x_and_a_lone_ok(self):
        self.assertEqual(wp.tutorial_close_button([("SkipButton", "SKIP TUTORIAL"), ("Close_Button", "")]), 1)
        self.assertEqual(wp.tutorial_close_button([("btnExit", "")]), 0)
        self.assertEqual(wp.tutorial_close_button([("btnX", "")]), 0)
        self.assertEqual(wp.tutorial_close_button([("Button", "X")]), 0)
        self.assertEqual(wp.tutorial_close_button([("SkipButton", ""), ("btnOk", "OK")]), 1)
        # The screen's reading of a Skip label is not followed.
        self.assertEqual(wp.tutorial_close_button([("Button1", "Skip"), ("Button2", "Close")], preferred="Skip"), 1)

    def test_next_first_then_close(self):
        page = wp.read_tree(tree("TutorialWindow", ("MessageText", "Welcome!"), ("SkipButton", "SKIP TUTORIAL"),
                                 ("NextButton", "NEXT"), ("Close_Button", "")))
        decision = wp.decide(page)
        self.assertEqual((decision.action, decision.rule, page.buttons[decision.button][0]),
                         (wp.PRESS, "tutorial_next", "NextButton"))
        decision = wp.decide(page, next_spent=True)
        self.assertEqual((decision.rule, page.buttons[decision.button][0]), ("tutorial_close", "Close_Button"))


class Steps(unittest.TestCase):
    def test_what_a_press_did(self):
        before = wp.read_tree(tree("TutorialWindow", ("MessageText", "Page one"), ("NextButton", "NEXT")))
        after = wp.read_tree(tree("TutorialWindow", ("MessageText", "Page two"), ("NextButton", "NEXT")))
        self.assertEqual(wp.after_press(before, None), "gone")
        self.assertEqual(wp.after_press(before, after), "turned")
        self.assertEqual(wp.after_press(before, before), "nothing")

    def test_pages_turn_then_the_close_button_closes(self):
        steps = wp.TutorialSteps()
        self.assertEqual(steps.note("T", "tutorial_next", "turned", now=0), "turned")
        self.assertEqual(steps.pages("T"), 1)
        self.assertFalse(steps.next_spent("T"))
        self.assertEqual(steps.note("T", "tutorial_close", "gone", now=0), "closed")
        self.assertEqual(steps.pages("T"), 0, "a closed window is forgotten")

    def test_a_next_that_changes_nothing_twice_gives_way_to_close(self):
        steps = wp.TutorialSteps()
        self.assertEqual(steps.note("T", "tutorial_next", "nothing", now=0), "again")
        self.assertFalse(steps.next_spent("T"))
        steps.note("T", "tutorial_next", "nothing", now=0)
        self.assertTrue(steps.next_spent("T"))

    def test_a_close_that_does_not_close_is_left_alone_for_an_hour(self):
        steps = wp.TutorialSteps()
        self.assertEqual(steps.note("T", "tutorial_close", "nothing", now=0), "again")
        self.assertEqual(steps.note("T", "tutorial_close", "nothing", now=0), "again")
        self.assertEqual(steps.note("T", "tutorial_close", "nothing", now=0), "stuck")
        self.assertFalse(steps.may_act("T", now=60))
        self.assertTrue(steps.may_act("T", now=wp.GIVE_UP_SECONDS + 1))

    def test_pages_are_limited(self):
        steps = wp.TutorialSteps()
        for _ in range(wp.TUTORIAL_PAGES):
            steps.note("T", "tutorial_next", "turned", now=0)
        self.assertTrue(steps.next_spent("T"))

    def test_a_window_that_closed_is_new_when_it_comes_back(self):
        steps = wp.TutorialSteps()
        steps.note("T", "tutorial_next", "nothing", now=0)
        steps.note("T", "tutorial_next", "nothing", now=0)
        steps.open_now(set())
        self.assertFalse(steps.next_spent("T"))


class Window:
    """A game window for the engine's reads (window_sweep reads name, is_visible, children,
    maybe_text). `page` is shared by a tutorial and its buttons, so a press can turn it."""

    def __init__(self, name, children=(), text="", visible=True):
        self._name, self._children, self._text, self.visible = name, list(children), text, visible

    async def name(self):
        return self._name

    async def is_visible(self):
        return self.visible

    async def children(self):
        return [child for child in self._children]

    async def maybe_text(self):
        return self._text


class Tutorial:
    """A TutorialWindow under WorldView with pages; NEXT turns them, the close button closes it.
    `stubborn` makes every press do nothing."""

    def __init__(self, pages, close_name="Close_Button", stubborn=False, name="TutorialWindow"):
        self.pages, self.page, self.stubborn, self.pressed = list(pages), 0, stubborn, []
        self.text = Window("MessageText")
        self.next = Window("NextButton", text="NEXT")
        self.skip = Window("SkipButton", text="SKIP TUTORIAL")
        self.close = Window(close_name)
        self.window = Window(name, [self.text, self.skip, self.next, self.close])
        self.root = Window("root", [Window("WorldView", [Window("windowHUD"), self.window])])
        self.show()

    def show(self):
        self.text._text = self.pages[self.page]
        self.next.visible = self.page < len(self.pages) - 1

    async def click(self, window, *args, **kwargs):
        self.pressed.append(await window.name())
        if self.stubborn:
            return
        if window is self.next:
            self.page += 1
            self.show()
        elif window is self.close:
            self.window.visible = False
        elif window is self.skip:
            raise AssertionError("SKIP TUTORIAL was pressed")


class Closer(fakes.EngineTestCase):
    def setUp(self):
        super().setUp()
        engine = self.engine
        for name, value in (("tutorial_steps", engine.window_policy.TutorialSteps()),
                            ("tutorial_seen", engine.window_policy.Tracker()), ("tutorial_cache", {}),
                            ("windows_logged", set()), ("TUTORIAL_SETTLE_SECONDS", 0),
                            ("is_free", mock.AsyncMock(return_value=True)), ("ensure_window_owners", lambda client: None),
                            ("OWNERS", engine.window_policy.Owners())):
            patcher = mock.patch.object(engine, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        engine.away["place"] = "world"

    def run_closer(self, tutorial, force=True):
        client = self.client(root_window=tutorial.root)
        client.mouse_handler = mock.Mock(click_window=mock.AsyncMock(side_effect=tutorial.click))
        return self.run_async(self.engine.step_through_tutorials(client, force=force))

    def test_next_until_the_last_page_then_close_and_it_is_gone(self):
        tutorial = Tutorial(["Welcome, young wizard.", "Your deck holds your spells.", "That is all for now."])
        self.assertEqual(self.run_closer(tutorial), 1)
        self.assertEqual(tutorial.pressed, ["NextButton", "NextButton", "Close_Button"])
        closed = self.events("tutorial_closed")
        self.assertEqual(len(closed), 1)
        self.assertEqual((closed[0]["pages"], closed[0]["last"], closed[0]["window"]),
                         (2, "tutorial_close", "WorldView/TutorialWindow"))
        self.assertEqual([e["rule"] for e in self.events("window_closed")],
                         ["tutorial_next", "tutorial_next", "tutorial_close"])

    def test_a_tip_with_only_an_x(self):
        tutorial = Tutorial(["Tip: the quest arrow points the way."], close_name="btnX", name="TipWindow")
        self.assertEqual(self.run_closer(tutorial), 1)
        self.assertEqual(tutorial.pressed, ["btnX"])

    def test_presses_that_change_nothing_are_not_repeated_blindly(self):
        tutorial = Tutorial(["Page one", "Page two"], stubborn=True)
        self.assertEqual(self.run_closer(tutorial), 0)
        # Two Nexts that turned nothing, then the close button three times, then left alone.
        self.assertEqual(tutorial.pressed, ["NextButton"] * wp.TUTORIAL_NEXT_MISSES
                         + ["Close_Button"] * wp.TUTORIAL_CLOSE_TRIES)
        self.assertEqual(len(self.events("tutorial_stuck")), 1)
        self.assertIn("could not close", self.engine.state["notice"]["text"])
        tutorial.pressed.clear()
        self.run_closer(tutorial)
        self.assertEqual(tutorial.pressed, [], "left alone for an hour")

    def test_a_lesson_the_hunt_is_stepping_through_is_left_to_it(self):
        self.engine.OWNERS.hold("tutorial lesson", kinds=(self.engine.window_policy.TUTORIAL,))
        tutorial = Tutorial(["Welcome to your first duel lesson.", "Approach the puppet."])
        self.assertEqual(self.run_closer(tutorial), 0)
        self.assertEqual(tutorial.pressed, [])

    def test_not_in_a_duel_or_a_dialogue(self):
        self.engine.is_free.return_value = False
        tutorial = Tutorial(["Welcome!", "More."])
        self.assertEqual(self.run_closer(tutorial), 0)
        self.assertEqual(tutorial.pressed, [])

    def test_not_away_from_the_world(self):
        self.engine.away["place"] = "character"
        tutorial = Tutorial(["Welcome!", "More."])
        self.assertEqual(self.run_closer(tutorial), 0)
        self.assertEqual(tutorial.pressed, [])

    def test_looked_at_every_few_seconds_only(self):
        tutorial = Tutorial(["Welcome!", "More."])
        self.engine.state["tutorials_looked"] = __import__("time").time()
        self.assertEqual(self.run_closer(tutorial, force=False), 0)
        self.assertEqual(tutorial.pressed, [])

    def test_a_page_known_by_its_next_button_counts_only_over_the_world(self):
        page = Window("", [Window("txt", text="Choose a realm"), Window("btnNext")])
        tutorial = Tutorial(["Welcome!"], stubborn=True)
        tutorial.root._children = [page]   # a root window: the login and character screens
        self.run_closer(tutorial)
        self.assertEqual(tutorial.pressed, [])

    def test_one_stepper_at_a_time(self):
        self.engine.state["tutorials_busy"] = True
        self.addCleanup(self.engine.state.pop, "tutorials_busy", None)
        tutorial = Tutorial(["Welcome!", "More."])
        self.assertEqual(self.run_closer(tutorial), 0)
        self.assertEqual(tutorial.pressed, [])

    def test_its_own_loop(self):
        self.assertIn(self.engine.tutorial_loop, self.engine.LOOPS)

    def test_a_new_window_is_logged_once_when_it_appears(self):
        tutorial = Tutorial(["Welcome!"], stubborn=True)
        tutorial.window._children.append(Window("Odd", [Window("txt", text="Something new")]))
        unknown = Window("SomethingNew", [Window("txt", text="A box nobody knows"), Window("btnClose")])
        tutorial.root._children[0]._children.append(unknown)
        self.run_closer(tutorial)
        self.run_closer(tutorial)
        appeared = [e["window"] for e in self.events("window_appeared")]
        self.assertEqual(sorted(set(appeared)), ["WorldView/SomethingNew", "WorldView/TutorialWindow"])
        self.assertEqual(len(appeared), 2, "each one once")


class Photomancy(fakes.EngineTestCase):
    def test_a_camera_quest_is_an_activity_he_does_not_play(self):
        engine = self.engine
        self.assertEqual(engine.activity_in_words("Practice Photomancy in Golem Court"), "photomancy")
        self.assertEqual(engine.activity_in_words("<image;Art_Quest_Photomancy.dds> Take 3 pictures"), "photomancy")
        self.assertEqual(engine.activity_in_words("Defeat 3 Rattlebones in Unicorn Way"), "")
        self.assertIn("photomancy", engine.UNDOABLE_ACTIVITIES)
        with mock.patch.object(engine, "read_objective", mock.AsyncMock(return_value="Practice Photomancy in Golem Court")):
            self.assertEqual(self.run_async(engine.tracked_quest_activity(self.client())), "photomancy")

    def test_the_stall_doctor_switches_away_from_one(self):
        verdict = stuck_doctor.diagnose({"questing": True, "objective": "Practice Photomancy in Golem Court",
                                         "activity": "photomancy", "stay_in_world": True, "world": "WizardCity"})
        self.assertEqual(verdict["action"], "switch_side_quest")


if __name__ == "__main__":
    unittest.main()
