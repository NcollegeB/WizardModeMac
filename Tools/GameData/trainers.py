#!/usr/bin/env python3
"""Read the school trainers' spell lists out of the installed game's own data files.

usage: trainers.py [--all] [--game-data DIR]

Prints, as JSON, each school's trainers in the order a wizard of that school visits them, and
for each one: the spells it teaches (the name the trainer window shows, the level the game
asks for, the spell that must be known first), where the trainer stands, and the doors on the
way there from Ravenwood. `Engine/spell_plan.py` holds the output of this script; run it again
after a game update and compare.

Left out unless --all is given: the starter spell, every spell the game puts behind a quest,
spells above level 33 (from 40 on the game makes the wizard choose between two), and any
spell whose prerequisite is not itself on the list.

Nothing here touches the running game. It only reads files under
~/Library/Application Support/Wizard101/Bottles/wizard101/drive_c/ProgramData/KingsIsle Entertainment/Wizard101/Data/GameData.

File formats, as far as this script needs them:
- *.wad: "KIWAD", version, file count, then per file offset, size, compressed size, zip flag,
  crc, name; contents are zlib streams.
- "BINd" object files (serializer flags 7): an object is [type hash u32][size in bits u32]
  [properties]; a property is [size in bits u32][name hash u32][value]. Sizes are exact bit
  counts measured from the previous end, a bool is one bit, and every header starts on a byte
  border. No type list is needed to walk the tree; the handful of property hashes used below
  were identified by their values.
- gamedata.bin in a zone's wad: the placed objects, each ending in "<template> instance".
- volumes.xml in a zone's wad: named volumes with a centre. The ones a wizard steps into to
  change zone are the doors used for the routes below.
"""
import argparse
import json
import os
import re
import struct
import sys
import zlib

GAME_DATA = os.path.expanduser("~/Library/Application Support/Wizard101/Bottles/wizard101/drive_c/ProgramData/"
                               "KingsIsle Entertainment/Wizard101/Data/GameData")

# Property hashes, identified from the data (see the module text).
P_BEHAVIORS = 0x47651BD2
P_BEHAVIOR_NAME = 0xBA9B842C
P_TRAINING_LIST = 0x80CE8EA7
P_SPELL_NAME = 0xA03F077C       # TrainingData spell, and the spell a requirement asks for
P_LEVEL = 0x7085724E
P_SCHOOL = 0xC9C855C4
P_REQUIREMENTS = 0xD6E10342
P_QUEST_REQUIREMENT = 0x7A80F14E
P_DISPLAY_KEY = 0x91D8BC92      # "<lang file>_<key>" for the shown name, on spells and NPCs
P_TEMPLATE_NAME = 0x665CD49C    # SpellTemplate m_name
P_OBJECT_NAME = 0x8071C6F3
P_TEMPLATE_ID = 0x4CB232F6

RAVENWOOD, COMMONS, NIGHTSIDE = "WizardCity-WC_Ravenwood", "WizardCity-WC_Hub", "WizardCity-WC_NightSide"
MAX_LEVEL = 33

# Each school's trainers inside Wizard City, in the order its wizards visit them:
# (NPC template, the zone it stands in, the doors from Ravenwood as (zone, the door's volume,
# what lies in front of the door)). A door is walked through, not landed on, so each one needs
# the side to come from: for Ravenwood's doors that is the middle of the ring of schools
# ("plaza"), elsewhere a volume on the near side.
# Five professors teach inside their school buildings in
# Ravenwood. The Death school building is gone from Ravenwood: the student Malorn Ashthorn
# teaches the first Death spells where it stood, and the professor, Dworgyn, teaches the rest
# in the Death School in Nightside, behind the waterfall in the Commons. Balance has no
# building in Wizard City; Arthur Wethersfield teaches outdoors in Ravenwood.
PLAZA = "plaza"
SCHOOL_DOORS = [f"TeleportVol_Teleport location (to {name}School)" for name in ("Fire", "Ice", "Storm", "Myth")] + ["Activator Volume"]
FRONT_DISTANCE = 350.0


def _school_door(name):
    return [(RAVENWOOD, f"TeleportVol_Teleport location (to {name}School)", PLAZA)]


TRAINERS = {
    "Fire": [("WC-RAV-NPC04", "WizardCity-Interiors-WC_SchoolFire", _school_door("Fire"))],
    "Ice": [("WC-RAV-NPC03", "WizardCity-Interiors-WC_SchoolFrost", _school_door("Ice"))],
    "Storm": [("WC-RAV-NPC05", "WizardCity-Interiors-WC_SchoolStorm", _school_door("Storm"))],
    "Myth": [("WC-RAV-NPC02", "WizardCity-Interiors-WC_SchoolMyth", _school_door("Myth"))],
    # The Life school's door volume has no telling name; it is the one inside the "School of Life" area.
    "Life": [("WC-RAV-NPC01", "WizardCity-Interiors-WC_SchoolLife", [(RAVENWOOD, "Activator Volume", PLAZA)])],
    "Death": [("WC-RAV-NPC08", RAVENWOOD, []),
              ("WC-NIS-NPC01", "WizardCity-Interiors-WC_SchoolDeath",
               [(RAVENWOOD, "TeleportVol_Teleport location (to Commons)", PLAZA),
                (COMMONS, "Activator Volume 0 (2)", "Rainbow Bridge Waterfall"),
                (NIGHTSIDE, "TeleportVol_Teleport location (Nightside DeathSchool Entrance)", "The Commons Zone Entry")])],
    "Balance": [("WC-RAV-NPC09", RAVENWOOD, [])],
}
V_X, V_Y, V_Z = 0x7DB3F828, 0x7DB3F829, 0x7DB3F82A


