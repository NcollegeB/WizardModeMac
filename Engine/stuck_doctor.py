"""What stopped the wizard, and the way out that fits it (not in Deimos).

The user, 2026-11-26, after he stood in Grizzleheim for 5 minutes: "how can we code this in to
figure out if he gets stuck what happened" "and how he can get back". The stall check
(stuck_policy.py) only knew THAT he was stuck, and restarted the loops whatever the cause.

Now each stall is looked at first. The engine reads what the game shows (world, quest step,
message boxes, open windows, the fight, the loading screen) and writes it to the incident log
with his last actions. diagnose() names the cause in plain words and picks the way out that
fits it. The loops are restarted as before, and stuck_policy's escalation (the loops, then the
game) stays the backstop when the same stall comes back.

Facts are a dict; any key may be missing:
  world, home_world      the world he is in; the world he was taken out of (home_world.py)
  stay_in_world          side quests in this world only
  battle, loading, dialogue
  objective              the tracked step; goal_worlds the worlds of its open goals
  mainline               the tracked quest is the main quest
  activity               "fishing", "gardening"... for a quest the engine cannot play (else the
                         step's icon is read: activity_from_objective)
  box_text, box_buttons  a message box and its button labels
  windows                open windows that have a close-like button (their names)
  reason                 stuck_policy's reason; stalls how often this step stalled
  dead_end               the step's "Talk To" target showed no talk prompt
  place_unknown          the place the step names, when no zone the engine knows has that name
  finder_empty           the Quest Finder said there are no quests here, lately

Nothing here imports wizwalker, so the choices are tested on any Python.
"""
from __future__ import annotations

import re

import window_policy

UNDOABLE_ACTIVITIES = ("fishing", "gardening", "crafting", "pet", "photomancy")
# Activities the game's quest data has no type for (wizwalker's ActivityType stops at pet), told
# by the icon the game puts on the step instead: "Practice Photomancy in Golem Court" shows
# GUI/QuestButtons/Art_Quest_Photomancy.dds. On 2026-11-29 that step ("Say Cheese!") cost about
# ten minutes in each of two runs, X pressed where nothing answered, until two stalls dropped it.
# (Fishing and the rest have a type in the quest data. A portrait icon names a person, so a
# "talk to" step is never taken for an activity.)
ICON_ACTIVITIES = ("photomancy",)


def activity_from_objective(objective) -> str:
    """The activity the step's own icon names ("photomancy"), or ""."""
    for icon in re.findall(r"<image;([^;>]+)", objective or ""):
        path = icon.replace("\\", "/").casefold()
        if "portrait" in path:
            continue
        name = path.rsplit("/", 1)[-1]
        for activity in ICON_ACTIVITIES:
            if activity in name:
                return activity
    return ""
# Which button answers a message box is window_policy.py's (the one never-press list).

# What the engine does about each cause (engine.py carries them out).
ACTIONS = {
    "close_box": "pressing OK on it",
    "accept_quest": "pressing Accept (quest offers are accepted)",
    "decline_box": "pressing its No/Cancel button",
    "report_box": "leaving it for you (it asks for a choice the engine does not make)",
    "close_windows": "closing them",
    "go_home": "taking him back",
    "switch_side_quest": "dropping this step for another side quest",
    "find_quest": "looking for a new quest (quest book, Quest Finder, then NPCs)",
    "restart_loops": "restarting questing, combat and dialogue",
    "reset_position": "restarting from the dorm or the world's hub",
}


def _words(world) -> str:
    """"Wizard City" for "WizardCity" (camel case split, as quest_book.world_from_zone)."""
    out = ""
    for ch in world or "":
        if ch.isupper() and out and out[-1].islower():
            out += " "
        out += ch
    return out or "another world"


def _side_quest(facts) -> bool:
    return bool(facts.get("stay_in_world")) and not facts.get("mainline")


