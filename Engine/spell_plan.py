"""Which trainer to visit and for which spells, and the checks before a spell is bought.

Pure functions over what trainer_data.py reads from the game's own files (every placed trainer,
the spells each teaches, the level and the requirement tree of each). Nothing here is a list
of spells or trainers, and nothing here touches the game, so `Tests/EngineTests` runs it anywhere.

A wizard only ever learns spells of his own school here: a trainer's entry counts when the
spell's own school, from its template, is the wizard's. The game's tutorial says those are
free ("you may train spells in your School of Focus for free"), and the cost column is still
read every time instead of being assumed: a row is only ever chosen when its spell is one of
these, the game shows it enabled, the level it shows is the level the files give, and the
cost it shows is "Free".

Requirements are read per school. A spell whose tree says "yes" for this wizard is a reason
to go. One that depends on a school quest ("maybe": the files cannot tell whether he has done
it) is not a reason on its own, but is tried when he is at that trainer anyway; the game greys
it out if the quest is not done. A spell whose prerequisite is another spell he will learn
earlier in the same visit counts as "yes".
"""
import re
from dataclasses import dataclass
from typing import Optional

import phrases
from trainer_data import evaluate

# stats.school_id() values, as in Deimos's combat_objects.school_id_to_names.
SCHOOL_IDS = {2343174: "Fire", 72777: "Ice", 83375795: "Storm", 2448141: "Myth", 2330892: "Life",
              78318724: "Death", 1027491821: "Balance"}

_TAG = re.compile(r"<[^>]*>")
CONFIRMATION_TEXT = "add this spell to your spellbook"  # GUI.lang TrainConfirmationMsg


def clean(text) -> str:
    """Window text without layout tags such as <center>."""
    return _TAG.sub("", text or "").replace("\\n", " ").replace("\n", " ").strip()


def same(a, b) -> bool:
    return clean(a).casefold() == clean(b).casefold() != ""


def parse_number(text) -> Optional[int]:
    """The single whole number in a level, cost or training point field."""
    found = re.findall(r"\d+", clean(text))
    return int(found[0]) if len(found) == 1 else None


def parse_cost(text) -> Optional[int]:
    """Training points a row costs: "Free" is 0. None when the text is anything unexpected."""
    shown = clean(text).casefold()
    if shown == phrases.TRAINER_FREE:
        return 0
    return int(shown) if shown.isdigit() else None


@dataclass(frozen=True)
class Row:
    """One line of the trainer window as the game shows it."""
    slot: int
    name: str
    level: Optional[int]
    cost: Optional[int]
    greyed: bool
    page: int = 1
    level_text: str = ""  # the raw texts, kept for the event log
    cost_text: str = ""


def lessons(trainer: dict, school: str) -> list:
    """A trainer's entries for spells of this school, lowest level first."""
    return sorted((spell for spell in trainer["spells"] if spell["school"] == school), key=lambda spell: spell["level"])


# What a visit found that is not worth another trip at the same level, and what never is.
NEVER_AGAIN = ("not offered",)
PRICED = re.compile(r"^costs \d+ training point")


def skip(settled: dict, spell: dict, level: int, dry_run: bool) -> bool:
    """A spell an earlier visit already answered for: the trainer did not list it (known, or
    not sold there: never again), wanted training points (never again: the price does not
    change), or the game refused it at this level (again at the next level). A dry run's
    "would train" is left alone while dry run stays on."""
    last = (settled or {}).get(spell["template"])
    if not last:
        return False
    result = last.get("result", "")
    if result in NEVER_AGAIN or PRICED.match(result):
        return True
    return last.get("level") == level and (result != "would train" or dry_run)


def due(trainer: dict, school: str, level: int, known=(), settled=None, dry_run: bool = False):
    """(wanted, maybe) at one trainer: spells to go for, and spells to try while there.

    `known` are spell templates the wizard has (from his spellbook, or seen bought).
    """
    have = set(known)
    wanted, maybe = [], []
    for spell in lessons(trainer, school):
        if spell["level"] > level or spell["template"] in have or skip(settled, spell, level, dry_run):
            continue
        state, quests = evaluate(spell.get("needs"), school, have)
        if state == "yes":
            wanted.append(spell)
            have.add(spell["template"])
        elif state == "maybe":
            maybe.append(dict(spell, quests=[q.get("title") or q.get("quest") for q in quests]))
    return wanted, maybe