class Wad:
    def __init__(self, path):
        self.file = open(path, "rb")
        if self.file.read(5) != b"KIWAD":
            raise ValueError(f"{path} is not a KIWAD archive")
        version, count = struct.unpack("<II", self.file.read(8))
        if version >= 2:
            self.file.read(1)
        self.files = {}
        for _ in range(count):
            offset, size, zsize, is_zip, _crc, name_len = struct.unpack("<IIIBII", self.file.read(21))
            self.files[self.file.read(name_len).rstrip(b"\0").decode()] = (offset, size, zsize, is_zip)

    def read(self, name):
        offset, size, zsize, is_zip = self.files[name]
        self.file.seek(offset)
        return zlib.decompress(self.file.read(zsize)) if is_zip else self.file.read(size)

    def close(self):
        self.file.close()


_open_wads = {}


def wad(game_data, name) -> Wad:
    """An archive of the game, opened once and kept until close_wads()."""
    path = os.path.join(game_data, name + ".wad")
    if path not in _open_wads:
        _open_wads[path] = Wad(path)
    return _open_wads[path]


def close_wads():
    for archive in _open_wads.values():
        archive.close()
    _open_wads.clear()


def _u32(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def _align(bits):
    return (bits + 7) & ~7


def _length(data, offset, limit):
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


def _string(raw):
    found = _length(raw, 0, len(raw))
    if not found or found[1] + found[0] != len(raw):
        return None
    text = raw[found[1]:]
    return text.decode() if all(32 <= c < 127 or c in (9, 10, 13) for c in text) else None


def _value(data, start_bits, end_bits):
    bits, offset = end_bits - start_bits, start_bits // 8
    if bits == 0:
        return b""
    if bits == 1:
        return bool(data[offset] & 1)
    raw = data[offset:_align(end_bits) // 8]
    if len(raw) >= 8:
        parsed = _object(data, offset, end_bits)
        if parsed and parsed[0] is not None and _align(parsed[1]) == _align(end_bits):
            return parsed[0]
        listed = _object_list(data, offset, end_bits)
        if listed:
            return listed
    if bits % 8 == 0:
        text = _string(raw)
        if text is not None and len(raw) > 1:
            return text
        if len(raw) == 1:
            return raw[0]
        if len(raw) == 4:
            return struct.unpack("<i", raw)[0]
        if len(raw) == 8:
            return struct.unpack("<q", raw)[0]
    return raw


def load_object(data):
    if data[:4] != b"BINd":
        raise ValueError("not a BINd object file")
    parsed = _object(data, 8, len(data) * 8)
    if not parsed:
        raise ValueError("could not walk the object")
    return parsed[0]


def props(obj):
    out = {}
    for key, value in obj["props"]:
        out.setdefault(key, value)
    return out


def walk(value):
    if isinstance(value, dict):
        yield value
        for _key, inner in value["props"]:
            yield from walk(inner)
    elif isinstance(value, list):
        for item in value:
            yield from walk(item)


def lang(root, name):
    lines = root.read(f"Locale/en-US/{name}.lang").decode("utf-16").replace("\r\n", "\n").split("\n")
    return {lines[i].strip(): lines[i + 2] for i in range(1, len(lines) - 2, 3)}


def shown_name(root, cache, key):
    if not isinstance(key, str) or "_" not in key:
        return None
    file_name, entry = key.split("_", 1)
    if file_name not in cache:
        try:
            cache[file_name] = lang(root, file_name)
        except KeyError:
            cache[file_name] = {}
    return cache[file_name].get(entry)


def placed_objects(game_data, wad_name):
    """{template name: (x, y, z)} for the objects placed in a zone."""
    data = wad(game_data, wad_name).read("gamedata.bin")
    location = b"\xa0\x00\x00\x00\x1b\xdc\x7e\x85"
    out, previous = {}, 0
    for match in re.finditer(rb"([\x20-\x7e]{3,80}?) instance", data):
        at = data.rfind(location, previous, match.start())
        if at >= 0:
            out.setdefault(match.group(1).decode(), tuple(round(v, 1) for v in struct.unpack_from("<fff", data, at + 8)))
        previous = match.end()
    return out


def volume_centres(game_data, wad_name):
    """{volume name: (x, y, z)} from a zone's volumes.xml."""
    def as_float(value):
        return round(struct.unpack("<f", struct.pack("<i", value))[0], 1) if isinstance(value, int) and not isinstance(value, bool) else 0.0
    out = {}
    for obj in walk(load_object(wad(game_data, wad_name).read("volumes.xml"))):
        fields = props(obj)
        names = [v for _k, v in obj["props"] if isinstance(v, str) and v and v not in ("STATIC_CLIENT_SERVER", "Sphere", "Box", "Cylinder")]
        if names and V_X in fields:
            out.setdefault(names[0], (as_float(fields.get(V_X)), as_float(fields.get(V_Y)), as_float(fields.get(V_Z))))
    return out


def zone_name(wad_name):
    return wad_name.replace("-", "/")


def in_front(spot, toward, distance=FRONT_DISTANCE):
    """The point `distance` from a door's spot on the side `toward` lies, at the door's height."""
    dx, dy = toward[0] - spot[0], toward[1] - spot[1]
    length = (dx * dx + dy * dy) ** 0.5 or 1.0
    return (round(spot[0] + dx / length * distance, 1), round(spot[1] + dy / length * distance, 1), spot[2])


def door(game_data, wad_name, volume, front):
    """[zone, the door's spot, the point in front of it to walk from]."""
    centres = volume_centres(game_data, wad_name)
    spot = centres.get(volume)
    if front == PLAZA:
        doors = [centres[name] for name in SCHOOL_DOORS]
        toward = (sum(d[0] for d in doors) / len(doors), sum(d[1] for d in doors) / len(doors))
    else:
        toward = centres.get(front)
    return [zone_name(wad_name), spot, in_front(spot, toward)]


def trainer(game_data, root, spells, cache, npc, zone_wad, doors, everything, taught_before):
    template = props(load_object(root.read(f"ObjectData/WC/{npc}.xml")))
    training = next(props(b) for b in template[P_BEHAVIORS] if props(b).get(P_BEHAVIOR_NAME) == "WizTrainingBehavior")
    listed = []
    for item in training[P_TRAINING_LIST]:
        entry = props(item)
        level = entry.get(P_LEVEL) if isinstance(entry.get(P_LEVEL), int) else 0
        requirements = [props(r) for r in walk(entry.get(P_REQUIREMENTS) or [])]
        needs = [r[P_SPELL_NAME] for r in requirements if isinstance(r.get(P_SPELL_NAME), str)]
        quests = [r[P_QUEST_REQUIREMENT] for r in requirements if isinstance(r.get(P_QUEST_REQUIREMENT), str)]
        spell_file = spells.get(entry[P_SPELL_NAME])
        shown = shown_name(root, cache, props(load_object(root.read(spell_file))).get(P_DISPLAY_KEY)) if spell_file else None
        listed.append({"name": shown or entry[P_SPELL_NAME], "template": entry[P_SPELL_NAME], "level": level,
                       "requires": needs[0] if needs else None, **({"quests": quests} if quests else {})})
    shown_as = {entry["template"]: entry["name"] for entry in listed}
    entries, have = [], set(taught_before)
    for entry in sorted(listed, key=lambda e: e["level"]):
        if not everything:
            plain = all(ch.isalnum() or ch in " '-" for ch in entry["name"])
            starter = entry["level"] < 1
            if starter:
                have.add(entry["template"])  # every wizard starts with it
            needed = entry["requires"]
            if starter or entry["template"] in taught_before or entry.get("quests") or entry["level"] > MAX_LEVEL or not plain \
                    or (needed and needed not in have):
                continue
            have.add(entry["template"])
        entries.append({"name": entry["name"], "level": entry["level"], "requires": shown_as.get(entry["requires"], entry["requires"]),
                        **({"template": entry["template"], "quests": entry.get("quests", [])} if everything else {})})
    out = {"trainer": shown_name(root, cache, template.get(P_DISPLAY_KEY)) or npc, "object": template.get(P_OBJECT_NAME, npc),
           "zone": zone_name(zone_wad), "position": placed_objects(game_data, zone_wad).get(npc),
           "route": [door(game_data, wad_name, volume, front) for wad_name, volume, front in doors], "spells": entries}
    if doors:  # indoors: the volume that leads back out, walked to from the trainer's side of the room
        way_out = next((centre for name, centre in volume_centres(game_data, zone_wad).items() if name.endswith(" Exit)")), None)
        out["exit"] = [way_out, in_front(way_out, out["position"], 250.0)] if way_out else None
    return out, have


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--all", action="store_true", help="every spell each trainer lists, with its internal name and quests")
    parser.add_argument("--game-data", default=GAME_DATA)
    args = parser.parse_args()
    root = wad(args.game_data, "Root")
    spells = {}
    for name in root.files:
        if name.startswith("Spells/") and name.endswith(".xml"):
            data = root.read(name)
            if data[:4] == b"BINd":
                with_name = props(load_object(data)).get(P_TEMPLATE_NAME)
                if isinstance(with_name, str):
                    spells.setdefault(with_name, name)
    cache, out = {}, {}
    for school, chain in TRAINERS.items():
        out[school], taught = [], set()
        for npc, zone, doors in chain:
            stage, taught = trainer(args.game_data, root, spells, cache, npc, zone, doors, args.all, taught)
            out[school].append(stage)
    close_wads()
    json.dump(out, sys.stdout, indent=2)
    print()


if __name__ == "__main__":
    main()
