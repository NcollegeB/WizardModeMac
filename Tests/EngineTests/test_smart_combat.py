"""Stand-in duels for Engine/smart_combat.py, run through the real pinned
SprintyCombat and the real combat config parser.

Needs the pinned upstream sources (.build/deimos-src, or DEIMOS_SRC) and the
pure-Python packages loguru and lark. Windows-only modules are stubbed; nothing
touches the game. Skips cleanly when the sources or packages are missing.

Run (from a venv with loguru and lark):
  python -m unittest discover -s Tests/EngineTests
"""
import asyncio
import ctypes
import importlib.abc
import importlib.machinery
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "Engine"))


def _find_src():
    for cand in (os.environ.get("DEIMOS_SRC"), os.path.join(ROOT, ".build", "deimos-src"),
                 os.path.join(ROOT, "..", "WizardModeMac", ".build", "deimos-src")):
        if cand and os.path.isdir(os.path.join(cand, "libs", "wizwalker")):
            return cand
    return None


class _StubWindowsModules(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    roots = {"yaml", "requests", "pymem", "win32api", "win32con", "win32gui", "win32process", "pywintypes", "win32com", "winreg",
             "regex", "appdirs", "aiofiles", "janus", "pefile", "thefuzz"}

    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in self.roots:
            return importlib.machinery.ModuleSpec(name, self, is_package=True)
        return None

    def create_module(self, spec):
        module = mock.MagicMock(name=spec.name)
        module.__path__, module.__spec__ = [], spec
        return module

    def exec_module(self, module):
        pass


SKIP = None
SRC = _find_src()
try:
    import loguru  # noqa: F401
    import lark  # noqa: F401
except ImportError:
    SKIP = "needs loguru and lark (pip install loguru lark)"
if SRC is None:
    SKIP = "pinned upstream sources not found (.build/deimos-src or DEIMOS_SRC)"

if SKIP is None:
    sys.meta_path.insert(0, _StubWindowsModules())
    if not hasattr(ctypes, "windll"):
        ctypes.windll = mock.MagicMock()
        ctypes.WinDLL = mock.MagicMock()
        ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE
    sys.path[:0] = [os.path.join(SRC, "libs", "wizwalker"), SRC]
    import wizwalker.extensions  # noqa: E402
    wizwalker.extensions.__path__.insert(0, os.path.join(SRC, "libs", "wizsprinter", "wizwalker", "extensions"))
    from wizwalker.memory.memory_objects.enums import EffectTarget as T, SpellEffects as E, WindowFlags  # noqa: E402
    from wizwalker.extensions.wizsprinter.sprinty_combat import SprintyCombat  # noqa: E402
    from src.config_combat import StrCombatConfigProvider, default_config  # noqa: E402
    from wizwalker.memory.memory_objects.spell_effect import RandomSpellEffect  # noqa: E402
    import smart_combat  # noqa: E402

    class RandomEff(RandomSpellEffect):
        """A ranged spell as the game stores it: one wrapper, five possible rolls."""
        def __init__(self, kids):
            self._kids = kids

        async def effects_list(self):
            return list(self._kids)

        async def effect_target(self):
            return T.enemy_single

        async def effect_type(self):
            return E.invalid_spell_effect


class Eff:
    def __init__(self, etype, target, param, school="Death", rounds=0, template=0):
        self._v = dict(effect_type=etype, effect_target=target, effect_param=param, num_rounds=rounds,
                       string_damage_type=school, spell_template_id=template, disposition=None)

    def __getattr__(self, name):
        if name.startswith("_") or name not in self._v:
            raise AttributeError(name)
        value = self._v[name]

        async def read():
            return value
        return read


class Card:
    def __init__(self, duel, name, effects, template):
        self.duel, self._name, self._effects, self._template = duel, name, effects, template

    async def name(self): return self._name
    async def is_castable(self): return True
    async def is_enchanted(self): return False
    async def is_enchanted_from_item_card(self): return False
    async def is_treasure_card(self): return False
    async def is_item_card(self): return False
    async def is_cloaked(self): return False
    async def get_spell_effects(self): return list(self._effects)
    async def template_id(self): return self._template

    async def accuracy(self):
        if self._name not in ACCURACY:
            raise ValueError("no accuracy in the stand-in")
        return ACCURACY[self._name]

    async def wait_for_graphical_spell(self):
        raise ValueError("no pip data in the stand-in")

    async def cast(self, target=None, *, sleep_time=None):
        who = await target.name() if hasattr(target, "name") and callable(target.name) else target
        self.duel.casts.append((self._name, who))
        self.duel.hand.clear()   # the game hides the hand once a spell is chosen


class Participant:
    def __init__(self, member):
        self.member = member

    async def hanging_effects(self):
        if self.member.broken:
            raise RuntimeError("unreadable")
        return list(self.member.hanging)


class Member:
    def __init__(self, name, hp, max_hp=None, boss=False, hanging=()):
        self._name, self.hp, self.max_hp, self.boss = name, hp, max_hp or hp, boss
        self.hanging, self.broken = list(hanging), False

    async def name(self): return self._name
    async def health(self): return self.hp
    async def max_health(self): return self.max_hp
    async def is_boss(self): return self.boss
    async def is_stunned(self): return False
    async def get_participant(self): return Participant(self)


# Cards a level-4 Death wizard might hold. Damage values are stand-ins.
def death_trap(t=101): return [Eff(E.modify_incoming_damage, T.enemy_single, 40, template=t)]
def feint(t=102): return [Eff(E.modify_incoming_damage, T.enemy_single, 70, school="", template=t)]
def deathblade(t=201): return [Eff(E.modify_outgoing_damage, T.self, 35, template=t)]
def dark_sprite(): return [RandomEff([Eff(E.damage, T.enemy_single, v) for v in (65, 75, 85, 95, 105)])]
def ghoul(): return [Eff(E.steal_health, T.enemy_single, 160)]
def wave(): return [Eff(E.damage, T.enemy_team, 60)]
def potion_heal(): return [Eff(E.heal, T.self, 300, school="Life")]
# Read live on 2026-11-25: 250 to the caster first, then 700 to a chosen ally (himself included)
def sacrifice(): return [Eff(E.damage, T.self, 250, school="Moon"), Eff(E.heal, T.friendly_single, 700, school="Life")]
def pixie(): return [Eff(E.heal, T.self, 400, school="Life")]

TEMPLATES = {"Death Trap": 101, "Feint": 102, "Deathblade": 201}
ACCURACY = {"Sacrifice": 85, "Pixie": 100}   # others fall back as before


class Duel:
    def __init__(self, cls, foes, hand, me=None, config=None, mode="auto"):
        self.casts, self.passed, self.round = [], False, 1
        self.me = me or Member("Wizard", 500)
        self.foes = foes
        self.hand = []
        for name, effects in hand:
            self.hand.append(Card(self, name, effects, TEMPLATES.get(name, 900)))
        self.events = []
        config = config or default_config
        if cls is not SprintyCombat:
            config = smart_combat.smart_config(config, default_config)   # as engine.make_battle does
        provider = StrCombatConfigProvider(config, cast_time=0)
        client = mock.MagicMock()
        pet = mock.MagicMock()
        pet.name = mock.AsyncMock(return_value="PetCard")
        pet.flags = mock.AsyncMock(return_value=WindowFlags.disabled)
        client.root_window.get_windows_with_type = mock.AsyncMock(return_value=[pet])
        client.root_window.get_windows_with_name = mock.AsyncMock(return_value=[])
        self.flask = [0.0]
        client.stats.potion_charge = mock.AsyncMock(side_effect=lambda: self.flask[0])
        self.client = client
        duel = self

        class Battle(cls):
            async def get_cards(self): return list(duel.hand)
            async def get_castable_cards(self): return list(duel.hand)
            async def get_members(self): return [duel.me] + duel.foes
            async def get_client_member(self): return duel.me
            async def get_enemies(self): return list(duel.foes)
            async def get_allies(self): return []
            async def round_number(self): return duel.round
            async def get_num_card_windows(self): return len(duel.hand)
            async def pass_button(self): duel.passed = True

        if cls is SprintyCombat:
            self.battle = Battle(client, provider, True)
        else:
            self.battle = Battle(client, provider, True, on_decision=lambda event, **d: duel.events.append(d),
                                 mode=mode)
        self.provider = provider

    def play_round(self):
        async def go():
            line = await self.provider.get_relative_round(0)
            for priority in line.priorities:
                if await self.battle.try_execute_config(priority):
                    return
            self.passed = True
        asyncio.run(go())
        return self.casts[-1] if self.casts else ("pass", None)


def both(foes_fn, hand, **kw):
    stock = Duel(SprintyCombat, foes_fn(), hand, **kw).play_round()
    smart_duel = Duel(smart_combat.SmartCombat, foes_fn(), hand, **kw)
    return stock, smart_duel.play_round(), smart_duel


def trapped(t=101, param=40, school="Death"):
    return Eff(E.modify_incoming_damage, T.enemy_single, param, school=school, template=t)


@unittest.skipIf(SKIP is not None, SKIP or "")
class StandInDuels(unittest.TestCase):
    def test_ranged_spell_read_as_one_roll(self):
        duel = Duel(smart_combat.SmartCombat, [Member("A", 300)], [("Dark Sprite", dark_sprite())])
        card = asyncio.run(duel.battle._card(duel.hand[0]))
        self.assertEqual((card.kind, card.damage, card.damage_low), ("damage", 85, 65))

    def test_reported_fight_never_retraps(self):
        foes = lambda: [Member("Skeleton", 300, hanging=[trapped()]), Member("Wraith", 320)]
        stock, smart, duel = both(foes, [("Death Trap", death_trap()), ("Dark Sprite", dark_sprite())])
        self.assertEqual(stock, ("Death Trap", "Skeleton"))     # what the user saw
        self.assertNotEqual(smart, ("Death Trap", "Skeleton"))
        self.assertTrue(any("action" in e for e in duel.events))

    def test_user_example_minion_135(self):
        hand = [("Death Trap", death_trap()), ("Death Trap", death_trap()), ("Dark Sprite", dark_sprite()),
                ("Ghoul", ghoul())]
        foes = lambda: [Member("Minion", 135, 300, hanging=[trapped()]), Member("Other", 300)]
        stock, smart, _ = both(foes, hand)
        self.assertEqual(stock, ("Death Trap", "Minion"))
        self.assertEqual(smart, ("Ghoul", "Minion"))              # pips unknown: anything castable counts

    def test_finish_the_weak_enemy_instead_of_buffing(self):
        foes = lambda: [Member("Skeleton", 300), Member("Wraith", 60, 320)]
        stock, smart, _ = both(foes, [("Deathblade", deathblade()), ("Death Trap", death_trap()),
                                      ("Dark Sprite", dark_sprite())])
        self.assertEqual(stock, ("Deathblade", "Wizard"))
        self.assertEqual(smart, ("Dark Sprite", "Wraith"))

    def test_blade_not_recast(self):
        me = Member("Wizard", 500, hanging=[Eff(E.modify_outgoing_damage, T.self, 35, template=201)])
        stock, smart, _ = both(lambda: [Member("Skeleton", 500)],
                               [("Deathblade", deathblade()), ("Dark Sprite", dark_sprite())], me=me)
        self.assertEqual(stock[0], "Deathblade")
        self.assertNotEqual(smart[0], "Deathblade")

    def test_area_attack_only_when_it_pays(self):
        _, smart, _ = both(lambda: [Member("Skeleton", 500)], [("Wave", wave()), ("Dark Sprite", dark_sprite())])
        self.assertEqual(smart[0], "Dark Sprite")
        _, smart, _ = both(lambda: [Member("A", 500), Member("B", 500), Member("C", 500)],
                           [("Wave", wave()), ("Dark Sprite", dark_sprite())])
        self.assertEqual(smart[0], "Wave")

    def test_a_card_that_also_hits_one_enemy_is_cast_at_a_target(self):
        # Hits one chosen enemy and splashes the team. The `@ aoe` line turns such a card down
        # (it needs a target), so planning it as an area attack used to cast nothing at all.
        beetle = [Eff(E.damage, T.enemy_single, 150), Eff(E.damage, T.enemy_team, 50)]
        duel = Duel(smart_combat.SmartCombat, [Member("A", 500), Member("B", 500), Member("C", 500)],
                    [("Beetle", beetle)])
        self.assertFalse(asyncio.run(duel.battle._card(duel.hand[0])).aoe)
        self.assertEqual(duel.play_round()[0], "Beetle")

    def test_an_area_trap_goes_on_before_the_area_attack(self):
        # An area trap lands on every enemy; the stock `any<trap> @ enemy` line casts it. It used
        # to be left out of the plan, so it never left the hand.
        mass_trap = [Eff(E.modify_incoming_damage, T.enemy_team, 40, template=103)]
        _, smart, duel = both(lambda: [Member("A", 500), Member("B", 500), Member("C", 500)],
                              [("Mass Death Trap", mass_trap), ("Wave", wave())])
        self.assertEqual(smart[0], "Mass Death Trap")
        plans = [e for e in duel.events if e.get("action")]
        self.assertEqual(plans[-1]["action"], "trap")

    def test_heal_by_health_and_mode(self):
        hand = [("Pixie", potion_heal()), ("Dark Sprite", dark_sprite())]
        _, smart, _ = both(lambda: [Member("Skeleton", 500)], hand, me=Member("Wizard", 170, 500))
        self.assertEqual(smart[0], "Pixie")                          # 34%: under the 40% line
        _, smart, _ = both(lambda: [Member("Skeleton", 50, 500)], hand, me=Member("Wizard", 170, 500))
        self.assertEqual(smart, ("Dark Sprite", "Skeleton"))         # a kill first
        _, smart, _ = both(lambda: [Member("Skeleton", 50, 500)], hand, me=Member("Wizard", 100, 500))
        self.assertEqual(smart[0], "Pixie")                          # 20%: heal anyway

    def test_mode_changes_choice(self):
        hand = [("Pixie", potion_heal()), ("Dark Sprite", dark_sprite())]
        duel = Duel(smart_combat.SmartCombat, [Member("Skeleton", 500)], hand, me=Member("Wizard", 260, 500),
                    mode="safe")
        self.assertEqual(duel.play_round()[0], "Pixie")              # 52%: safe heals under 55%
        duel = Duel(smart_combat.SmartCombat, [Member("Skeleton", 500)], hand, me=Member("Wizard", 260, 500))
        self.assertEqual(duel.play_round()[0], "Dark Sprite")

    def test_learns_resistance_from_a_real_hit(self):
        smart_combat.TAKEN.clear()
        boss = Member("Bastilla", 440, boss=True)
        hand = [("Ghoul", ghoul())]
        duel = Duel(smart_combat.SmartCombat, [boss], hand)
        self.assertEqual(duel.play_round(), ("Ghoul", "Bastilla"))
        boss.hp -= 80                                   # Ghoul (160 expected) only took 80
        duel.round = 2
        duel.hand[:] = [Card(duel, "Ghoul", ghoul(), 900)]
        duel.play_round()
        self.assertAlmostEqual(smart_combat.TAKEN["Bastilla"]["death"], 0.5)
        self.assertTrue(any(e.get("factor") == 0.5 for e in duel.events))
        smart_combat.TAKEN.clear()

    def test_drinks_a_potion_only_when_one_shot(self):
        import src.utils
        boss = Member("Bastilla", 400, 440, boss=True)
        wizard = Member("Wizard", 621)
        duel = Duel(smart_combat.SmartCombat, [boss], [("Dark Sprite", dark_sprite())], me=wizard)
        duel.flask[0] = 2.0
        clicks = []

        async def click(client, path, *a, **k):
            clicks.append(path)
            duel.flask[0] -= 1
            duel.hand.clear()

        with mock.patch.object(src.utils, "click_window_by_path", click), \
                mock.patch.object(src.utils, "is_visible_by_path", mock.AsyncMock(return_value=True)):
            self.assertEqual(duel.play_round(), ("Dark Sprite", "Bastilla"))     # round 1: full health
            wizard.hp, duel.round = 431, 2                                      # took a 190 hit
            duel.hand[:] = [Card(duel, "Dark Sprite", dark_sprite(), 900)]
            duel.play_round()
            self.assertEqual(clicks, [])                                        # 431 survives 190
            wizard.hp, duel.round = 180, 3                                      # another big hit
            duel.hand[:] = [Card(duel, "Dark Sprite", dark_sprite(), 900)]
            duel.play_round()
        self.assertEqual(len(clicks), 1)
        self.assertEqual(duel.flask[0], 1.0)
        self.assertTrue(any(e.get("used") for e in duel.events))

    def test_a_planned_wait_is_not_undone_by_the_enemies_line(self):
        """Live 2026-11-25: the plan said wait, and the default config's late
        'any<damage> @ enemies' line cast Dark Sprite anyway."""
        import combat_brain
        duel = Duel(smart_combat.SmartCombat, [Member("Fodder", 150)], [("Dark Sprite", dark_sprite())])
        with mock.patch.object(combat_brain, "plan_round", lambda *a, **k: combat_brain.Plan("pass", reason="test")):
            self.assertEqual(duel.play_round(), ("pass", None))

    def test_unreadable_effects_fall_back_to_stock(self):
        foes = [Member("Skeleton", 300), Member("Wraith", 320)]
        for f in foes:
            f.broken = True
        duel = Duel(smart_combat.SmartCombat, foes, [("Death Trap", death_trap()), ("Dark Sprite", dark_sprite())])
        self.assertEqual(duel.play_round(), ("Death Trap", "Skeleton"))

    def test_a_heal_that_hurts_him_is_read_with_its_own_damage(self):
        duel = Duel(smart_combat.SmartCombat, [Member("A", 300)], [("Sacrifice", sacrifice())])
        card = asyncio.run(duel.battle._card(duel.hand[0]))
        self.assertEqual((card.kind, card.heal, card.self_damage), ("heal", 700.0, 250.0))

    def test_never_casts_a_card_that_could_kill_him(self):
        """240 health, Sacrifice does 250 to him: not cast, whatever the lines say."""
        duel = Duel(smart_combat.SmartCombat, [Member("Skeleton", 500)],
                    [("Sacrifice", sacrifice()), ("Dark Sprite", dark_sprite())], me=Member("Wizard", 240, 702))
        self.assertNotEqual(duel.play_round()[0], "Sacrifice")

    def test_casts_it_when_safe_and_the_better_heal(self):
        duel = Duel(smart_combat.SmartCombat, [Member("Skeleton", 500)],
                    [("Sacrifice", sacrifice()), ("Dark Sprite", dark_sprite())], me=Member("Wizard", 270, 702))
        self.assertEqual(duel.play_round()[0], "Sacrifice")          # 38%: heal, and 270 can take 250
        duel = Duel(smart_combat.SmartCombat, [Member("Skeleton", 500)],
                    [("Sacrifice", sacrifice()), ("Pixie", pixie()), ("Dark Sprite", dark_sprite())],
                    me=Member("Wizard", 270, 702))
        self.assertEqual(duel.play_round()[0], "Pixie")              # 400 sure beats 0.85 x 432

    def test_the_stock_lines_skip_it_too_when_the_plan_defers(self):
        """Enemies unreadable, so Deimos's own lines choose; at 21% its heal line would take
        Sacrifice, which would kill him at 150 health."""
        foes = [Member("Skeleton", 300)]
        foes[0].broken = True
        duel = Duel(smart_combat.SmartCombat, foes, [("Sacrifice", sacrifice()), ("Dark Sprite", dark_sprite())],
                    me=Member("Wizard", 150, 702))
        self.assertNotEqual(duel.play_round()[0], "Sacrifice")
        self.assertTrue(any(e.get("card") == "Sacrifice" and "own_damage" in e for e in duel.events))

    def test_config_lines(self):
        self.assertEqual(smart_combat.smart_config("any<damage> @ enemy", default_config), "any<damage> @ enemy")
        cfg = smart_combat.smart_config(default_config, default_config)
        for line in smart_combat.PLANNER_LINES:
            self.assertIn(line, cfg)
        allowed = smart_combat.allowed_actions(StrCombatConfigProvider(cfg).config)
        self.assertEqual(allowed, frozenset({"attack", "aoe", "trap", "blade", "heal", "ward"}))
        custom = smart_combat.allowed_actions(StrCombatConfigProvider("any<damage> @ enemy").config)
        self.assertEqual(custom, frozenset({"attack"}))


if __name__ == "__main__":
    unittest.main()
