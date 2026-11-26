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

    def test_a_deck_file_becomes_a_deck(self):
        behavior = Obj(0x0B0F551E, (data.P_BEHAVIOR_NAME, text("BasicDeckBehavior")), (data.P_DECK_DEFAULT, text("")),
                       (data.P_DECK_SCHOOL, text("")), (data.P_DECK_OTHER_RANK, i32(-1)), (data.P_DECK_SCHOOL_RANK, i32(-1)),
                       (data.P_DECK_OTHER_COPIES, i32(3)), (data.P_DECK_SCHOOL_COPIES, i32(4)), (data.P_DECK_MAX_SPELLS, i32(20)),
                       (data.P_DECK_TREASURE_CARDS, i32(8)), (0x19A178DD, f32(5.0)))
        raw = file_bytes(Obj(data.T_ITEM, (data.P_BEHAVIORS, [behavior]), (data.P_OBJECT_NAME, text("Deck-T1-009")),
                             (data.P_TEMPLATE_ID, i32(4748)), (data.P_ADJECTIVES, texts("Deck-T1-009.AdjRef", "Deck")),
                             (data.P_REQUIREMENTS, req_list(level_req(10), school_req("Death"))), (data.P_EFFECTS, []),
                             (data.P_SCHOOL, text("Death"))))
        item = data.parse_item(data.load_object(raw), "Novice Death Deck")
        self.assertEqual((item.slot, item.name), ("Deck", "Novice Death Deck"))
        self.assertEqual(item.deck, {"maxSpells": 20, "schoolCopies": 4, "otherCopies": 3, "treasureCards": 8, "schoolMaxRank": -1,
                                     "otherMaxRank": -1, "school": "", "defaultDeck": ""})
        self.assertIsNone(data.parse_item(data.load_object(item_file(7, "Ring-1", "Ring", []))).deck, "only decks have card limits")
        self.assertEqual(Item.from_json(item.to_json()), item, "a deck survives the cache file")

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

    def test_decks_and_their_card_limits(self):
        starter, novice = self.library.item(4740), self.library.item(4748)
        self.assertEqual((starter.name, starter.slot), ("Starter Deck", "Deck"))
        self.assertEqual(chooser.deck_room(starter, "Death"), (14, 3, 3, 5))
        self.assertEqual((novice.name, chooser.deck_room(novice, "Death")), ("Novice Death Deck", (20, 3, 3, 8)))
        self.assertEqual(chooser.eligible(novice, 10, "Death"), (True, ""))
        self.assertFalse(chooser.eligible(novice, 9, "Death")[0])
        self.assertFalse(chooser.eligible(novice, 10, "Fire")[0])
        self.assertEqual(chooser.describe_stats(novice), "holds 20 cards, 3 copies, 3 of other schools, 8 treasure cards")

    def test_spells_are_named_as_the_deck_page_names_them(self):
        # The ids of Wizard's deck, read from memory on 2026-11-24, and the names the deck page showed.
        self.assertEqual(self.library.spell(82556199), {"name": "Ghoul", "school": "Death"})
        self.assertEqual(self.library.spell(1731857280), {"name": "Dark Sprite", "school": "Death"})
        self.assertEqual(self.library.spell(74836240), {"name": "Pixie", "school": "Life"})
        self.assertIsNone(self.library.spell(4740), "an item is not a spell")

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

def deck_limits(cards=20, own=3, other=3, treasure=8, school="", rank=-1):
    return {"maxSpells": cards, "schoolCopies": own, "otherCopies": other, "treasureCards": treasure,
            "schoolMaxRank": rank, "otherMaxRank": rank, "school": school, "defaultDeck": ""}


