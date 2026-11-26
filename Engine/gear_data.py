"""Equipment as the installed game's own data files describe it.

The running client tells the engine which items the wizard carries and wears (a template id
for each). What an item gives, which slot it goes in and who may wear it is not read from the
client's memory: it is looked up here, in the same files the client loads them from, so a
layout change in a new client build cannot turn into a wrong number. Nothing in this module
touches the running game.

File formats, as far as this module needs them (the same ones `Tools/GameData` documents):
- Root.wad: "KIWAD", version, file count, then per file offset, size, compressed size, zip
  flag, crc, name; contents are zlib streams.
- TemplateManifest.xml in Root.wad: a compressed object file listing every template's file
  name and id.
- "BINd" object files: an object is [type hash u32][size in bits u32][properties]; a property
  is [size in bits u32][name hash u32][value]. A bool is one bit and every header starts on
  a byte border. No type list is needed to walk the tree. Values are kept as raw bytes here
  and read with `as_int` / `as_text` / `as_float`, because a guess from the bytes alone
  cannot tell the number 1 from an empty string.

Numbers, checked on 2026-11-24 (r814545) against what the game itself shows when the pointer
rests on an item in the backpack (22 items, Docs/Auto-Equip.md):
- "Canonical<School><Stat>" effects hold whole numbers, and the game shows one more than is
  stored: a stored 34 is "+35 Max Health", a stored 1 is "+2" flat damage.
- Percentages (damage, resist, accuracy, power pip chance, piercing, healing, stun resist)
  are stored 100 higher still: a stored 104 is "+5%" accuracy.
- "StartingPips" holds pips and power pips; "ProvideSpell" an item card and its copies.

A deck item carries a "BasicDeckBehavior" with its card limits. The property names were
found by matching the file's name hashes against the names the game client registers
(hash = string_id(type) + djb2(name), checked against m_objectName, m_templateID and
others): m_maxSpells (cards in the deck), m_schoolMaxInstances and m_genericMaxInstances
(copies of a spell of the wizard's school, and of any other spell), m_maxTreasureCards,
m_schoolMaxRank and m_genericMaxRank (-1: no limit on a spell's pips), m_primarySchoolName,
m_defaultDeck and m_maxArchmasteryPoints. The Starter Deck reads 14 cards, 3 and 3 copies,
5 treasure cards.
"""
import dataclasses
import json
import os
import struct

try:
    import zlib
except ImportError:  # a runtime built without it: the library then reports "not available"
    zlib = None

WINDOWS_GAME_DATA = r"C:\ProgramData\KingsIsle Entertainment\Wizard101\Data\GameData"
MAC_GAME_DATA = os.path.expanduser("~/Library/Application Support/Wizard101/Bottles/wizard101/drive_c/ProgramData/"
                                   "KingsIsle Entertainment/Wizard101/Data/GameData")

