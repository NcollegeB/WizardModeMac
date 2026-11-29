"""Who teaches which spell, where they stand, and what each spell asks for, from the game's files.

Nothing here is a hand-written list. At run time the engine reads the installed client's own
data, the same files the client loads:
- every NPC template in Root.wad that carries a WizTrainingBehavior: the spells that trainer
  teaches, the level the game asks for, and the requirement tree of each (prerequisite spells,
  school, school quests);
- each spell's template for its school and the name the trainer window shows (Locale/en-US);
- every downloaded zone's gamedata.bin for where each trainer stands;
- AccessPass.xml for which zones are free to play;
- every NPC template that carries a PotionShopBehavior, and where each stands: the potion
  vendors of every world (Hilda Brewer in the Commons, and one in each world after it), so a
  potion trip can buy in the world he is in.
So it covers every world the game ships, and a game update needs nothing but a fresh read
(the result is cached in the run folder and thrown away when the files change).

The game server, not the client, decides where a door leads; door_map.py deals with that.
Nothing in this module touches the running game.

File formats: see gear_data.py. Property hashes below were identified from the data by their
values (Tools/GameData/trainers.py prints what this module reads).
"""
import json
import os
import re
import struct

import gear_data
from gear_data import as_int, as_text, load_object, props

P_BEHAVIORS = 0x47651BD2
P_BEHAVIOR_NAME = 0xBA9B842C
P_TRAINING_LIST = 0x80CE8EA7
P_SPELL_NAME = 0xA03F077C      # a training entry's spell, and the spell a requirement asks for
P_LEVEL = 0x7085724E
P_REQUIREMENTS = 0xD6E10342
P_TEMPLATE_NAME = 0x665CD49C   # a spell template's own name
P_SPELL_SCHOOL = 0x79563758
P_DISPLAY_KEY = gear_data.P_DISPLAY_KEY
P_OBJECT_NAME = gear_data.P_OBJECT_NAME
T_REQ_LIST = gear_data.T_REQ_LIST
T_REQ_SCHOOL = gear_data.T_REQ_SCHOOL
T_REQ_SPELL = 0x622850FC
T_REQ_QUEST = 0x023DA487
P_REQ_QUEST = 0x7A80F14E
LOCATION = b"\xa0\x00\x00\x00\x1b\xdc\x7e\x85"   # a placed object's position in gamedata.bin
INSTANCE = re.compile(rb"([\x20-\x7e]{3,80}?) instance")
FREE_PASS = "FreeToPlay"
POTION_SHOP = "PotionShopBehavior"   # the behavior the potion vendors' templates carry (Root.wad)


def zone_of_wad(file_name) -> str:
    """"WizardCity-Interiors-WC_SchoolFire.wad" -> "WizardCity/Interiors/WC_SchoolFire"."""
    return os.path.basename(file_name)[:-4].replace("-", "/")


def world_of(zone) -> str:
    return (zone or "").split("/")[0]


# --- requirements ---------------------------------------------------------------------------

def parse_requirements(node):
    """The requirement tree as plain data: lists (with "join" AND/OR and "not"), and the checks a
    trainer uses: school, spell (a prerequisite) and quest (a quest that must be complete)."""
    if not isinstance(node, dict):
        return None
    fields = props(node)
    out = {"not": fields.get(gear_data.P_REQ_NOT) is True,
           "join": "OR" if as_text(fields.get(gear_data.P_REQ_JOIN)) == "ROP_OR" else "AND"}
    if node["type"] == T_REQ_LIST:
        children = fields.get(gear_data.P_REQ_CHILDREN)
        children = children if isinstance(children, list) else ([children] if isinstance(children, dict) else [])
        out.update(kind="list", items=[parsed for parsed in map(parse_requirements, children) if parsed])
    elif node["type"] == T_REQ_SCHOOL:
        out.update(kind="school", school=as_text(fields.get(gear_data.P_REQ_SCHOOL)))
    elif node["type"] == T_REQ_SPELL:
        out.update(kind="spell", spell=as_text(fields.get(P_SPELL_NAME)))
    elif node["type"] == T_REQ_QUEST:
        out.update(kind="quest", quest=as_text(fields.get(P_REQ_QUEST)), title=as_text(fields.get(P_DISPLAY_KEY)))
    else:
        out.update(kind="unknown", type=f"{node['type']:#010x}")
    return out


