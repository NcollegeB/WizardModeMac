"""Spell training against a stand-in for the game. Run: python3 -m unittest discover -s Tests/EngineTests

The stand-in models the trainer window as the game's GUI/NPCTraining.gui lays it out: rows
with a name, a level and a cost, a preview pane, a Train button and a Yes/No box.
"""
import asyncio
import json
import os
import sys
import tempfile
import types
import unittest
import unittest.mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import spell_plan  # noqa: E402
import spell_training  # noqa: E402
from spell_plan import PLANS, Row  # noqa: E402

DEATH, FIRE = 78318724, 2343174
RAVENWOOD = "WizardCity/WC_Ravenwood"


STARTERS = {"Fire": "Fire Cat", "Ice": "Frost Beetle", "Storm": "Thunder Snake", "Myth": "Blood Bat", "Life": "Imp",
            "Death": "Dark Sprite", "Balance": "Scarab"}
COMMONS, NIGHTSIDE = "WizardCity/WC_Hub", "WizardCity/WC_NightSide"
DEATH_SCHOOL, FIRE_SCHOOL = "WizardCity/Interiors/WC_SchoolDeath", "WizardCity/Interiors/WC_SchoolFire"


class FakeGame:
    """A wizard (Death unless told otherwise), the doors of Wizard City, and the window of
    whichever trainer of his school stands in the zone he is in. `known` are the spells he has."""

    def __init__(self, level=6, known=("Dark Sprite",), zone="WizardCity/WC_Streets/WC_Unicorn", school_id=DEATH):
        self.level_now, self.known, self.zone_now, self.school_id = level, list(known), zone, school_id
        self.points = 2
        self.costs = {}                 # spell -> cost text, default "Free"
        self.menu = None                # NPC menu texts shown before the window, or None
        self.greetings = 0              # dialogue boxes before anything opens
        self.opens = True               # the trainer window opens at all
        self.preview_override = None
        self.title_override = None
        self.caption = "Are you sure you want to add this spell to your spellbook?"
        self.buttons = [("leftButton", "<center>Yes</center>", True), ("rightButton", "<center>No</center>", True), ("centerButton", "OK", False)]
        self.charge_on_train = 0        # training points the "game" takes although the row said Free
        self.is_free = True
        self.dorm_button_works, self.home_key_works = True, True
        self.at_trainer = False         # the trainer's interact prompt is already showing
        self.menu_already_open = False  # the NPC's menu was left open by an earlier visit
        self.window = self.box = False
        self.selected = None
        self.calls = []
        self.x_presses = 0
        self.closed_doors = set()       # zones whose door does not let the wizard through
        self.unreadable_rows = 0        # rows the window shows whose text does not read
        # Every door spot in the table: where it stands and where it leads.
        self.doors = {}
        for stages in PLANS.values():
            for stage in stages:
                route = stage.get("route", [])
                for index, (zone, spot, _front) in enumerate(route):
                    self.doors[(zone, spot)] = route[index + 1][0] if index + 1 < len(route) else stage["zone"]
                if stage.get("exit"):
                    self.doors[(stage["zone"], stage["exit"][0])] = route[-1][0]

    # --- what the engine reads
    async def free(self): return self.is_free
    async def idle_in_world(self): return self.is_free
    async def zone(self): return self.zone_now
    async def level(self): return self.level_now
    async def school(self): return self.school_id, spell_plan.SCHOOL_IDS.get(self.school_id)
    async def wizard_key(self): return "42"
    async def spell_count(self): return len(self.known)
    async def training_points(self): return self.points if self.window else None

    async def loading(self): return False
    async def prepare(self): return []

    async def press_dorm_button(self):
        self.calls.append(("dorm button",))
        if self.dorm_button_works:
            self.zone_now = spell_training.DORM
        return "clicked"

    async def press_home_key(self):
        self.calls.append(("home key",))
        if self.home_key_works:
            self.zone_now = spell_training.DORM
        return "pressed twice"

    async def wait_for_zone_change(self, old, seconds): return self.zone_now

    async def leave_dorm(self):
        self.calls.append(("leave dorm",))
        self.zone_now = RAVENWOOD

    async def through_door(self, spot, zone_before, front=None):
        assert front is not None, "a door is walked through from the point in front of it"
        self.calls.append(("door", zone_before, tuple(spot)))
        leads_to = self.doors.get((self.zone_now, tuple(spot)))
        if leads_to and self.zone_now not in self.closed_doors:
            self.zone_now = leads_to
        return self.zone_now

    async def visible_windows(self): return ["WorldView", "WorldView/windowHUD", "WorldView/SomePopup"]

    async def approach(self, plan, attempt):
        self.calls.append(("approach", plan["trainer"], attempt))
        return {"prompt": True, "title": plan["trainer"], "foundInZone": True, "position": list(plan["position"])}

    async def prompt(self):
        return {"prompt": self.at_trainer, "title": "Malorn Ashthorn" if self.at_trainer else "", "foundInZone": None, "position": None}

    def _trainer_here(self):
        """The trainer of the wizard's own school standing in this zone, if any."""
        school = spell_plan.SCHOOL_IDS.get(self.school_id)
        return next((stage for stage in PLANS.get(school, []) if stage["zone"] == self.zone_now), None)

    async def interact(self):
        self.x_presses += 1
        if self.greetings or self._trainer_here() is None:
            return
        if self.menu is None and self.opens:
            self.window = True

    async def trainer_window_open(self): return self.window
    async def npc_menu_options(self):
        shown = self.menu is not None and not self.window and not self.greetings and (self.x_presses or self.menu_already_open)
        return self.menu if shown else None

    async def choose_npc_menu(self, index):
        self.calls.append(("menu", self.menu[index]))
        self.window, self.menu = self.opens, None

    async def close_npc_menu(self): self.calls.append(("close menu",)); self.menu = None
    async def dialogue_open(self): return self.greetings > 0 and self.x_presses > 0
    async def advance_dialogue(self): self.greetings -= 1

    def _rows(self):
        rows = []
        for spell in (self._trainer_here() or {"spells": []})["spells"]:
            if spell["name"] in self.known:
                continue  # this stand-in hides learned spells
            cost = self.costs.get(spell["name"], "Free")
            rows.append(Row(slot=len(rows) + 1, name=spell["name"], level=spell["level"], cost=spell_plan.parse_cost(cost),
                            greyed=spell["requires"] not in self.known or spell["level"] > self.level_now, level_text=str(spell["level"]), cost_text=cost))
        return rows

    async def read_rows(self): return self._rows() if self.window else []
    async def visible_rows(self): return len(self._rows()) + self.unreadable_rows if self.window else 0
    async def first_page(self): pass
    async def next_page(self): return False

    async def select(self, slot):
        self.selected = next(row.name for row in self._rows() if row.slot == slot)
        self.calls.append(("select", self.selected))

    async def selection(self):
        slot = next((row.slot for row in self._rows() if row.name == self.selected), None)
        return self.preview_override if self.preview_override is not None else self.selected, [slot] if slot else []

    async def train_button(self): return "ready" if self.selected else "greyed out"

    async def press_train(self):
        self.calls.append(("train", self.selected))
        self.box = True

    async def confirmation(self): return (self.caption, self.buttons) if self.box else None
    async def box_title(self): return self.title_override if self.title_override is not None else (self.selected or "")

    async def press_box_button(self, name):
        self.calls.append(("box", name))
        self.box = False
        if name == "leftButton" and "add this spell" in self.caption:
            self.known.append(self.selected)
            self.points -= self.charge_on_train
            self.selected = None

    async def decline_box(self): self.calls.append(("box", "declined")); self.box = False
    async def dismiss_notice(self): pass

    async def close_trainer(self):
        if self.window:
            self.calls.append(("close",))
        self.window = False
        return True

    def did(self, what): return [call for call in self.calls if call[0] == what]


class SpellTrainingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.events, self.state, self.clock = [], {}, [1000.0]
        self.flags = {"spellTraining": True, "spellTrainingDryRun": False, "dialogue": True, "sideQuests": True}
        spell_training.configure(emit=lambda kind, **data: self.events.append((kind, data)), state=self.state, flags=self.flags,
                                 run_dir=self.directory.name)

        async def no_sleep(_seconds):
            pass
        spell_training._sleep = no_sleep
        spell_training._now = lambda: self.clock[0]
        self.rebuilds = []
        deck = types.ModuleType("deck_update")
        deck.request_rebuild = self.rebuilds.append
        sys.modules["deck_update"] = deck
        self.addCleanup(sys.modules.pop, "deck_update", None)

    def run_step(self, game):
        return asyncio.run(spell_training._step(game))

    def remember(self, *learned, school="Death"):
        """The record of an earlier run: these spells were seen to be learned."""
        with open(os.path.join(self.directory.name, "spell-training.json"), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "wizards": {f"{school}:42": {"learned": list(learned), "settled": {}}}}, f)

    def kinds(self): return [kind for kind, _data in self.events]
    def event(self, kind): return next(data for name, data in self.events if name == kind)
    def record(self):
        with open(os.path.join(self.directory.name, "spell-training.json"), encoding="utf-8") as f:
            return json.load(f)["wizards"]["Death:42"]

    def test_an_error_is_reported_once_and_never_reaches_questing(self):
        class Broken:
            def __init__(self, _client): pass
            async def idle_in_world(self): raise RuntimeError("read failed")
        with unittest.mock.patch.object(spell_training, "Game", Broken):
            for _ in range(3):
                self.clock[0] += spell_training.CHECK_EVERY + 1
                self.assertFalse(asyncio.run(spell_training.step(object())))
        self.assertEqual(self.kinds().count("spell_training_error"), 1)

    def test_dry_run_reports_and_buys_nothing(self):
        self.flags["spellTrainingDryRun"] = True
        game = FakeGame(level=6)
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.calls[:2], [("dorm button",), ("leave dorm",)])
        self.assertEqual(game.zone_now, RAVENWOOD)
        self.assertEqual(game.did("select"), [("select", "Ghoul")])
        self.assertEqual(game.did("train"), [], "a dry run never presses Train")
        self.assertEqual(game.known, ["Dark Sprite"])
        self.assertEqual(self.event("spell_training_would_train"), {"spell": "Ghoul", "level": 5, "cost": 0, "trainingPoints": 2, "selectionConfirmed": True})
        self.assertFalse(game.window, "the trainer window is closed again")
        self.assertIsNone(self.state["side_task"])
        self.assertEqual(spell_training.status()["spellTrainingNote"], "Dry run: would learn Ghoul from Malorn Ashthorn (free)")
        self.assertEqual(self.rebuilds, [])
        self.assertFalse(self.run_step(game), "the same dry run is not repeated at the same level")
        self.flags["spellTrainingDryRun"] = False
        self.assertTrue(self.run_step(game), "switching dry run off makes the real visit")
        self.assertEqual(game.known, ["Dark Sprite", "Ghoul"])

    def test_learns_the_free_spell_and_asks_for_a_deck_rebuild(self):
        game = FakeGame(level=6)
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("train"), [("train", "Ghoul")])
        self.assertEqual(game.did("box"), [("box", "leftButton")])
        self.assertEqual(game.known, ["Dark Sprite", "Ghoul"])
        self.assertEqual(game.points, 2)
        learned = self.event("spell_learned")
        self.assertEqual((learned["spell"], learned["cost"], learned["trainingPoints"], learned["spells"]), ("Ghoul", 0, [2, 2], [1, 2]))
        self.assertTrue(learned["deckRebuildRequested"])
        self.assertEqual(self.rebuilds, ["spell learned: Ghoul"])
        self.assertEqual(self.record()["learned"], ["Ghoul"])
        self.assertEqual(spell_training.status()["spellTrainingNote"], "Learned Ghoul from Malorn Ashthorn")
        self.assertFalse(self.run_step(game), "nothing more until the next listed level")
        game.level_now = 7
        self.assertFalse(self.run_step(game))
        game.level_now = 8
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.known, ["Dark Sprite", "Ghoul", "Dream Shield"])

    def test_catches_up_in_one_visit_in_the_games_order(self):
        game = FakeGame(level=10)
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("train"), [("train", "Ghoul"), ("train", "Dream Shield"), ("train", "Banshee")])
        self.assertEqual(len(game.did("leave dorm")), 1)
        self.assertEqual(self.record()["learned"], ["Ghoul", "Dream Shield", "Banshee"])

    def test_a_spell_already_known_costs_one_look_only(self):
        game = FakeGame(level=6, known=("Dark Sprite", "Ghoul"))
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("train"), [])
        self.assertEqual(self.record()["settled"]["Ghoul"]["result"], "not offered")
        game.level_now = 7
        self.assertFalse(self.run_step(game), "no visit per level for a spell the trainer does not list")
        game.level_now = 8
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("train"), [("train", "Dream Shield")])
        self.assertEqual(self.record()["learned"], ["Dream Shield", "Ghoul"], "being sold Dream Shield proves Ghoul was known")

    def test_a_row_that_costs_a_training_point_is_never_bought(self):
        game = FakeGame(level=6)
        game.costs["Ghoul"] = "1"
        self.assertTrue(self.run_step(game))
        self.assertEqual((game.did("select"), game.did("train")), ([], []))
        self.assertEqual(self.record()["settled"]["Ghoul"]["result"], "costs 1 training point")
        self.assertFalse(self.run_step(game))

    def test_a_cost_that_is_not_free_or_a_number_is_refused(self):
        game = FakeGame(level=6)
        game.costs["Ghoul"] = "Required"
        self.run_step(game)
        self.assertEqual(game.did("train"), [])
        self.assertEqual(self.record()["settled"]["Ghoul"]["result"], "cost not readable")

    def test_a_preview_naming_another_spell_stops_before_train(self):
        game = FakeGame(level=6)
        game.preview_override = "Banshee"
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("train"), [])
        self.assertEqual(game.known, ["Dark Sprite"])
        self.assertIn("could not be confirmed", self.event("spell_training_done")["why"])
        self.assertFalse(self.run_step(game), "a failed visit is not repeated straight away")
        self.clock[0] += spell_training.RETRY_AFTER + 1
        self.assertTrue(self.run_step(game))

    def test_an_unexpected_box_is_declined(self):
        game = FakeGame(level=6)
        game.caption = "Are you sure you want to buy back Training Points?"
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("box"), [("box", "declined")])
        self.assertEqual(game.known, ["Dark Sprite"])

    def test_a_box_headed_with_another_spell_is_declined(self):
        game = FakeGame(level=6)
        game.title_override = "Banshee"
        self.run_step(game)
        self.assertEqual(game.did("box"), [("box", "declined")])
        self.assertEqual(game.known, ["Dark Sprite"])

    def test_a_box_without_a_single_yes_is_declined(self):
        game = FakeGame(level=6)
        game.buttons = [("centerButton", "OK", True)]
        self.run_step(game)
        self.assertEqual(game.did("box"), [("box", "declined")])

    def test_a_training_point_taken_anyway_is_reported_not_recorded(self):
        game = FakeGame(level=6)
        game.charge_on_train = 1
        self.assertTrue(self.run_step(game))
        self.assertNotIn("spell_learned", self.kinds())
        self.assertIn("training points 2 to 1", self.event("spell_training_done")["why"])
        self.assertEqual(self.record()["learned"], [])
        self.assertEqual(self.rebuilds, [])

    def test_gets_through_a_greeting_and_the_npc_menu(self):
        game = FakeGame(level=6)
        game.greetings, game.menu = 2, ["Quests", "Train"]
        self.flags["dialogue"] = False
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("menu"), [("menu", "Train")])
        self.assertEqual(game.known, ["Dark Sprite", "Ghoul"])

    def test_picks_the_unlabelled_entry_next_to_a_quest(self):
        game = FakeGame(level=8, known=("Dark Sprite", "Ghoul"))
        game.menu = ["The Buried Truth", ""]
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("menu"), [("menu", "")])
        self.assertEqual(game.known, ["Dark Sprite", "Ghoul", "Dream Shield"])

    def test_a_menu_left_open_is_used_without_teleporting_or_pressing_x(self):
        game = FakeGame(level=8, known=("Dark Sprite", "Ghoul"), zone=RAVENWOOD)
        game.menu, game.menu_already_open = ["The Buried Truth", ""], True
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("approach"), [], "the game holds the wizard while the menu is up: no teleport")
        self.assertEqual(game.x_presses, 0)
        self.assertEqual(game.known, ["Dark Sprite", "Ghoul", "Dream Shield"])

    def test_no_teleport_when_the_trainers_prompt_is_already_showing(self):
        game = FakeGame(level=8, known=("Dark Sprite", "Ghoul"), zone=RAVENWOOD)
        game.at_trainer = True
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("approach"), [])
        self.assertEqual(game.x_presses, 1)
        self.assertEqual(game.known, ["Dark Sprite", "Ghoul", "Dream Shield"])

    def test_a_menu_without_training_is_closed(self):
        game = FakeGame(level=6)
        game.menu = ["Quests", "Shop"]
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("close menu"), [("close menu",)])
        self.assertEqual(self.event("spell_training_done")["why"], "the trainer's menu has no training entry")

    def test_gives_up_after_three_failed_visits_at_a_level(self):
        game = FakeGame(level=6)
        game.opens = False
        for _ in range(spell_training.MAX_FAILURES):
            self.assertTrue(self.run_step(game))
            self.clock[0] += spell_training.RETRY_AFTER + 1
        self.assertFalse(self.run_step(game))
        self.assertEqual(spell_training.status()["spellTrainingNote"], "Spell training did not finish: the trainer window did not open")
        game.level_now, game.opens = 7, True
        self.assertTrue(self.run_step(game), "a new level is a new chance")

    def test_a_restarted_engine_remembers_a_failed_visit(self):
        game = FakeGame(level=6)
        game.opens = False
        self.assertTrue(self.run_step(game))
        self.assertEqual(self.record()["failure"]["count"], 1)
        # the engine is started again: a fresh module state, the same run folder
        spell_training.configure(emit=lambda kind, **data: self.events.append((kind, data)), state=self.state, flags=self.flags,
                                 run_dir=self.directory.name)
        self.assertFalse(self.run_step(game), "no second trip straight after a restart")
        self.clock[0] += spell_training.RETRY_AFTER + 1
        self.assertTrue(self.run_step(game))
        self.assertEqual(self.record()["failure"]["count"], 2)
        game.opens = True
        self.clock[0] += spell_training.RETRY_AFTER + 1
        self.assertTrue(self.run_step(game))
        self.assertNotIn("failure", self.record(), "a visit that works clears it")
        self.assertEqual(game.known, ["Dark Sprite", "Ghoul"])

    def test_a_failing_step_leaves_the_turns_in_between_to_questing_and_the_deck(self):
        game = FakeGame(level=6)
        game.opens = False
        turns = [self.run_step(game) for _ in range(30)]
        self.assertEqual(turns.count(True), 1, "one visit, then every other turn is handed back at once")
        visits = self.kinds().count("spell_training_visit")
        for _ in range(40):  # an hour and more of play at this level, looked at every ten minutes
            self.clock[0] += spell_training.RETRY_AFTER + 1
            self.run_step(game)
        self.assertEqual(self.kinds().count("spell_training_visit") - visits, spell_training.MAX_FAILURES - 1, "three tries per level in all")

    def test_stays_put_when_there_is_nothing_to_do_or_it_is_not_safe(self):
        self.assertFalse(self.run_step(FakeGame(level=4)), "below the first listed level")
        self.assertFalse(self.run_step(FakeGame(level=6, zone="WizardCity/WC_Streets/Interiors/WC_Unicorn_HedgeMaze")), "inside a tower")
        self.assertFalse(self.run_step(FakeGame(level=6, zone="Krokotopia/KT_Hub")), "outside Wizard City")
        busy = FakeGame(level=6)
        busy.is_free = False
        self.assertFalse(self.run_step(busy), "in a duel, loading or talking")
        dorm = FakeGame(level=6, zone=spell_training.DORM)
        self.assertTrue(self.run_step(dorm), "the dorm is a fine place to start from")
        self.assertEqual(dorm.calls[0], ("leave dorm",))
        self.assertEqual(self.kinds().count("spell_training_visit"), 1)

    def test_unknown_school_does_nothing(self):
        self.assertFalse(self.run_step(FakeGame(level=6, school_id=1)))
        self.assertEqual(self.event("spell_training_unknown_school"), {"school_id": 1})

    def test_a_fire_wizard_goes_into_the_fire_school_and_to_no_other_trainer(self):
        fire = FakeGame(level=6, known=("Fire Cat",), school_id=FIRE)
        self.assertTrue(self.run_step(fire))
        door = PLANS["Fire"][0]["route"][0]
        self.assertEqual(fire.calls[:4], [("dorm button",), ("leave dorm",), ("door", RAVENWOOD, door[1]), ("approach", "Dalia Falmea", 0)])
        self.assertEqual(fire.known, ["Fire Cat", "Fire Elf"])
        self.assertEqual(self.event("spell_training_visit")["trainer"], "Dalia Falmea")
        self.assertEqual(fire.did("door")[-1], ("door", FIRE_SCHOOL, PLANS["Fire"][0]["exit"][0]), "and back out of the building")
        self.assertEqual(fire.zone_now, RAVENWOOD)
        self.assertEqual(self.event("spell_training_left"), {"trainer": "Dalia Falmea", "zone": RAVENWOOD})
        self.assertEqual({call[1] for call in fire.did("approach")}, {"Dalia Falmea"})

    def test_every_school_reaches_its_own_first_trainer(self):
        for school_id, school in spell_plan.SCHOOL_IDS.items():
            self.events.clear()
            spell_training.configure(emit=lambda kind, **data: self.events.append((kind, data)), state=self.state, flags=self.flags,
                                     run_dir=self.directory.name)
            game = FakeGame(level=5, known=(STARTERS[school],), school_id=school_id)
            self.assertTrue(self.run_step(game), school)
            first = PLANS[school][0]
            self.assertEqual(game.known, [STARTERS[school], first["spells"][0]["name"]], school)
            self.assertEqual({call[1] for call in game.did("approach")}, {first["trainer"]}, school)
            self.assertEqual(len(game.did("door")), 2 * len(first.get("route", [])), f"{school}: in through each door, out through one")

    def test_a_death_wizard_moves_on_to_dworgyn_when_malorn_is_done(self):
        game = FakeGame(level=22, known=("Dark Sprite", "Ghoul", "Dream Shield", "Banshee"))
        self.assertTrue(self.run_step(game))
        self.assertEqual(self.event("spell_training_visit")["trainer"], "Malorn Ashthorn", "Vampire first, where he already goes")
        self.assertEqual(game.known[-1], "Vampire")
        self.assertEqual(game.did("door"), [])
        self.events.clear()
        self.assertTrue(self.run_step(game))
        visit = self.event("spell_training_visit")
        self.assertEqual((visit["trainer"], visit["wanted"]), ("Dworgyn", ["Dream Golem", "Feint"]))
        route = PLANS["Death"][1]["route"]
        self.assertEqual(game.did("door")[:3], [("door", zone, spot) for zone, spot, _front in route])
        self.assertEqual([leg[0] for leg in route], [RAVENWOOD, COMMONS, NIGHTSIDE])
        self.assertEqual(game.known[-2:], ["Dream Golem", "Feint"])
        self.assertEqual(game.zone_now, NIGHTSIDE, "out of the Death School again")
        self.assertEqual(spell_training.status()["spellTrainingNote"], "Learned Dream Golem, Feint from Dworgyn")

    def test_a_wizard_already_on_the_way_goes_on_from_there(self):
        self.remember("Ghoul", "Dream Shield", "Banshee", "Vampire")
        game = FakeGame(level=22, known=("Dark Sprite", "Ghoul", "Dream Shield", "Banshee", "Vampire"), zone=COMMONS)
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("dorm button"), [], "no trip home from the Commons")
        self.assertEqual([call[1] for call in game.did("door")[:2]], [COMMONS, NIGHTSIDE])
        self.assertEqual(game.known[-1], "Feint")

    def test_without_a_record_an_empty_list_sends_him_on_to_the_next_trainer(self):
        game = FakeGame(level=22, known=("Dark Sprite", "Ghoul", "Dream Shield", "Banshee", "Vampire"))  # trained by hand
        self.assertTrue(self.run_step(game))
        self.assertEqual(self.event("spell_training_visit")["trainer"], "Malorn Ashthorn")
        self.assertEqual(self.event("spell_trainer_nothing_listed"), {"trainer": "Malorn Ashthorn", "reason": "the trainer's list is empty"})
        self.assertEqual(spell_training.status()["spellTrainingNote"], "Nothing to learn from Malorn Ashthorn at level 22")
        self.events.clear()
        self.assertTrue(self.run_step(game), "no waiting: an empty list is an answer, not a failure")
        self.assertEqual(self.event("spell_training_visit")["trainer"], "Dworgyn")
        self.assertEqual(game.known[-2:], ["Dream Golem", "Feint"])

    def test_rows_that_show_but_do_not_read_are_a_failure_not_an_empty_list(self):
        game = FakeGame(level=22, known=("Dark Sprite", "Ghoul", "Dream Shield", "Banshee", "Vampire"))
        game.unreadable_rows = 2
        self.assertTrue(self.run_step(game))
        self.assertEqual(self.event("spell_training_done")["why"], "no rows could be read in the trainer window")
        self.assertFalse(self.run_step(game), "he is not sent on to Dworgyn on a misread")

    def test_a_door_that_stays_shut_ends_the_visit_and_says_which(self):
        self.remember("Ghoul", "Dream Shield", "Banshee", "Vampire")
        game = FakeGame(level=22, known=("Dark Sprite", "Ghoul", "Dream Shield", "Banshee", "Vampire"))
        game.closed_doors.add(COMMONS)  # Nightside not opened to this wizard yet
        self.assertTrue(self.run_step(game))
        self.assertEqual(self.event("spell_training_done")["why"], "could not get from the Commons into Nightside")
        self.assertEqual(game.zone_now, COMMONS)
        self.assertEqual(game.did("approach"), [])
        self.assertEqual(spell_training.status()["spellTrainingNote"], "Spell training did not finish: could not get from the Commons into Nightside")
        self.assertFalse(self.run_step(game), "not tried again straight away")

    def test_a_route_check_walks_to_the_named_schools_trainers_and_buys_nothing(self):
        with open(os.path.join(self.directory.name, spell_training.ROUTE_CHECK_FILE), "w", encoding="utf-8") as f:
            f.write("Fire, death\n")
        game = FakeGame(level=4, zone=RAVENWOOD)  # a Death wizard too low for any spell
        self.assertTrue(self.run_step(game))
        checks = [(d["school"], d["trainer"], d["ok"]) for kind, d in self.events if kind == "spell_trainer_route_check"]
        self.assertEqual(checks, [("Fire", "Dalia Falmea", True), ("Death", "Malorn Ashthorn", True), ("Death", "Dworgyn", True)])
        self.assertEqual((game.x_presses, game.did("select"), game.did("train")), (0, [], []))
        self.assertFalse(os.path.exists(os.path.join(self.directory.name, spell_training.ROUTE_CHECK_FILE)), "runs once")
        self.assertIsNone(self.state["side_task"])
        self.assertFalse(self.run_step(game))

    def test_a_cancelled_visit_takes_its_mark_off_and_closes_the_window_next_time(self):
        game = FakeGame(level=6)
        hits = []

        async def cancel_twice(self_game=game):
            hits.append(1)
            raise asyncio.CancelledError()  # the engine restarting its loops, asking a second time
        original_select, original_close = game.select, game.close_trainer

        async def cancelled_select(slot):
            raise asyncio.CancelledError()
        game.select, game.close_trainer = cancelled_select, cancel_twice
        with self.assertRaises(asyncio.CancelledError):
            self.run_step(game)
        self.assertIsNone(self.state["side_task"], "the quest menu loop is not left paused")
        self.assertTrue(game.window, "the window is still open")
        game.select, game.close_trainer = original_select, original_close
        self.clock[0] += 1
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.calls.count(("close",)), 2, "closed first, then the normal visit")
        self.assertEqual(game.known, ["Dark Sprite", "Ghoul"])

    def test_the_home_key_is_the_second_way_into_the_dorm(self):
        game = FakeGame(level=6)
        game.dorm_button_works = False
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.calls[:3], [("dorm button",), ("home key",), ("leave dorm",)])
        self.assertEqual(game.known, ["Dark Sprite", "Ghoul"])
        ways = [(data["how"], data["zone"]) for kind, data in self.events if kind == "spell_training_travel"]
        self.assertEqual(ways, [("dorm button", "WizardCity/WC_Streets/WC_Unicorn"), ("home key", spell_training.DORM)])

    def test_a_visit_that_cannot_leave_reports_what_is_on_screen(self):
        game = FakeGame(level=6)
        game.dorm_button_works = game.home_key_works = False
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.calls, [("dorm button",), ("home key",), ("dorm button",)])
        self.assertEqual(self.event("spell_training_travel_blocked")["windows"], ["WorldView", "WorldView/windowHUD", "WorldView/SomePopup"])
        self.assertEqual(self.event("spell_training_done")["why"], "could not get to Ravenwood")

    def test_starting_in_ravenwood_or_the_dorm_skips_the_trip_home(self):
        there = FakeGame(level=6, zone=RAVENWOOD)
        self.assertTrue(self.run_step(there))
        self.assertEqual(there.calls[0], ("approach", "Malorn Ashthorn", 0))

    def test_a_failing_event_log_does_not_cut_a_visit_short(self):
        def emit(kind, **data):
            self.events.append((kind, data))
            if kind == "spell_trainer_confirmation":
                raise UnicodeEncodeError("charmap", "x", 0, 1, "character maps to <undefined>")  # as seen live
        spell_training._engine["emit"] = emit
        game = FakeGame(level=6)
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("box"), [("box", "leftButton")])
        self.assertEqual(game.known, ["Dark Sprite", "Ghoul"])

    def test_only_text_that_reads_like_text_is_kept(self):
        self.assertEqual(spell_training._plain("Yes"), "Yes")
        self.assertEqual(spell_training._plain("Train\x00"), "Train")
        self.assertEqual(spell_training._plain("\u01ce\u03c0"), "", "what the No button read as before the fix")
        self.assertEqual(spell_training._plain("Are you sure you want to add this spell to your spellbook?"),
                         "Are you sure you want to add this spell to your spellbook?")
        self.assertEqual(spell_training._plain(None), "")

    def test_says_so_once_when_the_last_trainer_has_nothing_left(self):
        game = FakeGame(level=16)
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.known, ["Dark Sprite", "Ghoul", "Dream Shield", "Banshee", "Vampire"])
        game.level_now = 18
        self.assertFalse(self.run_step(game), "Malorn is done and Dworgyn has nothing before level 20")
        self.assertNotIn("spell_training_finished", self.kinds())
        game.level_now = 33
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.known[5:], ["Dream Golem", "Feint", "Skeletal Pirate", "Doom and Gloom", "Deadzone"])
        game.level_now = 40
        self.assertFalse(self.run_step(game))
        self.assertFalse(self.run_step(game))
        self.assertEqual(self.kinds().count("spell_training_finished"), 1)
        self.assertEqual(spell_training.status()["spellTrainingNote"],
                         "Dworgyn has nothing more to teach. Higher spells are not on this list (it stops at level 33), and some come from quests.")

    def test_balance_ends_in_wizard_city_with_a_word_about_where_next(self):
        game = FakeGame(level=33, known=("Scarab",), school_id=1027491821)
        self.assertTrue(self.run_step(game))
        self.assertEqual(len(game.known), 8)
        self.assertFalse(self.run_step(game))
        self.assertEqual(spell_training.status()["spellTrainingNote"],
                         "Arthur Wethersfield has nothing more to teach. The Balance professor teaches in Krokotopia, outside Wizard City.")

    def test_the_mark_stays_on_while_a_window_left_open_is_closed(self):
        game = FakeGame(level=4, zone=RAVENWOOD)
        game.window = True
        spell_training._run["left_open"] = True
        seen = []

        async def close():
            seen.append(self.state.get("side_task"))
            game.window = False
            return True
        game.close_trainer = close
        self.assertFalse(self.run_step(game))
        self.assertEqual(seen, ["spell training"])
        self.assertIsNone(self.state["side_task"])
        self.assertFalse(spell_training._run["left_open"])

    def test_the_toggle_off_never_touches_the_game(self):
        self.flags["spellTraining"] = False
        self.assertFalse(asyncio.run(spell_training.step(object())))


