"""Named spots of a zone from the game's own files (not in Deimos).

A "Go To" quest step is reached by walking into a named volume of the zone. The quest helper
gives no arrow for some quests (2026-11-26: "Find the Smiths" sends the wizard to a smith in
each Wizard City street, quest position 0,0,0), and no object of that name stands there. The
zone's archive (World-Zone.wad) lists its volumes in volumes.xml with their names and centres:
Golem Court's has one called "Golem Court Smith". Read here, nothing named in code.
"""
from __future__ import annotations

import os
import re

import gear_data
from gear_data import as_text, load_object, props

V_X, V_Y, V_Z = 0x7DB3F828, 0x7DB3F829, 0x7DB3F82A   # a volume's centre (same hashes as door_map.py)
SHAPES = ("STATIC_CLIENT_SERVER", "Sphere", "Box", "Cylinder")
_cache: dict = {}


def wad_name(zone: str) -> str:
    """"WizardCity-WC_Golem_Tower.wad" for "WizardCity/WC_Golem_Tower"."""
    return zone.replace("/", "-") + ".wad"


def _walk(value):
    if isinstance(value, dict):
        yield value
        for _key, inner in value["props"]:
            yield from _walk(inner)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


def parse_volumes(data: bytes) -> dict:
    """name -> (x, y, z) from a volumes.xml object file."""
    found = {}
    for obj in _walk(load_object(data)):
        fields = props(obj)
        if V_X not in fields:
            continue
        names = [as_text(v) for _k, v in obj["props"] if isinstance(v, (bytes, bytearray)) and as_text(v)]
        names = [n for n in names if n not in SHAPES and not n.startswith(("Enter_", "Exit_"))]
        if names:
            found.setdefault(names[0], tuple(gear_data.as_float(fields.get(k)) for k in (V_X, V_Y, V_Z)))
    return found


def volumes(zone: str, game_data: str | None = None) -> dict:
    """The named volumes of `zone`, or {} when its archive cannot be read."""
    if zone in _cache:
        return _cache[zone]
    result = {}
    root = gear_data.find_game_data(game_data)
    path = os.path.join(root, wad_name(zone)) if root else None
    if path and os.path.isfile(path):
        archive = gear_data.Wad(path)
        try:
            if "volumes.xml" in archive.files:
                result = parse_volumes(archive.read("volumes.xml"))
        except Exception:
            result = {}
        finally:
            archive.close()
    _cache[zone] = result
    return result


def _words(text: str) -> list:
    return re.findall(r"[a-z0-9']+", (text or "").lower())


def best_match(target: str, names) -> str | None:
    """The volume name that is the target (all of its words, in any order), or None."""
    want = _words(target)
    if not want:
        return None
    best = None
    for name in names:
        have = _words(name)
        if not have:
            continue
        if sorted(have) == sorted(want):
            return name
        if all(w in have for w in want) and (best is None or len(have) < len(_words(best))):
            best = name
    return best


_lang: dict = {}


def lang_table(name: str, game_data: str | None = None) -> dict:
    """key -> text of Root.wad's Locale/en-US/<name>.lang (UTF-16 lines: key, note, text)."""
    if name in _lang:
        return _lang[name]
    table = {}
    root = gear_data.find_game_data(game_data)
    if root:
        archive = gear_data.Wad(os.path.join(root, "Root.wad"))
        try:
            entry = f"Locale/en-US/{name}.lang"
            if entry in archive.files:
                lines = archive.read(entry).decode("utf-16", errors="ignore").splitlines()
                for i in range(1, len(lines) - 2, 3):
                    if lines[i]:
                        table[lines[i]] = lines[i + 2]
        except Exception:
            table = {}
        finally:
            archive.close()
    _lang[name] = table
    return table


def zone_display_name(zone: str, game_data: str | None = None) -> str | None:
    """"The Commons" for "WizardCity/WC_Hub": the zone's own display-name token in its
    gamedata.bin ("WizardZone_TheCommons") looked up in the game's strings. wizsprinter's
    zone list lacks some zones a quest names (The Commons, Ravenwood)."""
    root = gear_data.find_game_data(game_data)
    path = os.path.join(root, wad_name(zone)) if root else None
    if not path or not os.path.isfile(path):
        return None
    archive = gear_data.Wad(path)
    try:
        if "gamedata.bin" not in archive.files:
            return None
        data = archive.read("gamedata.bin")
    except Exception:
        return None
    finally:
        archive.close()
    for token in re.findall(rb"(WizardZone[A-Za-z]*)_([A-Za-z0-9_]+)", data):
        table, key = token[0].decode("latin-1"), token[1].decode("latin-1")
        text = lang_table(table, game_data).get(key)
        if text:
            return re.sub(r"<[^>]*>", "", text).strip()
    return None


_DOOR_WORDS = ("teleport", "zoneentry", "zone entry", "door", "portal", "exit", "entrance", "gate")


def is_door_name(name: str) -> bool:
    """A volume whose name says it moves the wizard to another zone ("TeleportVol_...",
    "TheCommonsZoneEntry", "Teleport to Fire Cave", "Exit"...)."""
    low = (name or "").lower()
    return any(word in low for word in _DOOR_WORDS)


def segment_distance(ax, ay, bx, by, px, py) -> float:
    """Distance from point p to the segment a-b, on the ground plane."""
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    cx, cy = ax + t * dx, ay + t * dy
    return ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5