def deck(name, level=1, school=None, template=0, stats=None, **limits):
    item = gear(name, slot="Deck", level=level, school=school, stats=stats, template=template)
    item.deck = deck_limits(**limits)
    return item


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

    def test_each_slot_is_decided_on_its_own_and_decks_without_known_limits_stay(self):
        owned = [Owned(1, gear("Hat A", stats={"MaxHealth": 10}), True), Owned(2, gear("Hat B", stats={"MaxHealth": 50})),
                 Owned(3, gear("Robe A", slot="Robe", stats={"MaxHealth": 90}), True), Owned(4, gear("Robe B", slot="Robe", stats={"MaxHealth": 40})),
                 Owned(5, gear("Deck A", slot="Deck"), True), Owned(6, gear("Deck B", slot="Deck", stats={"MaxHealth": 500})),
                 Owned(7, gear("Pet", slot="Pet", stats={"MaxHealth": 500}))]
        found = self.plan(owned)
        self.assertEqual([(s.slot, s.new.owned.gid) for s in found.swaps], [("Hat", 2)])
        self.assertEqual(sorted(found.slots), ["Deck", "Hat", "Robe"], "pets are not looked at")
        self.assertEqual({r.owned.gid: r.why for r in found.slots["Deck"]}, {5: "its card limits could not be read", 6: "its card limits could not be read"})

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
        # 2026-11-24: Wizard (Death, level 10, 702 health). The helm with damage is the one to wear.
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

    def test_decks_damage_first_then_card_room_then_treasure_then_the_rest(self):
        worn = Owned(1, deck("Starter Deck", cards=14, treasure=5), True)
        roomy = Owned(2, deck("Novice Death Deck", level=10, school="Death", cards=20, treasure=8))
        self.assertEqual([s.new.owned.gid for s in self.plan([worn, roomy]).swaps], [2])
        copies = Owned(3, deck("Copy Deck", cards=20, own=4, treasure=1))
        self.assertEqual([s.new.owned.gid for s in self.plan([worn, roomy, copies]).swaps], [3], "same room: more copies of his school")
        other = Owned(4, deck("Other Deck", cards=20, own=3, other=4, treasure=1))
        self.assertEqual([s.new.owned.gid for s in self.plan([worn, roomy, other]).swaps], [4], "then more copies of other spells")
        treasure = Owned(5, deck("Treasure Deck", cards=20, treasure=12))
        self.assertEqual([s.new.owned.gid for s in self.plan([worn, roomy, treasure]).swaps], [5], "then more treasure cards")
        health = Owned(6, deck("Health Deck", cards=20, treasure=8, stats={"MaxHealth": 30}))
        self.assertEqual([s.new.owned.gid for s in self.plan([worn, roomy, health]).swaps], [6], "then the rest")
        damage = Owned(7, deck("Damage Deck", cards=7, treasure=0, stats={"Death.FlatDamage": 1}))
        self.assertEqual([s.new.owned.gid for s in self.plan([worn, roomy, health, damage]).swaps], [7], "damage before everything")
        self.assertEqual(self.plan([Owned(1, roomy.item, True), Owned(2, worn.item)]).swaps, [], "a smaller deck never replaces a bigger one")
        found = self.plan([worn, roomy])
        self.assertEqual(chooser.swap_json(found.swaps[0])["room"], [20, 3, 3, 8])
        self.assertEqual(chooser.describe(found), "Deck: Novice Death Deck (holds 20 cards, 3 copies, 3 of other schools, 8 treasure cards) "
                                                  "over Starter Deck (holds 14 cards, 3 copies, 3 of other schools, 5 treasure cards)")

    def test_a_deck_swap_comes_after_the_gear(self):
        found = self.plan([Owned(1, deck("Small", cards=14), True), Owned(2, deck("Big", cards=20)),
                           Owned(3, gear("Old Hat", stats={"MaxHealth": 5}), True), Owned(4, gear("New Hat", stats={"MaxHealth": 50}))])
        self.assertEqual([s.slot for s in found.swaps], ["Hat", "Deck"])

    def test_decks_he_may_not_use_or_that_limit_spell_ranks_are_never_chosen(self):
        worn = Owned(1, deck("Starter Deck", cards=14), True)
        limited = Owned(2, deck("Rank Deck", cards=64, rank=4))
        fire = Owned(3, deck("Novice Fire Deck", level=10, school="Fire", cards=20))
        found = self.plan([worn, limited, fire])
        self.assertEqual(found.swaps, [])
        why = {r.owned.gid: r.why for r in found.slots["Deck"]}
        self.assertEqual(why[2], "it limits how many pips a spell may cost")
        self.assertEqual(why[3], "level >= 10, Fire only")

    def test_a_deck_of_another_school_counts_his_spells_as_other_spells(self):
        self.assertEqual(chooser.deck_copies(deck_limits(own=8, other=6, school="Fire"), "Death"), (6, 6))
        self.assertEqual(chooser.deck_copies(deck_limits(own=8, other=6, school="Death"), "Death"), (8, 6))
        self.assertEqual(chooser.deck_copies(deck_limits(own=8, other=6, school="All"), "Death"), (8, 6))
        self.assertEqual(chooser.deck_copies(deck_limits(own=8, other=6), "Death"), (8, 6))

    def test_any_deck_is_better_than_none(self):
        found = self.plan([Owned(1, deck("Starter Deck", cards=14))])
        self.assertEqual([(s.slot, s.new.owned.gid, s.old) for s in found.swaps], [("Deck", 1, None)])

    def test_the_plan_as_json_lists_every_candidate(self):
        found = self.plan([Owned(1, gear("Old Hat", stats={"MaxHealth": 20}), True), Owned(2, gear("Level 30 Hat", level=30, stats={"MaxHealth": 99}))])
        body = chooser.plan_json(found)
        self.assertEqual(body["swaps"], [])
        self.assertEqual([(row["name"], row["worn"], row["eligible"]) for row in body["slots"]["Hat"]],
                         [("Level 30 Hat", False, False), ("Old Hat", True, True)])