# Property and type hashes, identified from the data by their values.
T_ITEM = 0x3B1F88D1
P_OBJECT_NAME = 0x8071C6F3
P_TEMPLATE_ID = 0x4CB232F6
P_DISPLAY_KEY = 0x91D8BC92
P_ADJECTIVES = 0xBE731606
P_SCHOOL = 0x915990A3
P_REQUIREMENTS = 0xA4AA318A
P_EFFECTS = 0x31DDEF7F
P_EFFECT_NAME = 0x78F28C29
T_STAT_EFFECT = 0x7C12A158
P_STAT_VALUE = 0x60F44FCC
T_PIPS_EFFECT = 0x6C92B65D
P_PIPS = 0x503E21CF
P_POWER_PIPS = 0x16866D1C
T_SPELL_EFFECT = 0x004854EF
P_SPELL_NAME = 0xA03F077C
P_SPELL_COPIES = 0x4BAB017D
T_REQ_LIST = 0x5CE01A51
T_REQ_LEVEL = 0x0F6D5D64
T_REQ_SCHOOL = 0x176A89F3
P_REQ_NOT = 0x6816DA0A
P_REQ_JOIN = 0x9F4F92FD
P_REQ_CHILDREN = 0x5055D21C
P_REQ_NUMBER = 0x1F1BCB67
P_REQ_COMPARE = 0x84CE7551
P_REQ_SCHOOL = 0x5F307BA4
P_BEHAVIORS = 0x47651BD2
P_BEHAVIOR_NAME = 0xBA9B842C
DECK_BEHAVIOR = "BasicDeckBehavior"
P_DECK_MAX_SPELLS = 0x30CA8B33        # m_maxSpells
P_DECK_SCHOOL_COPIES = 0x6C64B710     # m_schoolMaxInstances
P_DECK_OTHER_COPIES = 0x66CE39E5      # m_genericMaxInstances
P_DECK_TREASURE_CARDS = 0x16D8B2D8    # m_maxTreasureCards
P_DECK_SCHOOL_RANK = 0x5F603334       # m_schoolMaxRank
P_DECK_OTHER_RANK = 0x58D25CE9        # m_genericMaxRank
P_DECK_SCHOOL = 0xBF699FA8            # m_primarySchoolName
P_DECK_DEFAULT = 0x8D963CF7           # m_defaultDeck
P_SPELL_TEMPLATE_NAME = 0x665CD49C    # m_name of a spell template: the name the deck page lists
P_SPELL_SCHOOL = 0x79563758           # m_sMagicSchoolName
M_FILE_NAME = b"\xbc\x90\xce\xb9"
M_TEMPLATE_ID = b"\x3a\x8f\x35\x89"

# The gear slots this feature fills. Decks are filled too, but compared by their card room
# (gear_chooser) and swapped with care for the cards in them (auto_equip). Pets and mounts
# are not gear.
SLOTS = ("Hat", "Robe", "Shoes", "Weapon", "Athame", "Amulet", "Ring")
DECK = "Deck"
OTHER_SLOTS = (DECK, "Pet", "Mount", "Jewel", "Elixir", "Housing")
SCHOOLS = ("Fire", "Ice", "Storm", "Myth", "Life", "Death", "Balance")
STAT_SCHOOLS = SCHOOLS + ("Shadow", "All")
# Stored as 99 + the percent shown; everything else as one less than the number shown.
PERCENT_STATS = ("PowerPip", "Damage", "ReduceDamage", "Accuracy", "ArmorPiercing", "IncHealing", "Healing", "StunResistance")
COMPARE = {"OPERATOR_GREATER_THAN_EQ": ">=", "OPERATOR_GREATER_THAN": ">", "OPERATOR_LESS_THAN_EQ": "<=",
           "OPERATOR_LESS_THAN": "<", "OPERATOR_EQUALS": "==", "OPERATOR_NOT_EQUALS": "!="}


def find_game_data(explicit=None):
    """The GameData folder: inside the runtime it is on drive C, in tests on the Mac's disk."""
    if zlib is None:
        return None
    for path in (explicit, os.environ.get("WIZARD101_GAME_DATA"), WINDOWS_GAME_DATA, MAC_GAME_DATA):
        if path and os.path.isfile(os.path.join(path, "Root.wad")):
            return path
    return None


# --- archive and object files -----------------------------------------------------------------

class Wad:
    def __init__(self, path):
        self.path = path
        self.file = open(path, "rb")
        if self.file.read(5) != b"KIWAD":
            raise ValueError(f"{path} is not a KIWAD archive")
        version, count = struct.unpack("<II", self.file.read(8))
        if version >= 2:
            self.file.read(1)
        self.files = {}
        for _ in range(count):
            offset, size, zsize, is_zip, _crc, name_len = struct.unpack("<IIIBII", self.file.read(21))
            self.files[self.file.read(name_len).rstrip(b"\0").decode("latin-1")] = (offset, size, zsize, is_zip)

    def read(self, name):
        offset, size, zsize, is_zip = self.files[name]
        self.file.seek(offset)
        return zlib.decompress(self.file.read(zsize)) if is_zip else self.file.read(size)

    def close(self):
        self.file.close()


