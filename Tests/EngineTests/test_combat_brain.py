"""Offline tests for Engine/combat_brain.py (the round planner).

Card numbers are a Death wizard's real spells, read from the installed game's spell files.
Run: python3 -m unittest discover -s Tests/EngineTests
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import combat_brain as b  # noqa: E402

DEATH_TRAP = b.Modifier(101, "modify_incoming_damage", 40, "Death")
FEINT = b.Modifier(102, "modify_incoming_damage", 70, "All")
FEINT_SELF = b.Modifier(102, "modify_incoming_damage", 30, "All")
DEATHBLADE = b.Modifier(201, "modify_outgoing_damage", 35, "Death")


def sprite(): return b.Card("ds", "Dark Sprite", "damage", 85, 65, "Death", pips=1, accuracy=.85)
def ghoul(): return b.Card("g", "Ghoul", "damage", 160, 160, "Death", pips=2, accuracy=.85, drain=.5)
def banshee(): return b.Card("bs", "Banshee", "damage", 275, 245, "Death", pips=3, accuracy=.85)
def wave(dmg=100): return b.Card("w", "Wave", "damage", dmg, dmg, "Death", aoe=True, pips=1, accuracy=.85)
def trap(): return b.Card("t", "Death Trap", "trap", places=DEATH_TRAP, pips=0)
def feint(): return b.Card("f", "Feint", "trap", places=FEINT, self_mod=FEINT_SELF, pips=1)
def blade(): return b.Card("bl", "Deathblade", "blade", places=DEATHBLADE, pips=0)
def pixie(): return b.Card("p", "Pixie", "heal", pips=2)


def me(pips=1, hp=500, max_hp=500, mods=()):
    return b.Member("me", "Wizard", hp, max_hp, modifiers=list(mods), pips=pips)


def foe(name, hp, max_hp=None, boss=False, mods=()):
    return b.Member(name, name, hp, max_hp or max(hp, 300), boss, list(mods))


def plan(m, foes, hand, mode="auto", **kw):
    return b.plan_round(m, foes, hand, b.MODES[mode], **kw)


def said(p):
    return (p.action, p.card.name if p.card else None, p.target.name if p.target else None)


class NoWastedBuffs(unittest.TestCase):
    def test_reported_fight_never_retraps_the_same_enemy(self):
        """One enemy already trapped, three traps in hand: the old code trapped it again and again."""
        for pips in (0, 1, 2):
            for mode in b.MODES:
                p = plan(me(pips), [foe("Skeleton", 300, mods=[DEATH_TRAP]), foe("Wraith", 320)],
                         [trap(), trap(), trap(), sprite()], mode)
                self.assertNotEqual(said(p), ("trap", "Death Trap", "Skeleton"), (pips, mode, p.options))

    def test_user_example_135_health_minion(self):
        """A 135-health minion: trapping it three times wastes turns. Ghoul (160) finishes it outright."""
        hand = [trap(), trap(), trap(), sprite(), ghoul()]
        p = plan(me(2), [foe("Minion", 135), foe("Other", 300)], hand)
        self.assertEqual(said(p), ("attack", "Ghoul", "Minion"))
        self.assertEqual(p.reason, "finishes this enemy")
        trapped = plan(me(1), [foe("Minion", 135, mods=[DEATH_TRAP]), foe("Other", 300)], hand)
        self.assertNotEqual(said(trapped)[2:], ("Minion",) if trapped.action == "trap" else ("-",))
        # Ghoul is a pip away and kills the trapped minion; a Dark Sprite would only use the trap
        # up (user's rule, 2026-11-25), so the free trap goes on the other enemy meanwhile.
        self.assertEqual(said(trapped), ("trap", "Death Trap", "Other"))

    def test_user_example_spare_trap_goes_on_the_other_enemy(self):
        """No pips yet. The next hit (a Dark Sprite, a pip away) does not kill the 135-health
        minion, so the free trap on it is not wasted: trapped, two Sprites kill it by round 3.
        (Until 2026-11-26 the planner counted Ghoul, two pips away, as the next hit.)"""
        hand = [trap(), trap(), trap(), sprite(), sprite(), ghoul()]
        p = plan(me(0), [foe("Minion", 135), foe("Other", 300)], hand)
        self.assertEqual(p.action, "trap")
        # with a pip, Ghoul one-shots the minion next round, as soon as two Sprites would: the
        # one-shot wins the tie (user, 2026-11-26: "I would rather it goes for one shots"),
        # and the free trap goes on the other enemy meanwhile
        p = plan(me(1), [foe("Minion", 135), foe("Other", 300)], hand)
        self.assertEqual(said(p), ("trap", "Death Trap", "Other"))
        p = plan(me(0), [foe("Minion", 135, mods=[DEATH_TRAP]), foe("Other", 300)], hand)
        self.assertEqual(said(p), ("trap", "Death Trap", "Other"))

    def test_no_trap_on_an_enemy_the_next_hit_kills(self):
        """Live fight: a Haunted Minion at 38 got a Death Trap while Ghoul waited for its pip."""
        p = plan(me(1), [foe("Haunted Minion", 38, 135)], [trap(), ghoul()])
        self.assertNotEqual(p.action, "trap")

    def test_no_buff_when_the_plain_hit_kills(self):
        p = plan(me(1), [foe("Skeleton", 300), foe("Wraith", 60)], [blade(), trap(), sprite()])
        self.assertEqual(said(p), ("attack", "Dark Sprite", "Wraith"))

    def test_blade_not_recast(self):
        p = plan(me(0, mods=[DEATHBLADE]), [foe("A", 900)], [blade(), sprite()])
        self.assertNotEqual(p.action, "blade")


class OutOfAttacks(unittest.TestCase):
    """Live fight, 2026-11-24: the deck at 0 of 15 with only traps and blades in hand. Cards are
    never discarded (the user's rule); with no attack left to draw the wizard leaves the duel."""

    def test_flee_only_with_no_attack_and_an_empty_deck(self):
        self.assertTrue(b.out_of_attacks([trap(), blade()], 0))
        self.assertFalse(b.out_of_attacks([trap(), sprite()], 0))
        self.assertFalse(b.out_of_attacks([trap(), blade()], 3))
        self.assertFalse(b.out_of_attacks([trap(), blade()], None))   # unreadable: don't flee
        self.assertFalse(b.out_of_attacks([], 0))                     # empty read: don't flee


class PipsAndSetUp(unittest.TestCase):
    def test_bank_a_pip_with_a_free_trap_when_ghoul_is_next(self):
        """1 pip: Dark Sprite now leaves 1 pip next round (no Ghoul). A free trap now
        means a trapped Ghoul next round: 160 x 1.4 beats 85 + 85."""
        p = plan(me(1), [foe("A", 400)], [trap(), sprite(), ghoul()])
        self.assertEqual(said(p), ("trap", "Death Trap", "A"))

    def test_saves_pips_for_banshee_on_a_big_boss(self):
        """User question, Foulgaze at 550: why Ghoul instead of saving for Banshee (3 pips)?
        With 2 pips the free trap now banks the third pip; next round is a trapped Banshee."""
        boss = foe("Foulgaze", 550, 550, boss=True)
        boss.taken = {"death": 0.5}
        p = plan(me(2), [boss], [ghoul(), banshee(), trap(), sprite()])
        self.assertNotEqual(p.card.name if p.card else None, "Ghoul")
        p = plan(me(3), [boss], [ghoul(), banshee(), sprite()])
        self.assertEqual(said(p), ("attack", "Banshee", "Foulgaze"))

    def test_boss_gets_set_up_for_a_big_hit(self):
        p = plan(me(1), [foe("Boss", 1200, boss=True)], [trap(), blade(), sprite(), banshee()], "boss")
        self.assertIn(p.action, ("trap", "blade"))

    def test_boss_mode_clears_a_killable_minion_first(self):
        p = plan(me(2), [foe("Boss", 1500, boss=True), foe("Minion", 120)], [trap(), blade(), ghoul()], "boss")
        self.assertEqual(said(p), ("attack", "Ghoul", "Minion"))


class Targets(unittest.TestCase):
    def test_focus_the_enemy_that_dies_sooner(self):
        p = plan(me(1), [foe("Big", 500), foe("Hurt", 150)], [sprite()])
        self.assertEqual(said(p), ("attack", "Dark Sprite", "Hurt"))

    def test_kill_check_uses_the_lowest_roll(self):
        # Dark Sprite averages 85 but can roll 65: an 80-health enemy is not a sure kill
        self.assertFalse(b.kills(sprite(), me(), foe("A", 80)))
        self.assertTrue(b.kills(sprite(), me(), foe("A", 60)))

    def test_traps_and_blades_multiply(self):
        dmg = b.estimate_damage(ghoul(), me(mods=[DEATHBLADE]), foe("A", 900, mods=[DEATH_TRAP]))
        self.assertAlmostEqual(dmg, 160 * 1.35 * 1.4)

    def test_other_school_trap_ignored_universal_counted(self):
        storm = b.Modifier(9, "modify_incoming_damage", 25, "Storm")
        self.assertAlmostEqual(b.estimate_damage(ghoul(), me(), foe("A", 900, mods=[storm, FEINT])), 160 * 1.7)

    def test_identical_trap_matched_without_template_id(self):
        self.assertTrue(b.has_same([b.Modifier(None, "modify_incoming_damage", 40, "death")], DEATH_TRAP))
        self.assertFalse(b.has_same([FEINT], DEATH_TRAP))


class LearnedResistance(unittest.TestCase):
    """Live fight: a trapped Ghoul did 113 to Bastilla against about 224 expected."""

    def test_learning_blends_and_clamps(self):
        self.assertAlmostEqual(b.learn_taken(None, 224, 113), 113 / 224)
        self.assertAlmostEqual(b.learn_taken(0.5, 100, 100), 0.75)
        self.assertEqual(b.learn_taken(None, 100, 1000), 2.5)
        self.assertEqual(b.learn_taken(0.6, 100, 0), 0.6)          # a miss teaches nothing
        self.assertIsNone(b.learn_taken(None, 0, 50))

    def test_resisting_enemy_is_not_a_sure_kill(self):
        boss = foe("Bastilla", 150, 440, boss=True)
        self.assertTrue(b.kills(ghoul(), me(), boss))
        boss.taken = {"death": 0.5}
        self.assertFalse(b.kills(ghoul(), me(), boss))
        self.assertAlmostEqual(b.estimate_damage(ghoul(), me(), boss), 80)

    def test_focus_shifts_to_the_enemy_that_takes_damage(self):
        tough = foe("Tough", 200)
        tough.taken = {"death": 0.4}
        p = plan(me(1), [tough, foe("Soft", 260)], [sprite()])
        self.assertEqual(said(p), ("attack", "Dark Sprite", "Soft"))


class AreaAttacks(unittest.TestCase):
    def test_area_attack_with_several_enemies(self):
        p = plan(me(1), [foe("A", 300), foe("B", 300), foe("C", 300)], [wave(80), sprite()])
        self.assertEqual(p.action, "aoe")

    def test_single_hit_against_one_enemy(self):
        p = plan(me(1), [foe("A", 300)], [wave(70), sprite()])
        self.assertEqual(said(p), ("attack", "Dark Sprite", "A"))


def area(dmg=200, low=170, pips=3, ready=True):
    return b.Card("ar", "Scarecrow", "damage", dmg, low, "Death", aoe=True, pips=pips, accuracy=.85, ready=ready)


def mass_trap(): return b.Card("mt", "Mass Death Trap", "trap", places=DEATH_TRAP, aoe=True, pips=0)


class GroupsOfEnemies(unittest.TestCase):
    """User, 2026-11-29: "BETTER COMBAT FOR GROUPS OF ENEMIES (AKA PRIO AOE IF MULTIPLE ENEMIES)"."""

    def full_hand(self):
        return [trap(), trap(), blade(), sprite(), ghoul(), banshee(), wave(150)]

    def test_area_attack_wins_a_near_tie_with_a_single_hit(self):
        p = plan(me(3, hp=879, max_hp=879), [foe("A", 310), foe("B", 310)], self.full_hand())
        self.assertEqual(p.action, "aoe")

    def test_a_blade_still_goes_on_before_the_area_attack(self):
        p = plan(me(1, hp=879, max_hp=879), [foe("A", 310), foe("B", 310)], self.full_hand())
        self.assertEqual(p.action, "blade")

    def test_a_clearly_better_single_hit_still_goes_first(self):
        p = plan(me(2, hp=879, max_hp=879), [foe("A", 150), foe("B", 150)], [ghoul(), wave(60), sprite()])
        self.assertEqual(said(p)[:2], ("attack", "Ghoul"))

    def test_saves_for_an_area_attack_that_wipes_the_group_in_short_modes_too(self):
        # 3 pips away: the fast and safe modes look 2 rounds ahead, so the wipe was out of sight
        # and a Dark Sprite went now.
        for mode in ("fast", "safe", "auto"):
            p = plan(me(1, hp=879, max_hp=879), [foe("A", 150), foe("B", 150), foe("C", 150)],
                     [sprite(), area(ready=False)], mode)
            self.assertEqual(p.action, "pass", mode)

    def test_traps_are_held_for_an_area_attack_that_kills_through_them(self):
        cards = [sprite(), area(200, 190, 3, ready=False)]
        foes = [foe("A", 250, mods=[DEATH_TRAP]), foe("B", 250)]
        held = b._hold_traps_for(("attack", 0, 0), cards, me(1), foes, pips=1, in_danger=False)
        self.assertEqual((held[0].name, held[1].name), ("Scarecrow", "A"))

    def test_two_casts_of_an_area_attack_count_as_a_quick_kill(self):
        foes = [foe("A", 150), foe("B", 150)]
        self.assertEqual(b._quick_kill([sprite(), wave(100)], me(1), foes, 1), ("aoe", 1, None))
        self.assertEqual(b._quick_kill([sprite(), wave(100)], me(1), [foe("A", 120)], 1), ("attack", 0, 0),
                         "one enemy left: an area attack is no better than a single hit of the same cost")

    def test_an_area_trap_goes_on_every_enemy_before_the_area_attack(self):
        foes = [foe("A", 500), foe("B", 500), foe("C", 500)]
        p = plan(me(1), foes, [mass_trap(), wave(60)])
        self.assertEqual(said(p)[:2], ("trap", "Mass Death Trap"))
        state = b._State(tuple(b._Foe(i, 500.0, ()) for i in range(3)), (), (0, 1), 1, 1.0)
        after, _ = b._apply(state, ("trap", 0, 0), [mass_trap(), wave(60)], b.MODES["auto"])
        self.assertTrue(all(f.mods == (DEATH_TRAP,) for f in after.foes))

    def test_an_area_trap_aims_at_an_enemy_it_adds_to_and_is_not_recast(self):
        foes = [foe("A", 500, mods=[DEATH_TRAP]), foe("B", 500), foe("C", 500)]
        p = plan(me(1), foes, [mass_trap(), wave(60)])
        if p.action == "trap":
            self.assertNotEqual(p.target.name, "A")
        trapped = [foe(n, 500, mods=[DEATH_TRAP]) for n in "ABC"]
        self.assertNotEqual(plan(me(1), trapped, [mass_trap(), wave(60)]).action, "trap")

    def test_an_area_attack_with_no_config_line_is_never_waited_for(self):
        no_area = frozenset({"attack", "trap", "blade", "heal", "ward"})
        p = plan(me(1, hp=879, max_hp=879), [foe("A", 150), foe("B", 150), foe("C", 150)],
                 [sprite(), area(ready=False)], "fast", allowed=no_area)
        self.assertEqual(said(p)[:2], ("attack", "Dark Sprite"))


class HealingAndModes(unittest.TestCase):
    def test_heal_under_the_mode_line(self):
        hand = [pixie(), sprite()]
        self.assertEqual(plan(me(2, hp=190), [foe("A", 500)], hand).action, "heal")            # 38% < 40%
        self.assertEqual(plan(me(2, hp=240), [foe("A", 500)], hand).action, "attack")          # 48%
        self.assertEqual(plan(me(2, hp=240), [foe("A", 500)], hand, "safe").action, "heal")    # safe heals at 55%
        self.assertEqual(plan(me(2, hp=190), [foe("A", 500)], hand, "fast").action, "attack")  # fast waits to 30%

    def test_heal_early_when_hits_are_big(self):
        """Live fight: Bastilla hit for about 190 a round; waiting for 40% left the wizard dead."""
        hand = [pixie(), sprite()]
        hurt = me(2, hp=318, max_hp=621)
        hurt.incoming = 190                    # 51% health, but two such hits would kill
        self.assertEqual(plan(hurt, [foe("Bastilla", 327, 440, boss=True)], hand).action, "heal")
        hurt.incoming = 100
        self.assertEqual(plan(hurt, [foe("Bastilla", 327, 440, boss=True)], hand).action, "attack")

    def test_potion_only_when_the_next_round_could_kill(self):
        """The user's rule: drink only if the wizard would be one-shot."""
        boss = [foe("Bastilla", 400, 440, boss=True)]
        h = me(1, hp=180, max_hp=621)
        h.potions, h.incoming = 2, 190
        self.assertEqual(plan(h, boss, [sprite()]).action, "potion")
        h.incoming = 150                                   # would survive: keep fighting
        self.assertEqual(plan(h, boss, [sprite()]).action, "attack")
        h.incoming, h.potions = 190, 0.5                   # flask not full
        self.assertNotEqual(plan(h, boss, [sprite()]).action, "potion")

    def test_no_potion_while_the_duel_hides_its_button(self):
        """2026-11-29 01:50Z: a potion was planned with the potion button hidden, nothing was drunk
        and he lost. With the button hidden the next way of staying up is planned instead."""
        boss = [foe("Bastilla", 400, 440, boss=True)]
        h = me(2, hp=138, max_hp=851)
        h.potions, h.incoming, h.potion_ready = 2, 190, False
        self.assertNotEqual(plan(h, boss, [sprite()]).action, "potion")
        self.assertEqual(plan(h, boss, [pixie(), sprite()]).action, "heal")
        h.potion_ready = True
        self.assertEqual(plan(h, boss, [sprite()]).action, "potion")

    def test_heal_card_before_potion_and_kill_before_potion(self):
        h = me(2, hp=180, max_hp=621)
        h.potions, h.incoming = 2, 190
        self.assertEqual(plan(h, [foe("A", 400)], [pixie(), sprite()]).action, "heal")
        self.assertEqual(said(plan(h, [foe("A", 50)], [sprite()])), ("attack", "Dark Sprite", "A"))
        self.assertEqual(plan(h, [foe("A", 50), foe("B", 400)], [sprite()]).action, "potion")

    def test_finish_a_kill_before_healing_unless_critical(self):
        hand = [pixie(), sprite()]
        self.assertEqual(said(plan(me(2, hp=170), [foe("A", 50)], hand)), ("attack", "Dark Sprite", "A"))
        self.assertEqual(plan(me(2, hp=100), [foe("A", 50)], hand).action, "heal")

    def test_safe_mode_shields_without_a_heal(self):
        shield = b.Card("ds", "Death Shield", "ward", places=b.Modifier(301, "modify_incoming_damage", -80, "Death"), pips=0)
        self.assertEqual(plan(me(1, hp=200), [foe("A", 500)], [shield, sprite()], "safe").action, "ward")
        self.assertNotEqual(plan(me(1, hp=200), [foe("A", 500)], [shield, sprite()]).action, "ward")

    def test_safe_mode_avoids_feint(self):
        p = plan(me(1), [foe("A", 900)], [feint(), sprite(), ghoul()], "safe")
        self.assertNotEqual(p.card.name if p.card else None, "Feint")

    def test_mode_lookup(self):
        self.assertEqual(b.get_mode("BOSS").name, "boss")
        self.assertEqual(b.get_mode("nonsense").name, "auto")
        self.assertEqual(b.get_mode(None).name, "auto")


class SavesForAOneShot(unittest.TestCase):
    def test_user_buried_fear_1_pip(self):
        """Live, 2026-11-26: 1 pip, Buried Fear at 200, hand of Death Traps, two Banshees (grey)
        and one Dark Sprite. The Sprite was cast (about 72); the user: saving, with a Death Trap
        meanwhile, kills it with Banshee. The look-ahead now reaches the Banshee, and a card
        cast leaves the hand (one Sprite is not a Sprite every round)."""
        from dataclasses import replace
        grey = replace(banshee(), ready=False)
        m = me(1, hp=480, max_hp=797)
        m.incoming = 120
        p = plan(m, [foe("Buried Fear", 200, 300)], [trap(), grey, trap(), grey, trap(), sprite()])
        self.assertEqual(said(p), ("trap", "Death Trap", "Buried Fear"), p.options)

    def test_any_school_and_cost(self):
        """Generic: a 4-pip spell two pips away is reached too."""
        big = b.Card("m", "Meteor", "damage", 400, 360, "Fire", pips=4, accuracy=.75, ready=False)
        small = b.Card("s", "Firecat", "damage", 100, 80, "Fire", pips=1, accuracy=.75)
        ft = b.Card("ft", "Fire Trap", "trap", places=b.Modifier(1, "modify_incoming_damage", 40, "Fire"), pips=0)
        m = me(2, hp=600, max_hp=800)
        m.incoming = 100
        p = plan(m, [foe("Golem", 350, 500)], [ft, big, small, ft])
        self.assertNotEqual(p.card.name if p.card else None, "Firecat", p.options)


    def test_saves_for_the_cheapest_one_shot_not_the_biggest(self):
        """User, 2026-11-26: save until a spell can one-shot the enemy, not for the biggest.
        At 0 pips vs 150 health, trapped Ghoul (2 pips) one-shots it; Banshee (3) is not waited for."""
        m = me(0, hp=600, max_hp=800)
        m.incoming = 80
        grey = lambda c: __import__("dataclasses").replace(c, ready=False)
        p = plan(m, [foe("Skeleton", 150, 300)], [trap(), grey(ghoul()), grey(banshee()), trap()])
        self.assertNotEqual(p.card.name if p.card else None, "Dark Sprite", p.options)
        p = plan(me(2, hp=600, max_hp=800), [foe("Skeleton", 150, 300)], [trap(), ghoul(), grey(banshee())])
        self.assertEqual(said(p), ("attack", "Ghoul", "Skeleton"))

    def test_looks_five_rounds_ahead(self):
        """User, 2026-11-26: "expand the thinking to like 5 rounds"."""
        m = me(1, hp=600, max_hp=800)
        p = plan(m, [foe("Golem", 2000, 2000)], [trap(), sprite(), __import__("dataclasses").replace(banshee(), ready=False)])
        self.assertIn("5 rounds", p.reason)


class OneShots(unittest.TestCase):
    def test_trap_then_ghoul_over_two_sprites(self):
        """Live, 2026-11-26: 1 pip vs a Lumbering Troll; two Dark Sprites killed it in two rounds,
        but a Death Trap then Ghoul one-shots it in the same two. The user wants the one-shot."""
        from dataclasses import replace
        m = me(1, hp=700, max_hp=800)
        m.incoming = 80
        p = plan(m, [foe("Lumbering Troll", 200, 200)], [trap(), replace(ghoul(), ready=False), sprite(), sprite()])
        self.assertEqual(said(p), ("trap", "Death Trap", "Lumbering Troll"), p.options)


class Limits(unittest.TestCase):
    def test_only_actions_the_config_can_cast(self):
        p = plan(me(1), [foe("A", 400)], [trap(), sprite(), ghoul()], allowed=frozenset({"attack"}))
        self.assertIn(p.action, ("attack", "pass"))   # never the trap; holding a pip for Ghoul is allowed

    def test_unknown_damage_defers_to_stock(self):
        odd = b.Card("x", "Odd", "damage", None)
        self.assertEqual(plan(me(1), [foe("A", 400)], [odd, sprite()]).action, "defer")

    def test_full_hand_four_enemies_three_rounds_is_quick(self):
        hand = [trap(), blade(), sprite(), ghoul(), banshee(), feint(), wave()]
        foes = [foe("A", 400), foe("B", 450), foe("C", 500), foe("Boss", 2000, boss=True)]
        start = time.time()
        p = plan(me(3), foes, hand, "boss")
        self.assertLess(time.time() - start, 2.0)
        self.assertNotEqual(p.action, "defer")


class Situations(unittest.TestCase):
    """A sweep of common fight situations (user: make sure it handles most of them)."""

    def test_three_enemies_kills_the_one_it_can_and_never_retraps(self):
        foes = [foe("A", 400, mods=[DEATH_TRAP]), foe("B", 60), foe("C", 350)]
        p = plan(me(1), foes, [trap(), sprite(), sprite()])
        self.assertEqual(said(p), ("attack", "Dark Sprite", "B"))

    def test_enemy_shield_steers_the_hit_elsewhere(self):
        shield = b.Modifier(301, "modify_incoming_damage", -80, "Death")
        p = plan(me(2), [foe("Shielded", 200, mods=[shield]), foe("Open", 220)], [ghoul(), sprite()])
        self.assertEqual(p.target.name, "Open")

    def test_weak_to_death_enemy_becomes_a_kill(self):
        weak = foe("Weak", 200)
        weak.taken = {"death": 1.4}                     # 160 x 1.4 = 224
        p = plan(me(2), [weak, foe("Other", 300)], [ghoul(), sprite()])
        self.assertEqual(said(p), ("attack", "Ghoul", "Weak"))
        self.assertEqual(p.reason, "finishes this enemy")

    def test_power_pips_make_banshee_affordable(self):
        # 1 normal + 1 power pip = 3 for a school spell: Banshee now
        p = plan(me(3), [foe("Boss", 900, boss=True)], [banshee(), ghoul(), sprite()])
        self.assertEqual(p.card.name, "Banshee")

    def test_low_health_heals_before_anything_with_two_enemies(self):
        h = me(2, hp=200, max_hp=702)
        h.incoming = 150
        p = plan(h, [foe("A", 300), foe("B", 300)], [pixie(), banshee(), ghoul(), trap()])
        self.assertEqual(p.action, "heal")

    def test_kill_shot_beats_saving_pips(self):
        p = plan(me(2), [foe("Hurt", 150, 500)], [ghoul(), banshee(), trap()])
        self.assertEqual(said(p), ("attack", "Ghoul", "Hurt"))

    def test_saving_beats_a_chip_that_kills_nothing(self):
        p = plan(me(2), [foe("Big", 700, boss=True)], [ghoul(), banshee(), trap(), sprite()], "boss")
        self.assertNotEqual(p.card.name if p.card else None, "Dark Sprite")

    def test_clogged_hand_recasts_a_free_trap_instead_of_passing(self):
        """Live vs Lord Nightshade: Death Traps already on him, passed ten rounds, never drew Banshee."""
        boss = foe("Lord Nightshade", 534, 690, boss=True, mods=[DEATH_TRAP])
        p = plan(me(7, hp=600, max_hp=732), [boss], [trap(), trap(), trap()])
        self.assertEqual(said(p), ("trap", "Death Trap", "Lord Nightshade"))
        self.assertIn("draw", p.reason)

    def test_empty_deck_dead_hand_flees(self):
        self.assertTrue(b.out_of_attacks([trap(), blade(), feint()], 0))


class HoldTrapsForTheBigHit(unittest.TestCase):
    """Live team fight vs Lord Nightshade, 2026-11-25: two Death Traps on a Field Guard, and a
    Dark Sprite used them up for about 115 while Banshee sat in hand one pip short."""

    def guard(self, hp=395):
        g = foe("Field Guard", hp, 395, mods=[DEATH_TRAP, b.Modifier(102, "modify_incoming_damage", 40, "Death")])
        return g

    def grey(self, card):
        from dataclasses import replace
        return replace(card, ready=False)

    def test_waits_for_banshee_when_it_kills_through_the_traps(self):
        for pips in (1, 2):
            p = plan(me(pips, hp=600, max_hp=732), [self.guard()], [sprite(), self.grey(banshee())])
            self.assertNotEqual(said(p)[:2], ("attack", "Dark Sprite"), pips)

    def test_uses_the_cheap_hit_when_it_is_the_biggest_in_hand(self):
        p = plan(me(1, hp=600, max_hp=732), [self.guard()], [sprite(), trap()])
        self.assertEqual(said(p), ("attack", "Dark Sprite", "Field Guard"))

    def test_uses_the_cheap_hit_when_it_kills(self):
        # the user's example: an enemy at 115 of 300 gets the Dark Sprite
        p = plan(me(1, hp=600, max_hp=732), [self.guard(hp=115)], [sprite(), self.grey(banshee())])
        self.assertEqual(said(p), ("attack", "Dark Sprite", "Field Guard"))

    def test_casts_banshee_once_affordable(self):
        p = plan(me(3, hp=600, max_hp=732), [self.guard()], [sprite(), banshee()])
        self.assertEqual(said(p), ("attack", "Banshee", "Field Guard"))

    def test_greyed_cards_are_never_cast_now(self):
        p = plan(me(1), [foe("A", 900)], [self.grey(banshee()), self.grey(ghoul())])
        self.assertNotIn(p.action, ("attack", "aoe"))

    def test_greyed_card_with_unknown_cost_counts_as_one_more_pip(self):
        from dataclasses import replace
        unknown = replace(banshee(), pips=None, ready=False)
        p = plan(me(1), [foe("A", 900)], [sprite(), unknown])
        self.assertIn(p.action, ("attack", "pass", "trap"))     # no crash, Banshee not cast now
        self.assertNotEqual(p.card.name if p.card else None, "Banshee")

    def test_hold_rule_does_not_apply_in_danger(self):
        h = me(2, hp=200, max_hp=732)
        h.incoming = 150
        p = plan(h, [self.guard()], [sprite(), self.grey(banshee())])
        self.assertNotIn("keeping the traps", p.reason)


class HoldTrapsAnySchool(unittest.TestCase):
    """The rule is generic (user, 2026-11-25: 'make it work for any class and any card')."""

    def test_storm_wizard_waits_for_the_big_storm_hit(self):
        snake = b.Card("ts", "Thunder Snake", "damage", 125, 105, "Storm", pips=1, accuracy=.7)
        bolt = b.Card("sb", "Storm Bolt", "damage", 400, 360, "Storm", pips=3, accuracy=.7, ready=False)
        storm_trap = b.Modifier(501, "modify_incoming_damage", 30, "Storm")
        target = foe("Ogre", 500, 500, mods=[storm_trap, FEINT])
        p = plan(me(2), [target], [snake, bolt])
        self.assertNotEqual(said(p)[:2], ("attack", "Thunder Snake"))

    def test_other_school_traps_are_not_held_for(self):
        # Fire traps do nothing for a Storm hit, so there is nothing to keep: cast now
        snake = b.Card("ts", "Thunder Snake", "damage", 125, 105, "Storm", pips=1, accuracy=.7)
        bolt = b.Card("sb", "Storm Bolt", "damage", 400, 360, "Storm", pips=3, accuracy=.7, ready=False)
        fire_trap = b.Modifier(601, "modify_incoming_damage", 40, "Fire")
        p = plan(me(1), [foe("Ogre", 500, 500, mods=[fire_trap])], [snake, bolt])
        self.assertNotIn("keeping the traps", p.reason)

    def test_universal_trap_counts_for_any_school(self):
        cat = b.Card("fc", "Fire Cat", "damage", 100, 80, "Fire", pips=1, accuracy=.75)
        big = b.Card("fe", "Fire Elf", "damage", 300, 300, "Fire", pips=3, accuracy=.75, ready=False)
        p = plan(me(2), [foe("Golem", 400, 400, mods=[FEINT])], [cat, big])
        self.assertNotEqual(said(p)[:2], ("attack", "Fire Cat"))

    def test_any_school_cheap_hit_that_kills_goes_now(self):
        cat = b.Card("fc", "Fire Cat", "damage", 100, 80, "Fire", pips=1, accuracy=.75)
        big = b.Card("fe", "Fire Elf", "damage", 300, 300, "Fire", pips=3, accuracy=.75, ready=False)
        p = plan(me(1), [foe("Golem", 100, 400, mods=[FEINT])], [cat, big])
        self.assertEqual(said(p), ("attack", "Fire Cat", "Golem"))


class HoldTrapsHighPipSpells(unittest.TestCase):
    """User: 'this should also work with a 6 pip spell and etc'."""

    def big(self, pips, dmg):
        return b.Card("x", f"{pips}-pip spell", "damage", dmg, dmg, "Death", pips=pips, accuracy=.85, ready=False)

    def trapped_boss(self, hp=1500):
        return foe("Boss", hp, hp, boss=True, mods=[DEATH_TRAP, b.Modifier(102, "modify_incoming_damage", 40, "Death")])

    def test_waits_for_a_six_pip_spell_when_healthy(self):
        h = me(2, hp=2000, max_hp=2000)
        h.incoming = 150
        p = plan(h, [self.trapped_boss()], [sprite(), self.big(6, 700)])
        self.assertNotEqual(said(p)[:2], ("attack", "Dark Sprite"))

    def test_seven_pip_spell_works_too(self):
        h = me(3, hp=3000, max_hp=3000)
        h.incoming = 200
        p = plan(h, [self.trapped_boss(2000)], [sprite(), self.big(7, 1100)])
        self.assertNotEqual(said(p)[:2], ("attack", "Dark Sprite"))

    def test_does_not_wait_longer_than_health_allows(self):
        h = me(1, hp=500, max_hp=2000)
        h.incoming = 200
        p = plan(h, [self.trapped_boss()], [sprite(), self.big(5, 700)])
        self.assertNotIn("keeping the traps", p.reason)

    def test_four_pip_spell_cast_when_affordable(self):
        big = b.Card("v", "Vampire", "damage", 335, 335, "Death", pips=4, accuracy=.85, drain=.5)
        p = plan(me(4, hp=900, max_hp=900), [self.trapped_boss(600)], [sprite(), big])
        self.assertEqual(said(p), ("attack", "Vampire", "Boss"))


class MostDamageNoOverkill(unittest.TestCase):
    """User: 'use the most damage possible without overkilling it'."""

    def test_cheapest_hit_that_kills_not_the_biggest(self):
        p = plan(me(3), [foe("Imp", 60, 300)], [sprite(), ghoul(), banshee()])
        self.assertEqual(said(p), ("attack", "Dark Sprite", "Imp"))

    def test_mid_hit_when_the_small_one_cannot_kill(self):
        p = plan(me(3), [foe("Ogre", 150, 300)], [sprite(), ghoul(), banshee()])
        self.assertEqual(said(p), ("attack", "Ghoul", "Ogre"))

    def test_saves_for_a_six_pip_spell_on_a_1000_health_enemy(self):
        h = me(2, hp=2000, max_hp=2000)
        h.incoming = 120
        six = b.Card("x", "Big Six", "damage", 700, 650, "Death", pips=6, accuracy=.85, ready=False)
        target = foe("Brute", 1000, 1000, boss=True, mods=[DEATH_TRAP, b.Modifier(102, "modify_incoming_damage", 40, "Death")])
        p = plan(h, [target], [sprite(), six])
        self.assertNotEqual(said(p)[:2], ("attack", "Dark Sprite"))


class LowHealthPrefersHealing(unittest.TestCase):
    """User: at low health use an attack that heals (Ghoul) or a heal spell (Sacrifice) instead of saving."""

    def trapped(self, hp=600):
        return foe("Guard", hp, hp, mods=[DEATH_TRAP, b.Modifier(102, "modify_incoming_damage", 40, "Death")])

    def test_drain_attack_goes_now_when_low(self):
        from dataclasses import replace
        h = me(2, hp=250, max_hp=732)
        p = plan(h, [self.trapped()], [ghoul(), replace(banshee(), ready=False)])
        self.assertEqual(said(p)[:2], ("attack", "Ghoul"))

    def test_heal_spell_first_when_low(self):
        from dataclasses import replace
        sacrifice = b.Card("s", "Sacrifice", "heal", pips=2)
        p = plan(me(2, hp=250, max_hp=732), [self.trapped()], [sprite(), sacrifice, replace(banshee(), ready=False)])
        self.assertEqual(p.action, "heal")

    def test_healthy_still_saves(self):
        from dataclasses import replace
        p = plan(me(2, hp=700, max_hp=732), [self.trapped()], [ghoul(), replace(banshee(), ready=False)])
        self.assertNotEqual(said(p)[:2], ("attack", "Ghoul"))


class HitNowWhenWaitingIsNotFaster(unittest.TestCase):
    """Live, 2026-11-25: passing for Ghoul against a 150-health Fodder took three rounds; two Dark Sprites win in two."""

    def test_fodder_gets_two_sprites_not_a_wait(self):
        from dataclasses import replace
        fodder = foe("Rotting Fodder", 150, 150)
        fodder.taken = {"death": 1.32}
        hand = [trap(), replace(ghoul(), ready=False), replace(ghoul(), ready=False), replace(banshee(), ready=False), sprite()]
        p = plan(me(1, hp=770, max_hp=770), [fodder], hand)
        self.assertEqual(said(p), ("attack", "Dark Sprite", "Rotting Fodder"))

    def test_minion_gets_a_sprite_now(self):
        from dataclasses import replace
        minion = foe("Haunted Minion", 135, 135)
        p = plan(me(1, hp=770, max_hp=770), [minion], [replace(ghoul(), ready=False), sprite(), trap()])
        self.assertEqual(said(p), ("attack", "Dark Sprite", "Haunted Minion"))

    def test_big_enemy_still_waits(self):
        from dataclasses import replace
        p = plan(me(1), [foe("Ogre", 600, 600)], [sprite(), trap(), replace(ghoul(), ready=False)])
        self.assertNotEqual(said(p)[:2], ("attack", "Dark Sprite"))


if __name__ == "__main__":
    unittest.main()


class CardsThatHurtTheCaster(unittest.TestCase):
    """The user's rules (2026-11-26): always check whether a card can kill him; a card that costs
    health is fine whenever it is the better choice and can't. Numbers are Sacrifice's and Pixie's
    as read from the live game; the code reads them from each card, nothing is tied to these two."""

    def sacrifice(self):
        return b.Card("s", "Sacrifice", "heal", pips=3, accuracy=.85, heal=700, self_damage=250)

    def pixie(self):
        return b.Card("p", "Pixie", "heal", pips=2, accuracy=1.0, heal=400)

    def test_a_card_is_unsafe_when_its_own_damage_plus_the_worst_hit_reaches_his_health(self):
        h = me(3, hp=300, max_hp=702)
        self.assertFalse(b.would_kill_me(self.sacrifice(), h))
        h.incoming = 50
        self.assertTrue(b.would_kill_me(self.sacrifice(), h))          # 300 <= 250 + 50
        self.assertFalse(b.would_kill_me(self.pixie(), h))
        self.assertFalse(b.would_kill_me(sprite(), me(1, hp=1)))

    def test_heal_gain_counts_its_own_damage_and_what_he_is_missing(self):
        h = me(3, hp=300, max_hp=702)
        self.assertAlmostEqual(b.heal_gain(self.sacrifice(), h), .85 * 402)   # 300 - 250 + 700 caps at 702
        self.assertAlmostEqual(b.heal_gain(self.pixie(), h), 400)
        self.assertAlmostEqual(b.heal_gain(self.sacrifice(), me(3, hp=300, max_hp=1500)), .85 * 450)
        self.assertAlmostEqual(b.heal_gain(self.pixie(), me(2, hp=600, max_hp=702)), 102)
        self.assertIsNone(b.heal_gain(pixie(), h), "a heal whose size was not read")

    def test_the_heal_giving_more_health_is_cast(self):
        big = b.Card("s", "Big Heal", "heal", pips=3, accuracy=1.0, heal=900, self_damage=250)
        p = plan(me(3, hp=300, max_hp=1500), [foe("A", 500)], [self.pixie(), big, sprite()])
        self.assertEqual((p.action, p.card.name), ("heal", "Big Heal"))

    def test_a_heal_that_could_kill_him_is_passed_over_for_one_that_cannot(self):
        h = me(3, hp=270, max_hp=702)
        h.incoming = 100
        p = plan(h, [foe("A", 500)], [self.sacrifice(), self.pixie(), sprite()])
        self.assertEqual((p.action, p.card.name), ("heal", "Pixie"))

    def test_never_cast_when_it_could_kill_him_even_as_the_only_heal(self):
        h = me(3, hp=260, max_hp=702)
        h.incoming = 100
        p = plan(h, [foe("A", 500)], [self.sacrifice(), sprite()])
        self.assertNotEqual(p.action, "heal")
        self.assertFalse(p.card is not None and p.card.name == "Sacrifice")

    def test_cast_early_while_still_safe_when_it_is_the_only_heal(self):
        """At 450 of 702 with 190-point hits he needs a heal next round, and by then 250 of
        its own damage plus a hit could kill him: so it goes now."""
        h = me(3, hp=450, max_hp=702)
        h.incoming = 190
        p = plan(h, [foe("Boss", 900, boss=True)], [self.sacrifice(), banshee()])
        self.assertEqual((p.action, p.card.name), ("heal", "Sacrifice"))
        h.incoming = 60                       # small hits: no hurry, keep attacking
        self.assertNotEqual(plan(h, [foe("Boss", 900, boss=True)], [self.sacrifice(), banshee()]).action, "heal")

    def test_an_attack_that_could_kill_him_is_not_planned(self):
        reckless = b.Card("r", "Reckless", "damage", 400, 400, "Death", pips=1, accuracy=1.0, self_damage=200)
        p = plan(me(2, hp=150), [foe("A", 300)], [reckless, sprite()])
        self.assertEqual(said(p)[:2], ("attack", "Dark Sprite"))
        p = plan(me(2, hp=500), [foe("A", 300)], [reckless, sprite()])
        self.assertEqual(said(p)[:2], ("attack", "Reckless"), "safe and the better hit: it competes like any card")
