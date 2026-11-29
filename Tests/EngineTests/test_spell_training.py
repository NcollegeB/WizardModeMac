"""Spell training against a stand-in for the game. Run: python3 -m unittest discover -s Tests/EngineTests

The stand-in models the trainer window as the game's GUI/NPCTraining.gui lays it out: rows
with a name, a level and a cost, a preview pane, a Train button and a Yes/No box. Trainers,
spells and doors come from a small book shaped like what trainer_data and door_map read from
the game's files; the tests at the end read the installed game itself, when it is there.
"""
import asyncio
import json
import math
import os
import sys
import tempfile
import types
import unittest
import unittest.mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import door_map  # noqa: E402
import gear_data  # noqa: E402
import places  # noqa: E402
import spell_plan  # noqa: E402
import spell_training  # noqa: E402
import trainer_data  # noqa: E402
from spell_plan import Row  # noqa: E402

DEATH, FIRE, BALANCE = 78318724, 2343174, 1027491821
RAVENWOOD, COMMONS, NIGHTSIDE = "WizardCity/WC_Ravenwood", "WizardCity/WC_Hub", "WizardCity/WC_NightSide"
DEATH_SCHOOL, FIRE_SCHOOL = "WizardCity/Interiors/WC_SchoolDeath", "WizardCity/Interiors/WC_SchoolFire"
UNICORN = "WizardCity/WC_Streets/WC_Unicorn"
KT_HUB, KT_SCHOOL, SPHINX = "Krokotopia/KT_Hub", "Krokotopia/Interiors/KT_School", "Krokotopia/KT_Hub_Sphinx"
# Home as the engine knows it before the game has shown it one: the home Deimos's route knows.
DORM = "WizardCity/Interiors/WC_Housing_Dorm_Interior"


def needs(*spells, quest=None):
    """A requirement tree in the shape trainer_data.parse_requirements gives."""
    items = [{"kind": "spell", "spell": spell, "not": False, "join": "AND"} for spell in spells]
    if quest:
        branches = [{"kind": "list", "not": False, "join": "OR", "items": [
            {"kind": "school", "school": school, "not": False, "join": "AND"},
            {"kind": "quest", "quest": key, "title": "QuestTitle_" + key, "not": False, "join": "AND"}]}
            for school, key in quest.items()]
        items.append({"kind": "list", "not": False, "join": "AND", "items": branches})
    return {"kind": "list", "not": False, "join": "AND", "items": items}


def lesson(template, level, school, *prerequisites, name=None, quest=None):
    return {"template": template, "name": name or template, "school": school, "level": level, "needs": needs(*prerequisites, quest=quest)}


DEATH_BASICS = [lesson("Dark Sprite", 1, "Death"), lesson("Ghoul", 5, "Death", "Dark Sprite"),
                lesson("Dream Shield", 8, "Death", "Ghoul"), lesson("Banshee", 10, "Death", "Dream Shield"),
                lesson("Vampire", 16, "Death", "Banshee")]
TRAINERS = [
    {"npc": "WC-RAV-NPC08", "name": "Malorn Ashthorn", "zone": RAVENWOOD, "position": [229.3, 6034.8, -30.5], "spells": DEATH_BASICS},
    {"npc": "WC-NIS-NPC01", "name": "Dworgyn", "zone": DEATH_SCHOOL, "position": [748.5, 8.4, 104.0], "spells": DEATH_BASICS + [
        lesson("Poison", 18, "Death", "Banshee", quest={"Death": "WC-DETH-C03", "Fire": "WC-FIRE-C03"}),
        lesson("SteelGolemDeath_Trainable", 20, "Death", "Dream Shield", name="Dream Golem"),
        lesson("Feint", 22, "Death", "Vampire")]},
    {"npc": "WC-RAV-NPC04", "name": "Dalia Falmea", "zone": FIRE_SCHOOL, "position": [787.0, 9.5, 99.8], "spells": [
        lesson("Fire Cat", 1, "Fire"), lesson("Fire Elf", 5, "Fire", "Fire Cat"), lesson("Glacial Shield", 8, "Fire", "Fire Elf")]},
    {"npc": "WC-RAV-NPC09", "name": "Arthur Wethersfield", "zone": RAVENWOOD, "position": [558.6, 445.0, 7.2], "spells": [
        lesson("Scarab", 1, "Balance"), lesson("Scorpion", 5, "Balance", "Scarab")]},
    {"npc": "KT-SPHub-NPC02", "name": "Alhazred", "zone": KT_SCHOOL, "position": [1939.3, 3.1, 100.0], "spells": [
        lesson("Scarab", 1, "Balance"), lesson("Scorpion", 5, "Balance", "Scarab"), lesson("Spectral Blast", 26, "Balance", "Scorpion")]},
    {"npc": "KT-BAL-NPC01", "name": "Niles", "zone": SPHINX, "position": [14608.8, 1086.1, 1315.3], "spells": [
        lesson("Tri Trap", 15, "Balance")]},
    {"npc": "WC-HUB-NPC02", "name": "Sabrina Greenstar", "zone": COMMONS, "position": [-3282.5, -541.7, 255.7], "spells": [
        lesson("Fire Shield", 10, "Fire"), lesson("Storm Shield", 10, "Storm")]},
]
IDS = {}
for _trainer in TRAINERS:
    for _spell in _trainer["spells"]:
        IDS.setdefault(_spell["template"], 1000 + len(IDS))


class FakeBook:
    def __init__(self, trainers=TRAINERS):
        self._trainers = trainers

    def available(self): return True
    def trainers(self): return self._trainers
    def free_to_play(self, zone): return False if zone == SPHINX else True
    def template_name(self, template_id): return {v: k for k, v in IDS.items()}.get(template_id)
    def quest_title(self, key): return "Title of " + key


def door(start, goal, spot, volume="door"):
    return {"from": start, "to": goal, "spot": list(spot), "volume": volume, "source": "named"}


DOORS = [
    dict(door(DORM, RAVENWOOD, (0.0, -400.0, 0.0), "Dorm exit"), source="seen"),
    door(RAVENWOOD, FIRE_SCHOOL, (1762.3, 6211.4, 19.1), "to FireSchool"),
    door(FIRE_SCHOOL, RAVENWOOD, (-347.9, -12.2, 34.1), "FireSchool Ravenwood Exit"),
    door(RAVENWOOD, COMMONS, (21.6, -2170.2, -105.0), "to Commons"),
    door(COMMONS, RAVENWOOD, (-44.9, 1854.3, -30.5), "Activator Volume (2)"),
    door(COMMONS, NIGHTSIDE, (2600.0, 5100.0, 0.0), "waterfall"),
    door(NIGHTSIDE, COMMONS, (629.9, -2802.0, 142.5), "Nightside Hub Exit"),
    door(NIGHTSIDE, DEATH_SCHOOL, (455.3, 46.7, 34.2), "Nightside DeathSchool Entrance"),
    door(DEATH_SCHOOL, NIGHTSIDE, (-351.4, -12.2, 34.1), "DeathSchool Nightside Exit"),
    door(KT_HUB, KT_SCHOOL, (10.0, 10.0, 0.0), "to Balance school"),
    door(KT_SCHOOL, KT_HUB, (0.0, 0.0, 0.0), "Balance school exit"),
    door(KT_HUB, SPHINX, (500.0, 500.0, 0.0), "to Sphinx"),
]


class FakeDoors(door_map.DoorMap):
    """door_map's routes and learning over a fixed set of doors, with no game files."""

    def __init__(self, doors=DOORS, store_file=None):
        self.game_data, self.store_file, self.navigator_dir = None, store_file, None
        self._zones, self._named, self._gates = {}, {}, []
        self._seen = self._load()
        self.fixed = list(doors)

    def named(self, world): return [d for d in self.fixed if trainer_data.world_of(d["from"]) == world]
    def gates(self, world): return []
    def front(self, door): return [door["spot"][0], door["spot"][1] + 300.0, door["spot"][2]]


