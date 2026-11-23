#!/usr/bin/env python3
"""Read the school trainers' spell lists out of the installed game's own data files.

usage: trainers.py [--all] [--game-data DIR]

Prints, as JSON, what each Wizard City school trainer teaches: the spell's internal name, the
name the trainer window shows, the level the game asks for and the spell that must be known
first, plus where the trainer stands. `Engine/spell_plan.py` holds the output of this script
for the levels a wizard reaches in Wizard City; run it again after a game update and compare.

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

# One trainer per school. The Death school building is gone from Ravenwood: its professor,
# Dworgyn, teaches in Nightside, and the student Malorn Ashthorn teaches the first Death
# spells in Ravenwood where the school stood.
TRAINERS = {
    "Fire": ("WC-RAV-NPC04", "WizardCity-Interiors-WC_SchoolFire"),
    "Ice": ("WC-RAV-NPC03", "WizardCity-Interiors-WC_SchoolFrost"),
    "Storm": ("WC-RAV-NPC05", "WizardCity-Interiors-WC_SchoolStorm"),
    "Myth": ("WC-RAV-NPC02", "WizardCity-Interiors-WC_SchoolMyth"),
    "Life": ("WC-RAV-NPC01", "WizardCity-Interiors-WC_SchoolLife"),
    "Death": ("WC-RAV-NPC08", "WizardCity-WC_Ravenwood"),
    "Balance": ("WC-RAV-NPC09", "WizardCity-WC_Ravenwood"),
}
ALSO = {"Death (Nightside)": ("WC-NIS-NPC01", "WizardCity-Interiors-WC_SchoolDeath")}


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
    data = Wad(os.path.join(game_data, wad_name + ".wad")).read("gamedata.bin")
    location = b"\xa0\x00\x00\x00\x1b\xdc\x7e\x85"
    out, previous = {}, 0
    for match in re.finditer(rb"([\x20-\x7e]{3,80}?) instance", data):
        at = data.rfind(location, previous, match.start())
        if at >= 0:
            out.setdefault(match.group(1).decode(), tuple(round(v, 1) for v in struct.unpack_from("<fff", data, at + 8)))
        previous = match.end()
    return out


def trainer(game_data, root, spells, cache, npc, zone_wad, wizard_city_only):
    template = props(load_object(root.read(f"ObjectData/WC/{npc}.xml")))
    training = next(props(b) for b in template[P_BEHAVIORS] if props(b).get(P_BEHAVIOR_NAME) == "WizTrainingBehavior")
    entries = []
    for item in training[P_TRAINING_LIST]:
        entry = props(item)
        level = entry.get(P_LEVEL) if isinstance(entry.get(P_LEVEL), int) else 0
        requirements = [props(r) for r in walk(entry.get(P_REQUIREMENTS) or [])]
        needs = [r[P_SPELL_NAME] for r in requirements if isinstance(r.get(P_SPELL_NAME), str)]
        quests = [r[P_QUEST_REQUIREMENT] for r in requirements if isinstance(r.get(P_QUEST_REQUIREMENT), str)]
        if wizard_city_only and (level < 1 or level > 16 or quests):
            continue  # the starter spell, spells behind a quest, and levels past Wizard City
        spell_file = spells.get(entry[P_SPELL_NAME])
        shown = shown_name(root, cache, props(load_object(root.read(spell_file))).get(P_DISPLAY_KEY)) if spell_file else None
        entries.append({"name": shown or entry[P_SPELL_NAME], "template": entry[P_SPELL_NAME], "level": level,
                        "requires": needs[0] if needs else None, **({"quests": quests} if quests else {})})
    zone = zone_wad.replace("-", "/")
    return {"trainer": shown_name(root, cache, template.get(P_DISPLAY_KEY)) or npc, "object": template.get(P_OBJECT_NAME, npc),
            "templateId": template.get(P_TEMPLATE_ID), "zone": zone,
            "position": placed_objects(game_data, zone_wad).get(npc), "spells": entries}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--all", action="store_true", help="every spell each trainer lists, not only levels 1 to 16 without a quest")
    parser.add_argument("--game-data", default=GAME_DATA)
    args = parser.parse_args()
    root = Wad(os.path.join(args.game_data, "Root.wad"))
    spells = {}
    for name in root.files:
        if name.startswith("Spells/") and name.endswith(".xml"):
            data = root.read(name)
            if data[:4] == b"BINd":
                with_name = props(load_object(data)).get(P_TEMPLATE_NAME)
                if isinstance(with_name, str):
                    spells.setdefault(with_name, name)
    cache = {}
    wanted = dict(TRAINERS, **ALSO) if args.all else TRAINERS
    out = {school: trainer(args.game_data, root, spells, cache, npc, zone, not args.all) for school, (npc, zone) in wanted.items()}
    json.dump(out, sys.stdout, indent=2)
    print()


if __name__ == "__main__":
    main()
