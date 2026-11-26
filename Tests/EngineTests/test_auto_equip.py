"""Offline tests for auto equip: the data reader, the chooser and the backpack visit.

Nothing here touches the game. The object files are built in the test in the game's own
format; a second group of tests reads the installed game's real files and is skipped when the
game is not installed.

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import asyncio
import os
import struct
import sys
import tempfile
import unittest
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "Engine"))

import auto_equip  # noqa: E402
import gear_chooser as chooser  # noqa: E402
import gear_data as data  # noqa: E402
from gear_chooser import Owned  # noqa: E402
from gear_data import Item  # noqa: E402


# --- building object files in the game's format -------------------------------------------------

class Bits:
    """Writes the "BINd" layout: sizes in bits, a bool is one bit, headers start on a byte."""

    def __init__(self):
        self.buf, self.pos = bytearray(), 0

    def align(self):
        self.pos = (self.pos + 7) & ~7
        assert len(self.buf) * 8 == self.pos

    def raw(self, chunk):
        self.align()
        self.buf += chunk
        self.pos += len(chunk) * 8

    def value(self, value):
        if isinstance(value, bool):
            self.align()
            self.buf.append(1 if value else 0)
            self.pos += 1
        elif isinstance(value, Obj):
            self.obj(value)
        elif isinstance(value, list):
            self.raw(bytes([len(value) << 1]))
            for entry in value:
                self.obj(entry)
        else:
            self.raw(value)

    def obj(self, obj):
        self.align()
        self.buf += struct.pack("<II", obj.kind, 0)
        size_at, start = len(self.buf) - 4, self.pos + 32
        self.pos += 64
        for name, value in obj.fields:
            begin = self.pos
            self.align()
            header = len(self.buf)
            self.buf += struct.pack("<II", 0, name)
            self.pos += 64
            self.value(value)
            struct.pack_into("<I", self.buf, header, self.pos - begin)
        struct.pack_into("<I", self.buf, size_at, self.pos - start)


class Obj:
    def __init__(self, kind, *fields):
        self.kind, self.fields = kind, list(fields)


def text(value):
    raw = value.encode()
    return bytes([len(raw) << 1]) + raw


def texts(*values):
    return bytes([len(values) << 1]) + b"".join(text(v) for v in values)


def i32(value):
    return struct.pack("<i", value)


def f32(value):
    return struct.pack("<f", value)


def file_bytes(obj):
    writer = Bits()
    writer.buf += b"BINd" + struct.pack("<I", 7)
    writer.pos = 64
    writer.obj(obj)
    return bytes(writer.buf)


def stat(name, value):
    return Obj(data.T_STAT_EFFECT, (data.P_EFFECT_NAME, text(name)), (data.P_STAT_VALUE, i32(value)))


def level_req(level, compare="OPERATOR_GREATER_THAN_EQ", negate=False):
    return Obj(data.T_REQ_LEVEL, (data.P_REQ_NOT, negate), (data.P_REQ_JOIN, text("ROP_AND")), (data.P_REQ_NUMBER, f32(level)),
               (data.P_REQ_COMPARE, text(compare)), (data.P_REQ_SCHOOL, text("Fire")))


def school_req(school, negate=False, join="ROP_AND"):
    return Obj(data.T_REQ_SCHOOL, (data.P_REQ_NOT, negate), (data.P_REQ_JOIN, text(join)), (data.P_REQ_SCHOOL, text(school)))


def req_list(*children):
    return Obj(data.T_REQ_LIST, (data.P_REQ_NOT, False), (data.P_REQ_JOIN, text("ROP_AND")), (data.P_REQ_CHILDREN, list(children)))


def item_file(template_id, name, slot, effects, requirements=None, school="Death", extra_words=()):
    fields = [(data.P_OBJECT_NAME, text(name)), (data.P_TEMPLATE_ID, i32(template_id)),
              (data.P_ADJECTIVES, texts(name + ".AdjRef", slot, *extra_words)), (0x56E57813, False),
              (data.P_DISPLAY_KEY, text("WizardEquipment_" + name))]
    if requirements is not None:
        fields.append((data.P_REQUIREMENTS, requirements))
    fields += [(data.P_EFFECTS, list(effects)), (data.P_SCHOOL, text(school))]
    return file_bytes(Obj(data.T_ITEM, *fields))


def wad_bytes(files):
    names = list(files)
    table_size = sum(21 + len(name) + 1 for name in names)
    offset = 5 + 8 + 1 + table_size
    table, body = b"", b""
    for name in names:
        packed = zlib.compress(files[name])
        table += struct.pack("<IIIBII", offset + len(body), len(files[name]), len(packed), 1, 0, len(name) + 1) + name.encode() + b"\0"
        body += packed
    return b"KIWAD" + struct.pack("<II", 2, len(names)) + b"\0" + table + body


def manifest_bytes(entries):
    payload = b"\x01\x02\x03\x04"
    for template_id, name in entries:
        payload += data.M_FILE_NAME + text(name) + b"\x60\x00\x00\x00" + data.M_TEMPLATE_ID + struct.pack("<I", template_id) + b"\x44\xd6\x3c\x43"
    return b"BINd" + struct.pack("<I", 0x0F) + b"\x01" + struct.pack("<I", len(payload)) + zlib.compress(payload)


def lang_bytes(entries):
    lines = ["header"]
    for key, shown in entries.items():
        lines += [key, "0", shown]
    return ("\r\n".join(lines) + "\r\n").encode("utf-16")


# --- gear_data ----------------------------------------------------------------------------------

class ReadingItems(unittest.TestCase):
    def test_an_item_file_becomes_an_item(self):
        raw = item_file(4697, "Athame-T1-010", "Athame",
                        [stat("CanonicalMaxMana", 9), stat("CanonicalMaxHealth", 11), stat("CanonicalDeathDamage", 103),
                         stat("CanonicalAllReduceDamage", 102), stat("CanonicalPowerPip", 105), stat("CanonicalAllBlock", 1),
                         stat("CanonicalLifeHealing", 108), stat("CanonicalIncHealing", 96),
                         Obj(data.T_PIPS_EFFECT, (data.P_EFFECT_NAME, text("StartingPips")), (data.P_PIPS, i32(1)), (data.P_POWER_PIPS, i32(0))),
                         Obj(data.T_SPELL_EFFECT, (data.P_EFFECT_NAME, text("ProvideSpell")), (data.P_SPELL_NAME, text("Wand Hit")),
                             (data.P_SPELL_COPIES, i32(5))),
                         Obj(0x740998AB, (data.P_EFFECT_NAME, text("SpeedBuff")), (0x01EFF512, i32(4)))],
                        req_list(level_req(5), school_req("Death")), extra_words=("FLAG_NoAuction",))
        item = data.parse_item(data.load_object(raw), "Offset Dagger")
        self.assertEqual((item.template_id, item.object_name, item.name, item.slot, item.school),
                         (4697, "Athame-T1-010", "Offset Dagger", "Athame", "Death"))
        # The game shows one more than is stored, and percentages are stored 100 higher still.
        self.assertEqual(item.stats, {"MaxMana": 10, "MaxHealth": 12, "Death.Damage": 4, "All.ReduceDamage": 3, "PowerPip": 6,
                                      "All.Block": 2, "Healing": 9, "IncHealing": -3})
        self.assertEqual((item.pips, item.power_pips, item.cards), (1, 0, {"Wand Hit": 5}))
        self.assertEqual(item.other_effects, ["SpeedBuff"])
        self.assertEqual(item.flags, ["FLAG_NoAuction"])
        self.assertEqual(item.requirements["kind"], "list")
        self.assertEqual([(node["kind"], node.get("value"), node.get("school")) for node in item.requirements["items"]],
                         [("level", 5.0, None), ("school", None, "Death")])
        self.assertEqual(Item.from_json(item.to_json()), item, "an item survives the cache file")

    def test_the_number_one_is_not_taken_for_an_empty_string(self):
        # 01 00 00 00 is the number 1 and also a valid empty long string; a reader that guesses reads it wrong.
        item = data.parse_item(data.load_object(item_file(7, "Ring-1", "Ring", [stat("CanonicalAllBlock", 1)])))
        self.assertEqual(item.stats, {"All.Block": 2})

    def test_a_stored_zero_percent_is_no_effect(self):
        item = data.parse_item(data.load_object(item_file(7, "Ring-1", "Ring", [stat("CanonicalAllReduceDamage", 0)])))
        self.assertEqual(item.stats, {"All.ReduceDamage": 0})

    def test_things_that_are_not_gear_get_no_gear_slot(self):
        for slot in ("Deck", "Pet", "Mount", "Housing"):
            item = data.parse_item(data.load_object(item_file(9, "Thing", slot, [])))
            self.assertNotIn(item.slot, data.SLOTS)

    def test_unknown_requirements_are_kept_as_unknown(self):
        odd = Obj(0x387E3881, (data.P_REQ_NOT, False), (data.P_REQ_JOIN, text("ROP_AND")), (0x8319347D, text("FEMALE")))
        item = data.parse_item(data.load_object(item_file(9, "Hat-9", "Hat", [], req_list(level_req(1), odd))))
        self.assertEqual(item.requirements["items"][1]["kind"], "unknown")

    def test_split_stat(self):
        self.assertEqual(data.split_stat("CanonicalDeathDamage"), ("Death", "Damage"))
        self.assertEqual(data.split_stat("CanonicalAllReduceDamage"), ("All", "ReduceDamage"))
        self.assertEqual(data.split_stat("CanonicalMaxHealth"), ("", "MaxHealth"))
        self.assertEqual(data.split_stat("CanonicalLifeHealing"), ("", "Healing"), "outgoing healing is not a Life stat")
        self.assertEqual(data.split_stat("CanonicalLifeDamage"), ("Life", "Damage"))
        self.assertEqual(data.split_stat("CanonicalIncHealing"), ("", "IncHealing"))
        self.assertEqual(data.split_stat("CanonicalShadowPipRating"), ("", "ShadowPipRating"))
        self.assertEqual(data.split_stat("CanonicalShadowDamage"), ("Shadow", "Damage"))


class TheLibrary(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        files = {
            "ObjectData/Hats/Hat-1.xml": item_file(101, "Hat-1", "Hat", [stat("CanonicalMaxHealth", 30)], req_list(level_req(5))),
            "ObjectData/Hats/Hat-2.xml": item_file(102, "Hat-2", "Hat", [stat("CanonicalMaxHealth", 60)], req_list(level_req(10))),
            "ObjectData/Wrong.xml": item_file(999, "Wrong", "Hat", []),
            "ObjectData/Other.xml": b"<Objects></Objects>",
            "TemplateManifest.xml": manifest_bytes([(1, "ObjectData/Other.xml"), (101, "ObjectData/Hats/Hat-1.xml"),
                                                    (102, "ObjectData/Hats/Hat-2.xml"), (103, "ObjectData/Wrong.xml"),
                                                    (104, "ObjectData/Missing.xml")]),
            "Locale/en-US/WizardEquipment.lang": lang_bytes({"Hat-1": "Cap of Vigor", "Hat-2": "Helm of Might"}),
        }
        with open(os.path.join(self.folder.name, "Root.wad"), "wb") as f:
            f.write(wad_bytes(files))
        self.cache = os.path.join(self.folder.name, "gear-cache.json")

    def test_items_are_found_by_template_id_and_named_in_english(self):
        library = data.GearLibrary(self.folder.name, self.cache)
        self.assertTrue(library.available())
        hat = library.item(102)
        self.assertEqual((hat.name, hat.slot, hat.stats, hat.file), ("Helm of Might", "Hat", {"MaxHealth": 61}, "ObjectData/Hats/Hat-2.xml"))
        self.assertEqual(library.item(101).name, "Cap of Vigor")
        self.assertIsNone(library.item(1), "a file that is not an object file is not an item")
        self.assertIsNone(library.item(103), "a file whose own id differs from the manifest's is not trusted")
        self.assertIsNone(library.item(104), "a manifest entry with no file")
        self.assertIsNone(library.item(55555), "an id the manifest does not list")
        library.close()

    def test_the_cache_is_used_and_dropped_when_the_game_updates(self):
        first = data.GearLibrary(self.folder.name, self.cache)
        first.item(102)
        first.item(55555)
        first.close()
        second = data.GearLibrary(self.folder.name, self.cache)
        second._root = lambda: self.fail("the archive was opened although the cache had the answer")
        self.assertEqual(second.item(102).name, "Helm of Might")
        self.assertIsNone(second.item(55555))
        with open(os.path.join(self.folder.name, "Root.wad"), "ab") as f:
            f.write(b"\0")  # a game update: the archive changed
        third = data.GearLibrary(self.folder.name, self.cache)
        self.assertEqual(third._items, {})
        self.assertEqual(third.item(101).name, "Cap of Vigor")
        third.close()

    def test_no_game_data_means_not_available(self):
        empty = tempfile.TemporaryDirectory()
        self.addCleanup(empty.cleanup)
        found = data.find_game_data
        data.find_game_data = lambda explicit=None: None
        self.addCleanup(setattr, data, "find_game_data", found)
        library = data.GearLibrary(empty.name)
        self.assertFalse(library.available())
        self.assertIsNone(library.item(101))


@unittest.skipUnless(data.find_game_data(), "the game is not installed on this machine")
class TheInstalledGame(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library = data.GearLibrary()

    @classmethod
    def tearDownClass(cls):
        cls.library.close()

    def test_an_item_whose_card_is_well_known(self):
        robe = self.library.item(819563)
        self.assertEqual((robe.name, robe.slot, robe.school), ("Hades' Armor of Mortality", "Robe", "Death"))
        self.assertEqual(robe.stats, {"MaxHealth": 480, "Death.Damage": 21, "PowerPip": 9, "Death.CriticalHit": 84,
                                      "All.ArmorPiercing": 5, "Healing": 9, "Death.Accuracy": 3})
        self.assertEqual(chooser.eligible(robe, 90, "Death"), (True, ""))
        self.assertFalse(chooser.eligible(robe, 89, "Death")[0])
        self.assertFalse(chooser.eligible(robe, 130, "Fire")[0])

    def test_items_whose_card_the_game_showed_in_the_backpack(self):
        # What the pointer showed over each of these on 2026-11-24 (.build/evidence/probe_gear-1.txt).
        shown = {77555: ("Martyr's Hat", {"Death.ReduceDamage": 2}), 4807: ("Martyr's Wraps", {"Death.FlatDamage": 2}),
                 77604: ("Helm of Nightmares", {"Death.ReduceDamage": 3, "Death.FlatDamage": 3}),
                 1475826: ("Wand of the Seven Schools", {"All.Accuracy": 5})}
        for template, (name, stats) in shown.items():
            item = self.library.item(template)
            self.assertEqual((item.name, item.stats), (name, stats))
        by_name = {}
        root = self.library._root()
        for file in ("Tier1/Hats", "Tier1/Rings", "Tier1/Athames", "Tier1/Shoes"):
            for name in root.files:
                if name.startswith(f"ObjectData/{file}/"):
                    item = self.library.load_file(name)
                    by_name.setdefault(item.name, item.stats)
        self.assertEqual(by_name["Sapphyra's Studded Helm"], {"MaxHealth": 35})
        self.assertEqual(by_name["Simple Opal Ring"], {"MaxHealth": 20})
        self.assertEqual(by_name["Flawed Opal Band"], {"MaxHealth": 10})
        self.assertEqual(by_name["Sturdy Blade"], {"MaxHealth": 20})
        self.assertEqual(by_name["Novice's Athame"], {"MaxMana": 18})
        self.assertEqual(by_name["Engraved Jade Ring"], {"MaxHealth": 18, "MaxMana": 14})
        self.assertEqual(by_name["Onyx Studded Boots"], {"MaxHealth": 14})

    def test_a_wand_with_a_pip_and_cards(self):
        staff = self.library.item(819698)
        self.assertEqual((staff.slot, staff.pips, staff.power_pips, staff.cards), ("Weapon", 1, 0, {"Wand-Storm-Zeus-L30": 5}))

    def test_a_sample_of_every_kind_of_item_reads(self):
        root = self.library._root()
        names = sorted(name for name in root.files if name.startswith("ObjectData/") and name.endswith(".xml"))[::97]
        slots, unknown = {}, 0
        for name in names:
            raw = root.read(name)
            if raw[:4] != b"BINd":
                continue
            item = data.parse_item(data.load_object(raw), file=name)
            slots[item.slot] = slots.get(item.slot, 0) + 1
            if item.slot in data.SLOTS:
                self.assertTrue(all(isinstance(value, int) and abs(value) < 5000 for value in item.stats.values()), (name, item.stats))
                unknown += chooser.meets(item.requirements, 200, "Death") is None
        self.assertGreater(sum(slots.get(slot, 0) for slot in data.SLOTS), 100)
        self.assertLess(unknown, 20, "requirements of gear are nearly always level and school")


# --- gear_chooser -------------------------------------------------------------------------------

def gear(name, slot="Hat", level=1, school=None, stats=None, pips=0, power_pips=0, cards=None, requirements="auto", template=0):
    if requirements == "auto":
        nodes = [{"kind": "level", "compare": ">=", "value": float(level), "not": False, "join": "AND"}]
        if school:
            nodes.append({"kind": "school", "school": school, "not": False, "join": "AND"})
        requirements = {"kind": "list", "not": False, "join": "AND", "items": nodes}
    return Item(template_id=template or abs(hash(name)) % 100000 + 1, object_name=name, name=name, slot=slot, school=school or "All",
                requirements=requirements, stats=dict(stats or {}), pips=pips, power_pips=power_pips, cards=dict(cards or {}))


class Requirements(unittest.TestCase):
    def test_level_and_school(self):
        hat = gear("Hat", level=10, school="Death")
        self.assertEqual(chooser.eligible(hat, 10, "Death"), (True, ""))
        self.assertEqual(chooser.eligible(hat, 9, "Death"), (False, "level >= 10, Death only"))
        self.assertFalse(chooser.eligible(hat, 10, "Fire")[0])
        self.assertEqual(chooser.required_level(hat.requirements), 10)

    def test_no_requirements_at_all(self):
        self.assertTrue(chooser.eligible(gear("Hat", requirements=None), 1, "Death")[0])

    def test_inverted_and_joined_requirements(self):
        not_fire = {"kind": "school", "school": "Fire", "not": True, "join": "AND"}
        self.assertTrue(chooser.meets(not_fire, 5, "Death"))
        self.assertFalse(chooser.meets(not_fire, 5, "Fire"))
        either = {"kind": "list", "not": False, "join": "AND", "items": [
            {"kind": "school", "school": "Fire", "not": False, "join": "AND"},
            {"kind": "school", "school": "Death", "not": False, "join": "OR"}]}
        self.assertTrue(chooser.meets(either, 5, "Death"))
        self.assertFalse(chooser.meets(either, 5, "Ice"))

    def test_what_cannot_be_checked_is_never_eligible(self):
        odd = {"kind": "list", "not": False, "join": "AND", "items": [{"kind": "unknown", "type": "0x387e3881", "not": False, "join": "AND"}]}
        self.assertIsNone(chooser.meets(odd, 50, "Death"))
        self.assertEqual(chooser.eligible(gear("Hat", requirements=odd), 50, "Death"), (False, "it has a requirement this cannot check"))
        strange = {"kind": "level", "compare": "?", "value": 5.0, "not": False, "join": "AND"}
        self.assertIsNone(chooser.meets(strange, 50, "Death"))
        self.assertFalse(chooser.eligible(gear("Hat"), 50, None)[0], "an unread school makes nothing eligible")

    def test_only_the_seven_gear_slots(self):
        for slot in ("Deck", "Pet", "Mount", ""):
            self.assertFalse(chooser.eligible(gear("Thing", slot=slot), 50, "Death")[0])


class Scoring(unittest.TestCase):
    def test_health_is_the_yardstick(self):
        self.assertEqual(chooser.score(gear("Hat", stats={"MaxHealth": 45}), "Death", 700)[0], 45)
        self.assertEqual(chooser.score(gear("Hat", stats={"MaxHealth": 45, "MaxMana": 10}), "Death", 700)[0], 48)

    def test_percent_stats_scale_with_the_wizards_health(self):
        low = chooser.score(gear("Hat", stats={"Death.Damage": 3}), "Death", 700)[0]
        high = chooser.score(gear("Hat", stats={"Death.Damage": 3}), "Death", 3000)[0]
        self.assertAlmostEqual(low, 3 * 3.0 * 7.0)
        self.assertAlmostEqual(high, 3 * 3.0 * 30.0)
        self.assertEqual(chooser.unit(120), 4.0, "a brand new wizard's percent stats are not worth nothing")

    def test_other_schools_stats_count_for_nothing(self):
        self.assertEqual(chooser.score(gear("Hat", stats={"Fire.Damage": 9, "Fire.Accuracy": 5, "Storm.CriticalHit": 40}), "Death", 700)[0], 0)
        self.assertGreater(chooser.score(gear("Hat", stats={"All.Damage": 2}), "Death", 700)[0], 0)
        own = chooser.score(gear("Hat", stats={"Death.ReduceDamage": 7}), "Death", 700)[0]
        other = chooser.score(gear("Hat", stats={"Fire.ReduceDamage": 7}), "Death", 700)[0]
        everything = chooser.score(gear("Hat", stats={"All.ReduceDamage": 7}), "Death", 700)[0]
        self.assertAlmostEqual(own, other)
        self.assertAlmostEqual(everything, own * 7, places=1)

    def test_pips_and_cards(self):
        points, parts = chooser.score(gear("Wand", slot="Weapon", pips=1, power_pips=1, cards={"Hit": 6, "Other": 6}), "Death", 1000)
        self.assertEqual(parts, {"pips": 80.0, "power pips": 120.0, "item cards": 0.8}, "item cards count for next to nothing")
        self.assertEqual(points, 200.8)
        choker = Owned(1, gear("Choker", slot="Amulet", cards={"Troll": 1}))
        self.assertEqual(chooser.score(choker.item, "Death", 1000)[0], 0.2)
        self.assertEqual([s.new.owned.gid for s in chooser.plan([choker], 10, "Death", 700).swaps], [1],
                         "an item that only gives a card goes into an empty slot")
        plain = Owned(2, gear("Plain Amulet", slot="Amulet"), True)
        many = Owned(3, gear("Card Amulet", slot="Amulet", cards={"A": 9, "B": 9}))
        self.assertEqual(chooser.plan([plain, many], 10, "Death", 700).swaps, [], "but cards alone never take anything off")
        health = Owned(4, gear("Health Amulet", slot="Amulet", stats={"MaxHealth": 1}))
        self.assertEqual([s.new.owned.gid for s in chooser.plan([choker, health], 10, "Death", 700).swaps], [4],
                         "and one point of health goes before any card")

    def test_a_negative_stat_counts_against_the_item(self):
        self.assertLess(chooser.score(gear("Hat", stats={"MaxHealth": 10, "Death.Damage": -5}), "Death", 700)[0], 0)

    def test_describe_stats(self):
        hat = gear("Hat", stats={"MaxHealth": 45, "Death.Damage": 3, "All.ReduceDamage": 2, "PowerPip": 5, "All.Block": 12}, pips=1, cards={"Hit": 5})
        self.assertEqual(chooser.describe_stats(hat), "+45 health, +3% Death damage, +2% resist, +5% power pip chance, +12 block, 1 pip, 5 item cards")
        self.assertEqual(chooser.describe_stats(gear("Hat")), "no stats")


class Totals(unittest.TestCase):
    def test_worth_uses_the_same_rates_as_the_items(self):
        self.assertEqual(chooser.totals_worth({"health": 700, "mana": 100, "damage": 4.0}, 700), 700 + 30 + 4 * 3.0 * 7)
        self.assertEqual(chooser.totals_worth({}, 700), 0)

    def test_judge(self):
        before = {"health": 700, "damage": 0.0, "flatDamage": 2.0}
        self.assertEqual(chooser.judge(before, dict(before, health=735), True), ("better", 35.0))
        self.assertEqual(chooser.judge(before, dict(before, health=900, flatDamage=0.0), True), ("worse", 170.0),
                         "less damage is worse whatever the health gained")
        self.assertEqual(chooser.judge(before, dict(before, health=600, damage=1.0), True), ("better", -79.0),
                         "and more damage is better whatever the health lost")
        self.assertEqual(chooser.judge(before, dict(before, health=690), True), ("worse", -10.0))
        self.assertEqual(chooser.judge(before, dict(before), True), ("no gain", 0.0))
        self.assertEqual(chooser.judge(before, dict(before), False), ("same", 0.0))
        self.assertEqual(chooser.judge({}, dict(before), True), ("unread", 0.0))
        self.assertEqual(chooser.judge(before, {"damage": 3.0}, True), ("unread", 0.0))

    def test_changes_are_worded_for_the_wizards_school(self):
        before = {"health": 702, "damage": 12.0, "resist": 1.4, "accuracy": 5.0}
        after = {"health": 737, "damage": 18.0, "resist": 1.4, "accuracy": 5.0}
        self.assertEqual(chooser.totals_changes(before, after, "Fire"), ["Health 702 \u2192 737", "Fire damage 12% \u2192 18%"])
        self.assertEqual(chooser.totals_changes(before, before, "Fire"), [])

    def test_measurable(self):
        self.assertTrue(chooser.measurable(gear("Hat", stats={"MaxHealth": 5}), "Fire"))
        self.assertTrue(chooser.measurable(gear("Hat", stats={"Fire.Damage": 2}), "Fire"))
        self.assertTrue(chooser.measurable(gear("Hat", stats={"Death.ReduceDamage": 2}), "Fire"))
        self.assertFalse(chooser.measurable(gear("Hat", stats={"Death.Damage": 2}), "Fire"), "another school's damage moves nothing of his")
        self.assertFalse(chooser.measurable(gear("Amulet", slot="Amulet", cards={"Troll": 1}), "Fire"))
        self.assertFalse(chooser.measurable(gear("Wand", slot="Weapon", pips=1), "Fire"))


class Planning(unittest.TestCase):
    def plan(self, owned, level=10, school="Death", health=700):
        return chooser.plan(owned, level, school, health)

    def test_a_clearly_better_item_replaces_the_worn_one(self):
        worn = Owned(1, gear("Old Hat", stats={"MaxHealth": 20}), True)
        better = Owned(2, gear("New Hat", level=10, stats={"MaxHealth": 60}))
        found = self.plan([worn, better])
        self.assertEqual([(s.slot, s.new.owned.gid, s.old.owned.gid, s.gain) for s in found.swaps], [("Hat", 2, 1, 40.0)])
        self.assertEqual(chooser.describe(found), "Hat: New Hat (+60 health) over Old Hat (+20 health)")

    def test_nothing_changes_for_a_gain_inside_the_margin(self):
        worn = Owned(1, gear("Old Hat", stats={"MaxHealth": 60}), True)
        same = Owned(2, gear("Twin Hat", stats={"MaxHealth": 60}))
        hair_better = Owned(3, gear("Hair Better", stats={"MaxHealth": 61}))
        self.assertEqual(self.plan([worn, same]).swaps, [])
        self.assertEqual(self.plan([worn, same, hair_better]).swaps, [], "one point on sixty is under the two percent margin")
        self.assertEqual(chooser.describe(self.plan([worn, same])), "Best gear is already on")

    def test_too_high_a_level_or_another_school_is_passed_over(self):
        worn = Owned(1, gear("Old Hat", stats={"MaxHealth": 20}), True)
        too_high = Owned(2, gear("Level 15 Hat", level=15, stats={"MaxHealth": 200}))
        wrong_school = Owned(3, gear("Fire Hat", school="Fire", stats={"MaxHealth": 150}))
        fine = Owned(4, gear("Fine Hat", level=8, school="Death", stats={"MaxHealth": 40}))
        found = self.plan([worn, too_high, wrong_school, fine])
        self.assertEqual([s.new.owned.gid for s in found.swaps], [4])
        table = {r.owned.gid: (r.eligible, r.why) for r in found.slots["Hat"]}
        self.assertEqual(table[2], (False, "level >= 15"))
        self.assertEqual(table[3], (False, "level >= 1, Fire only"))
        self.assertEqual([s.new.owned.gid for s in self.plan([worn, too_high, wrong_school, fine], level=15).swaps], [2])

    def test_the_choice_follows_the_wizards_own_school(self):
        worn = Owned(1, gear("Plain Hat", stats={"MaxHealth": 20}), True)
        death = Owned(2, gear("Death Hat", level=5, school="Death", stats={"MaxHealth": 90, "Death.Damage": 5}))
        fire = Owned(3, gear("Fire Hat", level=5, school="Fire", stats={"MaxHealth": 40, "Fire.Damage": 3}))
        anyone = Owned(4, gear("Deathly Hat For Anyone", stats={"MaxHealth": 30, "Death.Damage": 4}))
        owned = [worn, death, fire, anyone]
        self.assertEqual([s.new.owned.item.name for s in self.plan(owned, school="Fire").swaps], ["Fire Hat"])
        self.assertEqual([s.new.owned.item.name for s in self.plan(owned, school="Death").swaps], ["Death Hat"])
        for_fire = {r.owned.item.name: r for r in self.plan(owned, school="Fire").slots["Hat"]}
        self.assertEqual((for_fire["Death Hat"].eligible, for_fire["Death Hat"].why), (False, "level >= 5, Death only"))
        self.assertEqual(for_fire["Deathly Hat For Anyone"].score, 30, "Death damage is worth nothing to a Fire wizard")
        self.assertEqual([s.new.owned.item.name for s in self.plan(owned, school="Ice").swaps], ["Deathly Hat For Anyone"],
                         "an Ice wizard may wear neither school hat, so the open one wins on its health alone")

    def test_every_school_gets_its_own_schools_gear(self):
        from gear_data import SCHOOLS
        worn = Owned(1, gear("Plain Hat", stats={"MaxHealth": 20}), True)
        hats = [Owned(10 + index, gear(f"{school} Hat", level=5, school=school, stats={f"{school}.Damage": 3, "MaxHealth": 10}))
                for index, school in enumerate(SCHOOLS)]
        open_hats = [Owned(30 + index, gear(f"Open {school} Damage Hat", stats={f"{school}.FlatDamage": 2}))
                     for index, school in enumerate(SCHOOLS)]
        self.assertEqual(len(SCHOOLS), 7)
        for school in SCHOOLS:
            found = self.plan([worn] + hats + open_hats, school=school)
            self.assertEqual([s.new.owned.item.name for s in found.swaps], [f"{school} Hat"], school)
            table = {r.owned.item.name: r for r in found.slots["Hat"]}
            for other in SCHOOLS:
                if other != school:
                    self.assertFalse(table[f"{other} Hat"].eligible, (school, other))
                    self.assertEqual(table[f"Open {other} Damage Hat"].damage, 0, "another school's damage is no damage to him")
            self.assertGreater(table[f"Open {school} Damage Hat"].damage, 0)

    def test_a_life_wizard_values_outgoing_healing(self):
        healer = gear("Healer's Ring", slot="Ring", stats={"Healing": 5})
        self.assertGreater(chooser.score(healer, "Life", 700)[0], 4 * chooser.score(healer, "Death", 700)[0])

    def test_an_empty_slot_is_filled(self):
        ring = Owned(5, gear("Ring", slot="Ring", stats={"MaxHealth": 12}))
        useless = Owned(6, gear("Plain Ring", slot="Ring"))
        found = self.plan([ring, useless])
        self.assertEqual([(s.slot, s.new.owned.gid, s.old) for s in found.swaps], [("Ring", 5, None)])
        self.assertEqual(self.plan([useless]).swaps, [], "an item worth nothing is not put on for the sake of it")

    def test_each_slot_is_decided_on_its_own_and_decks_are_left_alone(self):
        owned = [Owned(1, gear("Hat A", stats={"MaxHealth": 10}), True), Owned(2, gear("Hat B", stats={"MaxHealth": 50})),
                 Owned(3, gear("Robe A", slot="Robe", stats={"MaxHealth": 90}), True), Owned(4, gear("Robe B", slot="Robe", stats={"MaxHealth": 40})),
                 Owned(5, gear("Deck A", slot="Deck"), True), Owned(6, gear("Deck B", slot="Deck", stats={"MaxHealth": 500})),
                 Owned(7, gear("Pet", slot="Pet", stats={"MaxHealth": 500}))]
        found = self.plan(owned)
        self.assertEqual([(s.slot, s.new.owned.gid) for s in found.swaps], [("Hat", 2)])
        self.assertEqual(sorted(found.slots), ["Hat", "Robe"])

    def test_a_worn_item_this_cannot_check_is_still_compared_by_its_stats(self):
        odd = {"kind": "unknown", "type": "0x1", "not": False, "join": "AND"}
        worn = Owned(1, gear("Odd Hat", requirements=odd, stats={"MaxHealth": 80}), True)
        weaker = Owned(2, gear("Weaker Hat", stats={"MaxHealth": 50}))
        stronger = Owned(3, gear("Stronger Hat", stats={"MaxHealth": 120}))
        self.assertEqual(self.plan([worn, weaker]).swaps, [])
        self.assertEqual([s.new.owned.gid for s in self.plan([worn, weaker, stronger]).swaps], [3])

    def test_damage_goes_over_health_for_sure(self):
        worn = Owned(1, gear("Health Hat", stats={"MaxHealth": 400}), True)
        damage = Owned(2, gear("Damage Hat", school="Death", stats={"Death.FlatDamage": 1}))
        found = self.plan([worn, damage], health=700)
        self.assertEqual([(s.new.owned.gid, s.damage_gain > 0, s.gain < 0) for s in found.swaps], [(2, True, True)],
                         "one point of damage wins over any amount of health")
        self.assertEqual(self.plan([Owned(1, damage.item, True), Owned(2, worn.item)], health=700).swaps, [],
                         "and no amount of health takes a damage item off")
        all_schools = Owned(3, gear("All Damage Hat", stats={"All.Damage": 1}))
        other = Owned(4, gear("Fire Damage Hat", stats={"Fire.Damage": 30, "MaxHealth": 5}))
        self.assertEqual([s.new.owned.gid for s in self.plan([worn, all_schools, other], health=700).swaps], [3],
                         "damage for all schools counts; another school's damage does not")

    def test_between_items_with_the_same_damage_the_rest_decides(self):
        worn = Owned(1, gear("Hat A", stats={"Death.FlatDamage": 2, "MaxHealth": 10}), True)
        more_health = Owned(2, gear("Hat B", stats={"Death.FlatDamage": 2, "MaxHealth": 40}))
        hair_more = Owned(3, gear("Hat C", stats={"Death.FlatDamage": 2, "MaxHealth": 10, "MaxMana": 1}))
        self.assertEqual([s.new.owned.gid for s in self.plan([worn, more_health]).swaps], [2])
        self.assertEqual(self.plan([worn, hair_more]).swaps, [], "inside the margin nothing changes")

    def test_the_users_own_example(self):
        # 2026-11-24: the test wizard (Death, level 10, 702 health). The helm with damage is the one to wear.
        worn = Owned(1, gear("Martyr's Hat", stats={"Death.ReduceDamage": 2}), True)
        health = Owned(2, gear("Sapphyra's Studded Helm", level=5, stats={"MaxHealth": 35}))
        nightmares = Owned(3, gear("Helm of Nightmares", level=10, school="Death", stats={"Death.ReduceDamage": 3, "Death.FlatDamage": 3}))
        found = self.plan([worn, health, nightmares], level=10, school="Death", health=702)
        self.assertEqual([s.new.owned.item.name for s in found.swaps], ["Helm of Nightmares"])
        cloak = Owned(4, gear("Onyx Studded Cloak", slot="Robe", level=5, school="Death", stats={"MaxHealth": 44}))
        raiment = Owned(5, gear("Martyr's Raiment", slot="Robe", stats={"Death.FlatDamage": 2}))
        self.assertEqual([s.new.owned.item.name for s in self.plan([cloak, raiment], level=10, school="Death", health=702).swaps],
                         ["Martyr's Raiment"], "into an empty slot too, the damage robe goes before the health robe")
        self.assertEqual([s.new.owned.item.name for s in self.plan([worn, health, nightmares], level=9, health=702).swaps],
                         ["Sapphyra's Studded Helm"], "one level short of the damage helm, the health helm is the best he may wear")
        self.assertEqual([s.new.owned.item.name for s in self.plan([worn, health, nightmares], school="Fire", health=702).swaps],
                         ["Sapphyra's Studded Helm"], "and a Fire wizard may not wear the Death helm at all")

    def test_the_plan_as_json_lists_every_candidate(self):
        found = self.plan([Owned(1, gear("Old Hat", stats={"MaxHealth": 20}), True), Owned(2, gear("Level 30 Hat", level=30, stats={"MaxHealth": 99}))])
        body = chooser.plan_json(found)
        self.assertEqual(body["swaps"], [])
        self.assertEqual([(row["name"], row["worn"], row["eligible"]) for row in body["slots"]["Hat"]],
                         [("Level 30 Hat", False, False), ("Old Hat", True, True)])


# --- auto_equip ---------------------------------------------------------------------------------

class FakeLibrary:
    def __init__(self, items):
        self.items = items

    def available(self):
        return True

    def item(self, template):
        return self.items.get(template)

    def save_cache(self):
        pass


class FakeGame:
    """A backpack: per slot a list of rows (gids, eight to a page) in the order the tab shows them."""

    def __init__(self, things, level=10, school="Death", health=700):
        self.things = {gid: dict(entry) for gid, entry in things.items()}   # gid -> {"item", "worn"}
        self.level_, self.school_, self.health_ = level, school, health
        self.order = {}
        for gid, entry in self.things.items():
            self.order.setdefault(entry["item"].slot, []).append(gid)
        self.open, self.tab, self.page_index, self.selected = False, None, 0, None
        self.is_free, self.mobs, self.box, self.opens_ok, self.refuses = True, False, False, True, set()
        self.log, self.zone_ = [], "WizardCity/WC_Hub"
        self.unreadable = False
        self.names_shown = True
        self.frozen_totals = None      # the game's totals never move
        self.totals_unreadable = False
        self.hidden_cost = {}          # gid -> health the game takes off while it is worn, unknown to the data files

    def worn(self, slot):
        return next((gid for gid, e in self.things.items() if e["worn"] and e["item"].slot == slot), None)

    async def free(self):
        return self.is_free

    async def idle_in_world(self):
        return self.is_free

    async def zone(self):
        return self.zone_

    async def level(self):
        return self.level_

    async def max_health(self):
        return self.health_

    async def school(self):
        return 78318724, self.school_

    async def raw_items(self):
        if self.unreadable:
            return None
        return [{"gid": gid, "template": e["item"].template_id, "worn": e["worn"]} for gid, e in self.things.items()]

    async def mobs_near(self, _distance):
        return self.mobs

    async def wizard_stats(self):
        if self.totals_unreadable:
            return {}
        if self.frozen_totals is not None:
            return dict(self.frozen_totals)
        totals = {"health": 600, "mana": 100, "damage": 0.0, "flatDamage": 0.0, "resist": 0.0}
        for gid, entry in self.things.items():
            if not entry["worn"]:
                continue
            totals["health"] -= self.hidden_cost.get(gid, 0)
            for key, value in entry["item"].stats.items():
                school, _, stat = key.rpartition(".")
                if stat == "MaxHealth":
                    totals["health"] += value
                elif stat == "MaxMana":
                    totals["mana"] += value
                elif stat == "Damage" and school in (self.school_, "All"):
                    totals["damage"] += value
                elif stat == "FlatDamage" and school in (self.school_, "All"):
                    totals["flatDamage"] += value
                elif stat == "ReduceDamage":
                    totals["resist"] += value if school == "All" else round(value / 7, 1)
        return totals

    async def message_box(self):
        return self.box

    async def prepare(self):
        return []

    async def backpack_open(self):
        return self.open

    async def book_open(self):
        return self.open

    async def open_backpack(self):
        self.log.append("open")
        self.open = self.opens_ok
        return self.open

    async def close_backpack(self):
        if self.open:
            self.log.append("close")
        self.open = False
        return True

    async def show_slot(self, slot):
        self.log.append(f"tab {slot}")
        self.tab, self.page_index, self.selected = slot, 0, None
        return True

    def _shown(self):
        rows = self.order.get(self.tab, [])
        return rows[self.page_index * 8:self.page_index * 8 + 8]

    async def first_page(self):
        self.page_index = 0

    async def next_page(self):
        if (self.page_index + 1) * 8 < len(self.order.get(self.tab, [])):
            self.page_index += 1
            self.selected = None
            return True
        return False

    async def rows(self):
        if not self.names_shown:
            return [{"row": row, "texts": [], "worn": False} for row in range(8)]
        return [{"row": row, "texts": [f"<center>{self.things[gid]['item'].name}</center>"], "worn": self.things[gid]["worn"]}
                for row, gid in enumerate(self._shown())]

    async def select_row(self, row):
        shown = self._shown()
        self.selected = shown[row] if row < len(shown) else None

    async def equip_ready(self):
        return self.selected is not None

    async def press_equip(self):
        gid = self.selected
        self.log.append(f"equip {gid}")
        if gid is None or gid in self.refuses:
            return
        entry = self.things[gid]
        if entry["worn"]:
            entry["worn"] = False
            return
        for other in self.things.values():
            if other["worn"] and other["item"].slot == entry["item"].slot:
                other["worn"] = False
        entry["worn"] = True


class Visits(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.state, self.flags = {}, {"autoEquip": True, "autoEquipDryRun": False}
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        auto_equip.configure(emit=lambda kind, **body: self.events.append((kind, body)), state=self.state, flags=self.flags,
                             run_dir=self.folder.name)
        self.clock = [1000.0]

        async def no_sleep(_seconds):
            self.clock[0] += 0.01

        self.addCleanup(setattr, auto_equip, "_sleep", auto_equip._sleep)
        self.addCleanup(setattr, auto_equip, "_now", auto_equip._now)
        auto_equip._sleep = no_sleep
        auto_equip._now = lambda: self.clock[0]

    def game(self, *entries, **settings):
        """entries: (gid, item, worn). Rows of a tab are in the order given."""
        things = {gid: {"item": item, "worn": worn} for gid, item, worn in entries}
        auto_equip._run["library"] = FakeLibrary({item.template_id: item for _gid, item, _worn in entries})
        return FakeGame(things, **settings)

    def step(self, game):
        return asyncio.run(auto_equip._step(game))

    def kinds(self):
        return [kind for kind, _body in self.events]

    def last(self, kind):
        return next(body for name, body in reversed(self.events) if name == kind)

    def hats(self):
        return [(1, gear("Old Hat", stats={"MaxHealth": 20}, template=11), True),
                (2, gear("Plain Hat", stats={"MaxHealth": 5}, template=12), False),
                (3, gear("New Hat", level=10, stats={"MaxHealth": 60}, template=13), False)]

    def test_the_better_hat_is_put_on_and_checked_in_memory(self):
        game = self.game(*self.hats())
        self.assertTrue(self.step(game))
        self.assertEqual(game.worn("Hat"), 3)
        self.assertFalse(game.open, "the backpack is closed again")
        self.assertIsNone(self.state["side_task"])
        done = self.last("auto_equip_done")
        self.assertTrue(done["complete"])
        self.assertEqual(done["equipped"], ["New Hat"])
        self.assertEqual(auto_equip.status()["autoEquipNote"], "Equipped New Hat: Health 620 \u2192 660")
        self.assertEqual(self.last("gear_equipped")["replaced"], "Old Hat")
        self.assertEqual([line for line in game.log if line.startswith("equip")], ["equip 3"], "only the named row is pressed")
        self.assertEqual(game.log, ["open", "tab Hat", "equip 3", "close"])

    def test_no_row_with_the_items_name_means_nothing_is_pressed(self):
        game = self.game(*self.hats())
        game.order["Hat"] = [1, 2]          # the page does not list the new hat
        self.assertTrue(self.step(game))
        self.assertEqual([line for line in game.log if line.startswith("equip")], [])
        self.assertEqual(game.worn("Hat"), 1)
        self.assertEqual(self.last("auto_equip_done")["why"], "no row on the Hat tab is named New Hat")
        self.assertEqual(self.last("gear_rows_seen")["rows"][0], [0, 0, ["<center>Old Hat</center>"], True])

    def test_two_rows_with_the_same_name_are_told_apart_by_what_memory_says(self):
        twin = gear("New Hat", level=10, stats={"MaxHealth": 31}, template=14)
        game = self.game(self.hats()[0], (4, twin, False), self.hats()[2])
        self.assertTrue(self.step(game))
        self.assertEqual(game.worn("Hat"), 3)
        self.assertEqual([line for line in game.log if line.startswith("equip")], ["equip 4", "equip 3"])

    def test_the_worn_copy_of_two_alike_items_is_never_pressed(self):
        # Pressing Equip on the worn item's row would take it off.
        old, plain_hat, new = self.hats()
        worn_twin = (5, gear("New Hat", level=10, stats={"MaxHealth": 10}, template=15), True)
        game = self.game(worn_twin, (1, old[1], False), plain_hat, new)
        self.assertTrue(self.step(game))
        self.assertEqual(game.worn("Hat"), 3)
        self.assertEqual([line for line in game.log if line.startswith("equip")], ["equip 3"])

    def test_the_totals_before_and_after_are_saved_and_shown(self):
        damage = gear("Reaper Hat", level=10, school="Death", stats={"MaxHealth": 30, "Death.Damage": 4}, template=21)
        game = self.game(self.hats()[0], (7, damage, False))
        self.assertTrue(self.step(game))
        self.assertEqual(game.worn("Hat"), 7)
        stats = self.last("gear_stats")
        self.assertEqual((stats["verdict"], stats["damageBefore"], stats["damageAfter"]), ("better", 0.0, 4.0))
        self.assertEqual(stats["changes"], ["Health 620 \u2192 630", "Death damage 0% \u2192 4%"])
        self.assertEqual((stats["before"]["health"], stats["after"]["health"]), (620, 630))
        done = self.last("auto_equip_done")
        self.assertEqual((done["damageBefore"], done["damageAfter"]), (0.0, 4.0))
        self.assertEqual(done["changes"], ["Health 620 \u2192 630", "Death damage 0% \u2192 4%"])
        self.assertEqual(auto_equip.status()["autoEquipNote"], "Equipped Reaper Hat: Health 620 \u2192 630, Death damage 0% \u2192 4%")
        import json
        with open(os.path.join(self.folder.name, auto_equip.RECORD_FILE), encoding="utf-8") as f:
            record = json.load(f)
        self.assertEqual((record["damageBefore"], record["damageAfter"]), (0.0, 4.0))

    def test_a_swap_the_games_totals_do_not_bear_out_is_undone_and_not_offered_again(self):
        game = self.game(*self.hats())
        game.hidden_cost = {3: 100}     # the new hat costs health the data files know nothing of
        self.assertTrue(self.step(game))
        self.assertEqual(game.worn("Hat"), 1, "the old hat is back on")
        undone = self.last("gear_undone")
        self.assertEqual((undone["item"], undone["verdict"], undone["restored"]), ("New Hat", "worse", True))
        self.assertEqual(undone["changes"], ["Health 620 \u2192 560"])
        self.assertIn("Took off again (the game showed no gain): New Hat", auto_equip.status()["autoEquipNote"])
        game.log.clear()
        for _ in range(3):
            self.clock[0] += auto_equip.RETRY_AFTER + 1
            self.assertFalse(self.step(game))
        self.assertEqual(game.log, [], "the rejected hat is not tried again")
        self.assertEqual(game.worn("Hat"), 1)

    def test_totals_that_do_not_move_mean_no_gain_and_the_swap_is_undone(self):
        game = self.game(*self.hats())
        game.frozen_totals = {"health": 620, "mana": 100, "damage": 0.0}
        self.assertTrue(self.step(game))
        self.assertEqual(game.worn("Hat"), 1)
        self.assertEqual(self.last("gear_undone")["verdict"], "no gain")

    def test_totals_that_follow_a_moment_later_are_waited_for(self):
        game = self.game(*self.hats())
        real, calls = game.wizard_stats, [0]

        async def late():
            calls[0] += 1
            totals = await real()
            if calls[0] < 8 and game.worn("Hat") == 3:
                totals["health"] = 620   # the old total, for a few reads after the swap
            return totals

        game.wizard_stats = late
        self.assertTrue(self.step(game))
        self.assertEqual(game.worn("Hat"), 3)
        self.assertEqual(self.last("gear_stats")["verdict"], "better")

    def test_an_item_that_only_gives_a_pip_needs_no_gain_in_the_totals(self):
        wand = gear("Pip Wand", slot="Weapon", pips=1, template=31)
        game = self.game((9, wand, False))
        self.assertTrue(self.step(game))
        self.assertEqual(game.worn("Weapon"), 9)
        self.assertEqual(self.last("gear_stats")["verdict"], "same")

    def test_unreadable_totals_do_not_undo_a_swap_memory_confirmed(self):
        game = self.game(*self.hats())
        game.totals_unreadable = True
        self.assertTrue(self.step(game))
        self.assertEqual(game.worn("Hat"), 3)
        self.assertEqual(self.last("gear_stats")["verdict"], "unread")
        self.assertEqual(auto_equip.status()["autoEquipNote"], "Equipped New Hat")

    def test_a_worse_item_in_an_empty_slot_is_taken_off_again(self):
        ring = gear("Cursed Ring", slot="Ring", stats={"MaxHealth": 12}, template=41)
        game = self.game((8, ring, False))
        game.hidden_cost = {8: 50}
        self.assertTrue(self.step(game))
        self.assertIsNone(game.worn("Ring"))
        self.assertTrue(self.last("gear_undone")["restored"])

    def test_rows_that_show_no_text_are_tried_one_by_one(self):
        game = self.game(*self.hats())
        game.names_shown = False
        self.assertTrue(self.step(game))
        self.assertEqual(game.worn("Hat"), 3)
        # The worn hat's row came first: pressing Equip there took it off, and the search went on.
        self.assertEqual([line for line in game.log if line.startswith("equip")], ["equip 1", "equip 2", "equip 3"])

    def test_rows_with_no_text_and_an_item_the_game_refuses_end_with_the_old_hat_back_on(self):
        game = self.game(*self.hats())
        game.names_shown, game.refuses = False, {3}
        self.assertTrue(self.step(game))
        self.assertEqual(game.worn("Hat"), 1)
        self.assertTrue(self.last("gear_equip_failed")["restored"])

    def test_name_match(self):
        self.assertEqual(auto_equip.plain("<center>Cap  of\nVigor</center>"), "cap of vigor")
        self.assertEqual(auto_equip.name_match(["<center>Cap of Vigor</center>", "Lvl 5+"], "Cap of Vigor"), 2)
        self.assertEqual(auto_equip.name_match(["Cap of Vigor (Equipped)"], "Cap of Vigor"), 1)
        self.assertEqual(auto_equip.name_match(["Cap of Vigour"], "Cap of Vigor"), 0)
        self.assertEqual(auto_equip.name_match([], "Cap of Vigor"), 0)
        self.assertEqual(auto_equip.name_match(["anything"], ""), 0)

    def test_afterwards_nothing_more_happens_until_something_changes(self):
        game = self.game(*self.hats())
        self.step(game)
        game.log.clear()
        self.assertFalse(self.step(game))   # plans afresh (the worn item changed): nothing better
        self.assertFalse(self.step(game))   # settled: not even planned
        self.assertEqual(game.log, [])
        self.assertEqual(self.kinds().count("gear_plan"), 2)
        self.assertEqual(auto_equip.status()["autoEquipNote"], "Best gear is already on")
        game.level_ = 11                     # a level gained: look again
        self.step(game)
        self.assertEqual(self.kinds().count("gear_plan"), 3)

    def test_a_dry_run_reports_and_never_opens_the_backpack(self):
        self.flags["autoEquipDryRun"] = True
        game = self.game(*self.hats())
        self.assertFalse(self.step(game))
        self.assertEqual(game.log, [])
        self.assertEqual(game.worn("Hat"), 1)
        self.assertEqual([swap["equip"] for swap in self.last("auto_equip_would")["swaps"]], ["New Hat"])
        self.assertEqual(auto_equip.status()["autoEquipNote"], "Dry run: would equip Hat: New Hat (+60 health) over Old Hat (+20 health)")
        self.assertFalse(self.step(game))
        self.assertEqual(self.kinds().count("auto_equip_would"), 1, "said once per backpack state")
        self.assertTrue(os.path.exists(os.path.join(self.folder.name, auto_equip.RECORD_FILE)))

    def test_switching_the_dry_run_off_acts_on_the_plan_it_reported(self):
        self.flags["autoEquipDryRun"] = True
        game = self.game(*self.hats())
        self.assertFalse(self.step(game))
        self.assertFalse(self.step(game))
        self.flags["autoEquipDryRun"] = False
        self.assertTrue(self.step(game))
        self.assertEqual(game.worn("Hat"), 3)

    def test_off_means_off(self):
        self.flags["autoEquip"] = False
        game = self.game(*self.hats())
        self.assertFalse(asyncio.run(auto_equip.step(game)))
        self.assertEqual((game.log, self.events), ([], []))

    def test_nothing_is_pressed_in_a_duel_or_with_a_mob_close_by(self):
        game = self.game(*self.hats())
        game.is_free = False
        self.assertFalse(self.step(game))
        self.assertEqual(self.events, [])
        game.is_free, game.mobs = True, True
        self.assertFalse(self.step(game))
        self.assertEqual(game.log, [])
        self.assertIn("waiting for a spot with no monsters", auto_equip.status()["autoEquipNote"])
        game.mobs = False
        self.assertTrue(self.step(game))
        self.assertEqual(game.worn("Hat"), 3)

    def test_the_players_own_open_backpack_is_left_alone(self):
        game = self.game(*self.hats())
        game.open = True
        self.assertFalse(self.step(game))
        self.assertTrue(game.open)
        self.assertEqual(game.log, [])

    def test_another_side_task_has_the_floor(self):
        game = self.game(*self.hats())
        self.state["side_task"] = "deck update"
        self.assertFalse(self.step(game))
        self.assertEqual((game.log, self.events), ([], []))

    def test_krokotopia_gets_auto_equip_too(self):
        # The user, 2026-11-26: questing keeps going past Wizard City, and auto equip with it.
        game = self.game(*self.hats())
        game.zone_ = "Krokotopia/KT_Hub"
        self.assertTrue(self.step(game))
        self.assertEqual(game.worn("Hat"), 3)
        self.assertEqual(game.log, ["open", "tab Hat", "equip 3", "close"])

    def test_between_zones_nothing_happens(self):
        game = self.game(*self.hats())
        game.zone_ = None
        self.assertFalse(self.step(game))
        self.assertEqual(self.events, [])

    def test_several_slots_in_one_visit_and_a_second_page(self):
        rings = [(100 + i, gear(f"Ring {i}", slot="Ring", stats={"MaxHealth": i}, template=200 + i), i == 0) for i in range(11)]
        game = self.game(*self.hats(), *rings)
        self.assertTrue(self.step(game))
        self.assertEqual((game.worn("Hat"), game.worn("Ring")), (3, 110))
        self.assertEqual(game.log.count("open"), 1)
        self.assertEqual(self.last("gear_equipped")["page"], 1)
        self.assertEqual(self.last("gear_equipped")["row"], 2)

    def test_an_item_the_game_refuses_leaves_the_old_one_on(self):
        game = self.game(*self.hats())
        game.refuses = {3}
        self.assertTrue(self.step(game))
        self.assertEqual(game.worn("Hat"), 1, "the hat worn before is back on")
        failed = self.last("gear_equip_failed")
        self.assertEqual((failed["item"], failed["restored"]), ("New Hat", True))
        done = self.last("auto_equip_done")
        self.assertFalse(done["complete"])
        self.assertIn("could not be put on", auto_equip.status()["autoEquipNote"])
        game.log.clear()
        self.assertFalse(self.step(game), "not tried again straight away")
        self.assertEqual(game.log, [])

    def test_a_failed_plan_is_tried_three_times_and_then_left(self):
        game = self.game(*self.hats())
        game.refuses = {3}
        visits = 0
        for _ in range(8):
            self.clock[0] += auto_equip.RETRY_AFTER + 1
            visits += bool(self.step(game))
        self.assertEqual(visits, auto_equip.MAX_FAILURES)
        self.assertEqual(game.worn("Hat"), 1)

    def test_a_backpack_that_does_not_open(self):
        game = self.game(*self.hats())
        game.opens_ok, game.box = False, True
        self.assertTrue(self.step(game))
        self.assertEqual(self.last("auto_equip_done")["why"], "the backpack did not open while a message box is on screen")
        self.assertEqual(game.worn("Hat"), 1)
        self.assertIsNone(self.state["side_task"])

    def test_items_that_cannot_be_read_wait(self):
        game = self.game(*self.hats())
        game.unreadable = True
        self.assertFalse(self.step(game))
        self.assertEqual(self.kinds(), ["auto_equip_no_items"])
        self.assertFalse(self.step(game))
        self.assertEqual(self.kinds(), ["auto_equip_no_items"], "said once")

    def test_an_unreadable_school_turns_it_off(self):
        game = self.game(*self.hats(), school=None)
        self.assertFalse(self.step(game))
        self.assertEqual(self.kinds(), ["auto_equip_unknown_school"])
        self.assertEqual(game.log, [])

    def test_a_visit_cut_short_still_closes_the_backpack_and_clears_the_mark(self):
        game = self.game(*self.hats())

        async def stuck(_row):
            await asyncio.sleep(3600)

        game.select_row = stuck
        self.addCleanup(setattr, auto_equip, "VISIT_SECONDS", auto_equip.VISIT_SECONDS)
        auto_equip.VISIT_SECONDS = 0.05
        self.assertTrue(self.step(game))
        self.assertFalse(game.open)
        self.assertIsNone(self.state["side_task"])
        self.assertEqual(self.last("auto_equip_done")["why"], "the visit took too long")

    def test_step_never_raises(self):
        game = self.game(*self.hats())

        async def broken():
            raise RuntimeError("memory read failed")

        game.level = broken
        client = object()
        original = auto_equip.Game
        self.addCleanup(setattr, auto_equip, "Game", original)
        auto_equip.Game = lambda _client: game
        self.assertFalse(asyncio.run(auto_equip.step(client)))
        self.assertEqual(self.kinds(), ["auto_equip_error"])

    def test_signature(self):
        raw = [{"gid": 1, "template": 11, "worn": True}, {"gid": 2, "template": 12, "worn": False}]
        same = auto_equip.signature(10, list(reversed(raw)))
        self.assertEqual(auto_equip.signature(10, raw), same)
        self.assertNotEqual(auto_equip.signature(11, raw), same)
        self.assertNotEqual(auto_equip.signature(10, raw[:1]), same)
        self.assertNotEqual(auto_equip.signature(10, [dict(raw[0], worn=False), raw[1]]), same)


if __name__ == "__main__":
    unittest.main()