# --- auto_equip ---------------------------------------------------------------------------------

class Interrupted(Exception):
    """Stands for deck_update.Interrupted: auto equip tells it by its name."""


SPELLS = {501: {"name": "Ghoul", "school": "Death"}, 502: {"name": "Banshee", "school": "Death"},
          503: {"name": "Pixie", "school": "Life"}, 504: {"name": "Death Trap", "school": "Death"}}


class FakeLibrary:
    def __init__(self, items):
        self.items = items

    def available(self):
        return True

    def item(self, template):
        return self.items.get(template)

    def spell(self, template):
        return SPELLS.get(template)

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
        for entry in self.things.values():
            entry.setdefault("cards", {})  # a deck's cards: spell template id -> copies
        self.shown_box = None          # a message box on screen
        self.pending_deck = None       # a deck waiting for the answer to the copy question
        self.copy_question = True      # the game asks before an empty deck goes on
        self.box_labels = ("Yes", "No")
        self.odd_box_after = None      # gid: an unexpected box after this item goes on
        self.decks_unreadable = False
        self.copy_fails = []           # per copy through the deck page: "interrupt", "short" or ""
        self.copies = []

    def deck_on(self):
        return self.worn("Deck")

    def _capped(self, cards, gid):
        limits = self.things[gid]["item"].deck or {}
        own, other = limits.get("schoolCopies", 99), limits.get("otherCopies", 99)
        out = {}
        for template, count in cards.items():
            cap = own if SPELLS.get(template, {}).get("school") == self.school_ else other
            out[template] = min(count, cap)
        return out

    async def deck_cards(self):
        if self.decks_unreadable:
            return None
        gid = self.deck_on()
        return dict(self.things[gid]["cards"]) if gid is not None else {}

    async def read_box(self):
        return self.shown_box

    def _answer(self, label):
        self.log.append(f"box {label}")
        self.shown_box = None
        if self.pending_deck is not None:
            gid, old = self.pending_deck
            self.pending_deck = None
            if label == "Yes" and old is not None:
                self.things[gid]["cards"] = self._capped(self.things[old]["cards"], gid)
            self._wear(gid)

    async def press_box_button(self, name):
        labels = dict(zip(("centerButton", "rightButton"), self.box_labels))
        self._answer(labels.get(name, "?"))

    async def dismiss_box(self):
        self._answer("Esc")

    async def copy_cards(self, names, reason):
        self.copies.append(dict(names))
        mode = self.copy_fails.pop(0) if self.copy_fails else ""
        if mode == "interrupt":
            raise Interrupted("a duel or a dialogue started")
        by_name = {spell["name"]: template for template, spell in SPELLS.items()}
        wanted = {by_name[name]: count for name, count in names.items()}
        if mode == "short":
            wanted = dict(list(wanted.items())[:1])
        gid = self.deck_on()
        self.things[gid]["cards"] = self._capped(wanted, gid)
        return {"matches": mode == "", "deck": dict(names)}

    def _wear(self, gid):
        entry = self.things[gid]
        for other in self.things.values():
            if other["worn"] and other["item"].slot == entry["item"].slot:
                other["worn"] = False
        entry["worn"] = True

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
        if entry["item"].slot == "Deck" and not entry["cards"] and self.copy_question and self.deck_on() is not None:
            self.pending_deck = (gid, self.deck_on())
            self.shown_box = {"title": "<center>Equipping Empty Deck</center>",
                              "caption": "<center>Would you like to copy the spells from your old deck to your empty deck?</center>",
                              "buttons": [("leftButton", "", False), ("centerButton", self.box_labels[0], True),
                                          ("rightButton", self.box_labels[1], True)]}
            return
        self._wear(gid)
        if gid == self.odd_box_after:
            self.shown_box = {"title": "Notice", "caption": "Something else entirely?",
                              "buttons": [("centerButton", "Yes", True), ("rightButton", "No", True)]}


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
        self.rebuilds = []
        self.addCleanup(setattr, auto_equip, "_tell_deck", auto_equip._tell_deck)
        auto_equip._tell_deck = lambda reason: self.rebuilds.append(reason) or True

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

    # --- decks --------------------------------------------------------------------------------

    HIS_CARDS = {501: 3, 502: 3, 503: 2, 504: 2}   # Ghoul, Banshee, Pixie, Death Trap: Wizard's kind of deck

    def decks(self, new_cards=None, **limits):
        starter = (20, deck("Starter Deck", cards=14, treasure=5, template=4740), True)
        novice = (21, deck("Novice Death Deck", level=10, school="Death", template=4748, **dict(dict(cards=20, treasure=8), **limits)), False)
        game = self.game(starter, novice)
        game.things[20]["cards"] = dict(self.HIS_CARDS)
        game.things[21]["cards"] = dict(new_cards or {})
        return game

    def test_a_roomier_deck_goes_on_and_the_game_copies_his_cards_into_it(self):
        game = self.decks()
        self.assertTrue(self.step(game))
        self.assertEqual(game.deck_on(), 21)
        self.assertEqual(game.things[21]["cards"], self.HIS_CARDS, "every card of the old deck is in the new one")
        self.assertEqual(game.things[20]["cards"], self.HIS_CARDS, "and the old deck still has them")
        self.assertEqual(game.log, ["open", "tab Deck", "equip 21", "box Yes", "close"])
        box = self.last("gear_box")
        self.assertEqual((box["answer"], box["title"]), ("yes", "equipping empty deck"))
        self.assertEqual(self.last("gear_deck_copied")["by"], "the game")
        equipped = self.last("gear_equipped")
        self.assertEqual((equipped["item"], equipped["copiedBy"], equipped["room"]), ("Novice Death Deck", "the game", [20, 3, 3, 8]))
        self.assertEqual(equipped["cardsAfter"], {"Ghoul": 3, "Banshee": 3, "Pixie": 2, "Death Trap": 2})
        self.assertEqual(self.rebuilds, ["deck changed to Novice Death Deck"], "the deck update is asked to fill the new room")
        self.assertIn("His cards were copied into Novice Death Deck", auto_equip.status()["autoEquipNote"])
        self.assertIsNone(auto_equip._run["deck_copy"])
        self.assertIsNone(self.state["side_task"])

    def test_a_deck_with_fewer_copies_keeps_as_many_as_it_allows(self):
        game = self.decks(cards=24, own=2, other=2)
        self.assertTrue(self.step(game))
        self.assertEqual(game.deck_on(), 21)
        self.assertEqual(game.things[21]["cards"], {501: 2, 502: 2, 503: 2, 504: 2})
        self.assertEqual(self.last("gear_deck_copied")["by"], "the game")

    def test_a_deck_that_is_not_empty_gets_his_cards_through_the_deck_page(self):
        game = self.decks(new_cards={502: 1})
        self.assertTrue(self.step(game))
        self.assertNotIn("box Yes", game.log, "the game only asks about an empty deck")
        self.assertEqual(game.copies, [{"Ghoul": 3, "Banshee": 3, "Pixie": 2, "Death Trap": 2}])
        self.assertEqual(game.things[21]["cards"], self.HIS_CARDS)
        self.assertEqual(self.last("gear_deck_copied")["by"], "the deck page")
        self.assertEqual(self.rebuilds, ["deck changed to Novice Death Deck"])
        self.assertIsNone(auto_equip._run["deck_copy"])
        self.assertFalse(os.path.exists(os.path.join(self.folder.name, auto_equip.DECK_COPY_FILE)))

    def test_when_his_cards_cannot_be_copied_the_old_deck_goes_back_on_and_the_new_one_is_left(self):
        game = self.decks(new_cards={502: 1})
        game.copy_fails = ["short"]
        self.assertTrue(self.step(game))
        self.assertEqual(game.deck_on(), 20, "the old deck is back on")
        self.assertEqual(game.things[20]["cards"], self.HIS_CARDS, "with every card it had")
        restored = self.last("gear_deck_restored")
        self.assertEqual((restored["item"], restored["back"], restored["restored"]), ("Novice Death Deck", "Starter Deck", True))
        self.assertIn("Put Starter Deck back on", auto_equip.status()["autoEquipNote"])
        self.assertEqual(self.rebuilds, [])
        game.log.clear()
        for _ in range(3):
            self.clock[0] += auto_equip.RETRY_AFTER + 1
            self.assertFalse(self.step(game))
        self.assertEqual(game.log, [], "the new deck is not tried again")

    def test_an_interrupted_copy_goes_on_at_the_next_look(self):
        game = self.decks(new_cards={502: 1})
        game.copy_fails = ["interrupt"]
        self.assertTrue(self.step(game))
        self.assertEqual(game.deck_on(), 21)
        self.assertIsNotNone(auto_equip._run["deck_copy"])
        self.assertIn("will go on", auto_equip.status()["autoEquipNote"])
        self.assertTrue(os.path.exists(os.path.join(self.folder.name, auto_equip.DECK_COPY_FILE)))
        self.assertTrue(self.step(game), "the next look finishes the copy before anything else")
        self.assertEqual(game.things[21]["cards"], self.HIS_CARDS)
        self.assertIsNone(auto_equip._run["deck_copy"])

    def test_an_unfinished_copy_survives_an_engine_restart(self):
        game = self.decks(new_cards={502: 1})
        game.copy_fails = ["interrupt"]
        self.step(game)
        auto_equip.configure(emit=lambda kind, **body: self.events.append((kind, body)), state=self.state, flags=self.flags,
                             run_dir=self.folder.name)
        auto_equip._run["library"] = FakeLibrary({4740: game.things[20]["item"], 4748: game.things[21]["item"]})
        pending = auto_equip._run["deck_copy"]
        self.assertEqual((pending["newName"], pending["target"]), ("Novice Death Deck", self.HIS_CARDS))
        self.assertTrue(self.step(game))
        self.assertEqual(game.things[21]["cards"], self.HIS_CARDS)

    def test_a_copy_left_for_a_deck_no_longer_worn_is_dropped(self):
        game = self.decks(new_cards={502: 1})
        game.copy_fails = ["interrupt"]
        self.step(game)
        game._wear(20)   # the player put the old deck back on by hand
        game.copies.clear()
        self.step(game)
        self.assertEqual(game.copies, [], "the deck page is not used on a deck that is not the one being filled")
        self.assertIsNone(auto_equip._run["deck_copy"])
        self.assertEqual(self.last("gear_deck_copy_dropped")["why"], "another deck is worn now")
        self.assertEqual(game.things[20]["cards"], self.HIS_CARDS)

    def test_copies_interrupted_again_and_again_end_with_the_old_deck(self):
        game = self.decks(new_cards={502: 1})
        game.copy_fails = ["interrupt"] * 5
        for _ in range(auto_equip.COPY_TRIES):
            self.step(game)
        self.assertEqual(game.deck_on(), 20)
        self.assertTrue(self.last("gear_deck_restored")["restored"])

    def test_no_deck_is_changed_while_his_cards_cannot_be_read(self):
        game = self.decks()
        game.decks_unreadable = True
        self.assertTrue(self.step(game))
        self.assertEqual(game.deck_on(), 20)
        self.assertNotIn("tab Deck", game.log)
        self.assertIn("could not be read", self.last("auto_equip_done")["why"])

    def test_a_copy_question_without_a_readable_yes_is_answered_no_and_the_page_copies(self):
        game = self.decks()
        game.box_labels = ("", "No")
        self.assertTrue(self.step(game))
        self.assertIn("box No", game.log)
        self.assertEqual(self.last("gear_box")["answer"], "no")
        self.assertEqual(game.things[21]["cards"], self.HIS_CARDS)
        self.assertEqual(self.last("gear_deck_copied")["by"], "the deck page")

    def test_an_unexpected_box_is_answered_no_and_logged(self):
        game = self.game(*self.hats())
        game.odd_box_after = 3
        self.assertTrue(self.step(game))
        self.assertIn("box No", game.log)
        box = self.last("gear_box")
        self.assertEqual((box["answer"], box["why"], box["caption"]), ("no", "a box auto equip does not expect", "something else entirely?"))
        self.assertEqual(game.worn("Hat"), 3)

    def test_gear_and_deck_in_one_visit_deck_last(self):
        game = self.game(*self.hats(), (20, deck("Starter Deck", cards=14, template=4740), True),
                         (21, deck("Novice Death Deck", level=10, school="Death", template=4748), False))
        game.things[20]["cards"] = dict(self.HIS_CARDS)
        self.assertTrue(self.step(game))
        self.assertEqual((game.worn("Hat"), game.deck_on()), (3, 21))
        self.assertEqual(game.log, ["open", "tab Hat", "equip 3", "tab Deck", "equip 21", "box Yes", "close"])

    def test_a_dry_run_names_the_deck_it_would_put_on(self):
        self.flags["autoEquipDryRun"] = True
        game = self.decks()
        self.assertFalse(self.step(game))
        self.assertEqual(game.log, [])
        self.assertIn("Deck: Novice Death Deck (holds 20 cards", auto_equip.status()["autoEquipNote"])

    def test_copy_target_and_shortfall(self):
        spells = {t: SPELLS[t] for t in self.HIS_CARDS}
        target, room = auto_equip.copy_target(self.HIS_CARDS, deck_limits(cards=20, own=2, other=1), spells, "Death")
        self.assertEqual((target, room), ({501: 2, 502: 2, 503: 1, 504: 2}, 20), "Pixie is a Life spell: other copies")
        self.assertEqual(auto_equip.copy_shortfall(target, room, {501: 2, 502: 2, 503: 1, 504: 2, 999: 3}), [])
        self.assertEqual(auto_equip.copy_shortfall(target, room, {501: 2, 502: 1, 503: 1, 504: 2}), [(502, 2, 1)])
        self.assertEqual(auto_equip.copy_shortfall(target, room, None), [("unreadable", 7, 0)])
        tight, room = auto_equip.copy_target(self.HIS_CARDS, deck_limits(cards=6), spells, "Death")
        self.assertEqual(auto_equip.copy_shortfall(tight, room, {501: 3, 502: 3}), [], "a deck that cannot hold them all must be full of them")
        self.assertEqual(auto_equip.copy_shortfall(tight, room, {501: 3, 502: 2}), [("total", 6, 5)])
        unknown, _ = auto_equip.copy_target({777: 4}, deck_limits(own=4, other=2), {}, "Death")
        self.assertEqual(unknown, {777: 2}, "a spell the files do not know counts as the stricter kind")

    def test_box_choice(self):
        copy = {"caption": "<center>Would you like to copy the spells from your old deck to your empty deck?</center>",
                "buttons": [("centerButton", "Yes", True), ("rightButton", "No", True)]}
        self.assertEqual(auto_equip.box_choice("Deck", copy)[:2], ("centerButton", "yes"))
        self.assertEqual(auto_equip.box_choice("Hat", copy)[:2], ("rightButton", "no"), "only a deck is copied into")
        hidden = dict(copy, buttons=[("centerButton", "Yes", False), ("rightButton", "No", True)])
        self.assertEqual(auto_equip.box_choice("Deck", hidden)[:2], ("rightButton", "no"))
        self.assertEqual(auto_equip.box_choice("Deck", {"caption": "Sell this?", "buttons": []})[:2], (None, "no"))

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
