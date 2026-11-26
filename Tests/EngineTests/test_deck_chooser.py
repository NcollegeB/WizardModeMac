"""Offline tests for Engine/deck_chooser.py. Run: python3 -m unittest discover -s Tests/EngineTests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import deck_chooser as chooser  # noqa: E402
from deck_chooser import Card, Effect  # noqa: E402


def hit(low, high=None, target="enemy_single", kind="damage"):
    """An attack. A damage range is a random list of fixed hits, as the game stores it."""
    if high is None:
        return (Effect(kind=kind, target=target, param=low),)
    return (Effect(mode="random", parts=tuple(Effect(kind=kind, target=target, param=value) for value in range(low, high + 1, 10))),)


def blade(percent, school, target="friendly_single"):
    return (Effect(kind="modify_outgoing_damage", target=target, param=percent, damage_type=school),)


def trap(percent, school):
    return (Effect(kind="modify_incoming_damage", target="enemy_single", param=percent, damage_type=school),)


def heal(amount, target="friendly_single"):
    return (Effect(kind="heal", target=target, param=amount),)


def death_wizard(copies=4, in_deck=None):
    """A Death wizard around level 15, with one off-school heal and a few cards the chooser should leave out."""
    in_deck = in_deck or {}
    cards = [
        Card("Dark Sprite", "Death", 1, 85, hit(65, 105), copies),
        Card("Ghoul", "Death", 2, 85, hit(160, kind="steal_health"), copies),
        Card("Banshee", "Death", 3, 85, hit(245, 285), copies),
        Card("Deathblade", "Death", 0, 100, blade(40, "Death"), copies),
        Card("Death Trap", "Death", 0, 100, trap(30, "Death"), copies),
        Card("Pixie", "Life", 2, 90, heal(400), copies),
        Card("Fire Cat", "Fire", 1, 75, hit(80, 120), copies),
        Card("Death Shield", "Death", 0, 100, (Effect(kind="modify_incoming_damage", target="friendly_single", param=-80, damage_type="Death"),), copies),
        Card("Fireblade", "Fire", 0, 100, blade(35, "Fire"), copies),
        Card("Animate", "Death", 3, 85, (Effect(kind="summon_creature", target="self", param=1),), copies),
    ]
    for card in cards:
        card.current_copies = in_deck.get(card.name, 0)
    return cards


class Classification(unittest.TestCase):
    def test_roles_match_what_combat_would_play(self):
        roles = {card.name: chooser.role_of(card, "Death") for card in death_wizard()}
        self.assertEqual(roles, {
            "Dark Sprite": "attack", "Ghoul": "attack", "Banshee": "attack", "Fire Cat": "attack",
            "Deathblade": "blade", "Death Trap": "trap", "Pixie": "heal",
            "Death Shield": None, "Fireblade": None, "Animate": None,
        })

    def test_a_damage_range_counts_as_its_average(self):
        self.assertEqual(chooser.damage_of(hit(65, 105)), 85)
        self.assertEqual(chooser.damage_of(hit(160, kind="steal_health")), 160)

    def test_a_list_of_hits_adds_up(self):
        two_hits = (Effect(mode="all", parts=(Effect(kind="damage", target="enemy_single", param=100),
                                               Effect(kind="damage_over_time", target="enemy_single", param=210, rounds=3))),)
        self.assertEqual(chooser.damage_of(two_hits), 310)

    def test_area_means_no_single_target_hit(self):
        self.assertTrue(chooser.hits_every_enemy(hit(100, target="enemy_team")))
        mixed = hit(100, target="enemy_team") + hit(50)
        self.assertFalse(chooser.hits_every_enemy(mixed))
        self.assertFalse(chooser.hits_every_enemy(blade(40, "Death", "friendly_team")))

    def test_damage_to_the_caster_is_not_an_attack(self):
        sacrifice = Card("Sacrifice", "Death", 3, 85, (Effect(kind="damage", target="self", param=250), Effect(kind="heal", target="self", param=700)), 3)
        self.assertEqual(chooser.role_of(sacrifice, "Death"), "heal")

    def test_a_heal_that_hurts_him_first_stays_next_to_one_that_does_not(self):
        """As read live on 2026-11-25. Combat casts it only while his health can take its own damage."""
        sacrifice = Card("Sacrifice", "Death", 3, 85, (Effect(kind="damage", target="self", param=250, damage_type="Moon"),
                                                       Effect(kind="heal", target="friendly_single", param=700, damage_type="Life")), 3)
        pixie = Card("Pixie", "Life", 2, 100, (Effect(kind="heal", target="self", param=400, damage_type="Life"),), 3)
        self.assertEqual(chooser.self_damage_of(sacrifice.effects), 250)
        self.assertAlmostEqual(chooser.heal_value(sacrifice), 450 * .85)
        self.assertEqual(sorted(chooser.pick_order([sacrifice, pixie], "Death")), ["Pixie", "Sacrifice"],
                         "one of each beats two of either")
        self.assertEqual(chooser.pick_order([pixie, sacrifice], "Death")[0], "Pixie", "a one-heal deck gets the surer heal")
        self.assertEqual(chooser.pick_order([sacrifice], "Death"), ["Sacrifice", "Sacrifice"])

    def test_a_heal_that_costs_more_than_it_gives_is_left_out(self):
        bad = Card("Bad", "Death", 2, 100, (Effect(kind="damage", target="self", param=500), Effect(kind="heal", target="self", param=300)), 3)
        self.assertIsNone(chooser.role_of(bad, "Death"))

    def test_an_attack_that_hurts_him_counts_that_against_its_strength(self):
        reckless = Card("Reckless", "Death", 2, 100, (Effect(kind="damage", target="enemy_single", param=400),
                                                      Effect(kind="damage", target="self", param=150)), 3)
        self.assertEqual(chooser.role_of(reckless, "Death"), "attack")
        self.assertEqual(chooser.strength(reckless), 250)

    def test_a_blade_that_lasts_rounds_is_an_aura_not_a_blade(self):
        aura = Card("Aura", "Death", 4, 100, (Effect(kind="modify_outgoing_damage", target="self", param=25, rounds=4, damage_type="Death"),), 3)
        self.assertIsNone(chooser.role_of(aura, "Death"))

    def test_universal_boosts_count_on_own_school_and_balance_cards_only(self):
        feint = Card("Feint", "Death", 1, 100, (Effect(kind="modify_incoming_damage", target="enemy_single", param=70, damage_type=""),), 3)
        balanceblade = Card("Balanceblade", "Balance", 0, 100, blade(25, "All"), 3)
        self.assertEqual(chooser.role_of(feint, "Death"), "trap")
        self.assertIsNone(chooser.role_of(feint, "Ice"))
        self.assertEqual(chooser.role_of(balanceblade, "Ice"), "blade")

    def test_cards_that_cannot_be_used_are_left_out(self):
        for change in ({"usable_in_duels": False}, {"treasure": True}, {"shadow_pips": 1}, {"max_copies": 0}):
            card = Card("Banshee", "Death", 3, 85, hit(245, 285), 4)
            for key, value in change.items():
                setattr(card, key, value)
            self.assertIsNone(chooser.role_of(card, "Death"), change)

    def test_a_heal_that_cannot_target_the_caster_is_not_a_heal(self):
        self.assertIsNone(chooser.role_of(Card("Gift", "Life", 2, 90, heal(500, "friendly_single_not_me"), 3), "Death"))

    def test_school_guess_uses_the_attacks(self):
        self.assertEqual(chooser.guess_school(death_wizard()), "Death")
        self.assertEqual(chooser.guess_school([]), "")


class Ranking(unittest.TestCase):
    def test_strength_is_average_damage_times_accuracy_with_an_area_bonus(self):
        self.assertAlmostEqual(chooser.strength(Card("Banshee", "Death", 3, 85, hit(245, 285), 4)), 265 * 0.85)
        self.assertAlmostEqual(chooser.strength(Card("Storm", "Storm", 4, 70, hit(100, target="enemy_team"), 4)), 100 * 0.70 * 1.5)
        self.assertAlmostEqual(chooser.strength(Card("Unread", "Death", None, None, hit(100), 4)), 100)

    def test_strongest_attack_first_with_every_third_slot_an_opener(self):
        attacks = [c for c in death_wizard() if chooser.role_of(c, "Death") == "attack"]
        order = chooser._attack_order(attacks, "Death")
        self.assertEqual(order[:6], ["Banshee", "Banshee", "Ghoul", "Banshee", "Banshee", "Ghoul"])
        self.assertEqual(order[6:12], ["Ghoul", "Ghoul", "Dark Sprite", "Dark Sprite", "Dark Sprite", "Dark Sprite"])
        self.assertEqual(order[12:], ["Fire Cat"] * 4, "another school's attacks only after every own-school copy")

    def test_attacks_the_wizard_has_outgrown_come_after_every_stronger_copy(self):
        attacks = [c for c in death_wizard() if chooser.role_of(c, "Death") == "attack"]
        self.assertEqual(chooser.outclassed(attacks, "Death"), {"Dark Sprite", "Fire Cat"})
        self.assertEqual(chooser._attacks_strong_then_filler(attacks, "Death"),
                         ["Banshee", "Banshee", "Ghoul", "Banshee", "Banshee", "Ghoul", "Ghoul", "Ghoul"]
                         + ["Dark Sprite"] * 4 + ["Fire Cat"] * 4)

    def test_outgrown_is_judged_per_cast_not_per_pip(self):
        """Per pip Dark Sprite (85) beats Ghoul (80); per cast Ghoul is worth the round."""
        attacks = [c for c in death_wizard() if c.name in ("Dark Sprite", "Ghoul", "Banshee")]
        self.assertEqual(chooser.outclassed(attacks, "Death"), {"Dark Sprite"})

    def test_outgrown_attacks_fill_a_deck_instead_of_leaving_it_small(self):
        """The deck that ran thin on 2026-11-24: three copies allowed of Banshee, Ghoul, Dark Sprite,
        Death Trap and Pixie. Dropping Dark Sprite left ten cards; with it and a third trap it is fourteen."""
        cards = [c for c in death_wizard(copies=3) if c.name in ("Dark Sprite", "Ghoul", "Banshee", "Death Trap", "Pixie")]
        plan = chooser.plan_deck(cards, "Death", 14)
        self.assertEqual(plan.target, {"Banshee": 3, "Ghoul": 3, "Dark Sprite": 3, "Death Trap": 3, "Pixie": 2})

    def test_outgrown_attacks_are_the_first_to_go_when_the_deck_is_full(self):
        cards = [c for c in death_wizard(copies=3) if c.name in ("Dark Sprite", "Ghoul", "Banshee", "Death Trap", "Pixie")]
        order = chooser.pick_order(cards, "Death")
        first_filler = order.index("Dark Sprite")
        self.assertEqual(sorted(name for name in order[:first_filler] if name in ("Banshee", "Ghoul")), ["Banshee"] * 3 + ["Ghoul"] * 3,
                         "every Banshee and Ghoul is in before the first Dark Sprite")
        self.assertNotIn("Dark Sprite", chooser.plan_deck(cards, "Death", first_filler).target)
        self.assertEqual(chooser.plan_deck(cards, "Death", first_filler + 1).target["Dark Sprite"], 1)

    def test_a_wizard_with_only_small_attacks_keeps_them(self):
        attacks = [Card("Dark Sprite", "Death", 1, 85, hit(65, 105), 3), Card("Ghoul", "Death", 2, 85, hit(160, kind="steal_health"), 3)]
        self.assertEqual(chooser.outclassed(attacks, "Death"), set())

    def test_without_pip_costs_it_is_plain_strongest_first(self):
        attacks = [Card("Big", "Death", None, 85, hit(300), 2), Card("Small", "Death", None, 85, hit(80), 2)]
        self.assertEqual(chooser._attack_order(attacks, "Death"), ["Big", "Big", "Small", "Small"])

    def test_distinct_blades_before_second_copies(self):
        blades = [Card("Deathblade", "Death", 0, 100, blade(40, "Death"), 4), Card("Balanceblade", "Balance", 0, 100, blade(25, ""), 4)]
        self.assertEqual(chooser._round_robin(blades, lambda c: chooser.blade_of(c, "Death"), 3), ["Deathblade", "Balanceblade", "Deathblade"])
        self.assertEqual(chooser._round_robin(blades, lambda c: chooser.blade_of(c, "Death"), 2), ["Deathblade", "Balanceblade"])


class PickOrder(unittest.TestCase):
    def roles(self, names):
        role = {card.name: chooser.role_of(card, "Death") for card in death_wizard()}
        count = {}
        for name in names:
            count[role[name]] = count.get(role[name], 0) + 1
        return count

    def test_first_cards_are_attacks_and_a_small_deck_is_mostly_attacks(self):
        order = chooser.pick_order(death_wizard(), "Death")
        self.assertEqual(order[0], "Banshee")
        self.assertEqual(self.roles(order[:3]), {"attack": 2, "blade": 1})
        self.assertEqual(self.roles(order[:7]), {"attack": 4, "blade": 1, "trap": 1, "heal": 1})
        self.assertEqual(self.roles(order[:10]), {"attack": 6, "blade": 2, "trap": 1, "heal": 1})

    def test_fifteen_and_twenty_cards_follow_the_shares(self):
        order = chooser.pick_order(death_wizard(), "Death")
        self.assertEqual(self.roles(order[:15]), {"attack": 9, "blade": 2, "trap": 2, "heal": 2})
        self.assertEqual(self.roles(order[:20]), {"attack": 12, "blade": 3, "trap": 3, "heal": 2})

    def test_a_deck_is_never_padded_with_blades_traps_or_heals(self):
        """The wizard below knows six attack copies. However big the deck, he gets those, at most three
        blades, three traps and two heals: slots attacks cannot fill stay empty."""
        cards = [card for card in death_wizard(copies=3) if card.name in ("Dark Sprite", "Ghoul", "Deathblade", "Death Trap", "Pixie")]
        plan = chooser.plan_deck(cards, "Death", 40)
        self.assertEqual(plan.target, {"Ghoul": 3, "Dark Sprite": 3, "Deathblade": 3, "Death Trap": 3, "Pixie": 2})

    def test_every_prefix_stays_close_to_the_shares(self):
        order = chooser.pick_order(death_wizard(copies=6), "Death")
        for size in range(5, 16):
            attacks = self.roles(order[:size]).get("attack", 0)
            self.assertGreaterEqual(attacks, int(size * 0.6) - 1, size)

    def test_buffs_and_heals_are_capped_and_the_rest_is_attacks(self):
        order = chooser.pick_order(death_wizard(copies=6), "Death")
        self.assertEqual(self.roles(order), {"attack": 24, "blade": 3, "trap": 3, "heal": 2})

    def test_copy_limits_are_respected(self):
        order = chooser.pick_order(death_wizard(copies=2), "Death")
        for card in death_wizard(copies=2):
            self.assertLessEqual(order.count(card.name), 2, card.name)

    def test_a_new_wizard_with_one_spell(self):
        cards = [Card("Dark Sprite", "Death", 1, 85, hit(65, 105), 3)]
        self.assertEqual(chooser.pick_order(cards, "Death"), ["Dark Sprite"] * 3)

    def test_kept_cards_are_not_picked(self):
        self.assertNotIn("Ghoul", chooser.pick_order(death_wizard(), "Death", keep=["Ghoul"]))


class Planning(unittest.TestCase):
    def test_plan_lists_only_cards_whose_count_changes(self):
        cards = death_wizard(in_deck={"Dark Sprite": 4, "Ghoul": 2, "Death Shield": 1})
        plan = chooser.plan_deck(cards, "Death", 7)
        self.assertEqual(plan.target, {"Banshee": 3, "Ghoul": 1, "Deathblade": 1, "Death Trap": 1, "Pixie": 1})
        self.assertEqual(plan.changes, [
            {"card": "Banshee", "have": 0, "want": 3}, {"card": "Dark Sprite", "have": 4, "want": 0},
            {"card": "Death Shield", "have": 1, "want": 0}, {"card": "Death Trap", "have": 0, "want": 1},
            {"card": "Deathblade", "have": 0, "want": 1}, {"card": "Ghoul", "have": 2, "want": 1},
            {"card": "Pixie", "have": 0, "want": 1},
        ])
        self.assertTrue(plan.changed)

    def test_a_deck_that_already_matches_needs_no_changes(self):
        first = chooser.plan_deck(death_wizard(), "Death", 12)
        again = chooser.plan_deck(death_wizard(in_deck=first.target), "Death", 12)
        self.assertEqual(again.changes, [])
        self.assertFalse(again.changed)
        self.assertIn("already matches", chooser.describe(again))

    def test_kept_cards_stay_and_take_room(self):
        cards = death_wizard(in_deck={"Death Shield": 2, "Dark Sprite": 5})
        plan = chooser.plan_deck(cards, "Death", 7, keep=["Death Shield"])
        self.assertEqual(plan.kept, {"Death Shield": 2})
        self.assertEqual(plan.target["Death Shield"], 2)
        self.assertEqual(sum(plan.target.values()), 7)
        self.assertNotIn("Death Shield", [change["card"] for change in plan.changes])

    def test_plan_never_asks_for_more_than_the_deck_holds(self):
        for size in range(0, 40):
            plan = chooser.plan_deck(death_wizard(), "Death", size)
            self.assertLessEqual(sum(plan.target.values()), size)

    def test_next_picks_say_what_a_bigger_deck_would_add(self):
        plan = chooser.plan_deck(death_wizard(), "Death", 7)
        self.assertEqual(plan.next_picks[:3], chooser.pick_order(death_wizard(), "Death")[7:10])

    def test_description_is_readable(self):
        plan = chooser.plan_deck(death_wizard(in_deck={"Dark Sprite": 4}), "Death", 4)
        text = chooser.describe(plan)
        self.assertTrue(text.startswith("Deck for 4 cards: "), text)
        self.assertIn("Dark Sprite 4 to 0", text)


if __name__ == "__main__":
    unittest.main()
