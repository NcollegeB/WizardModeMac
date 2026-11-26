"""Questing beyond Wizard City, and the membership wall that ends it (not in Deimos).

The user's rule (2026-11-26): "just keep going until he hits a membership wall", with nothing
hard-coded per world. So no world stops questing. What does is the game itself refusing an
area: walking into one that needs a membership or crowns brings up one of its pay-to-play
windows (names from its own GUI files: PayToPlay, AccessPassOffer, buyAccessPassWindow, and
the unnamed AccessPass2Slots / AccessPass3Slots holding "subscribeBG"), saying "To play in ...
you will need to either Pay by Zone OR upgrade to a Membership!". The engine presses No Thanks
or Cancel there and stops. No button that buys, subscribes or opens the store is ever pressed.
(The game's own list, Root.wad AccessPass.xml, leaves Krokotopia's Oasis, World Teleporter,
shops and Balance school free; the Pyramid of the Sun on needs the area pass or a membership.)

The engine still never uses a Spiral door itself (engine.refuse_other_world).

The zone helpers here only read what wizsprinter's navigator already ships
(traversalData/zoneMap.txt, displayZones.txt) for whatever world the wizard stands in.

Nothing here imports wizwalker, so all of it can be tested on any Python.
"""
from __future__ import annotations

import contextlib
import re


def world_of(zone) -> str:
    """"Krokotopia" for "Krokotopia/KT_Hub": the first part of a zone's path."""
    return (zone or "").split("/")[0]


def same_world(zone, other) -> bool:
    return bool(world_of(zone)) and world_of(zone) == world_of(other)


# --- zone names and places -----------------------------------------------------------

_WORLD_PREFIX = re.compile(r"^[A-Z]{2,3}_")  # WC_, KT_, MB_, PA_ ...
_NUMBERED_PART = re.compile(r"_T\d+$")       # WC_HauntedCave_T1: a building or cave of that street


def squash(text) -> str:
    return "".join(ch for ch in (text or "").lower() if ch.isalnum())


def _without_the(text) -> str:
    text = (text or "").strip()
    return text[4:] if text.lower().startswith("the ") else text


def zone_stem(zone) -> str:
    """"Triton" for "WizardCity/WC_Streets/WC_Triton", "AltarOfKings" for "Krokotopia/KT_Pyramid/KT_AltarOfKings"."""
    return _WORLD_PREFIX.sub("", (zone or "").split("/")[-1])


def parse_display_zones(lines) -> list:
    """[(world, zone, display name)] from wizsprinter's traversalData/displayZones.txt.

    Lines are "World;Zone;display name". Some are off: "Krokotopia;;Krokotopia/KT_Hub;the oasis"
    has an extra field, so wizsprinter's own lookup never finds the Oasis, and "Krokopia;..."
    misspells its world. So the zone is the field with a slash in it, its world is the zone's
    first part, and the name is the last field."""
    out = []
    for line in lines:
        parts = [part.strip() for part in line.strip().split(";")]
        if len(parts) < 3:
            continue
        zone = next((part for part in parts[1:-1] if "/" in part), None)
        if zone and parts[-1]:
            out.append((world_of(zone), zone, parts[-1]))
    return out


def display_name(entries, zone) -> str | None:
    return next((name for _world, path, name in entries if path == zone), None)


def zone_for_place(entries, world, place) -> str | None:
    """The zone of `world` a quest calls `place` ("The Oasis", "Triton Avenue"), or None.

    Only the world given is looked at: asked for a zone in another world, the navigator would
    walk to the Spiral door and use it. The best match wins: the same name, then the place
    being part of the name (how wizsprinter matches), then the name being part of the place;
    the file's order breaks ties."""
    wanted = squash(_without_the(place))
    if not wanted:
        return None
    best, best_score = None, 0
    for entry_world, zone, name in entries:
        have = squash(_without_the(name))
        if entry_world != world or not have:
            continue
        score = 3 if have == wanted else 2 if wanted in have else 1 if have in wanted else 0
        if score > best_score:
            best, best_score = zone, score
    return best