def _u32(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def _align(bits):
    return (bits + 7) & ~7


def _length(data, offset, limit):
    """A length prefix: one byte when its low bit is clear, else four. Returns (length, prefix size)."""
    if offset >= limit:
        return None
    if data[offset] & 1 == 0:
        return data[offset] >> 1, 1
    return (_u32(data, offset) >> 1, 4) if offset + 4 <= limit else None


def _object(data, offset, limit_bits):
    """The object whose type hash is at byte `offset`: (object or None, end in bits), or False."""
    if (offset + 4) * 8 > _align(limit_bits):
        return False
    type_hash = _u32(data, offset)
    if type_hash == 0:
        return None, (offset + 4) * 8
    if (offset + 8) * 8 > _align(limit_bits):
        return False
    bits = _u32(data, offset + 4)
    end = (offset + 4) * 8 + bits
    if bits < 32 or end > _align(limit_bits):
        return False
    properties, position = [], (offset + 8) * 8
    while position < end:
        header = _align(position)
        if header + 64 > end:
            return False
        size = _u32(data, header // 8)
        property_end = position + size
        if size < 64 + (header - position) or property_end > end:
            return False
        properties.append((_u32(data, header // 8 + 4), _value(data, header + 64, property_end)))
        position = property_end
    return {"type": type_hash, "props": properties}, end


def _object_list(data, offset, end_bits):
    found = _length(data, offset, _align(end_bits) // 8)
    if not found or not 0 < found[0] <= 5000:
        return None
    out, position = [], (offset + found[1]) * 8
    for _ in range(found[0]):
        parsed = _object(data, _align(position) // 8, end_bits)
        if not parsed:
            return None
        out.append(parsed[0])
        position = parsed[1]
    return out if _align(position) == _align(end_bits) else None


def _value(data, start_bits, end_bits):
    """A nested object, a list of objects, a bool (one bit), or the raw bytes of anything else."""
    bits, offset = end_bits - start_bits, start_bits // 8
    if bits == 0:
        return b""
    if bits == 1:
        return bool(data[offset] & 1)
    raw = bytes(data[offset:_align(end_bits) // 8])
    if len(raw) >= 8:
        parsed = _object(data, offset, end_bits)
        if parsed and parsed[0] is not None and _align(parsed[1]) == _align(end_bits):
            return parsed[0]
        listed = _object_list(data, offset, end_bits)
        if listed:
            return listed
    return raw


def load_object(data):
    if data[:4] != b"BINd":
        raise ValueError("not a BINd object file")
    parsed = _object(data, 8, len(data) * 8)
    if not parsed or parsed[0] is None:
        raise ValueError("could not walk the object")
    return parsed[0]


def props(obj) -> dict:
    out = {}
    for key, value in obj["props"]:
        out.setdefault(key, value)
    return out


def as_int(value, default=0) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (bytes, bytearray)) and len(value) in (1, 2, 4, 8):
        return int.from_bytes(value, "little", signed=True)
    return default


def as_float(value, default=0.0) -> float:
    if isinstance(value, (bytes, bytearray)) and len(value) == 4:
        return struct.unpack("<f", value)[0]
    return default


def as_text(value, default="") -> str:
    if not isinstance(value, (bytes, bytearray)):
        return default
    found = _length(value, 0, len(value))
    if not found or found[1] + found[0] != len(value):
        return default
    return bytes(value[found[1]:]).decode("utf-8", errors="replace")


def as_text_list(value) -> list:
    if not isinstance(value, (bytes, bytearray)):
        return []
    found = _length(value, 0, len(value))
    if not found:
        return []
    out, offset = [], found[1]
    for _ in range(found[0]):
        entry = _length(value, offset, len(value))
        if not entry or offset + entry[1] + entry[0] > len(value):
            break
        out.append(bytes(value[offset + entry[1]:offset + entry[1] + entry[0]]).decode("utf-8", errors="replace"))
        offset += entry[1] + entry[0]
    return out


# --- an item ------------------------------------------------------------------------------------

@dataclasses.dataclass
class Item:
    template_id: int
    object_name: str = ""
    name: str = ""               # as the game shows it; the object name when no text is found
    slot: str = ""               # one of SLOTS or OTHER_SLOTS, or "" for anything else
    school: str = ""             # the item's own school label ("Death", "All", ...)
    requirements: dict = None    # see parse_requirements
    stats: dict = dataclasses.field(default_factory=dict)   # {"All.Damage": 3, "MaxHealth": 45, ...}; percents as percents
    pips: int = 0
    power_pips: int = 0
    cards: dict = dataclasses.field(default_factory=dict)   # {spell template name: copies}
    other_effects: list = dataclasses.field(default_factory=list)
    flags: list = dataclasses.field(default_factory=list)
    file: str = ""
    deck: dict = None            # a deck's card limits (see parse_deck), None for anything else

    def to_json(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_json(cls, body):
        known = {field.name for field in dataclasses.fields(cls)}
        return cls(**{key: value for key, value in body.items() if key in known})


def split_stat(effect_name):
    """"CanonicalDeathDamage" -> ("Death", "Damage"); "CanonicalMaxHealth" -> ("", "MaxHealth")."""
    name = effect_name[len("Canonical"):] if effect_name.startswith("Canonical") else effect_name
    if name == "LifeHealing":
        return "", "Healing"  # outgoing healing, not a Life-school stat
    if name == "ShadowPipRating":
        return "", name       # a rating of its own, not a Shadow-school stat
    for school in STAT_SCHOOLS:
        if name.startswith(school) and len(name) > len(school):
            return school, name[len(school):]
    return "", name


def stat_key(school, stat) -> str:
    return f"{school}.{stat}" if school else stat


def parse_requirements(node):
    """The requirement tree as plain data.

    {"kind": "list", "items": [...]}, {"kind": "level", "compare": ">=", "value": 5.0},
    {"kind": "school", "school": "Death"} or {"kind": "unknown", "type": "0x..."}; every
    node also has "not" (the check is inverted) and "join" ("AND"/"OR": how it combines
    with the nodes before it in its list)."""
    if not isinstance(node, dict):
        return None
    fields = props(node)
    out = {"not": bool(fields.get(P_REQ_NOT)) if isinstance(fields.get(P_REQ_NOT), bool) else False,
           "join": "OR" if as_text(fields.get(P_REQ_JOIN)) == "ROP_OR" else "AND"}
    if node["type"] == T_REQ_LIST:
        children = fields.get(P_REQ_CHILDREN)
        children = children if isinstance(children, list) else ([children] if isinstance(children, dict) else [])
        out.update(kind="list", items=[parse_requirements(child) for child in children])
    elif node["type"] == T_REQ_LEVEL:
        out.update(kind="level", compare=COMPARE.get(as_text(fields.get(P_REQ_COMPARE)), "?"),
                   value=round(as_float(fields.get(P_REQ_NUMBER)), 2))
    elif node["type"] == T_REQ_SCHOOL:
        out.update(kind="school", school=as_text(fields.get(P_REQ_SCHOOL)))
    else:
        out.update(kind="unknown", type=f"{node['type']:#010x}")
    return out


def parse_deck(behavior) -> dict:
    """A deck's card limits: {"maxSpells", "schoolCopies", "otherCopies", "treasureCards",
    "schoolMaxRank", "otherMaxRank", "school", "defaultDeck"}."""
    fields = props(behavior)
    return {"maxSpells": as_int(fields.get(P_DECK_MAX_SPELLS)), "schoolCopies": as_int(fields.get(P_DECK_SCHOOL_COPIES)),
            "otherCopies": as_int(fields.get(P_DECK_OTHER_COPIES)), "treasureCards": as_int(fields.get(P_DECK_TREASURE_CARDS)),
            "schoolMaxRank": as_int(fields.get(P_DECK_SCHOOL_RANK), -1), "otherMaxRank": as_int(fields.get(P_DECK_OTHER_RANK), -1),
            "school": as_text(fields.get(P_DECK_SCHOOL)), "defaultDeck": as_text(fields.get(P_DECK_DEFAULT))}


def parse_item(obj, shown_name=None, file="") -> Item:
    fields = props(obj)
    adjectives = [word for word in as_text_list(fields.get(P_ADJECTIVES)) if not word.endswith(".AdjRef")]
    slot = next((word for word in SLOTS + OTHER_SLOTS if word in adjectives), "")
    item = Item(template_id=as_int(fields.get(P_TEMPLATE_ID)), object_name=as_text(fields.get(P_OBJECT_NAME)),
                slot=slot if obj["type"] == T_ITEM else "", school=as_text(fields.get(P_SCHOOL)),
                requirements=parse_requirements(fields.get(P_REQUIREMENTS)),
                flags=[word for word in adjectives if word != slot], file=file)
    item.name = shown_name or item.object_name
    behaviors = fields.get(P_BEHAVIORS)
    for behavior in behaviors if isinstance(behaviors, list) else ([behaviors] if isinstance(behaviors, dict) else []):
        if isinstance(behavior, dict) and as_text(props(behavior).get(P_BEHAVIOR_NAME)) == DECK_BEHAVIOR:
            item.deck = parse_deck(behavior)
    effects = fields.get(P_EFFECTS)
    effects = effects if isinstance(effects, list) else ([effects] if isinstance(effects, dict) else [])
    for effect in effects:
        data = props(effect)
        name = as_text(data.get(P_EFFECT_NAME))
        if effect["type"] == T_STAT_EFFECT:
            school, stat = split_stat(name)
            stored = as_int(data.get(P_STAT_VALUE))
            if stat in PERCENT_STATS:
                value = stored - 99 if stored else 0  # a stored 0 is an empty line, not "minus 99%"
            else:
                value = stored + 1
            key = stat_key(school, stat)
            item.stats[key] = item.stats.get(key, 0) + value
        elif effect["type"] == T_PIPS_EFFECT:
            item.pips += as_int(data.get(P_PIPS))
            item.power_pips += as_int(data.get(P_POWER_PIPS))
        elif effect["type"] == T_SPELL_EFFECT:
            spell = as_text(data.get(P_SPELL_NAME))
            item.cards[spell] = item.cards.get(spell, 0) + max(1, as_int(data.get(P_SPELL_COPIES), 1))
        else:
            item.other_effects.append(name or f"{effect['type']:#010x}")
    return item


# --- the library: template id -> Item -----------------------------------------------------------

class GearLibrary:
    """Looks items up by template id, reading Root.wad only for ids it has not seen.

    `cache_file` keeps what was read between runs. It is tied to Root.wad's size and time,
    so a game update throws it away."""

    VERSION = 3

    def __init__(self, game_data=None, cache_file=None):
        self.game_data = find_game_data(game_data)
        self.cache_file = cache_file
        self._wad = None
        self._manifest = None
        self._lang = {}
        self._items = {}      # template id -> Item or None (None: not an item file, or not found)
        self._spells = {}     # spell template id -> {"name", "school"} or None
        self._stamp = None
        self._dirty = False
        self._load_cache()

    def available(self) -> bool:
        return self.game_data is not None

    def _root_stamp(self):
        if self._stamp is None and self.game_data:
            info = os.stat(os.path.join(self.game_data, "Root.wad"))
            self._stamp = [info.st_size, int(info.st_mtime)]
        return self._stamp

    def _load_cache(self):
        if not self.cache_file or not self.game_data:
            return
        try:
            with open(self.cache_file, encoding="utf-8") as f:
                body = json.load(f)
            if body.get("version") != self.VERSION or body.get("root") != self._root_stamp():
                return
            for key, entry in body.get("items", {}).items():
                self._items[int(key)] = Item.from_json(entry) if entry else None
            for key, entry in body.get("spells", {}).items():
                self._spells[int(key)] = entry if isinstance(entry, dict) else None
        except (OSError, ValueError, TypeError):
            self._items, self._spells = {}, {}

    def save_cache(self):
        if not self.cache_file or not self._dirty:
            return
        body = {"version": self.VERSION, "root": self._root_stamp(),
                "items": {str(key): (item.to_json() if item else None) for key, item in sorted(self._items.items())},
                "spells": {str(key): entry for key, entry in sorted(self._spells.items())}}
        try:
            with open(self.cache_file + ".tmp", "w", encoding="utf-8") as f:
                json.dump(body, f)
            os.replace(self.cache_file + ".tmp", self.cache_file)
            self._dirty = False
        except OSError:
            pass

    def _root(self):
        if self._wad is None:
            self._wad = Wad(os.path.join(self.game_data, "Root.wad"))
        return self._wad

    def _manifest_bytes(self):
        if self._manifest is None:
            data = self._root().read("TemplateManifest.xml")
            if data[:4] != b"BINd":
                raise ValueError("TemplateManifest.xml is not an object file")
            # flags, then for a compressed file: a marker byte, the full size, the zlib stream
            self._manifest = zlib.decompress(data[13:]) if _u32(data, 4) & 8 and data[8] == 1 else data[8:]
        return self._manifest

    def file_for(self, template_id):
        """The file that defines a template, from the game's own manifest."""
        manifest = self._manifest_bytes()
        needle = M_TEMPLATE_ID + struct.pack("<I", template_id & 0xFFFFFFFF)
        at = manifest.find(needle)
        while at >= 0:
            start = manifest.rfind(M_FILE_NAME, max(0, at - 700), at)
            if start >= 0:
                found = _length(manifest, start + 4, at)
                if found and start + 4 + found[1] + found[0] <= at:
                    name = manifest[start + 4 + found[1]:start + 4 + found[1] + found[0]].decode("latin-1")
                    if name in self._root().files:
                        return name
            at = manifest.find(needle, at + 1)
        return None

    def shown_name(self, key):
        """"WizardEquipment_00000594" -> the English text in Locale/en-US/WizardEquipment.lang."""
        if not key or "_" not in key:
            return None
        file_name, entry = key.split("_", 1)
        if file_name not in self._lang:
            table = {}
            try:
                lines = self._root().read(f"Locale/en-US/{file_name}.lang").decode("utf-16").replace("\r\n", "\n").split("\n")
                table = {lines[i].strip(): lines[i + 2] for i in range(1, len(lines) - 2, 3)}
            except Exception:
                pass
            self._lang[file_name] = table
        return self._lang[file_name].get(entry)

    def load_file(self, name):
        obj = load_object(self._root().read(name))
        return parse_item(obj, self.shown_name(as_text(props(obj).get(P_DISPLAY_KEY))), file=name)

    def item(self, template_id):
        """The Item for a template id, or None when it is not an item the files describe."""
        template_id = int(template_id) & 0xFFFFFFFF
        if template_id in self._items:
            return self._items[template_id]
        item = None
        if self.game_data:
            try:
                name = self.file_for(template_id)
                if name:
                    item = self.load_file(name)
                    if item.template_id != template_id:
                        item = None  # the manifest and the file disagree: trust neither
            except Exception:  # a file this cannot read is not an item; nothing is ever chosen from a guess
                item = None
        self._items[template_id] = item
        self._dirty = True
        return item

    def spell(self, template_id):
        """{"name", "school"} for a spell template id (what a deck holds), or None.

        The name is the spell template's own name, which is what the deck page lists and adds
        by: 82556199 is "Ghoul", 1731857280 "Dark Sprite" (checked against Wizard's deck read
        from memory and from the deck page, 2026-11-24)."""
        template_id = int(template_id) & 0xFFFFFFFF
        if template_id in self._spells:
            return self._spells[template_id]
        found = None
        if self.game_data:
            try:
                name = self.file_for(template_id)
                if name and name.startswith("Spells/"):
                    fields = props(load_object(self._root().read(name)))
                    spell_name = as_text(fields.get(P_SPELL_TEMPLATE_NAME))
                    if spell_name:
                        found = {"name": spell_name, "school": as_text(fields.get(P_SPELL_SCHOOL))}
            except Exception:
                found = None
        self._spells[template_id] = found
        self._dirty = True
        return found

    def close(self):
        self.save_cache()
        if self._wad is not None:
            self._wad.close()
            self._wad = None
        self._manifest = None