def choose(trainers, school: str, level: int, known=(), settled=None, dry_run: bool = False, trip=None):
    """The visit to make: (trainer, wanted, maybe, way) or (None, [], [], reasons).

    `trip(trainer)` says how he would get there: a dict with "cost" (lower is nearer), or with
    "why" when he cannot. A spell several trainers teach is taken from the nearest. Among
    trainers with something to go for, the nearest wins, then the one with the most.
    """
    trip = trip or (lambda trainer: {"cost": 0})
    options, reasons, taken = [], {}, set()
    ways = {}
    for trainer in trainers:
        wanted, maybe = due(trainer, school, level, known, settled, dry_run)
        if not wanted:
            continue
        key = (trainer["zone"], trainer["npc"])
        ways[key] = way = trip(trainer)
        if "why" in way:
            for spell in wanted:
                reasons.setdefault(spell["template"], f"{trainer['name']}: {way['why']}")
            continue
        options.append((way["cost"], trainer, wanted, maybe, way))
    options.sort(key=lambda option: (option[0], -len(option[2])))
    for cost, trainer, wanted, maybe, way in options:
        fresh = [spell for spell in wanted if spell["template"] not in taken]
        if fresh:
            return trainer, fresh, [spell for spell in maybe if spell["template"] not in taken], way
    return None, [], [], {template: why for template, why in reasons.items() if template not in taken}


def outgrown(trainers, school: str, known=()) -> bool:
    """True when the wizard knows every spell of his school that a placed trainer teaches."""
    spells = {spell["template"] for trainer in trainers for spell in lessons(trainer, school)}
    return bool(spells) and spells <= set(known)


def choose_row(rows, spell: dict, wizard_level: int, training_points_allowed: int = 0):
    """(row, "ok") when the game offers exactly this spell on the listed terms, else (None, why not)."""
    matches = [row for row in rows if same(row.name, spell["name"])]
    if not matches:
        return None, "not offered"
    if len(matches) > 1:
        return None, "listed more than once"
    row = matches[0]
    if row.greyed:
        return None, "greyed out by the game"
    if row.level is None:
        return None, "level not readable"
    if row.level != spell["level"]:
        return None, f"the game lists level {row.level}, the plan says {spell['level']}"
    if row.level > wizard_level:
        return None, f"needs level {row.level}"
    if row.cost is None:
        return None, "cost not readable"
    if row.cost > training_points_allowed:
        return None, f"costs {row.cost} training point{'s' if row.cost != 1 else ''}"
    return row, "ok"


def selection_confirmed(spell_name: str, preview_label: str, checked_slots, slot: int) -> bool:
    """After clicking a row: the preview pane names the spell, or (if that pane has no text) the
    row is the only one checked. A preview naming anything else is never accepted."""
    label = clean(preview_label)
    if label:
        return same(label, spell_name)
    return list(checked_slots) == [slot]


def is_training_confirmation(caption: str) -> bool:
    return CONFIRMATION_TEXT in clean(caption).casefold()


def yes_button(buttons) -> Optional[str]:
    """Name of the one visible button labelled Yes. `buttons` is [(name, text, visible)]."""
    yes = [name for name, text, visible in buttons if visible and clean(text).casefold() == "yes"]
    return yes[0] if len(yes) == 1 else None


def training_option(options) -> Optional[int]:
    """Index of the NPC menu entry that opens training. `options` are the raw button texts.

    A trainer who also has a quest shows a menu: the quest's title, and the training entry.
    Seen live on 2026-11-23, the training entry's text came back empty once layout tags were
    removed, so three things are tried in order, each only if it points at exactly one entry:
    a visible label saying train or spell; a label that is only a tag naming training (such
    as <string;GUI_Training>); the one entry with no readable label among labelled ones.
    """
    labels = [clean(text) for text in options]
    named = [i for i, label in enumerate(labels) if phrases.TRAINER_ENTRY.search(label)]
    if len(named) == 1:
        return named[0]
    if named:
        return None
    tagged = [i for i, text in enumerate(options) if not labels[i] and re.search(r"train", text or "", re.IGNORECASE)]
    if len(tagged) == 1:
        return tagged[0]
    blank = [i for i, label in enumerate(labels) if not label]
    if len(blank) == 1 and len(options) > 1 and not tagged:
        return blank[0]
    return None


def learned_confirmed(spells_before: Optional[int], spells_after: Optional[int], points_before: Optional[int],
                      points_after: Optional[int], cost: int, row_still_offered: bool) -> bool:
    """True when the game shows the spell was bought at the expected price."""
    if points_before is not None and points_after is not None and points_before - points_after != cost:
        return False
    if spells_before is not None and spells_after is not None:
        return spells_after == spells_before + 1
    return not row_still_offered