class SpellPlanTests(unittest.TestCase):
    def test_every_school_has_its_own_chain_in_level_order(self):
        self.assertEqual(sorted(PLANS), ["Balance", "Death", "Fire", "Ice", "Life", "Myth", "Storm"])
        self.assertEqual(sorted(spell_plan.SCHOOL_IDS.values()), sorted(PLANS))
        seen_spells, seen_trainers = set(), set()
        for school, stages in PLANS.items():
            known = {STARTERS[school]}
            levels = []
            for stage in stages:
                self.assertTrue(spell_plan.reachable(stage), stage["trainer"])
                self.assertNotIn(stage["trainer"], seen_trainers, "a trainer belongs to one school")
                seen_trainers.add(stage["trainer"])
                indoors = stage["zone"] != RAVENWOOD
                self.assertEqual(bool(stage.get("route")), indoors, stage["trainer"])
                self.assertEqual(bool(stage.get("exit")), indoors, stage["trainer"])
                if indoors:
                    self.assertEqual(stage["route"][0][0], RAVENWOOD, "every way starts in Ravenwood")
                    for _zone, spot, front in list(stage["route"]) + [(None,) + tuple(stage["exit"])]:
                        gap = ((spot[0] - front[0]) ** 2 + (spot[1] - front[1]) ** 2) ** 0.5
                        self.assertTrue(200 <= gap <= 400, f"{stage['trainer']}: the point in front of a door is a short walk from it")
                for spell in stage["spells"]:
                    self.assertIn(spell["requires"], known, f"{school}: {spell['name']} needs a spell that is not taught before it")
                    self.assertNotIn(spell["name"], seen_spells, "a spell is on one school's list only")
                    known.add(spell["name"]); seen_spells.add(spell["name"]); levels.append(spell["level"])
                    self.assertLessEqual(spell["level"], 33)
            self.assertEqual(levels[:4], [5, 8, 10, 16], school)
            self.assertEqual(levels, sorted(levels), school)
        self.assertEqual([stage["trainer"] for stage in PLANS["Death"]], ["Malorn Ashthorn", "Dworgyn"])
        self.assertEqual([len(stages) for school, stages in PLANS.items() if school != "Death"], [1] * 6)

    def test_the_table_is_what_the_installed_game_says(self):
        """Only where the game is installed: the table against Tools/GameData/trainers.py."""
        tools = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Tools", "GameData")
        sys.path.insert(0, tools)
        try:
            import trainers
        finally:
            sys.path.remove(tools)
        if not os.path.exists(os.path.join(trainers.GAME_DATA, "Root.wad")):
            self.skipTest("the game is not installed here")
        import io, contextlib as ctx
        out = io.StringIO()
        with ctx.redirect_stdout(out), unittest.mock.patch.object(sys, "argv", ["trainers.py"]):
            trainers.main()
        game = json.loads(out.getvalue())
        def plain(value):
            return json.loads(json.dumps(value))  # tuples become lists, as in the tool's output
        for school, stages in PLANS.items():
            for mine, theirs in zip(stages, game[school]):
                for field in ("trainer", "object", "zone", "position", "spells"):
                    self.assertEqual(plain(mine[field]), theirs[field], f"{school} {mine['trainer']} {field}")
                self.assertEqual(plain(mine.get("route", [])), theirs["route"], f"{school} {mine['trainer']} route")
                self.assertEqual(plain(mine.get("exit")), theirs.get("exit"), f"{school} {mine['trainer']} exit")
            self.assertEqual(len(stages), len(game[school]), school)

    def test_trainers_are_taken_in_order(self):
        death = spell_plan.stages_for("Death")
        stage, wanted = spell_plan.next_visit(death, 22, learned=["Ghoul", "Dream Shield", "Banshee"])
        self.assertEqual((stage["trainer"], [s["name"] for s in wanted]), ("Malorn Ashthorn", ["Vampire"]))
        stage, wanted = spell_plan.next_visit(death, 22, learned=["Ghoul", "Dream Shield", "Banshee", "Vampire"])
        self.assertEqual((stage["trainer"], [s["name"] for s in wanted]), ("Dworgyn", ["Dream Golem", "Feint"]))
        self.assertEqual(spell_plan.next_visit(death, 19, learned=["Ghoul", "Dream Shield", "Banshee", "Vampire"]), (None, []))
        self.assertEqual(spell_plan.next_visit(spell_plan.stages_for("Necromancy"), 50), (None, []))
        self.assertFalse(spell_plan.finished(death, ["Ghoul", "Dream Shield", "Banshee", "Vampire"]))

    def test_row_checks(self):
        ghoul = PLANS["Death"][0]["spells"][0]
        ok = Row(1, "<center>Ghoul</center>", 5, 0, False)
        self.assertEqual(spell_plan.choose_row([ok], ghoul, 6), (ok, "ok"))
        self.assertEqual(spell_plan.choose_row([ok], ghoul, 4)[1], "needs level 5")
        self.assertEqual(spell_plan.choose_row([Row(1, "Ghoul", 6, 0, False)], ghoul, 9)[1], "the game lists level 6, the plan says 5")
        self.assertEqual(spell_plan.choose_row([ok, Row(2, "ghoul", 5, 0, False)], ghoul, 6)[1], "listed more than once")
        self.assertEqual(spell_plan.choose_row([Row(1, "Ghoul", 5, 0, True)], ghoul, 6)[1], "greyed out by the game")
        self.assertEqual(spell_plan.choose_row([Row(1, "Ghoulish", 5, 0, False)], ghoul, 6)[1], "not offered")
        self.assertEqual(spell_plan.choose_row([Row(1, "Ghoul", 5, 2, False)], ghoul, 6)[1], "costs 2 training points")
        self.assertEqual(spell_plan.choose_row([Row(1, "Ghoul", 5, 2, False)], ghoul, 6, training_points_allowed=2)[1], "ok")

    def test_texts(self):
        self.assertEqual(spell_plan.parse_cost("<center>Free</center>"), 0)
        self.assertEqual(spell_plan.parse_cost(" 2 "), 2)
        for odd in ("", "Required", "1 TP", "-1", None):
            self.assertIsNone(spell_plan.parse_cost(odd), odd)
        self.assertEqual(spell_plan.parse_number("<center>12</center>"), 12)
        self.assertIsNone(spell_plan.parse_number("1/3"))
        self.assertTrue(spell_plan.selection_confirmed("Ghoul", "<center>ghoul</center>", [], 1))
        self.assertFalse(spell_plan.selection_confirmed("Ghoul", "Banshee", [1], 1))
        self.assertTrue(spell_plan.selection_confirmed("Ghoul", "", [1], 1))
        self.assertFalse(spell_plan.selection_confirmed("Ghoul", "", [1, 2], 1))
        self.assertFalse(spell_plan.selection_confirmed("Ghoul", "", [], 1))
        self.assertEqual(spell_plan.yes_button([("leftButton", "Yes", True), ("rightButton", "No", True)]), "leftButton")
        self.assertIsNone(spell_plan.yes_button([("leftButton", "Yes", False), ("rightButton", "No", True)]))
        self.assertIsNone(spell_plan.yes_button([("leftButton", "Yes", True), ("rightButton", "Yes", True)]))
        self.assertEqual(spell_plan.training_option(["Quests", "Train"]), 1)
        self.assertEqual(spell_plan.training_option(["Learn Spells"]), 0)
        self.assertIsNone(spell_plan.training_option(["Train", "Train pets"]))
        self.assertIsNone(spell_plan.training_option(["Quests", "Restrain"]))
        self.assertEqual(spell_plan.training_option(["The Buried Truth", ""]), 1, "Malorn Ashthorn at level 8, as read live")
        self.assertEqual(spell_plan.training_option(["The Buried Truth", "<string;GUI_Training>"]), 1)
        self.assertEqual(spell_plan.training_option(["<string;GUI_Training>", "<string;GUI_RespecService>", "A Quest"]), 0)
        self.assertIsNone(spell_plan.training_option(["", ""]), "two unlabelled entries: no guess")
        self.assertIsNone(spell_plan.training_option([""]), "a lone unlabelled entry is not known to be training")
        self.assertIsNone(spell_plan.training_option(["The Buried Truth", "Another Quest"]))

    def test_learned_needs_one_more_spell_at_the_expected_price(self):
        self.assertTrue(spell_plan.learned_confirmed(3, 4, 2, 2, 0, False))
        self.assertFalse(spell_plan.learned_confirmed(3, 4, 2, 1, 0, False))
        self.assertFalse(spell_plan.learned_confirmed(3, 3, 2, 2, 0, False))
        self.assertFalse(spell_plan.learned_confirmed(3, 5, 2, 2, 0, False))
        self.assertTrue(spell_plan.learned_confirmed(None, None, None, None, 0, False))
        self.assertFalse(spell_plan.learned_confirmed(None, None, 2, 2, 0, True))


if __name__ == "__main__":
    unittest.main()
