"""Which spells a wizard's own school trainer teaches, and the checks before one is bought.

Plain data and pure functions: nothing here reads the game, so `Tests/Engine` runs it with any
Python. `spell_training.py` does the travelling and clicking.

The lists are the game's own. `Tools/GameData/trainers.py` reads them from the installed
client's files (WizTrainingBehavior of each trainer, client build V_r814353); run it again
after a game update and compare. They stop at level 16 because this engine stays in Wizard
City, and they leave out the starter spell and every spell the game puts behind a quest.

The rule that keeps a training point from being spent by mistake: a row in the trainer window
is only ever chosen when it is on this list for the wizard's own school, the game shows it
enabled, the level it shows is the level listed here, and the cost it shows is "Free". The
game's own tutorial says so ("you may train spells in your School of Focus for free"), and
the cost column is still read every time instead of being assumed.
"""
import re
from dataclasses import dataclass
from typing import Optional

RAVENWOOD = "WizardCity/WC_Ravenwood"

# stats.school_id() values, as in Deimos's combat_objects.school_id_to_names.
SCHOOL_IDS = {2343174: "Fire", 72777: "Ice", 83375795: "Storm", 2448141: "Myth", 2330892: "Life",
              78318724: "Death", 1027491821: "Balance"}

# Output of Tools/GameData/trainers.py. "name" is what the trainer window shows.
PLANS = {
    "Fire": {"trainer": "Dalia Falmea", "object": "WC-RAV-NPC04", "zone": "WizardCity/Interiors/WC_SchoolFire",
             "position": (787.0, 9.5, 99.8),
             "spells": [{"name": "Fire Elf", "level": 5, "requires": "Fire Cat"},
                        {"name": "Glacial Shield", "level": 8, "requires": "Fire Elf"},
                        {"name": "Sunbird", "level": 10, "requires": "Glacial Shield"},
                        {"name": "Fire Trap", "level": 16, "requires": "Sunbird"}]},
    "Ice": {"trainer": "Lydia Greyrose", "object": "WC-RAV-NPC03", "zone": "WizardCity/Interiors/WC_SchoolFrost",
            "position": (761.5, 20.7, 147.8),
            "spells": [{"name": "Snow Serpent", "level": 5, "requires": "Frost Beetle"},
                       {"name": "Volcanic Shield", "level": 8, "requires": "Snow Serpent"},
                       {"name": "Evil Snowman", "level": 10, "requires": "Volcanic Shield"},
                       {"name": "Tower Shield", "level": 16, "requires": "Evil Snowman"}]},
    "Storm": {"trainer": "Halston Balestrom", "object": "WC-RAV-NPC05", "zone": "WizardCity/Interiors/WC_SchoolStorm",
              "position": (938.9, -1.2, 202.1),
              "spells": [{"name": "Lightning Bats", "level": 5, "requires": "Thunder Snake"},
                         {"name": "Thermic Shield", "level": 8, "requires": "Lightning Bats"},
                         {"name": "Storm Shark", "level": 10, "requires": "Thermic Shield"},
                         {"name": "Storm Trap", "level": 16, "requires": "Storm Shark"}]},
    "Myth": {"trainer": "Cyrus Drake", "object": "WC-RAV-NPC02", "zone": "WizardCity/Interiors/WC_SchoolMyth",
             "position": (807.5, 13.8, 100.0),
             "spells": [{"name": "Troll", "level": 5, "requires": "Bloodbat"},
                        {"name": "Myth Trap", "level": 8, "requires": "Troll"},
                        {"name": "Cyclops", "level": 10, "requires": "Myth Trap"},
                        {"name": "Ether Shield", "level": 16, "requires": "Cyclops"}]},
    "Life": {"trainer": "Moolinda Wu", "object": "WC-RAV-NPC01", "zone": "WizardCity/Interiors/WC_SchoolLife",
             "position": (760.2, 15.5, 100.0),
             "spells": [{"name": "Leprechaun", "level": 5, "requires": "Imp"},
                        {"name": "Legend Shield", "level": 8, "requires": "Leprechaun"},
                        {"name": "Sprite", "level": 10, "requires": "Legend Shield"},
                        {"name": "Spirit Armor", "level": 16, "requires": "Sprite"}]},
    # The Death school is gone from Ravenwood. Its professor, Dworgyn, teaches in Nightside; the
    # student Malorn Ashthorn teaches the same first five spells where the school stood.
    "Death": {"trainer": "Malorn Ashthorn", "object": "WC-RAV-NPC08", "zone": RAVENWOOD,
              "position": (229.3, 6034.8, -30.5),
              "after": "Later Death spells come from Dworgyn in Nightside, from level 18, and from quests.",
              "spells": [{"name": "Ghoul", "level": 5, "requires": "Dark Sprite"},
                         {"name": "Dream Shield", "level": 8, "requires": "Ghoul"},
                         {"name": "Banshee", "level": 10, "requires": "Dream Shield"},
                         {"name": "Vampire", "level": 16, "requires": "Banshee"}]},
    "Balance": {"trainer": "Arthur Wethersfield", "object": "WC-RAV-NPC09", "zone": RAVENWOOD,
                "position": (558.6, 445.0, 7.2),
                "spells": [{"name": "Scorpion", "level": 5, "requires": "Scarab"},
                           {"name": "Weakness", "level": 8, "requires": "Scorpion"},
                           {"name": "Locust Swarm", "level": 10, "requires": "Weakness"},
                           {"name": "Sandstorm", "level": 16, "requires": "Locust Swarm"}]},
}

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
    if shown == "free":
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


def plan_for(school: Optional[str]) -> Optional[dict]:
    return PLANS.get(school) if school else None


def finished(plan: dict, learned=()) -> bool:
    """True once every spell on the list is known: this trainer has nothing left to teach."""
    known = {name.casefold() for name in learned}
    return all(spell["name"].casefold() in known for spell in plan["spells"])


def what_comes_after(plan: dict) -> str:
    return plan.get("after", f"Higher spells come from {plan['trainer']} and from quests; this list stops at level 16.")


def reachable(plan: dict) -> bool:
    """Trainers standing outdoors in Ravenwood. Going into a school building is not built."""
    return plan["zone"] == RAVENWOOD


def due(plan: dict, level: int, learned=(), settled=None, dry_run: bool = False) -> list:
    """Listed spells worth a visit now, in the order the game teaches them.

    `learned` are spells already seen to be bought. `settled` maps a spell to what the last
    visit found: {"level": wizard level then, "dryRun": bool, "result": "..."}. A spell the
    trainer did not list (already known, or not sold there) is no reason for another visit,
    though every visit looks at it again. A spell the game would not sell for another reason
    is not asked for again until the wizard has gained a level. A spell a dry run already
    reported is left alone while dry run stays on.
    """
    settled = settled or {}
    known = {name.casefold() for name in learned}
    out = []
    for spell in plan["spells"]:
        if spell["level"] > level or spell["name"].casefold() in known:
            continue
        last = settled.get(spell["name"])
        if last and last.get("result") == "not offered":
            continue
        if last and last.get("level") == level and (last.get("result") != "would train" or dry_run):
            continue
        out.append(spell)
    return out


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
    named = [i for i, label in enumerate(labels) if re.search(r"\btrain|\bspells?\b", label, re.IGNORECASE)]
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