def zone_named_in(zone, objective, entries=(), numbered_parts=True) -> bool:
    """True when the objective's place ("... in Triton Avenue", "... in The Oasis") is this zone.

    By the zone's own name without its world prefix ("Triton" in "triton avenue") or by its
    display name ("the oasis" for KT_Hub, "altar of the kings" for KT_AltarOfKings).
    numbered_parts=False: a numbered part of a street ("WC_OldeTown_T2", a building) is not the
    street itself."""
    text = squash(objective)
    if not text or not zone:
        return False
    stem = zone_stem(zone)
    if _NUMBERED_PART.search(stem):
        if not numbered_parts:
            return False
        stem = _NUMBERED_PART.sub("", stem)
    if squash(stem) and squash(stem) in text:
        return True
    name = squash(_without_the(display_name(entries, zone)))
    return bool(name) and name in text


def ordered_worlds(ordered, names, zone_prefixes=None) -> list:
    """[(key, name)] in the game's story order, from Root.wad's own strings: OrderedWorlds.lang
    ("World_1" -> "Wizard City", "World_4" -> "Mooshu") gives the order, and WorldNames.lang
    ("MooShu" -> "MooShu", "DragonSpire" -> "Dragonspyre") the key that zone paths start with.
    Names are matched without case or spaces ("Mooshu" is "MooShu"). With `zone_prefixes` (say,
    the worlds the navigator has a Spiral door for), a key not among them is left out. (The game's
    zone files cannot tell: a world's arrive only once it has been visited.)"""
    keys_by_name = {}
    for key, text in names.items():
        name = squash(text)
        if name and (name not in keys_by_name or squash(key) == name):
            keys_by_name[name] = key   # a key spelled like its name wins ("MooShu" over another "MooShu")
    out = []
    slots = sorted((k for k in ordered if re.fullmatch(r"World_\d+", k or "")), key=lambda k: int(k.split("_")[1]))
    for slot in slots:
        key = keys_by_name.get(squash(ordered[slot]))
        if not key or key in (k for k, _ in out):
            continue
        if zone_prefixes is not None and key not in zone_prefixes:
            continue
        out.append((key, (names.get(key) or ordered[slot]).strip()))
    return out


def spiral_door_zones(location_lines) -> dict:
    """{world: zone} of each world's Spiral door, from wizsprinter's traversalData/
    uniqueObjectLocations.txt ("ZONEDOOR;x;y;z;Krokotopia/KT_WorldTeleporter"). Coming through
    the Spiral door, a wizard arrives in that zone."""
    out = {}
    for line in location_lines:
        parts = [part.strip() for part in line.strip().split(";")]
        if len(parts) >= 5 and parts[0] == "ZONEDOOR" and "/" in parts[4]:
            out.setdefault(world_of(parts[4]), parts[4])
    return out


def spiral_door_spot(location_lines, world):
    """(x, y, z, zone) of `world`'s Spiral door, or None."""
    for line in location_lines:
        parts = [part.strip() for part in line.strip().split(";")]
        if len(parts) >= 5 and parts[0] == "ZONEDOOR" and world_of(parts[4]) == world:
            with contextlib.suppress(ValueError):
                return float(parts[1]), float(parts[2]), float(parts[3]), parts[4]
    return None


def travel_zones(zone_map_lines, world) -> set:
    """Every zone of `world` on wizsprinter's traversalData/zoneMap.txt: the zones its
    navigator can start from."""
    zones = set()
    for line in zone_map_lines:
        for part in line.strip().split(";"):
            if world and part.startswith(world + "/"):
                zones.add(part)
    return zones


# --- membership walls ----------------------------------------------------------------

# The game's pay-to-play windows (GUI/AccessPass.gui, AccessPass2Slots.gui, AccessPass3Slots.gui,
# AccessPassOffer.gui, PayToPlay.gui). AccessPass2Slots and 3Slots have no name of their own, so
# their "subscribeBG" is what is found.
WALL_WINDOWS = ("PayToPlay", "AccessPassOffer", "buyAccessPassWindow", "subscribeBG")
# Buttons only an offer for an area has: Pay by Zone with crowns, or rent the area.
AREA_BUTTONS = ("btnAccessPass", "btnRentAccessPass")
# The only buttons ever pressed on such a window, in this order.
DECLINE_BUTTONS = ("btnNoThanks", "btnCancel")
# Big window trees that never hold one: not walked, to keep the look every few seconds cheap.
NOT_WALKED = ("windowHUD",)
# The game's own words for an area it wants paid for (GUI.lang AccessPassZones, PayToPlay,
# PremiumArea, 00000756; WizardZone.lang SubscriberOnlyZoneText), plain or still as the string
# tags a window can hold.
WALL_PHRASES = ("pay by zone", "upgrade to a membership", "access pass holders", "only available to subscribers",
                "zone is for subscribers only", "premium zone", "unlocks these premium areas",
                "accesspasszones", "gui_premiumarea", "subscriberonlyzone")