def _combine(before, now, join):
    if join == "OR":
        if "yes" in (before, now):
            return "yes"
        return "no" if before == now == "no" else "maybe"
    if "no" in (before, now):
        return "no"
    return "yes" if before == now == "yes" else "maybe"


def evaluate(tree, school, known):
    """(state, quests) for a wizard of `school` who knows the spell templates in `known`.

    state is "yes" (the game will offer it), "no" (it will not), or "maybe" (it depends on
    something the files cannot tell, almost always a school quest). quests are the
    requirement nodes still in play for this school, so the reason can be shown.
    """
    if not tree:
        return "yes", []
    kind = tree["kind"]
    quests = []
    if kind == "list":
        state = None
        for child in tree["items"]:
            value, found = evaluate(child, school, known)
            state = value if state is None else _combine(state, value, child["join"])
            if value != "no":
                quests += found
        state = state or "yes"
    elif kind == "school":
        state = "yes" if tree["school"] == school else "no"
    elif kind == "spell":
        state = "yes" if tree["spell"] in known else "no"
    elif kind == "quest":
        state, quests = "maybe", [tree]
    else:
        state = "maybe"
    if tree["not"]:
        state, quests = {"yes": "no", "no": "yes"}.get(state, state), []
    return state, (quests if state != "no" else [])


def prerequisites(tree, school) -> list:
    """Spell templates the tree asks for, in the branches that apply to this school."""
    if not tree or tree["not"]:
        return []
    if tree["kind"] == "spell":
        return [tree["spell"]]
    if tree["kind"] != "list":
        return []
    out = []
    for child in tree["items"]:
        if evaluate(child, school, set())[0] == "no" and not any(n["kind"] == "spell" for n in _nodes(child)):
            continue  # another school's branch
        out += prerequisites(child, school)
    return out


def _nodes(tree):
    yield tree
    for child in tree.get("items", ()):
        yield from _nodes(child)


# --- reading the files ------------------------------------------------------------------------