def diagnose(facts) -> dict:
    """{"cause", "action", "words"} for one stall; "words" says both, for the user."""
    def verdict(cause, action, words):
        return {"cause": cause, "action": action, "words": f"{words}; {ACTIONS[action]}"}

    box, labels = (facts.get("box_text") or "").strip(), [(b or "").strip() for b in facts.get("box_buttons") or []]
    if box:
        # The box has been up for a whole stall: what window_policy would press on it now.
        window = window_policy.Window(name="MessageBoxModalWindow", texts=(box,), buttons=tuple(("", b) for b in labels))
        decision = window_policy.decide(window, now=0, first_seen=-window_policy.LINGER_SECONDS,
                                        idle=window_policy.SWEEP_IDLE_SECONDS, popup=True)
        if decision.action == window_policy.PRESS and decision.rule == "ok_only":
            return verdict("box", "close_box", f"a message box was up (“{box[:80]}”), and the game ignores the HUD while one is")
        if decision.action == window_policy.PRESS and decision.rule == "quest_offer":
            return verdict("box", "accept_quest", f"a quest offer was waiting for an answer (“{box[:80]}”)")
        if decision.action == window_policy.PRESS:
            return verdict("box", "decline_box", f"a message box was waiting for an answer (“{box[:80]}”)")
        return verdict("box", "report_box", f"a message box was waiting for an answer (“{box[:80]}”)")
    if facts.get("windows"):
        return verdict("window", "close_windows", "a window was left open over the world (" + ", ".join(facts["windows"][:3]) + ")")
    world, home = facts.get("world") or "", facts.get("home_world") or ""
    if facts.get("stay_in_world") and home and world and world != home:
        return verdict("wrong_world", "go_home",
                       f"he was in {_words(world)}, taken out of {_words(home)}, where his side quests are")
    if facts.get("loading"):
        return verdict("loading", "restart_loops", "a loading screen did not end")
    if facts.get("battle"):
        return verdict("battle", "restart_loops", "the duel stopped moving")
    if facts.get("dialogue"):
        return verdict("dialogue", "restart_loops", "a dialogue stayed open")
    objective = (facts.get("objective") or "").strip()
    if facts.get("questing") and not objective:
        return verdict("no_quest", "find_quest", "no quest was tracked")
    goal_worlds = [w for w in facts.get("goal_worlds") or [] if w]
    if facts.get("stay_in_world") and world and goal_worlds and world not in goal_worlds:
        return verdict("other_world_step", "switch_side_quest",
                       f"the tracked step is in {_words(goal_worlds[0])}, not {_words(world)}")
    activity = facts.get("activity") or activity_from_objective(objective)
    if activity in UNDOABLE_ACTIVITIES:
        return verdict("activity", "switch_side_quest", f"the tracked quest is a {activity} quest, which the engine does not play")
    if facts.get("dead_end"):
        return verdict("dead_end", "switch_side_quest", "the person this step names had nothing to say to him")
    if facts.get("place_unknown"):
        where = facts["place_unknown"]
        if _side_quest(facts):
            return verdict("unknown_place", "switch_side_quest", f"the engine does not know where \u201c{where}\u201d is")
        return verdict("unknown_place", "restart_loops", f"the engine does not know where \u201c{where}\u201d is")
    if facts.get("finder_empty") and _side_quest(facts):
        return verdict("no_quest", "find_quest", "the Quest Finder had no quest for him here")
    moving = (facts.get("reason") or "") != "nothing changed"
    stalls = int(facts.get("stalls") or 1)
    if _side_quest(facts) and stalls >= 2:
        return verdict("same_step", "switch_side_quest",
                       "this side quest step made no progress twice" + (" though he kept moving" if moving else ""))
    if stalls >= 2:
        return verdict("same_step", "reset_position",
                       "this step made no progress twice" + (" though he kept moving" if moving else ""))
    if moving:
        return verdict("same_step", "restart_loops", "he kept moving but this step did not progress")
    return verdict("not_moving", "restart_loops", "nothing changed: he stood still with nothing open")