# Labels of message box buttons that may close a wall, and words that keep a button from ever
# being pressed.
DECLINE_LABELS = ("no thanks", "not now", "cancel", "close", "no", "exit", "ok")
NEVER_LABELS = ("buy", "purchase", "pay", "unlock", "upgrade", "subscribe", "member", "crowns", "yes", "accept", "rent")

_TAG = re.compile(r"<[^>]*>")


def plain(text) -> str:
    return " ".join(_TAG.sub(" ", text or "").split())


def is_wall_text(text) -> bool:
    """True for the game's words for an area that needs a membership or crowns."""
    raw = (text or "").lower()
    return any(phrase in raw or phrase in plain(raw) for phrase in WALL_PHRASES)


def wall_place(text) -> str | None:
    """"the Pyramid of the Sun" from "To play in the Pyramid of the Sun you will need to either
    Pay by Zone OR upgrade to a Membership!", else None."""
    match = re.search(r"to play in (.+?) you will need", plain(text), re.IGNORECASE)
    return match.group(1).strip() if match else None


def decline_label(labels) -> int | None:
    """Index of the button to press on a message box that is a wall, or None: a No Thanks or
    Cancel kind of button, never one that buys, subscribes or agrees to anything. An OK is
    pressed only when it is the only button."""
    cleaned = [plain(label).lower().strip() for label in labels]
    safe = [i for i, label in enumerate(cleaned) if not any(word in label.split() for word in NEVER_LABELS)]
    for wanted in DECLINE_LABELS:
        if wanted == "ok" and len(labels) != 1:
            continue
        for i in safe:
            if cleaned[i] == wanted:
                return i
    return None


async def _name(window) -> str:
    with contextlib.suppress(Exception):
        return await window.name() or ""
    return ""


async def _visible(window) -> bool:
    with contextlib.suppress(Exception):
        return bool(await window.is_visible())
    return False


async def _children(window) -> list:
    with contextlib.suppress(Exception):
        return list(await window.children())
    return []


async def find_wall(root, max_depth=4, max_windows=800):
    """A pay-to-play window on screen, or None.

    Returns {"panel": its name, "decline": the button to press (or None), "decline_name",
    "texts": what it says, "buttons": the button names in it, "area": True when it is an offer
    for an area (a membership wall), False for other upsells}. Only visible windows are walked,
    down to max_depth below the root; the windows inside a panel are walked in full."""
    pending, seen = [(root, 0)], 0
    while pending and seen < max_windows:
        window, depth = pending.pop(0)
        seen += 1
        if depth and not await _visible(window):
            continue
        name = await _name(window)
        if name in WALL_WINDOWS:
            wall = await _describe_wall(window, name)
            if wall is not None:
                return wall
            continue  # a box that only borrows the name (see _describe_wall)
        if depth < max_depth and name not in NOT_WALKED:
            pending.extend((child, depth + 1) for child in await _children(window))
    return None


async def _describe_wall(panel, panel_name, limit=300):
    texts, buttons, names, decline, looked = [], [], set(), {}, 0
    stack = [panel]
    while stack and looked < limit:
        window = stack.pop()
        looked += 1
        for child in await _children(window):
            if not await _visible(child):
                continue
            name = await _name(child)
            names.add(name)
            text = ""
            with contextlib.suppress(Exception):
                text = plain(await child.maybe_text())
            if name.lower().startswith("btn") or name.lower().endswith(("button", "btn")):
                buttons.append(name)
                if name in DECLINE_BUTTONS and name not in decline:
                    decline[name] = child
            elif text:
                texts.append(text)
            stack.append(child)
    if panel_name == "buyAccessPassWindow" and "AccessPassWindow" not in names and "btnBuy" not in buttons:
        # The game's confirm boxes (ConfirmWith3DView.gui, ConfirmWithWordWindow.gui) reuse this
        # name for a Confirm or Delete question. Not a wall, and not the engine's to answer.
        return None
    choice = next((name for name in DECLINE_BUTTONS if name in decline), None)
    area = (panel_name == "buyAccessPassWindow" or any(name in AREA_BUTTONS for name in buttons)
            or any(is_wall_text(text) for text in texts))
    return {"panel": panel_name, "decline": decline.get(choice), "decline_name": choice, "texts": texts[:12],
            "buttons": buttons[:20], "area": area}