class TrainerBook:
    """Every trainer the installed game has placed, with what they teach.

    trainers() -> [{"npc", "name", "zone", "position", "spells": [{"template", "name", "school",
    "level", "needs"}]}]; "needs" is the requirement tree from parse_requirements.
    """

    VERSION = 2   # 2: the potion vendors as well

    def __init__(self, game_data=None, cache_file=None):
        self.library = gear_data.GearLibrary(game_data)  # the root archive, the manifest, the text files
        self.game_data = self.library.game_data
        self.cache_file = cache_file
        self._data = None
        self._names = {}

    def available(self) -> bool:
        return self.game_data is not None

    # A zone downloaded since the last read can hold a trainer, so the stamp covers every
    # archive as well as the root one.
    def stamp(self):
        out = []
        for name in sorted(os.listdir(self.game_data)):
            if name.endswith(".wad"):
                info = os.stat(os.path.join(self.game_data, name))
                out.append([name, info.st_size, int(info.st_mtime)])
        return out

    def data(self) -> dict:
        if self._data is None and self.available():
            stamp = self.stamp()
            cached = self._load_cache()
            if cached and cached.get("version") == self.VERSION and cached.get("stamp") == stamp:
                self._data = cached
            else:
                self._data = dict(self.read(), version=self.VERSION, stamp=stamp)
                self._save_cache()
        return self._data or {"trainers": [], "free": [], "paid": [], "vendors": []}

    def trainers(self) -> list:
        """Every placed trainer. A trainer also placed in a quest's private copy of his building
        (a zone named ..._Instanced) is kept only where he normally stands: the copy is only
        open while that quest sends him there."""
        trainers = self.data()["trainers"]
        normal = {(t["npc"], t["zone"]) for t in trainers}
        return [t for t in trainers if not (t["zone"].endswith("_Instanced") and (t["npc"], t["zone"][:-len("_Instanced")]) in normal)]

    def potion_vendors(self) -> list:
        """Every placed potion vendor: [{"npc", "name", "zone", "position"}]. A vendor placed only
        in a quest's private copy of a zone (..._Instanced) is left out, as trainers are."""
        vendors = self.data().get("vendors", [])
        return [v for v in vendors if not v["zone"].endswith("_Instanced")]

    def free_to_play(self, zone):
        """True for a zone the game lists as free, False for one only a pass or membership opens,
        None for one it does not list (the client still asks the server when he walks in)."""
        data = self.data()
        if zone in data["free"]:
            return True
        return False if zone in data["paid"] else None

    def _load_cache(self):
        if not self.cache_file:
            return None
        try:
            with open(self.cache_file, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _save_cache(self):
        if not self.cache_file or not self._data:
            return
        try:
            with open(self.cache_file + ".tmp", "w", encoding="utf-8") as f:
                json.dump(self._data, f)
            os.replace(self.cache_file + ".tmp", self.cache_file)
        except OSError:
            pass

    def read(self) -> dict:
        root = self.library._root()
        templates, sellers = {}, {}
        for name in root.files:
            if name.startswith("ObjectData/") and name.endswith(".xml"):
                raw = root.read(name)
                if b"WizTrainingBehavior" in raw:
                    with_entries = self._trainer_template(raw)
                    if with_entries:
                        templates[with_entries["npc"]] = with_entries
                if POTION_SHOP.encode() in raw:
                    seller = self._vendor_template(raw)
                    if seller:
                        sellers[seller["npc"]] = seller
        spells = self._spells({entry["template"] for t in templates.values() for entry in t["spells"]})
        trainers, vendors = [], []
        placed = self._placements(set(templates) | set(sellers))
        for npc, places in placed.items():
            if npc in sellers:
                vendors.extend({"npc": npc, "name": sellers[npc]["name"], "zone": zone, "position": position}
                               for zone, position in places)
            if npc not in templates:
                continue
            template = templates[npc]
            entries = []
            for entry in template["spells"]:
                spell = spells.get(entry["template"])
                if spell:
                    entries.append(dict(entry, name=spell["name"], school=spell["school"]))
            for zone, position in places:
                trainers.append({"npc": npc, "name": template["name"], "zone": zone, "position": position, "spells": entries})
        trainers.sort(key=lambda t: (t["zone"], t["npc"]))
        vendors.sort(key=lambda v: (v["zone"], v["npc"]))
        free, paid = self._access()
        return {"trainers": trainers, "free": free, "paid": paid, "vendors": vendors}

    def _vendor_template(self, raw):
        """{"npc", "name"} for an NPC template one of whose behaviors is the potion shop."""
        try:
            fields = props(load_object(raw))
        except ValueError:
            return None
        behaviors = fields.get(P_BEHAVIORS)
        for behavior in behaviors if isinstance(behaviors, list) else []:
            if isinstance(behavior, dict) and (as_text(props(behavior).get(P_BEHAVIOR_NAME)) or "").startswith("PotionShop"):
                npc = as_text(fields.get(P_OBJECT_NAME))
                if npc:
                    return {"npc": npc, "name": self.library.shown_name(as_text(fields.get(P_DISPLAY_KEY))) or npc}
        return None

    def _trainer_template(self, raw):
        try:
            fields = props(load_object(raw))
        except ValueError:
            return None
        behaviors = fields.get(P_BEHAVIORS)
        for behavior in behaviors if isinstance(behaviors, list) else []:
            if not isinstance(behavior, dict):
                continue
            values = props(behavior)
            if as_text(values.get(P_BEHAVIOR_NAME)) != "WizTrainingBehavior":
                continue
            entries = []
            listed = values.get(P_TRAINING_LIST)
            for item in listed if isinstance(listed, list) else []:
                if not isinstance(item, dict):
                    continue
                entry = props(item)
                level = entry.get(P_LEVEL)
                if not isinstance(level, (bytes, bytearray)) or len(level) != 4:
                    continue  # no level at all: a spellement or fusion counter, not a trainer's list
                entries.append({"template": as_text(entry.get(P_SPELL_NAME)), "level": as_int(level),
                                "needs": parse_requirements(entry.get(P_REQUIREMENTS))})
            npc = as_text(fields.get(P_OBJECT_NAME))
            if npc and entries:
                return {"npc": npc, "name": self.library.shown_name(as_text(fields.get(P_DISPLAY_KEY))) or npc, "spells": entries}
        return None

    def _spells(self, wanted) -> dict:
        """template name -> {"name": shown name, "school"} for every wanted spell."""
        root = self.library._root()
        by_stem = {}
        for name in root.files:
            if name.startswith("Spells/") and name.endswith(".xml"):
                by_stem.setdefault(name.rsplit("/", 1)[-1][:-4].casefold(), []).append(name)
        out = {}

        def take(file_name):
            try:
                fields = props(load_object(root.read(file_name)))
            except (ValueError, KeyError):
                return
            template = as_text(fields.get(P_TEMPLATE_NAME))
            if template in wanted and template not in out:
                out[template] = {"name": self.library.shown_name(as_text(fields.get(P_DISPLAY_KEY))) or template,
                                 "school": as_text(fields.get(P_SPELL_SCHOOL))}

        for template in wanted:
            for file_name in by_stem.get(template.casefold(), ()):
                take(file_name)
        missing = [template for template in wanted if template not in out]
        if missing:  # a few spells live in files of another name; one pass over the rest finds them
            needles = [template.encode() for template in missing]
            for files in by_stem.values():
                for file_name in files:
                    raw = root.read(file_name)
                    if any(needle in raw for needle in needles):
                        take(file_name)
        return out

    def _placements(self, npcs) -> dict:
        """npc -> [(zone, (x, y, z))] from every downloaded zone's placed objects."""
        out = {}
        for file_name in sorted(os.listdir(self.game_data)):
            if not file_name.endswith(".wad") or file_name == "Root.wad" or "WorldData" in file_name:
                continue
            try:
                archive = gear_data.Wad(os.path.join(self.game_data, file_name))
            except (OSError, ValueError):
                continue
            try:
                if "gamedata.bin" not in archive.files:
                    continue
                data = archive.read("gamedata.bin")
            finally:
                archive.close()
            previous = 0
            for match in INSTANCE.finditer(data):
                npc = match.group(1).decode("latin-1")
                if npc in npcs:
                    at = data.rfind(LOCATION, previous, match.start())
                    if at >= 0:
                        position = [round(v, 1) for v in struct.unpack_from("<fff", data, at + 8)]
                        out.setdefault(npc, []).append((zone_of_wad(file_name), position))
                previous = match.end()
        return out

    def _access(self):
        """(zones free to play, zones listed only under some pass) from AccessPass.xml."""
        try:
            text = self.library._root().read("AccessPass.xml").decode("utf-8-sig", errors="replace")
        except KeyError:
            return [], []
        free, paid = set(), set()
        for key, body in re.findall(r'<AccessPass Key="([^"]*)"[^>]*>(.*?)</AccessPass>', text, re.S):
            zones = set(re.findall(r"<Zone>([^<]+)</Zone>", body))
            (free if key == FREE_PASS else paid).update(zones)
        return sorted(free), sorted(paid - free)

    # --- names for what the running client reports ------------------------------------------

    def template_name(self, template_id):
        """The template name of a spell the client knows by id (the spellbook keeps ids)."""
        template_id = int(template_id) & 0xFFFFFFFF
        if template_id not in self._names:
            name = None
            try:
                file_name = self.library.file_for(template_id)
                if file_name and file_name.startswith("Spells/"):
                    name = as_text(props(load_object(self.library._root().read(file_name))).get(P_TEMPLATE_NAME)) or None
            except Exception:
                name = None
            self._names[template_id] = name
        return self._names[template_id]

    def quest_title(self, key):
        return self.library.shown_name(key) or ""

    def close(self):
        self.library.close()