class FakeGame:
    """A wizard (Death unless told otherwise) in the world of TRAINERS and DOORS. `known` are
    the spell templates in his spellbook; the window lists his school's spells he lacks."""

    def __init__(self, level=6, known=("Dark Sprite",), zone=UNICORN, school_id=DEATH):
        self.level_now, self.known, self.zone_now, self.school_id = level, list(known), zone, school_id
        self.points = 2
        self.costs = {}                 # spell name -> cost text, default "Free"
        self.quests_done = set()        # quest keys the wizard has completed
        self.menu = None                # NPC menu texts shown before the window, or None
        self.greetings = 0
        self.opens = True
        self.preview_override = None
        self.title_override = None
        self.caption = "Are you sure you want to add this spell to your spellbook?"
        self.buttons = [("leftButton", "<center>Yes</center>", True), ("rightButton", "<center>No</center>", True), ("centerButton", "OK", False)]
        self.charge_on_train = 0
        self.is_free = True
        self.dorm_button_works, self.home_key_works, self.mark_works = True, True, True
        self.memory_readable = True
        self.at_trainer = False
        self.menu_already_open = False
        self.window = self.box = False
        self.selected = None
        self.marked = None
        self.calls = []
        self.x_presses = 0
        self.closed_doors = set()       # zones whose doors do not let the wizard through
        self.doors = {(d["from"], tuple(d["spot"])): d["to"] for d in DOORS}

    @property
    def school_name(self): return spell_plan.SCHOOL_IDS.get(self.school_id)

    # --- what the engine reads
    async def free(self): return self.is_free
    async def idle_in_world(self): return self.is_free
    async def zone(self): return self.zone_now
    async def level(self): return self.level_now
    async def school(self): return self.school_id, spell_plan.SCHOOL_IDS.get(self.school_id)
    async def wizard_key(self): return "42"
    async def spell_count(self): return len(self.known)
    async def training_points(self): return self.points if self.window else None
    async def known_spells(self, book): return set(self.known) if self.memory_readable else set()
    async def loading(self): return False
    async def prepare(self): return []

    async def press_dorm_button(self):
        self.calls.append(("dorm button",))
        if self.dorm_button_works:
            self.zone_now = DORM
        return "clicked"

    async def press_home_key(self):
        self.calls.append(("home key",))
        if self.home_key_works:
            self.zone_now = DORM
        return "pressed twice"

    async def wait_for_zone_change(self, old, seconds): return self.zone_now

    async def leave_dorm(self):
        self.calls.append(("leave dorm",))
        self.zone_now = RAVENWOOD

    async def mark_spot(self):
        self.calls.append(("mark", self.zone_now))
        if self.mark_works:
            self.marked = self.zone_now
        return self.mark_works

    async def recall(self):
        self.calls.append(("recall",))
        if self.marked:
            self.zone_now = self.marked
        return self.zone_now

    async def through_door(self, spot, zone_before, front=None, press=False, ride=False, expected=None):
        assert front is not None or press, "a door is walked through from the point in front of it"
        self.calls.append(("door", zone_before, tuple(spot)) + (("press", ride, expected),) * bool(press))
        leads_to = self.doors.get((self.zone_now, tuple(spot)))
        if leads_to and self.zone_now not in self.closed_doors:
            self.zone_now = leads_to
        return self.zone_now

    async def visible_windows(self): return ["WorldView", "WorldView/windowHUD", "WorldView/SomePopup"]

    async def approach(self, plan, attempt):
        self.calls.append(("approach", plan["trainer"], attempt))
        return {"prompt": True, "title": plan["trainer"], "foundInZone": True, "position": list(plan["position"])}

    async def prompt(self):
        return {"prompt": self.at_trainer, "title": self._trainer_here()["name"] if self.at_trainer else "", "foundInZone": None, "position": None}

    def _trainer_here(self):
        return next((t for t in TRAINERS if t["zone"] == self.zone_now and spell_plan.lessons(t, self.school_name)), None)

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

    def _lessons_here(self):
        trainer = self._trainer_here()
        return [spell for spell in spell_plan.lessons(trainer, self.school_name) if spell["template"] not in self.known] if trainer else []

    def _offered(self, spell):
        if spell["level"] > self.level_now:
            return False
        state, quests = trainer_data.evaluate(spell["needs"], self.school_name, set(self.known))
        return state == "yes" or (state == "maybe" and all(q["quest"] in self.quests_done for q in quests))

    def _rows(self):
        rows = []
        for spell in self._lessons_here():
            cost = self.costs.get(spell["name"], "Free")
            rows.append(Row(slot=len(rows) + 1, name=spell["name"], level=spell["level"], cost=spell_plan.parse_cost(cost),
                            greyed=not self._offered(spell), level_text=str(spell["level"]), cost_text=cost))
        return rows

    async def read_rows(self): return self._rows() if self.window else []
    async def visible_rows(self): return len(self._rows()) if self.window else 0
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
            template = next(s["template"] for s in self._lessons_here() if s["name"] == self.selected)
            self.known.append(template)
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
    def trained(self): return [call[1] for call in self.did("train")]


class SpellTrainingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.events, self.state, self.clock = [], {}, [1000.0]
        self.flags = {"spellTraining": True, "spellTrainingDryRun": False, "dialogue": True, "sideQuests": True}
        self.configure()

        async def no_sleep(_seconds):
            pass
        spell_training._sleep = no_sleep
        spell_training._now = lambda: self.clock[0]
        self.rebuilds = []
        deck = types.ModuleType("deck_update")
        deck.request_rebuild = self.rebuilds.append
        sys.modules["deck_update"] = deck
        self.addCleanup(sys.modules.pop, "deck_update", None)

    def configure(self):
        """A fresh engine start: new module state, the same run folder."""
        spell_training.configure(emit=lambda kind, **data: self.events.append((kind, data)), state=self.state, flags=self.flags,
                                 run_dir=self.directory.name, home=places.Places(home_zones=[DORM], hubs=[COMMONS, KT_HUB]))
        spell_training._run["book"] = FakeBook()
        spell_training._run["doors"] = FakeDoors(store_file=os.path.join(self.directory.name, spell_training.DOORS_SEEN))

    def run_step(self, game):
        return asyncio.run(spell_training._step(game))

    def remember(self, *learned, school="Death"):
        with open(os.path.join(self.directory.name, "spell-training.json"), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "wizards": {f"{school}:42": {"learned": list(learned), "settled": {}}}}, f)

    def kinds(self): return [kind for kind, _data in self.events]
    def event(self, kind): return next(data for name, data in self.events if name == kind)
    def note(self): return spell_training.status()["spellTrainingNote"]

    def record(self, school="Death"):
        with open(os.path.join(self.directory.name, "spell-training.json"), encoding="utf-8") as f:
            return json.load(f)["wizards"][f"{school}:42"]

    # --- buying, and what keeps a training point safe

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
        self.assertEqual(game.did("select"), [("select", "Ghoul")])
        self.assertEqual(game.did("train"), [], "a dry run never presses Train")
        self.assertEqual(self.event("spell_training_would_train")["spell"], "Ghoul")
        self.assertEqual(self.note(), "Dry run: would learn Ghoul from Malorn Ashthorn (free)")
        self.assertFalse(self.run_step(game), "the same dry run is not repeated at the same level")
        self.flags["spellTrainingDryRun"] = False
        self.assertTrue(self.run_step(game))
        self.assertIn("Ghoul", game.known)

    def test_learns_the_free_spell_and_asks_for_a_deck_rebuild(self):
        game = FakeGame(level=6)
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.trained(), ["Ghoul"])
        self.assertEqual(game.did("box"), [("box", "leftButton")])
        learned = self.event("spell_learned")
        self.assertEqual((learned["spell"], learned["trainingPoints"], learned["spells"]), ("Ghoul", [2, 2], [1, 2]))
        self.assertEqual(self.rebuilds, ["spell learned: Ghoul"])
        self.assertEqual(sorted(self.record()["learned"]), ["Dark Sprite", "Ghoul"], "and what Ghoul needed")
        self.assertEqual(self.note(), "Learned Ghoul from Malorn Ashthorn")
        self.assertFalse(self.run_step(game), "nothing more until the next listed level")
        game.level_now = 8
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.trained(), ["Ghoul", "Dream Shield"])

    def test_catches_up_in_one_visit_in_the_games_order(self):
        game = FakeGame(level=10)
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.trained(), ["Ghoul", "Dream Shield", "Banshee"])

    def test_his_spellbook_is_read_from_memory(self):
        game = FakeGame(level=10, known=("Dark Sprite", "Ghoul", "Dream Shield", "Banshee"))
        self.assertFalse(self.run_step(game), "he has all Malorn's spells up to his level")
        self.assertEqual(game.calls, [])

    def test_an_older_record_by_window_names_still_counts(self):
        self.remember("Dream Golem")  # kept by name before the record used templates
        game = FakeGame(level=20, known=("Dark Sprite", "Ghoul", "Dream Shield", "Banshee", "Vampire"))
        game.memory_readable = False
        self.assertTrue(self.run_step(game))
        self.assertNotIn("Dream Golem", [spell for spell in self.event("spell_training_visit")["wanted"]])

    def test_a_row_that_costs_a_training_point_is_never_bought_or_asked_for_again(self):
        game = FakeGame(level=6)
        game.costs["Ghoul"] = "1"
        self.assertTrue(self.run_step(game))
        self.assertEqual((game.did("select"), game.did("train")), ([], []))
        self.assertEqual(self.record()["settled"]["Ghoul"]["result"], "costs 1 training point")
        game.level_now = 7
        self.assertFalse(self.run_step(game), "the price does not change with his level")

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

    def test_a_failing_event_log_does_not_cut_a_visit_short(self):
        def emit(kind, **data):
            self.events.append((kind, data))
            if kind == "spell_trainer_confirmation":
                raise UnicodeEncodeError("charmap", "x", 0, 1, "character maps to <undefined>")  # as seen live
        spell_training._engine["emit"] = emit
        game = FakeGame(level=6)
        self.assertTrue(self.run_step(game))
        self.assertIn("Ghoul", game.known)

    # --- the trainer's prompt, menu and window

    def test_gets_through_a_greeting_and_the_npc_menu(self):
        game = FakeGame(level=6)
        game.greetings, game.menu = 2, ["Quests", "Train"]
        self.flags["dialogue"] = False
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("menu"), [("menu", "Train")])
        self.assertIn("Ghoul", game.known)

    def test_picks_the_unlabelled_entry_next_to_a_quest(self):
        game = FakeGame(level=8, known=("Dark Sprite", "Ghoul"))
        game.menu = ["The Buried Truth", ""]
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("menu"), [("menu", "")])
        self.assertIn("Dream Shield", game.known)

    def test_a_menu_left_open_is_used_without_teleporting_or_pressing_x(self):
        game = FakeGame(level=8, known=("Dark Sprite", "Ghoul"), zone=RAVENWOOD)
        game.menu, game.menu_already_open = ["The Buried Truth", ""], True
        self.assertTrue(self.run_step(game))
        self.assertEqual((game.did("approach"), game.x_presses), ([], 0))
        self.assertIn("Dream Shield", game.known)

    def test_no_teleport_when_the_trainers_prompt_is_already_showing(self):
        game = FakeGame(level=8, known=("Dark Sprite", "Ghoul"), zone=RAVENWOOD)
        game.at_trainer = True
        self.assertTrue(self.run_step(game))
        self.assertEqual((game.did("approach"), game.x_presses), ([], 1))

    def test_a_menu_without_training_is_closed(self):
        game = FakeGame(level=6)
        game.menu = ["Quests", "Shop"]
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("close menu"), [("close menu",)])
        self.assertEqual(self.event("spell_training_done")["why"], "the trainer's menu has no training entry")

    def test_an_empty_list_is_an_answer_and_the_next_trainer_gets_his_turn(self):
        game = FakeGame(level=22, known=("Dark Sprite", "Ghoul", "Dream Shield", "Banshee", "Vampire"))
        game.memory_readable = False  # he trained by hand and memory cannot be read: Malorn first
        self.assertTrue(self.run_step(game))
        self.assertEqual(self.event("spell_training_visit")["trainer"], "Malorn Ashthorn")
        self.assertEqual(self.event("spell_trainer_nothing_listed")["trainer"], "Malorn Ashthorn")
        self.events.clear()
        self.assertTrue(self.run_step(game))
        self.assertEqual(self.event("spell_training_visit")["trainer"], "Dworgyn")
        self.assertEqual(game.trained(), ["Dream Golem", "Feint"])

    def test_rows_that_show_but_do_not_read_are_a_failure_not_an_empty_list(self):
        game = FakeGame(level=6)

        async def unreadable():
            return []
        game.read_rows = unreadable  # the window shows rows, but none of them reads
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("select"), [])
        self.assertEqual(self.event("spell_training_done")["why"], "no rows could be read in the trainer window")

    # --- which trainer, and getting there

    def test_a_fire_wizard_goes_into_the_fire_school_and_back_out(self):
        fire = FakeGame(level=6, known=("Fire Cat",), school_id=FIRE)
        self.assertTrue(self.run_step(fire))
        self.assertEqual(fire.calls[:4], [("dorm button",), ("leave dorm",), ("door", RAVENWOOD, (1762.3, 6211.4, 19.1)),
                                          ("approach", "Dalia Falmea", 0)])
        self.assertEqual(fire.trained(), ["Fire Elf"])
        self.assertEqual(fire.did("door")[-1], ("door", FIRE_SCHOOL, (-347.9, -12.2, 34.1)), "out by the door he came in")
        self.assertEqual(fire.zone_now, RAVENWOOD)
        self.assertEqual({call[1] for call in fire.did("approach")}, {"Dalia Falmea"})

    def test_only_his_own_schools_spells_at_a_trainer_of_several_schools(self):
        fire = FakeGame(level=10, known=("Fire Cat", "Fire Elf", "Glacial Shield"), school_id=FIRE, zone=COMMONS)
        self.assertTrue(self.run_step(fire))
        self.assertEqual(self.event("spell_training_visit")["trainer"], "Sabrina Greenstar")
        self.assertEqual(fire.trained(), ["Fire Shield"])
        self.assertEqual(fire.did("dorm button"), [], "already in the Commons")

    def test_the_nearest_trainer_teaches_a_spell_several_teach(self):
        balance = FakeGame(level=5, known=("Scarab",), school_id=BALANCE, zone=RAVENWOOD)
        self.assertTrue(self.run_step(balance))
        self.assertEqual(self.event("spell_training_visit")["trainer"], "Arthur Wethersfield", "not Alhazred, another world away")

    def test_a_death_wizard_moves_on_to_dworgyn_when_malorn_is_done(self):
        game = FakeGame(level=22, known=("Dark Sprite", "Ghoul", "Dream Shield", "Banshee"))
        self.assertTrue(self.run_step(game))
        self.assertEqual(self.event("spell_training_visit")["trainer"], "Malorn Ashthorn", "Vampire first, the nearer one")
        self.assertEqual(game.trained(), ["Vampire"])
        self.events.clear()
        self.assertTrue(self.run_step(game))
        visit = self.event("spell_training_visit")
        self.assertEqual((visit["trainer"], visit["wanted"]), ("Dworgyn", ["Dream Golem", "Feint"]))
        self.assertEqual([call[1] for call in game.did("door")[:3]], [RAVENWOOD, COMMONS, NIGHTSIDE])
        self.assertEqual(game.trained()[-2:], ["Dream Golem", "Feint"])
        self.assertEqual(game.zone_now, NIGHTSIDE, "out of the Death School again")

    def test_a_wizard_already_on_the_way_goes_on_from_there(self):
        game = FakeGame(level=22, known=("Dark Sprite", "Ghoul", "Dream Shield", "Banshee", "Vampire"), zone=COMMONS)
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("dorm button"), [])
        self.assertEqual([call[1] for call in game.did("door")[:2]], [COMMONS, NIGHTSIDE])

    def test_a_door_that_stays_shut_ends_the_visit_and_says_which(self):
        game = FakeGame(level=22, known=("Dark Sprite", "Ghoul", "Dream Shield", "Banshee", "Vampire"))
        game.closed_doors.add(COMMONS)  # Nightside not opened to this wizard yet
        self.assertTrue(self.run_step(game))
        self.assertEqual(self.event("spell_training_done")["why"], "could not get from WC_Hub into WC_NightSide")
        self.assertFalse(self.run_step(game), "not tried again straight away")

    def test_a_quest_locked_spell_is_tried_when_there_but_is_no_reason_to_go(self):
        game = FakeGame(level=18, known=("Dark Sprite", "Ghoul", "Dream Shield", "Banshee", "Vampire"))
        self.assertFalse(self.run_step(game), "Poison alone needs a quest the files cannot see done")
        game.level_now = 20
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.trained(), ["Dream Golem"])
        results = {r["spell"]: r for r in self.event("spell_training_done")["results"]}
        self.assertEqual(results["Poison"]["result"], "greyed out by the game")
        self.assertIn("Title of QuestTitle_WC-DETH-C03", self.note(), "his school's quest, not another school's")
        self.assertNotIn("WC-FIRE", self.note())
        game.quests_done.add("WC-DETH-C03")
        game.level_now = 22
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.trained()[-2:], ["Feint", "Poison"])

    def test_a_trainer_in_a_paid_area_is_never_visited(self):
        balance = FakeGame(level=15, known=("Scarab", "Scorpion"), school_id=BALANCE, zone=KT_HUB)
        self.assertFalse(self.run_step(balance))
        self.assertEqual(balance.calls, [])
        self.assertIn("Niles: teaches in an area that needs a membership or a pass", self.note())

    def test_with_a_membership_a_paid_area_is_visited(self):
        # 2026-11-29: with a membership, the paid zones were still kept out of every trip.
        self.flags["member"] = True
        balance = FakeGame(level=15, known=("Scarab", "Scorpion"), school_id=BALANCE, zone=KT_HUB)
        self.assertTrue(self.run_step(balance))
        self.assertEqual(self.event("spell_training_visit")["trainer"], "Niles")
        self.assertIn(("door", KT_HUB, (500.0, 500.0, 0.0)), balance.calls)

    def test_a_membership_wall_closes_the_paid_areas_again(self):
        self.flags["member"] = True
        self.state["member_mismatch"] = True   # the game showed a wall although the switch is on
        balance = FakeGame(level=15, known=("Scarab", "Scorpion"), school_id=BALANCE, zone=KT_HUB)
        self.assertFalse(self.run_step(balance))
        self.assertIn("Niles: teaches in an area that needs a membership or a pass", self.note())

    def test_an_x_door_is_pressed_not_walked(self):
        doors = spell_training._run["doors"]
        doors.fixed = [d for d in DOORS if (d["from"], d["to"]) != (KT_HUB, KT_SCHOOL)] + [
            dict(door(KT_HUB, KT_SCHOOL, (10.0, 10.0, 0.0), ""), source="navigator", press=True, ride=True, kind="xSkipRideKrok1")]
        balance = FakeGame(level=26, known=("Scarab", "Scorpion"), school_id=BALANCE, zone=KT_HUB)
        self.assertTrue(self.run_step(balance))
        self.assertIn(("door", KT_HUB, (10.0, 10.0, 0.0), ("press", True, KT_SCHOOL)), balance.calls)
        self.assertEqual(self.event("spell_training_door")["gate"], "xSkipRideKrok1")

    def test_in_another_world_he_trains_there_without_going_home(self):
        balance = FakeGame(level=26, known=("Scarab", "Scorpion"), school_id=BALANCE, zone=KT_HUB)
        self.assertTrue(self.run_step(balance))
        self.assertEqual(self.event("spell_training_visit")["trainer"], "Alhazred")
        self.assertEqual((balance.did("dorm button"), balance.did("mark")), ([], []))
        self.assertEqual(balance.trained(), ["Spectral Blast"])
        self.assertEqual(balance.zone_now, KT_HUB)

    def test_from_another_world_he_marks_goes_home_trains_and_recalls(self):
        game = FakeGame(level=8, known=("Dark Sprite", "Ghoul"), zone=KT_HUB)
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.calls[0], ("mark", KT_HUB))
        self.assertEqual(game.calls[1:3], [("dorm button",), ("leave dorm",)])
        self.assertEqual(game.trained(), ["Dream Shield"])
        self.assertEqual(game.calls[-1], ("recall",))
        self.assertEqual(game.zone_now, KT_HUB)
        self.assertTrue(self.event("spell_training_recalled")["ok"])
        self.assertTrue(self.event("spell_training_visit")["recall"])

    def test_without_a_mark_he_does_not_leave_the_world(self):
        game = FakeGame(level=8, known=("Dark Sprite", "Ghoul"), zone=KT_HUB)
        game.mark_works = False
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.did("dorm button"), [])
        self.assertEqual(game.zone_now, KT_HUB)
        self.assertEqual(self.event("spell_training_done")["why"], "could not mark the spot to come back to")

    def test_the_home_key_is_the_second_way_into_the_dorm(self):
        game = FakeGame(level=6)
        game.dorm_button_works = False
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.calls[:3], [("dorm button",), ("home key",), ("leave dorm",)])
        self.assertIn("Ghoul", game.known)

    def test_a_visit_that_cannot_get_home_reports_what_is_on_screen(self):
        game = FakeGame(level=6)
        game.dorm_button_works = game.home_key_works = False
        self.assertTrue(self.run_step(game))
        self.assertEqual(self.event("spell_training_travel_blocked")["windows"], ["WorldView", "WorldView/windowHUD", "WorldView/SomePopup"])
        self.assertEqual(self.event("spell_training_done")["why"], "could not get home")

    def test_where_the_dorm_leads_is_remembered(self):
        game = FakeGame(level=6)
        self.run_step(game)
        with open(os.path.join(self.directory.name, "spell-training.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["home_landing"], RAVENWOOD)

    def test_a_door_seen_while_questing_opens_a_way(self):
        doors = spell_training._run["doors"]
        doors.fixed = [d for d in DOORS if not (d["from"] == COMMONS and d["to"] == NIGHTSIDE)]
        game = FakeGame(level=22, known=("Dark Sprite", "Ghoul", "Dream Shield", "Banshee", "Vampire"), zone=COMMONS)
        self.assertFalse(self.run_step(game))
        self.assertIn("Dworgyn: no way there is known yet (to WizardCity/Interiors/WC_SchoolDeath)", self.note())
        doors._seen.append({"from": COMMONS, "to": NIGHTSIDE, "spot": [2600.0, 5100.0, 0.0], "volume": "waterfall", "source": "seen"})
        self.clock[0] += spell_training.CHECK_EVERY
        self.assertTrue(self.run_step(game))
        self.assertEqual(game.trained(), ["Dream Golem", "Feint"])

    def test_from_another_world_a_home_trainer_with_no_known_door_says_so(self):
        # 2026-11-29 03:25Z: from Krokotopia, Mortis in Wizard City read "teaches in another
        # world". He is in the wizard's home world; it is the door that is not known.
        doors = spell_training._run["doors"]
        doors.fixed = [d for d in DOORS if not (d["from"] == COMMONS and d["to"] == NIGHTSIDE)]
        game = FakeGame(level=22, known=("Dark Sprite", "Ghoul", "Dream Shield", "Banshee", "Vampire"), zone=KT_HUB)
        self.assertFalse(self.run_step(game))
        self.assertIn("Dworgyn: no way there is known yet", self.note())
        self.assertNotIn("another world", self.note())

    # --- staying out of the way

    def test_gives_up_after_three_failed_visits_at_a_level(self):
        game = FakeGame(level=6)
        game.opens = False
        for _ in range(spell_training.MAX_FAILURES):
            self.assertTrue(self.run_step(game))
            self.clock[0] += spell_training.RETRY_AFTER + 1
        self.assertFalse(self.run_step(game))
        game.level_now, game.opens = 7, True
        self.assertTrue(self.run_step(game), "a new level is a new chance")

    def test_a_restarted_engine_remembers_a_failed_visit(self):
        game = FakeGame(level=6)
        game.opens = False
        self.assertTrue(self.run_step(game))
        self.configure()
        self.assertFalse(self.run_step(game), "no second trip straight after a restart")
        self.clock[0] += spell_training.RETRY_AFTER + 1
        game.opens = True
        self.assertTrue(self.run_step(game))
        self.assertNotIn("failure", self.record())

    def test_a_failing_step_leaves_the_turns_in_between_to_questing_and_the_deck(self):
        game = FakeGame(level=6)
        game.opens = False
        turns = [self.run_step(game) for _ in range(30)]
        self.assertEqual(turns.count(True), 1)

    def test_stays_put_when_there_is_nothing_to_do_or_it_is_not_safe(self):
        self.assertFalse(self.run_step(FakeGame(level=4)), "below the first level anything is taught")
        self.assertFalse(self.run_step(FakeGame(level=6, zone="WizardCity/WC_Streets/Interiors/WC_Unicorn_HedgeMaze")), "inside a tower")
        busy = FakeGame(level=6)
        busy.is_free = False
        self.assertFalse(self.run_step(busy))
        dorm = FakeGame(level=6, zone=DORM)
        self.assertTrue(self.run_step(dorm), "the dorm is a fine place to start from")
        self.assertEqual(dorm.calls[0], ("leave dorm",))

    def test_unknown_school_does_nothing(self):
        self.assertFalse(self.run_step(FakeGame(level=6, school_id=1)))
        self.assertEqual(self.event("spell_training_unknown_school"), {"school_id": 1})

    def test_says_so_once_when_every_trainer_is_done(self):
        everything = ("Dark Sprite", "Ghoul", "Dream Shield", "Banshee", "Vampire", "Poison", "SteelGolemDeath_Trainable", "Feint")
        game = FakeGame(level=50, known=everything)
        self.assertFalse(self.run_step(game))
        self.assertFalse(self.run_step(game))
        self.assertEqual(self.kinds().count("spell_training_finished"), 1)
        self.assertEqual(self.note(), "Every trainer the game has placed has taught him all they have for his school.")

    def test_the_toggle_off_never_touches_the_game(self):
        self.flags["spellTraining"] = False
        self.assertFalse(asyncio.run(spell_training.step(object())))

    def test_a_cancelled_visit_takes_its_mark_off_and_closes_the_window_next_time(self):
        game = FakeGame(level=6)
        original_select, original_close = game.select, game.close_trainer

        async def cancelled(*_args):
            raise asyncio.CancelledError()
        game.select, game.close_trainer = cancelled, cancelled
        with self.assertRaises(asyncio.CancelledError):
            self.run_step(game)
        self.assertIsNone(self.state["side_task"], "the quest menu loop is not left paused")
        self.assertTrue(game.window)
        game.select, game.close_trainer = original_select, original_close
        self.clock[0] += 1
        self.assertTrue(self.run_step(game))
        self.assertIn("Ghoul", game.known)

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

    def test_a_route_check_walks_to_the_named_schools_trainers_and_buys_nothing(self):
        with open(os.path.join(self.directory.name, spell_training.ROUTE_CHECK_FILE), "w", encoding="utf-8") as f:
            f.write("Fire, death\n")
        game = FakeGame(level=4, zone=RAVENWOOD)
        self.assertTrue(self.run_step(game))
        checks = {d["trainer"]: d["ok"] for kind, d in self.events if kind == "spell_trainer_route_check"}
        self.assertEqual(checks, {"Dalia Falmea": True, "Sabrina Greenstar": True, "Malorn Ashthorn": True, "Dworgyn": True})
        self.assertEqual((game.x_presses, game.did("select"), game.did("train")), (0, [], []))
        self.assertFalse(os.path.exists(os.path.join(self.directory.name, spell_training.ROUTE_CHECK_FILE)))
        self.assertIsNone(self.state["side_task"])

    def test_only_text_that_reads_like_text_is_kept(self):
        self.assertEqual(spell_training._plain("Train\x00"), "Train")
        self.assertEqual(spell_training._plain("ǎπ"), "", "what the No button read as before the fix")


class PlanTests(unittest.TestCase):
    def test_requirements_are_read_for_his_school(self):
        poison = TRAINERS[1]["spells"][5]["needs"]
        self.assertEqual(trainer_data.evaluate(poison, "Death", {"Banshee"})[0], "maybe")
        self.assertEqual([q["quest"] for q in trainer_data.evaluate(poison, "Death", {"Banshee"})[1]], ["WC-DETH-C03"])
        self.assertEqual(trainer_data.evaluate(poison, "Death", set())[0], "no", "Banshee first")
        self.assertEqual(trainer_data.evaluate(poison, "Ice", {"Banshee"})[0], "no", "no branch for Ice")
        self.assertEqual(trainer_data.evaluate(None, "Death", set()), ("yes", []))
        inverted = {"kind": "spell", "spell": "Contagion", "not": True, "join": "AND"}
        self.assertEqual(trainer_data.evaluate(inverted, "Death", {"Contagion"})[0], "no")
        self.assertEqual(trainer_data.prerequisites(poison, "Death"), ["Banshee"])

    def test_a_prerequisite_learned_earlier_in_the_same_visit_counts(self):
        wanted, maybe = spell_plan.due(TRAINERS[0], "Death", 10, {"Dark Sprite"})
        self.assertEqual([s["name"] for s in wanted], ["Ghoul", "Dream Shield", "Banshee"])
        self.assertEqual(maybe, [])

    def test_what_an_earlier_visit_found(self):
        ghoul = TRAINERS[0]["spells"][1]
        self.assertTrue(spell_plan.skip({"Ghoul": {"result": "not offered", "level": 5}}, ghoul, 9, False))
        self.assertTrue(spell_plan.skip({"Ghoul": {"result": "costs 2 training points", "level": 5}}, ghoul, 9, False))
        self.assertTrue(spell_plan.skip({"Ghoul": {"result": "greyed out by the game", "level": 9}}, ghoul, 9, False))
        self.assertFalse(spell_plan.skip({"Ghoul": {"result": "greyed out by the game", "level": 8}}, ghoul, 9, False))
        self.assertFalse(spell_plan.skip({"Ghoul": {"result": "would train", "level": 9}}, ghoul, 9, False))
        self.assertTrue(spell_plan.skip({"Ghoul": {"result": "would train", "level": 9}}, ghoul, 9, True))

    def test_the_nearest_reachable_trainer_wins(self):
        trip = {"Malorn Ashthorn": {"cost": 101}, "Dworgyn": {"cost": 3}}
        trainer, wanted, maybe, way = spell_plan.choose(TRAINERS, "Death", 8, {"Dark Sprite"}, trip=lambda t: trip.get(t["name"], {"why": "far"}))
        self.assertEqual((trainer["name"], [s["name"] for s in wanted]), ("Dworgyn", ["Ghoul", "Dream Shield"]))
        unreachable = spell_plan.choose(TRAINERS, "Death", 8, {"Dark Sprite"}, trip=lambda t: {"why": "far"})
        self.assertEqual(unreachable[:3], (None, [], []))
        self.assertEqual(unreachable[3]["Ghoul"], "Malorn Ashthorn: far")

    def test_row_checks(self):
        ghoul = TRAINERS[0]["spells"][1]
        ok = Row(1, "<center>Ghoul</center>", 5, 0, False)
        self.assertEqual(spell_plan.choose_row([ok], ghoul, 6), (ok, "ok"))
        self.assertEqual(spell_plan.choose_row([ok], ghoul, 4)[1], "needs level 5")
        self.assertEqual(spell_plan.choose_row([Row(1, "Ghoul", 6, 0, False)], ghoul, 9)[1], "the game lists level 6, the plan says 5")
        self.assertEqual(spell_plan.choose_row([ok, Row(2, "ghoul", 5, 0, False)], ghoul, 6)[1], "listed more than once")
        self.assertEqual(spell_plan.choose_row([Row(1, "Ghoul", 5, 0, True)], ghoul, 6)[1], "greyed out by the game")
        self.assertEqual(spell_plan.choose_row([Row(1, "Ghoulish", 5, 0, False)], ghoul, 6)[1], "not offered")
        self.assertEqual(spell_plan.choose_row([Row(1, "Ghoul", 5, 2, False)], ghoul, 6)[1], "costs 2 training points")

    def test_texts(self):
        self.assertEqual(spell_plan.parse_cost("<center>Free</center>"), 0)
        self.assertEqual(spell_plan.parse_cost(" 2 "), 2)
        for odd in ("", "Required", "1 TP", "-1", None):
            self.assertIsNone(spell_plan.parse_cost(odd), odd)
        self.assertEqual(spell_plan.parse_number("<center>12</center>"), 12)
        self.assertTrue(spell_plan.selection_confirmed("Ghoul", "<center>ghoul</center>", [], 1))
        self.assertFalse(spell_plan.selection_confirmed("Ghoul", "Banshee", [1], 1))
        self.assertEqual(spell_plan.yes_button([("leftButton", "Yes", True), ("rightButton", "No", True)]), "leftButton")
        self.assertIsNone(spell_plan.yes_button([("leftButton", "Yes", True), ("rightButton", "Yes", True)]))
        self.assertEqual(spell_plan.training_option(["Quests", "Train"]), 1)
        self.assertEqual(spell_plan.training_option(["The Buried Truth", ""]), 1, "Malorn Ashthorn at level 8, as read live")
        self.assertIsNone(spell_plan.training_option(["", ""]))

    def test_learned_needs_one_more_spell_at_the_expected_price(self):
        self.assertTrue(spell_plan.learned_confirmed(3, 4, 2, 2, 0, False))
        self.assertFalse(spell_plan.learned_confirmed(3, 4, 2, 1, 0, False))
        self.assertFalse(spell_plan.learned_confirmed(3, 3, 2, 2, 0, False))


class DoorTests(unittest.TestCase):
    def zone(self, name, volumes, triggers=(), nav=()):
        return door_map.Zone(name, dict(volumes), list(triggers), list(nav))

    def test_doors_are_linked_by_the_zone_files_names(self):
        ravenwood = self.zone(RAVENWOOD, {"TeleportVol_Teleport location (to FireSchool)": (1762.3, 6211.4, 19.1),
                                          "TeleportVol_Teleport location (to IceSchool)": (3605.0, 3662.4, 17.6),
                                          "TeleportVol_Teleport location (to Commons)": (21.6, -2170.2, -105.0),
                                          "Activator Volume": (-2904.7, 624.5, 0.0),
                                          "School of Ice Activator": (3628.0, 3937.2, -30.5)},
                              triggers=[("TriggerTeleportLifeSchool", "Activator Volume")])
        fire = self.zone(FIRE_SCHOOL, {"TeleportVol_Teleport location (FireSchool Ravenwood Exit)": (-347.9, -12.2, 34.1)})
        frost = self.zone("WizardCity/Interiors/WC_SchoolFrost", {"TeleportVol_Teleport location (FrostSchool Ravenwood Exit)": (-356.0, -12.2, 34.1)})
        life = self.zone("WizardCity/Interiors/WC_SchoolLife", {"TeleportVol_Teleport location (LifeSchool Ravenwood Exit)": (-359.5, -12.2, 34.1)})
        commons = self.zone(COMMONS, {"NightsideZoneEntry": (2577.1, 5079.5, -0.1), "Activator Volume (2)": (-44.9, 1854.3, -30.5)},
                            triggers=[("NightsideZoneEntryTrigger", "NightsideZoneEntry"), ("TeleportToRavenwoodTrigger", "Activator Volume (2)")])
        nightside = self.zone(NIGHTSIDE, {"TeleportVol_Teleport location (Nightside Hub Exit)": (629.9, -2802.0, 142.5)})
        zones = {z.zone: z for z in (ravenwood, fire, frost, life, commons, nightside)}
        links = {(d["from"], d["to"]): d["spot"][:2] for d in door_map.named_doors(zones)}
        self.assertEqual(links[(RAVENWOOD, FIRE_SCHOOL)], [1762.3, 6211.4])
        self.assertEqual(links[(RAVENWOOD, "WizardCity/Interiors/WC_SchoolFrost")], [3605.0, 3662.4], "IceSchool and FrostSchool share 'school'")
        self.assertEqual(links[(RAVENWOOD, "WizardCity/Interiors/WC_SchoolLife")], [-2904.7, 624.5], "through the trigger's volume")
        self.assertEqual(links[(FIRE_SCHOOL, RAVENWOOD)], [-347.9, -12.2])
        self.assertEqual(links[(NIGHTSIDE, COMMONS)], [629.9, -2802.0])
        self.assertEqual(links[(COMMONS, RAVENWOOD)], [-44.9, 1854.3])
        # The Commons' way into Nightside: the region its own trigger fires, paired with
        # Nightside's "(Nightside Hub Exit)". Walked through into Nightside on 2026-11-29 01:37Z.
        self.assertEqual(links[(COMMONS, NIGHTSIDE)], [2577.1, 5079.5])

    def test_a_zone_name_region_alone_is_not_a_door(self):
        # Ravenwood's "The Commons Zone Entry" sits 200 units from the Commons door: a region that
        # puts the place's name on the screen. With no trigger of its own name it stays out, as
        # does one beside a real way in.
        commons = self.zone(COMMONS, {"NightsideZoneEntry": (2577.1, 5079.5, -0.1)})
        nightside = self.zone(NIGHTSIDE, {"TeleportVol_Teleport location (Nightside Hub Exit)": (629.9, -2802.0, 142.5)})
        links = {(d["from"], d["to"]) for d in door_map.named_doors({z.zone: z for z in (commons, nightside)})}
        self.assertNotIn((COMMONS, NIGHTSIDE), links, "no trigger fires it")
        commons = self.zone(COMMONS, {"NightsideZoneEntry": (2577.1, 5079.5, -0.1), "TeleportVol_Teleport location (to Nightside)": (2400.0, 5300.0, 0.0)},
                            triggers=[("NightsideZoneEntryTrigger", "NightsideZoneEntry")])
        doors = door_map.named_doors({z.zone: z for z in (commons, nightside)})
        self.assertEqual([d["spot"][:2] for d in doors if (d["from"], d["to"]) == (COMMONS, NIGHTSIDE)], [[2400.0, 5300.0]],
                         "a named way in wins over the region")

    def test_a_zone_change_is_put_down_to_the_door_he_stood_at(self):
        with tempfile.TemporaryDirectory() as folder:
            doors = FakeDoors(doors=[], store_file=os.path.join(folder, "doors.json"))
            doors._zones[COMMONS] = self.zone(COMMONS, {"TeleportVol_Teleport location (Hub Nightside Entrance)": (2400.0, 5300.0, 0.0),
                                                       "Commons Pond": (3106.3, -328.0, -35.5)})
            watch = door_map.DoorWatch()
            self.assertIsNone(watch.feed(COMMONS, (100.0, 100.0, 0.0)))
            watch.feed(COMMONS, (2300.0, 5250.0, 0.0))
            change = watch.feed(None, None)
            self.assertIsNone(change, "nothing while loading")
            change = watch.feed(NIGHTSIDE, (600.0, -2500.0, 0.0))
            self.assertEqual(change[0], COMMONS)
            learned = doors.learn(*change)
            self.assertEqual((learned["to"], learned["spot"][:2]), (NIGHTSIDE, [2400.0, 5300.0]))
            again = FakeDoors(doors=[], store_file=os.path.join(folder, "doors.json"))
            self.assertEqual(again.route(COMMONS, NIGHTSIDE)[0]["volume"], "TeleportVol_Teleport location (Hub Nightside Entrance)")
            far = doors.learn(COMMONS, [(9000.0, 9000.0, 0.0)], RAVENWOOD)
            self.assertIsNone(far, "no door near where he stood: nothing is kept")
            self.assertIsNone(doors.learn(COMMONS, [(2300.0, 5250.0, 0.0), (2350.0, 5280.0, 0.0)], KT_HUB), "another world is not a door")
            standing = [(2300.0, 5250.0, 0.0)] * 6
            self.assertIsNone(doors.learn(COMMONS, standing, RAVENWOOD), "standing by a door and pressing Home is not walking through it")
            away = [(2300.0, 5250.0, 0.0), (2100.0, 5000.0, 0.0)]
            self.assertIsNone(doors.learn(COMMONS, away, RAVENWOOD), "nor is walking away from it")

    def test_routes_keep_out_of_paid_zones(self):
        doors = FakeDoors()
        self.assertIsNone(doors.route(KT_HUB, SPHINX, avoid=lambda z: z == SPHINX))
        self.assertEqual(len(doors.route(UNICORN if False else RAVENWOOD, DEATH_SCHOOL)), 3)
        self.assertIsNone(doors.route(RAVENWOOD, KT_SCHOOL), "no door between worlds")

    def test_nav_parser(self):
        import struct
        data = struct.pack("<hhh", 2, 2, 0) + struct.pack("<fffh", 1.0, 2.0, 3.0, 0) + struct.pack("<fffh", 4.0, 5.0, 6.0, 1) + struct.pack("<i", 0)
        self.assertEqual(door_map.parse_nav(data), [(1.0, 2.0, 3.0), (4.0, 5.0, 6.0)])


GAME_DATA = gear_data.find_game_data()
NAVIGATOR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".build", "deimos-src", "libs", "wizsprinter",
                         "wizwalker", "extensions", "wizsprinter", "traversalData")


@unittest.skipUnless(GAME_DATA, "the game is not installed here")
class InstalledGameTests(unittest.TestCase):
    """What the installed game's files give. Spell lists are checked against what the trainers
    taught live and what the earlier hand-written lists said (which they replace)."""

    @classmethod
    def setUpClass(cls):
        cls.book = trainer_data.TrainerBook()
        cls.trainers = cls.book.trainers()
        cls.doors = door_map.DoorMap(navigator_dir=NAVIGATOR if os.path.isdir(NAVIGATOR) else None)

    @classmethod
    def tearDownClass(cls):
        cls.book.close()

    def chain(self, school, starter, upto=33):
        """Spells in level order a wizard would learn from Wizard City trainers, no quests."""
        known, out = {starter}, []
        wizard_city = [t for t in self.trainers if t["zone"].startswith("WizardCity/") and "_C02" not in t["zone"]]
        for level in range(1, upto + 1):
            trainer, wanted, _maybe, _way = spell_plan.choose(wizard_city, school, level, known)
            while trainer:
                out += [(s["name"], s["level"]) for s in wanted]
                known |= {s["template"] for s in wanted}
                trainer, wanted, _maybe, _way = spell_plan.choose(wizard_city, school, level, known)
        return out

    def test_every_school_has_trainers_and_its_first_spells(self):
        self.assertGreaterEqual(len(self.trainers), 15)
        expected = {"Fire": ["Fire Elf", "Glacial Shield", "Sunbird", "Fire Trap"], "Ice": ["Snow Serpent", "Volcanic Shield", "Evil Snowman", "Tower Shield"],
                    "Storm": ["Lightning Bats", "Thermic Shield", "Storm Shark", "Storm Trap"], "Myth": ["Troll", "Myth Trap", "Cyclops", "Ether Shield"],
                    "Life": ["Leprechaun", "Legend Shield", "Sprite", "Spirit Armor"], "Death": ["Ghoul", "Dream Shield", "Banshee", "Vampire"],
                    "Balance": ["Scorpion", "Weakness", "Locust Swarm", "Sandstorm"]}
        starters = {"Fire": "Fire Cat", "Ice": "Frost Beetle", "Storm": "Thunder Snake", "Myth": "Bloodbat", "Life": "Imp", "Death": "Dark Sprite", "Balance": "Scarab"}
        for school, names in expected.items():
            chain = [name for name, _level in self.chain(school, starters[school])]
            positions = [chain.index(name) for name in names]
            self.assertEqual(positions, sorted(positions), f"{school}: {chain}")

    def test_wizard_city_professors_up_to_33_as_the_old_lists_had_them(self):
        old = {"Fire": [("Fire Elf", 5), ("Glacial Shield", 8), ("Sunbird", 10), ("Fire Trap", 16), ("Glacial Golem", 20), ("Meteor Strike", 22), ("Wyldfire", 26), ("Phoenix", 33)],
               "Ice": [("Snow Serpent", 5), ("Volcanic Shield", 8), ("Evil Snowman", 10), ("Tower Shield", 16), ("Volcanic Golem", 20), ("Ice Wyvern", 22), ("Blizzard", 26), ("Balefrost", 30), ("Blight Hound", 33)],
               "Storm": [("Lightning Bats", 5), ("Thermic Shield", 8), ("Storm Shark", 10), ("Storm Trap", 16), ("Thermic Golem", 20), ("Kraken", 22), ("Windstorm", 26), ("Darkwind", 30), ("Stormzilla", 33)]}
        starters = {"Fire": "Fire Cat", "Ice": "Frost Beetle", "Storm": "Thunder Snake"}
        for school, spells in old.items():
            chain = self.chain(school, starters[school])
            self.assertEqual([entry for entry in chain if entry in spells], spells, school)

    def test_death_goes_on_to_dworgyn_and_balance_to_alhazred(self):
        death = [t["name"] for t in self.trainers if any(s["template"] == "Feint" and s["school"] == "Death" for s in t["spells"])]
        self.assertIn("Dworgyn", death)
        balance = [(t["name"], t["zone"]) for t in self.trainers if any(s["name"] == "Spectral Blast" for s in t["spells"])]
        self.assertIn(("Alhazred", "Krokotopia/Interiors/KT_School"), balance)
        self.assertNotIn(("Alhazred", "Krokotopia/Interiors/KT_School_Instanced"), balance, "a quest's copy of his school is left out")
        self.assertTrue(self.book.free_to_play("Krokotopia/Interiors/KT_School"))
        self.assertFalse(self.book.free_to_play("Krokotopia/KT_Hub_Sphinx"), "Niles stands where a pass or membership is needed")

    def test_quest_locked_spells_name_the_quest_for_his_school(self):
        dworgyn = next(t for t in self.trainers if t["npc"] == "WC-NIS-NPC01")
        poison = next(s for s in dworgyn["spells"] if s["template"] == "Poison")
        state, quests = trainer_data.evaluate(poison["needs"], "Death", {"Banshee"})
        self.assertEqual(state, "maybe")
        self.assertTrue(all(self.book.quest_title(q["title"]) for q in quests))

    def test_the_named_doors_are_the_ones_walked_live(self):
        live = {"WC_SchoolFire": ((1762.3, 6211.4), (1621.2, 5891.1)), "WC_SchoolFrost": ((3605.0, 3662.4), (3261.6, 3594.7)),
                "WC_SchoolStorm": ((2909.5, 677.0), (2651.8, 913.9)), "WC_SchoolMyth": ((-3581.6, 3938.3), (-3240.7, 3859.1)),
                "WC_SchoolLife": ((-2904.7, 624.5), (-2622.7, 831.8))}
        for school, (spot, proven_front) in live.items():
            route = self.doors.route(RAVENWOOD, "WizardCity/Interiors/" + school)
            self.assertEqual([tuple(route[0]["spot"][:2])], [spot], school)
            front = self.doors.front(route[0])
            angle = math.degrees(math.atan2(front[1] - spot[1], front[0] - spot[0]) - math.atan2(proven_front[1] - spot[1], proven_front[0] - spot[0]))
            self.assertLess(abs((angle + 180) % 360 - 180), 25, school)
            back = self.doors.route("WizardCity/Interiors/" + school, RAVENWOOD)
            self.assertEqual(len(back), 1, school)

    @unittest.skipUnless(os.path.isdir(NAVIGATOR), "the navigator's data is not built here")
    def test_ravenwood_to_the_commons_uses_the_doors_own_volume(self):
        route = self.doors.route(RAVENWOOD, COMMONS)
        self.assertEqual(route[0]["spot"][:2], [21.6, -2170.2], "the spot walked live, not the navigator's raw gate")



class ThroughDoor(unittest.IsolatedAsyncioTestCase):
    """Game.through_door with a stand-in client: positions, the zone, and what it was asked to do."""

    class Client:
        def __init__(self, at, moves, door_works=False):
            self.at, self.moves, self.went = at, moves, []
            self.zone, self.door_works = "World/Interiors/Home", door_works

        async def zone_name(self):
            return self.zone

        async def is_loading(self):
            return False

        async def teleport(self, xyz):
            self.went.append(("teleport", round(xyz.x), round(xyz.y)))
            if self.moves:
                self.at = (xyz.x, xyz.y, xyz.z)
            if self.door_works and (round(xyz.x), round(xyz.y)) == (30, 4):
                self.zone = "World/Street"   # taken in at the door the way questing takes doors

        async def goto(self, x, y):
            self.went.append(("goto", round(x), round(y)))

        @property
        def body(self):
            client = self

            class Body:
                async def position(self):
                    return types.SimpleNamespace(x=client.at[0], y=client.at[1], z=client.at[2])
            return Body()

    async def through(self, client):
        xyz = lambda x, y, z: types.SimpleNamespace(x=x, y=y, z=z)  # noqa: E731
        sleep = spell_training._sleep
        spell_training._sleep = lambda _s: asyncio.sleep(0)
        try:
            with unittest.mock.patch.dict(sys.modules, {"wizwalker": types.SimpleNamespace(XYZ=xyz)}):
                return await spell_training.Game(client).through_door((30, 4, 0), "World/Interiors/Home", front=(30, 300, 0))
        finally:
            spell_training._sleep = sleep

    async def test_no_walk_past_the_door_from_anywhere_but_its_front(self):
        # 2026-11-27: the move to the door's front did not happen, and the walk "past the door"
        # took him through the dorm's walls to (-13336,20899).
        client = self.Client((-13336, 20899, 0), moves=False)
        self.assertEqual(await self.through(client), "World/Interiors/Home")
        self.assertNotIn("goto", [kind for kind, *_ in client.went], "never a walk past the door from out here")
        self.assertIn(("teleport", 30, 4), client.went, "the door itself, the way questing takes doors")

    async def test_short_of_the_front_he_is_taken_in_at_the_door(self):
        # 2026-11-29 01:24Z: the move to the front of the Shopping District's door ended "no way
        # there" 600 units off; the trip gave up, and questing went through that door 5 s later.
        client = self.Client((147, -548, 0), moves=False, door_works=True)
        self.assertEqual(await self.through(client), "World/Street")
        self.assertEqual(client.went, [("teleport", 30, 300), ("teleport", 30, 4)])

    async def test_from_the_front_he_walks_through(self):
        client = self.Client((500, 500, 0), moves=True)
        await self.through(client)
        self.assertIn("goto", [kind for kind, *_ in client.went])


class PressDoor(unittest.IsolatedAsyncioTestCase):
    """Game.press_door against a stand-in client: an X door and Krokotopia's boat, a ride that
    changes zone twice (Deimos's wiz_navigator presses X at the boat, then again to skip it)."""

    BOAT = (4524.3, 3189.2, 25.8)
    RIDE = "Krokotopia/KT_BoatRide"   # whatever zone the ride itself is

    def setUp(self):
        test = self
        self.clock, self.presses, self.zone, self.at = [0.0], [], KT_HUB, (0.0, 0.0, 0.0)
        self.prompt_in = {KT_HUB: True, self.RIDE: True}   # zones where the game offers X
        self.after_x = {KT_HUB: self.RIDE, self.RIDE: SPHINX}

        class Client:
            async def zone_name(self): return test.zone
            async def is_loading(self): return False

            async def teleport(self, xyz):
                test.at = (xyz.x, xyz.y, xyz.z)

        class Game(spell_training.Game):
            async def prompt(self):
                return {"prompt": test.prompt_in.get(test.zone, False), "title": "", "foundInZone": None, "position": None}

            async def interact(self):
                test.presses.append(test.zone)
                if test.zone in test.after_x:
                    test.zone = test.after_x[test.zone]

            async def near(self, point):
                return math.dist(test.at[:2], point[:2]) < 50

        async def sleep(seconds):
            self.clock[0] += seconds
        patches = [unittest.mock.patch.object(spell_training, "_sleep", sleep),
                   unittest.mock.patch.object(spell_training, "_now", lambda: self.clock[0]),
                   unittest.mock.patch.dict(sys.modules, {"wizwalker": types.SimpleNamespace(
                       XYZ=lambda x, y, z: types.SimpleNamespace(x=x, y=y, z=z))})]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.game = Game(Client())

    async def test_the_boat_is_pressed_and_its_ride_skipped(self):
        arrived = await self.game.press_door(self.BOAT, KT_HUB, ride=True, expected=SPHINX)
        self.assertEqual(arrived, SPHINX)
        self.assertEqual(self.presses, [KT_HUB, self.RIDE], "X at the boat, then X to skip the ride")
        self.assertEqual(self.at[:2], self.BOAT[:2], "stood at the boat, not walked past it")

    async def test_an_x_door_changes_zone_once(self):
        self.after_x = {SPHINX: KT_SCHOOL}
        self.prompt_in = {SPHINX: True}
        self.zone = SPHINX
        self.assertEqual(await self.game.press_door((14154.8, 1937.5, 1139.2), SPHINX, expected=KT_SCHOOL), KT_SCHOOL)
        self.assertEqual(self.presses, [SPHINX])

    async def test_no_prompt_no_press(self):
        self.prompt_in = {}
        self.assertEqual(await self.game.press_door(self.BOAT, KT_HUB, ride=True, expected=SPHINX), KT_HUB)
        self.assertEqual(self.presses, [])
        self.assertLess(self.clock[0], 20, "gives up soon when nothing is offered")

    async def test_a_ride_with_no_skip_is_waited_out(self):
        self.prompt_in = {KT_HUB: True}   # the ride offers no skip: it arrives by itself
        self.after_x = {KT_HUB: self.RIDE}
        arrive_at = []

        async def sleep(seconds):
            self.clock[0] += seconds
            if self.zone == self.RIDE and self.clock[0] > 30 and not arrive_at:
                arrive_at.append(self.clock[0])
                self.zone = SPHINX
        with unittest.mock.patch.object(spell_training, "_sleep", sleep):
            self.assertEqual(await self.game.press_door(self.BOAT, KT_HUB, ride=True, expected=SPHINX), SPHINX)
        self.assertEqual(self.presses, [KT_HUB])

    async def test_a_stuck_ride_ends_in_time(self):
        self.prompt_in = {KT_HUB: True}
        self.after_x = {KT_HUB: self.RIDE}
        self.assertEqual(await self.game.press_door(self.BOAT, KT_HUB, ride=True, expected=SPHINX), self.RIDE)
        self.assertLessEqual(self.clock[0], spell_training.RIDE_SECONDS + 10)

    async def test_not_at_the_door_nothing_is_pressed(self):
        async def teleport(_xyz):
            pass   # the jump was held: he is still where he was
        self.game.client.teleport = teleport
        self.assertEqual(await self.game.press_door(self.BOAT, KT_HUB, ride=True, expected=SPHINX), KT_HUB)
        self.assertEqual(self.presses, [])


class NavigatorGateKinds(unittest.TestCase):
    """door_map reads the navigator's X doors and rides as well as its walk-through doors."""

    LINES = [
        "WORLD - Krokotopia",
        "standard;24.05;-93.11;-59.30;Krokotopia/KT_Hub;Krokotopia/KT_WorldTeleporter",
        "xSkipRideKrok1;4524.328125;3189.2158203125;25.792236328125;Krokotopia/KT_Hub;Krokotopia/KT_Hub_Sphinx",
        "xNoWait;14154.7939453125;1937.5133056640625;1139.239013671875;Krokotopia/KT_Hub_Sphinx;Krokotopia/Interiors/KT_School",
        "dungeon;100.0;200.0;0.0;Krokotopia/KT_Hub;Krokotopia/Interiors/KT_SomeDungeon",
        "END",
    ]

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        with open(os.path.join(self.directory.name, "gates_list.txt"), "w") as f:
            f.write("\n".join(self.LINES) + "\n")
        self.doors = door_map.DoorMap(game_data=os.path.join(self.directory.name, "no game here"),
                                      store_file=os.path.join(self.directory.name, "seen.json"), navigator_dir=self.directory.name)
        self.doors.game_data = None

    def test_kinds_read(self):
        kinds = [kind for *_rest, kind in door_map.read_gates(os.path.join(self.directory.name, "gates_list.txt"))]
        self.assertEqual(kinds, ["standard", "xSkipRideKrok1", "xNoWait"], "dungeon doors are left to questing")

    def test_the_way_to_mortis(self):
        route = self.doors.route(KT_HUB, KT_SCHOOL)
        self.assertEqual([(d["to"], d.get("press"), d.get("ride")) for d in route],
                         [(SPHINX, True, True), (KT_SCHOOL, True, False)])
        self.assertEqual(route[0]["spot"], [4524.328125, 3189.2158203125, 25.792236328125], "an X door keeps its own spot")

    def test_an_x_door_wins_over_a_walked_one(self):
        self.doors._seen = [{"from": KT_HUB, "to": SPHINX, "spot": [4400.0, 3100.0, 25.0], "volume": "Dock", "source": "seen"}]
        self.assertTrue(self.doors.route(KT_HUB, SPHINX)[0].get("press"))

    def test_the_installed_navigator_has_the_boat(self):
        folder = door_map.navigator_folder() or next((d for d in (
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".build", "deimos-src", "libs", "wizsprinter", "wizwalker", "extensions", "wizsprinter", "traversalData"),)
            if os.path.isdir(d)), None)
        if not folder:
            self.skipTest("Deimos's navigator data is not here")
        doors = door_map.DoorMap(game_data=os.path.join(self.directory.name, "no game here"), navigator_dir=folder)
        doors.game_data = None
        route = doors.route(KT_HUB, KT_SCHOOL)
        self.assertIsNotNone(route)
        self.assertTrue(all(d.get("press") for d in route))


class TrainerApproachChecked(unittest.IsolatedAsyncioTestCase):
    """Game.approach against a stand-in client. 2026-11-28 23:35-23:38Z in the Commons: two
    trips to Sabrina Greenstar ended 1,000 units short (a jump pulled back, a walk blocked) and
    were looked at as if he stood at her; the third left him 147 units off, where the game
    offered the Mini Game Sigil beside her, and nothing was learned."""

    SABRINA = (-3282.5, -541.7, 255.7)
    SIGIL = (-3420.0, -510.0, 256.0)

    def setUp(self):
        test = self
        self.at = types.SimpleNamespace(x=0.0, y=0.0, z=0.0)
        self.teleports = []
        self.land = lambda aim: aim   # where a trip to `aim` leaves him

        def point(x, y, z):
            return types.SimpleNamespace(x=x, y=y, z=z)

        async def teleport(aim):
            test.teleports.append((round(aim.x), round(aim.y)))
            test.at = test.land(aim)

        async def position():
            return test.at

        async def entities(name):
            return []

        def nearest():
            """The prompt the game shows: the nearest of the two within 200 units."""
            spots = [("Sabrina Greenstar", self.SABRINA), ("Mini Game Sigil", self.SIGIL)]
            name, at = min(spots, key=lambda s: math.dist((s[1][0], s[1][1]), (test.at.x, test.at.y)))
            return name if math.dist((at[0], at[1]), (test.at.x, test.at.y)) < 200 else ""

        async def visible(_client, _path):
            return bool(nearest())

        async def window(_root, _path):
            return nearest() or None

        async def text(window):
            return window or ""
        client = types.SimpleNamespace(teleport=teleport, body=types.SimpleNamespace(position=position),
                                       get_base_entities_with_name=entities, root_window=None)
        modules = {"wizwalker": types.SimpleNamespace(XYZ=point),
                   "src": types.ModuleType("src"),
                   "src.paths": types.SimpleNamespace(npc_range_path=["npc"], popup_title_path=["title"]),
                   "src.utils": types.SimpleNamespace(get_window_from_path=window, is_visible_by_path=visible)}
        for patcher in (unittest.mock.patch.dict(sys.modules, modules),
                        unittest.mock.patch.object(spell_training, "_text", text),
                        unittest.mock.patch.object(spell_training, "_sleep", unittest.mock.AsyncMock())):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.game = spell_training.Game(client)
        self.plan = {"trainer": "Sabrina Greenstar", "object": "WC-NPC", "position": self.SABRINA}

    async def test_a_trip_that_ended_short_is_not_a_look_at_the_trainer(self):
        self.land = lambda aim: types.SimpleNamespace(x=-2480.0, y=364.0, z=235.0)   # walk blocked
        near = await self.game.approach(self.plan, 1)
        self.assertEqual((near["arrived"], near["prompt"]), (False, False))
        self.assertGreater(near["away"], spell_training.TRAINER_ARRIVED)
        self.assertEqual(near["at"][:2], [-2480.0, 364.0], "where he really stands is logged")

    async def test_someone_elses_prompt_and_he_steps_up_to_the_trainer(self):
        self.land = lambda aim: aim
        near = await self.game.approach(self.plan, 2)   # 110 units west of her: the sigil is nearer
        self.assertTrue(near["stepped"])
        self.assertEqual(near["title"], "Sabrina Greenstar")
        self.assertEqual(self.teleports[-1], (round(self.SABRINA[0]), round(self.SABRINA[1])))
        self.assertLessEqual(near["away"], spell_training.TRAINER_BESIDE)

    async def test_her_prompt_on_landing_needs_no_step(self):
        near = await self.game.approach(self.plan, 0)
        self.assertEqual((near["prompt"], near["title"], near["stepped"]), (True, "Sabrina Greenstar", False))
        self.assertEqual(len(self.teleports), 1)

    async def test_open_trainer_names_a_short_trip_and_never_presses_x(self):
        game = unittest.mock.AsyncMock()
        game.trainer_window_open.return_value = False
        game.npc_menu_options.return_value = None
        game.prompt.return_value = {"prompt": False, "title": ""}
        game.approach.return_value = {"prompt": False, "title": "", "arrived": False, "away": 1100}
        with unittest.mock.patch.object(spell_training, "_emit"):
            opened, why = await spell_training._open_trainer(game, self.plan)
        self.assertFalse(opened)
        self.assertIn("1100 units", why)
        game.interact.assert_not_called()


if __name__ == "__main__":
    unittest.main()
