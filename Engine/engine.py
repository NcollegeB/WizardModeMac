"""Headless Deimos for one wizard on the official Mac client.

The loop bodies below are the single-client paths of Deimos.py v3.14.1
(combat_loop, dialogue_loop, questing_loop, is_client_in_combat_loop) with the
GUI, hotkeys and multi-client branches removed. Decisions are made by the
unmodified Quester, SprintyCombat and combat config from the pinned source.

usage: engine.py --events out.jsonl --stop stopfile [--questing] [--combat] [--dialogue]
                 [--no-side-quests] [--until-objective-changes] [--max-minutes N]
                 [--control control.json] [--status status.json] [--spell-training [--spell-training-live]]
                 [--auto-equip [--auto-equip-live]]
                 [--screen-report watchdog.json] [--restart-frozen-game]

--questing/--combat/--dialogue are the starting toggle values. While the engine
runs, the control file can change them: {"questing": true, "combat": true,
"dialogue": false, "sideQuests": true}. The status file is rewritten about twice
a second for a front end to display. --max-minutes 0 means no time limit.

--credentials-stdin reads one JSON line {"username", "password"} from stdin. With
it the engine starts the game client itself, logs in, presses Play, and does so
again (at most three times an hour) if the client closes or crashes.

Differences from Deimos on Windows, all intentional for this user:
- one client only, no speedhack;
- questing keeps going beyond Wizard City (Krokotopia and on) until a membership wall, the
  game's pay-to-play window for an area, pressing only No Thanks or Cancel there. It never
  uses a Spiral door itself: it stops there too. See worlds.py.
Potions follow the Deimos defaults (use them, and buy refills in the Commons with
in-game gold) unless --no-potions is given or the control file turns them off.
- spell training (not in Deimos, off unless --spell-training): at the levels where the
  wizard's own school trainer in Ravenwood has a free spell for him, go there and learn it.
  A dry run that buys nothing unless --spell-training-live is given. See spell_training.py.
- auto equip (not in Deimos, off unless --auto-equip): when the backpack or the level changes,
  compare the gear the wizard owns and put on what is better, damage first. A dry run that
  only reports unless --auto-equip-live is given. See auto_equip.py.
- health guard (not in Deimos, on unless --no-health-guard): below 70% health the
  wizard stops questing, collects health wisps, and rests where health regenerates
  (using the game's own home teleport in home's world, and its Go To Hub key to the
  world's hub elsewhere, if nothing else helps) until back at 95%. Home, hubs and wisps
  come from the game's data and what the engine has seen: see places.py.
  Deimos alone walks a low-level wizard without potions straight back into the fight.
- Team Up or Solo for dungeons and bosses (not in Deimos; Team Up unless --no-team-up-always):
  with Team Up, questing presses a sigil's Team Up button instead of X, once per objective and
  again after a loss there, waits up to seven minutes for a team, and enters alone if none
  forms. With Solo he never queues (team_up_rules.py).
- screen watchdog (not in Deimos): see screen_watch.py. The app reports pop-ups, a still
  screen and Wine crash boxes; the engine closes the pop-ups and crash boxes and, with
  --restart-frozen-game and automatic login, restarts a frozen client.
"""
import argparse
import asyncio
import contextlib
import ctypes
import json
import os
import re
import sys
import tempfile
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bootstrap  # noqa: E402,F401
import mac_adapter  # noqa: E402,F401
import lifecycle  # noqa: E402
import autologin  # noqa: E402
import screen_watch  # noqa: E402
import stuck_policy  # noqa: E402
import idle_policy  # noqa: E402
import window_policy  # noqa: E402
import window_sweep  # noqa: E402
import quest_book  # noqa: E402
import home_world  # noqa: E402
import state_store  # noqa: E402
import stuck_doctor  # noqa: E402
import last_resort  # noqa: E402
import zone_volumes  # noqa: E402
import places  # noqa: E402
import auto_equip  # noqa: E402
import deck_update  # noqa: E402
import spell_training  # noqa: E402
import team_up_rules  # noqa: E402
import world_state  # noqa: E402
import travel  # noqa: E402
import teleport_governor  # noqa: E402
import worlds  # noqa: E402
import holds  # noqa: E402
import phrases  # noqa: E402
import dungeon  # noqa: E402
import heal_here  # noqa: E402

from loguru import logger  # noqa: E402
from wizwalker import XYZ, Keycode, utils  # noqa: E402
from wizwalker.constants import Primitive  # noqa: E402
from wizwalker.client import Client  # noqa: E402
from wizwalker.extensions.wizsprinter.sprinty_combat import SprintyCombat  # noqa: E402

import src.questing as questing_module  # noqa: E402
import src.utils as deimos_utils  # noqa: E402
from src.config_combat import StrCombatConfigProvider, default_config  # noqa: E402
from src.paths import (  # noqa: E402
    advance_dialog_path, cancel_multiple_quest_menu_path, cancel_spell_vendor, decline_quest_path,
    exit_equipment_shop_path, exit_recipe_shop_path, exit_reagent_shop_path, exit_snack_shop_path, exit_tc_vendor,
    play_button_path, potion_exit_path, quest_name_path,
)
from src.paths import (  # noqa: E402
    close_real_friend_list_button_path, close_spellbook_path, exit_pet_leveled_up_button_path,
    exit_skipped_pet_leveled_up_path, exit_true_friend_window, exit_won_pet_leveled_up_path,
)
from src.questing import Quester  # noqa: E402
from src.sprinty_client import SprintyClient  # noqa: E402
from src.utils import (  # noqa: E402
    click_window_by_path, exit_menus, get_window_from_path, is_free, is_visible_by_path,
    override_wiz_install_using_handle,
)
from src.paths import potion_buy_path, potion_fill_all_path, potion_shop_base_path, potion_usage_path  # noqa: E402
from src.paths import npc_range_path, popup_title_path  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("--events", required=True)
parser.add_argument("--stop", required=True)
parser.add_argument("--questing", action="store_true")
parser.add_argument("--combat", action="store_true")
parser.add_argument("--dialogue", action="store_true")
parser.add_argument("--no-side-quests", action="store_true")
parser.add_argument("--no-potions", action="store_true")
parser.add_argument("--no-health-guard", action="store_true")
parser.add_argument("--no-smart-combat", action="store_true")
parser.add_argument("--combat-mode", default="auto", choices=["auto", "fast", "safe", "boss"])
parser.add_argument("--team-up-always", dest="team_up_always", action="store_true", default=True,
                    help="dungeons and bosses through Team Up: queue at every entrance that offers it, and again "
                         "after a loss there (default)")
parser.add_argument("--no-team-up-always", dest="team_up_always", action="store_false",
                    help="dungeons and bosses solo: never queue for Team Up")
parser.add_argument("--stay-in-world", action="store_true",
                    help="side quests of the world he is in; never the main quest out of it (quest_book.py)")
parser.add_argument("--team-up-wait-minutes", default="7", metavar="MINUTES",
                    help="how long he waits in the Team Up queue before going in alone (default 7; the user, "
                         "2026-11-29: many dungeons and side quests are too hard solo); also teamUpWaitMinutes "
                         "in the control file")
parser.add_argument("--stay-world", default="", metavar="WORLD",
                    help="with --stay-in-world: the world to stay in (a zone path's first part, as the app lists them); "
                         "he is taken there and back there. Empty: the world he is in")
parser.add_argument("--member", action="store_true",
                    help="the account has a membership: no zone is skipped as behind the paywall")
parser.add_argument("--team-up-lost-to", metavar="OBJECTIVE",
                    help="count a loss on this objective that happened before the engine attached")
parser.add_argument("--travel-mode", choices=travel.MODES, default=travel.DEFAULT,
                    help="how he moves inside a zone: one jump, short hops, or on foot (travel.py)")
parser.add_argument("--until-objective-changes", action="store_true")
parser.add_argument("--max-minutes", type=float, default=30)
parser.add_argument("--control")
parser.add_argument("--status")
parser.add_argument("--credentials-stdin", action="store_true")
parser.add_argument("--screen-report", help="watchdog.json written by the app's screen watchdog")
parser.add_argument("--restart-frozen-game", action="store_true")
parser.add_argument("--spell-training", action="store_true")
parser.add_argument("--spell-training-live", action="store_true")
parser.add_argument("--auto-equip", action="store_true")
parser.add_argument("--auto-equip-live", action="store_true")


def parse_arguments(argv=None):
    """The engine's command line. Run as a program, it reads the real one. Imported instead (by
    a test), it starts from the defaults with its run files in a new temporary folder, so an
    import writes nothing into a real run and starts nothing: run() below starts the engine."""
    if argv is None and __name__ != "__main__":
        folder = tempfile.mkdtemp(prefix="wizardmode-engine-")
        argv = ["--events", os.path.join(folder, "events.jsonl"), "--stop", os.path.join(folder, "stop")]
    return parser.parse_args(argv)


args = parse_arguments()

# Game text can hold characters the runtime's console encoding lacks; printing one must
# never take a loop down (it did, in a spell training step, on 2026-11-24).
for _stream in (sys.stdout, sys.stderr):
    with contextlib.suppress(Exception):
        _stream.reconfigure(errors="replace")
EVENTS = state_store.open_log(args.events)   # kept under a set size (state_store.LOGS)
mac_adapter.set_trail_file(os.path.join(os.path.dirname(os.path.abspath(args.events)), "actions.log"))
state = {"stop": None, "phase": "starting"}
flags = {"questing": args.questing, "combat": args.combat, "dialogue": args.dialogue, "sideQuests": not args.no_side_quests,
         "potions": not args.no_potions, "healthGuard": not args.no_health_guard,
         "restartFrozenGame": args.restart_frozen_game,
         "smartCombat": not args.no_smart_combat,
         "teamUpAlways": args.team_up_always,
         # Not in Deimos (user, 2026-11-26: "a side quest toggle"): quests of this world only.
         "stayInWorld": args.stay_in_world,
         # Not in Deimos (user, 2026-11-28: "add a toggle between membership and not"): with a
         # membership no zone is skipped as walled, since the game opens them all.
         "member": args.member}
# Spell training at the school's trainer (spell_training.py). Off unless asked for, and a dry
# run that buys nothing unless --spell-training-live is given or the control file says so.
flags.update(spellTraining=args.spell_training, spellTrainingDryRun=not args.spell_training_live)
# Auto equip (auto_equip.py). Off unless asked for, and a dry run that only reports unless
# --auto-equip-live is given or the control file says so.
flags.update(autoEquip=args.auto_equip, autoEquipDryRun=not args.auto_equip_live)
settings = {"combatMode": args.combat_mode, "travelMode": args.travel_mode,   # non-toggle choices from the front end
            "stayWorld": args.stay_world or "", "teamUpWaitMinutes": "7"}
# flags["questing"] is the user's Questing switch: only read_control and the arguments above
# write it. The engine pauses questing with a named hold instead (holds.py): the side-quest
# hunt, a trip to the side-quest world, the membership wall, the Spiral door. Until
# 2026-11-26 those wrote the switch, so a hunt that failed left questing off, the stall check
# watched nothing meanwhile, and the app saved the engine's "off" as the user's setting.
quest_holds = holds.Holds(on_change=lambda: apply_questing())


def questing_running() -> bool:
    """Questing is driving the wizard: the user's switch is on and no hold pauses it."""
    return holds.questing_runs(flags["questing"], quest_holds)


def apply_questing(*clients):
    """Tell Deimos's questing (client.questing_status) whether to run, after any change of the
    switch or of a hold. Never on while the engine is stopping."""
    on = questing_running() and state.get("stop") is None
    for client in clients or state.get("clients", []):
        client.questing_status = on


def hold_questing(name, detail="", task=None, **kind) -> holds.Hold:
    """Pause questing under `name` (holds.KINDS); the hold put on, for release_questing()."""
    hold = quest_holds.put(name, time.time(), detail=detail, task=task, **kind)
    emit("questing_held", hold=name, reason=hold.reason, detail=detail[:120],
         held=[h.name for h in quest_holds.active()])
    return hold


def release_questing(hold, why="done"):
    """Take a hold off; questing goes on if the switch is on and nothing else holds it."""
    released = quest_holds.release(hold)
    if released is not None:
        emit("questing_released", hold=released.name, why=why, seconds=round(time.time() - released.since),
             held=[h.name for h in quest_holds.active()])
    return released


def clear_holds(event, why):
    """Release the holds `event` clears (holds.SWITCH, holds.START) and stop their tasks."""
    me = None
    with contextlib.suppress(RuntimeError):
        me = asyncio.current_task()
    for hold in quest_holds.clear(event):
        emit("questing_released", hold=hold.name, why=why, seconds=round(time.time() - hold.since),
             held=[h.name for h in quest_holds.active()])
        if hold.task is not None and hold.task is not me and not hold.task.done():
            lifecycle.retire(hold.task)   # may no longer move the wizard, even if it swallows the cancel
            lifecycle.spawn(cancel_all([hold.task], patience=10), name="stop paused task")


def apply_travel_mode(name) -> bool:
    """Jump, hops or walk (travel.py): the rulebook (teleport_governor) reads the mode at every move."""
    changed = travel.set_mode(name)
    settings["travelMode"] = travel.mode()
    return changed


apply_travel_mode(args.travel_mode)


def record_incident(component, summary, **details):
    """One line in run/incidents.jsonl, the same file the app writes its own incidents to
    (user, 2026-11-26: log every "quit unexpectedly" with what quit and why)."""
    with contextlib.suppress(Exception):
        path = os.path.join(os.path.dirname(os.path.abspath(args.events)), "incidents.jsonl")
        line = {"time": time.time(), "component": component, "summary": summary,
                "details": {k: str(v)[:300] for k, v in details.items() if k != "lines"},
                "lines": [str(x)[:300] for x in details.get("lines", [])][-30:]}
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")


def emit(kind, **data):
    now = time.time()
    data.update(kind=kind, t=time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + f".{int(now * 1000) % 1000:03d}Z")
    EVENTS.write(json.dumps(data, sort_keys=True, default=str) + "\n")
    EVENTS.flush()
    print(kind, {k: v for k, v in data.items() if k not in ("kind", "t")}, flush=True)


# What the engine learns and keeps between runs (state_store.py): written whole or not at all,
# with a time on every entry so an old verdict is checked again, and his own progress kept per
# wizard. The names below (WALLED_ZONES and the rest) are handles on its stores.
LEARNED = state_store.open_store(os.path.dirname(os.path.abspath(args.events)), emit=emit)


# The app takes a status file older than a few seconds (EngineStatus.isLive) for an engine
# that has exited. Long steps write nothing of their own (attaching, a login, a realm change,
# waiting out a duel before a stop, starting the game again after a lost client), so a
# heartbeat writes the file again every few seconds with the fields of the last write_status
# call. Without it the app said "The engine stopped unexpectedly" during such a step, and with
# automatic restarts on it started a second engine (2026-11-26: "it keeps saying the engine
# stopped"). The heartbeat runs on a thread of its own (lifecycle.Heartbeat): as an asyncio
# task it stood still whenever one call held the event loop, and a busy engine looked gone.
# loopLag in the status says how long the event loop has not run, so "busy" and "gone" differ.
STATUS_HEARTBEAT_SECONDS = 2
LOOP_HELD_ALARM_SECONDS = 30
status_fields = {}
# runId, hostPid and build: which run and which build wrote the status (lifecycle.run_identity).
RUN = lifecycle.run_identity(os.environ, os.path.dirname(os.path.abspath(__file__)))


def write_status(**fields):
    """Write the status file now. The fields replace those of the last call (zone, health, ...)."""
    global status_fields
    status_fields = dict(fields)   # swapped whole: the heartbeat thread may be reading the old one
    _write_status_file()


def _heartbeat_write():
    """Every few seconds for the engine's whole life, from the heartbeat thread. It rewrites
    the last fields; write_status() would clear them."""
    if state.get("phase") != "stopped":
        _write_status_file()


def _loop_held(seconds, stack):
    """The event loop has not run for LOOP_HELD_ALARM_SECONDS: say where it is held."""
    record_incident("engine", f"The engine's event loop was held for {seconds:.0f} s", lines=stack)


HEARTBEAT = lifecycle.Heartbeat(_heartbeat_write, period=STATUS_HEARTBEAT_SECONDS,
                                alarm=LOOP_HELD_ALARM_SECONDS, on_alarm=_loop_held)


def _write_status_file():
    if not args.status:
        return
    body = {"phase": state["phase"], "stopReason": state["stop"], "updated": time.time(), "pid": os.getpid(),
            "stopCode": lifecycle.stop_code(state["stop"]),
            "loopLag": HEARTBEAT.lag(), "leftovers": len(lifecycle.leftovers()),
            "recovering": recovery["active"], "autoLogin": bool(state.get("autoLogin")),
            "stuck": stuck["text"], "notice": state.get("notice"),
            "teamUp": team_up["status"], "holds": quest_holds.status(time.time())}   # pauses (holds.py)
    body.update(RUN)
    body.update(flags)
    body.update(settings)
    body.update(spell_training.status())
    body.update(auto_equip.status())
    body.update(status_fields)
    tmp = args.status + ".tmp"
    with lifecycle.STATUS_LOCK, contextlib.suppress(OSError):
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(body, f)
        os.replace(tmp, args.status)


def read_control(client):
    """Apply toggle changes written by the front end."""
    if not args.control:
        return
    try:
        stamp = os.path.getmtime(args.control)
    except OSError:
        return
    if stamp == state.get("control_stamp"):
        return
    state["control_stamp"] = stamp
    try:
        with open(args.control, encoding="utf-8") as f:
            wanted = json.load(f)
    except (OSError, ValueError):
        state["control_stamp"] = None  # half-written; read it again next time
        return
    mode = wanted.get("combatMode")
    if isinstance(mode, str) and mode == "auto" and mode != settings["combatMode"]:
        settings["combatMode"] = mode
        emit("combat_mode", mode=mode)
    way = wanted.get("travelMode")
    if isinstance(way, str) and way in travel.MODES and way != settings["travelMode"]:
        apply_travel_mode(way)
        emit("travel_mode", mode=way)
    chosen = wanted.get("stayWorld")
    if isinstance(chosen, str) and chosen != settings["stayWorld"] and (not chosen or chosen in world_keys()):
        settings["stayWorld"] = chosen
        home_world.save(HOME_WORLD, None)   # a chosen world replaces any "taken out of" record
        emit("stay_world", world=chosen)   # dropped_quests() goes by the chosen world: other drops are back
    minutes = wait_minutes(wanted.get("teamUpWaitMinutes"))
    if minutes is not None and minutes != settings["teamUpWaitMinutes"]:
        settings["teamUpWaitMinutes"] = minutes   # kept as the app writes it ("7"): the status sends it back
        emit("team_up_wait_minutes", minutes=float(minutes))
    changed = {k: bool(wanted[k]) for k in flags if k in wanted and bool(wanted[k]) != flags[k]}
    if changed:
        flags.update(changed)
        if "member" in changed:
            state.pop("member_mismatch", None)   # the user's new word on membership counts again
        if "questing" in changed:
            # The user's own word on questing ends the engine's pauses: switched off, a hunt or
            # a trip stops too (they used to switch questing back on when they ended).
            clear_holds(holds.SWITCH, "questing switched " + ("on" if flags["questing"] else "off"))
        apply_questing(client)
        client.combat_status = flags["combat"]
        client.use_potions = client.buy_potions = flags["potions"]
        emit("flags", **flags)


# Deimos calls a potion "needed" below 55%. A low-level wizard that walked into the
# Rattlebones fight at 66% beat the boss and then lost to his minion, so the guard
# starts earlier and fills nearly all the way.
DOOR_CLEARANCE = teleport_governor.limit("door_clearance")   # a door volume is a sphere of about 200; walk no nearer
RECOVER_BELOW = 0.70
RECOVER_UNTIL = 0.95
# Mana too (the user, 2026-11-25: "he is out of mana rn"). He had walked into Triton Avenue with
# 6 of 100 mana, could cast nothing and lost. Below 30% the guard holds questing as it does for
# health, and lets go at 80%: a potion if he has one, then mana wisps, then rest in the hub.
MANA_RECOVER_BELOW = 0.30
MANA_RECOVER_UNTIL = 0.80
# The game's home teleport. It takes a wizard to his dorm room, or to his house if he has one.
DORM_BUTTON = ["WorldView", "windowHUD", "compassAndTeleporterButtons", "GotoDormButton"]
# Home, the hubs to rest in, the zone to walk through and where wisps are come from places.py:
# the game's data and what the engine has seen. Until the game has shown them, the places
# Deimos's own routes use stand in, read from its functions (its home route and its world
# trip), so no place is named here.
# What it has seen is kept per wizard (a wizard with a house has another home), in the learned
# data (state_store.py); PLACES reads it again once identify_wizard knows who is logged in.
PLACES = places.Places(store=LEARNED.handle("places"),
                       home_zones=places.zones_in(deimos_utils.navigate_to_ravenwood),
                       hubs=places.zones_in(deimos_utils.to_world))
# Outside home's world the home teleport would take him out of that world for good (the way
# back is the Spiral door, which the engine never uses). There the game's own Go To Hub key
# (InputBindings.xml: GoHub = End) takes him to that world's hub, and he rests where it put him.
GO_HUB_KEY = Keycode.END
recovery = {"active": False, "last_hp": 0, "last_mp": 0, "last_gain": 0.0, "dorm_tried": 0.0, "left_the_street": False,
            "potion_tried": False, "fountain_tried": False, "resting_inside": False, "after_defeat": False}


async def vitals(client):
    """(health, max health, mana, max mana)."""
    return (await client.stats.current_hitpoints(), await client.stats.max_hitpoints(),
            await client.stats.current_mana(), await client.stats.max_mana())


def vitals_low(health, max_health, mana, max_mana) -> str | None:
    """Why the guard should step in ("health", "mana"), or None."""
    if max_health > 0 and health / max_health < RECOVER_BELOW:
        return "health"
    if max_mana > 0 and mana / max_mana < MANA_RECOVER_BELOW:
        return "mana"
    return None


def vitals_restored(health, max_health, mana, max_mana) -> bool:
    return (max_health <= 0 or health / max_health >= RECOVER_UNTIL) and (max_mana <= 0 or mana / max_mana >= MANA_RECOVER_UNTIL)


async def health_guard(client) -> bool:
    """True while questing should hold so the wizard can get health and mana back."""
    if not flags["healthGuard"]:
        recovery["active"] = False
        return False
    health, maximum, mana, max_mana = await vitals(client)
    if maximum <= 0:
        return False
    now = time.time()
    if not recovery["active"]:
        why = vitals_low(health, maximum, mana, max_mana)
        if why is None:
            recovery["after_defeat"] = False   # nothing to get back after the defeat: on with the quest
            await back_from_healing(client)   # well again, but a duel or a dialogue held up the Recall
            return False
        recovery.update(active=True, last_hp=health, last_mp=mana, last_gain=now, left_the_street=False, potion_tried=False,
                        fountain_tried=False, resting_inside=False)
        emit("health_recovery_start", health=health, max=maximum, mana=mana, max_mana=max_mana, low=why,
             zone=await client.zone_name(), after_defeat=bool(recovery.get("after_defeat")))
    if vitals_restored(health, maximum, mana, max_mana):
        recovery["active"] = False
        emit("health_recovery_done", health=health, max=maximum, mana=mana, max_mana=max_mana,
             after_defeat=bool(recovery.get("after_defeat")))
        recovery.update(after_defeat=False, resting_inside=False)
        await back_from_healing(client)
        return False
    if not await is_free(client):
        return True
    if not recovery["potion_tried"] and flags["potions"]:
        # A potion fills both, and is the quickest way back.
        recovery["potion_tried"] = True
        with contextlib.suppress(Exception):
            if await client.stats.potion_charge() >= 1:
                await deimos_utils.use_potion(client)
                await asyncio.sleep(2)
                health, maximum, mana, max_mana = await vitals(client)
                emit("potion_drunk", health=health, mana=mana, potions_left=await client.stats.potion_charge())
                return True
    if not recovery.get("fountain_tried"):
        # A fountain that heals, where the zone has one (dungeon.py): tried once per recovery, and
        # one that gave nothing is never tried again.
        recovery["fountain_tried"] = True
        if await use_fountain(client):
            return True
    if mana > recovery["last_mp"]:
        recovery.update(last_mp=mana, last_gain=now)  # mana coming back counts as progress too
    recovery["last_mp"] = max(recovery["last_mp"], mana)
    zone = await client.zone_name()
    if not recovery["left_the_street"] and await rest_inside(client, zone, health, mana):
        # Inside a dungeon, leaving for safety loses it: with no enemy near he rests where he is.
        recovery.update(left_the_street=True, last_hp=health, last_mp=mana, last_gain=now)
        return True
    if PLACES.is_pass_through(zone, zone_map(zone), await home_leads_to()):
        # Where home's door leads, next to the hub (places.py): no mobs here and health comes
        # back slowly; the way on leads through the hub, where it comes back about three times
        # faster and the guard holds.
        recovery.update(last_hp=health, last_gain=now)
        return False
    if not PLACES.is_rest(zone) and zone != recovery.get("hub_zone") and not recovery["left_the_street"]:
        # Where there are mobs, standing still to recover gets the wizard pulled into the
        # next duel (it happened: 361 health, pulled in, down to 46). Take the safe wisps at
        # once, and if that is not enough leave for home (the world's hub, outside home's
        # world) straight away.
        recovery["left_the_street"] = True
        sprinter = SprintyClient(client)
        wisps = await safe_wisps(sprinter, health, maximum, mana, max_mana)
        emit("health_wisps", count=len(wisps), health=health, mana=mana)
        await take_wisps(client, wisps)
        if not await is_free(client):
            return True
        if wisps:
            await asyncio.sleep(1)
        health, maximum, mana, max_mana = await vitals(client)
        if not vitals_restored(health, maximum, mana, max_mana) and await is_free(client):
            await heal_trip(client, health)
        recovery.update(last_hp=health, last_mp=mana, last_gain=time.time())
        return True
    if health > recovery["last_hp"]:
        recovery.update(last_hp=health, last_gain=now)  # regenerating here, or a wisp landed
        return True
    recovery["last_hp"] = health
    if now - recovery["last_gain"] < 6:
        return True
    sprinter = SprintyClient(client)
    wisps = await safe_wisps(sprinter, health, maximum, mana, max_mana)
    if wisps:
        emit("health_wisps", count=len(wisps), health=health, mana=mana)
        await take_wisps(client, wisps)
        recovery["last_gain"] = now - 3  # give the wisps a moment before trying anything else
        return True
    if health / maximum >= RECOVER_UNTIL and max_mana > 0 and mana / max_mana < MANA_RECOVER_UNTIL:
        # Health is back but mana is not, and mana does not come back by resting (2026-11-25:
        # 0 of 100 for minutes in the hub while health refilled). With no potion and no gold
        # for one, mana wisps are the way: go where they are.
        if now - recovery["last_gain"] > 20 and now - recovery.get("mana_run_at", 0) > MANA_RUN_RETRY_SECONDS:
            recovery["mana_run_at"] = now
            if not await mana_run(client):
                notify("Your wizard is out of mana and found no mana wisps to take. He is resting and will look again.")
            recovery["last_gain"] = time.time()
        return True
    patience = REST_INSIDE_PATIENCE if recovery.get("resting_inside") else 20
    if now - recovery["last_gain"] > patience and now - recovery["dorm_tried"] > 180:
        # Nothing heals here. Home is a zone with no mobs where health comes back; outside
        # home's world the hub is the place (and if he stands in it already, he waits).
        await heal_trip(client, health)
        recovery["last_gain"] = time.time()
    return True


MANA_RUN_RETRY_SECONDS = 180
MANA_STREET_SECONDS = 180    # in a zone where wisps are, waiting for safe ones to come back
MANA_LOOK_SECONDS = 4        # in a zone just reached, before deciding it has no wisps at all
MANA_RUN_ZONES = 4           # zones looked in per run, besides the one he is in


def zone_map(zone):
    """The navigator's zone map of the world `zone` is in (places.zone_graph), read once a world."""
    world = worlds.world_of(zone)
    maps = state.setdefault("zone_maps", {})
    if world not in maps:
        maps[world] = places.zone_graph(navigator_data("zoneMap.txt"), world)
    return maps[world]


async def mana_run(client) -> bool:
    """Take mana wisps away from mobs until mana is back to MANA_RECOVER_UNTIL. True when it is.

    Where he is first, then the zones of this world nearest on the navigator's zone map, never
    through a walled one (places.py: a zone where wisps were seen counts a step nearer, and one
    that had none lately is left out). With none found and potions on, a potion trip does it
    instead: to this world's vendor (heal_here.py), or Deimos's home to its own, buy, drink one
    there, and Recall to the mark."""
    health, maximum, mana, max_mana = await vitals(client)
    zone = await client.zone_name()
    emit("mana_run", mana=mana, max_mana=max_mana, zone=zone)
    sprinter = SprintyClient(client)
    walled = set(walled_zones())   # zones the engine met a membership wall in, as the hunt skips them
    stay = await kept_in_dungeon(client, "mana run", zone)   # this zone's wisps only
    for target in [zone] + ([] if stay else PLACES.wisp_zones(zone_map(zone), zone, "mana", avoid=walled.__contains__,
                                                               most=MANA_RUN_ZONES)):
        if state["stop"] is not None or not questing_running():
            return False
        if target != await client.zone_name():
            if not await travel_in_world(client, target, "mana_run"):
                PLACES.note_unreached(target)
                emit("mana_run_zone_unreached", zone=target, at=await client.zone_name())
                continue
        if await take_mana_wisps(client, sprinter, target):
            return True
    if flags["potions"] and state["stop"] is None:
        await bounded_refill_potions(client, mark=True)
        health, maximum, mana, max_mana = await vitals(client)
        return max_mana > 0 and mana / max_mana >= MANA_RECOVER_UNTIL
    return False


async def travel_in_world(client, target, why) -> bool:
    """To zone `target` of the world he is in, by the navigator (Deimos's toZone), passing through
    zones as travel.py says (walking_teleport). True when he is there."""
    from wizwalker.extensions.wizsprinter.wiz_navigator import toZone
    previous_teleport = client.__dict__.get("teleport")
    client.teleport = walking_teleport(client)
    try:
        await asyncio.wait_for(toZone([client], target), 300)
    except Exception as exc:  # noqa: BLE001
        emit(f"{why}_travel_failed", zone=target, error=type(exc).__name__)
    finally:
        if previous_teleport is None:
            client.__dict__.pop("teleport", None)
        else:
            client.teleport = previous_teleport
    for _ in range(20):
        if not await client.is_loading():
            break
        await asyncio.sleep(0.5)
    return await client.zone_name() == target


WISP_SURVEY_SETTLE = 3   # seconds in a newly reached zone before its wisps are counted


async def wisp_survey_loop(client):
    """Counts the wisps of each zone he arrives in, once a visit, so the mana run knows where
    they are before it needs them (places.py). Only zones with wisps are written down here: a
    count of none right after arriving may be a zone still loading, so only the mana run's own
    look rules a zone out. It only reads."""
    sprinter = SprintyClient(client)
    counted = None
    while True:
        await asyncio.sleep(2)
        try:
            if await client.is_loading():
                continue
            zone = await client.zone_name()
            if not zone or zone == counted:
                continue
            await asyncio.sleep(WISP_SURVEY_SETTLE)
            if await client.is_loading() or await client.zone_name() != zone:
                continue
            mana, health = len(await sprinter.get_mana_wisps()), len(await sprinter.get_health_wisps())
            if mana or health:
                PLACES.note_wisps(zone, mana=mana or None, health=health or None)
            counted = zone
        except asyncio.CancelledError:
            raise
        except Exception:
            continue


async def take_mana_wisps(client, sprinter, zone) -> bool:
    """Take the safe mana wisps in this zone for up to MANA_STREET_SECONDS. True once mana is
    back. A zone with no mana wisp at all is left after a short look, and what was seen is kept
    (places.py) for the next run."""
    deadline = time.time() + MANA_STREET_SECONDS
    looked_until = time.time() + MANA_LOOK_SECONDS
    taken, noted = 0, False
    mana = max_mana = 0
    while time.time() < deadline and state["stop"] is None:
        health, maximum, mana, max_mana = await vitals(client)
        if max_mana <= 0 or mana / max_mana >= MANA_RECOVER_UNTIL:
            emit("mana_run_done", mana=mana, max_mana=max_mana, wisps=taken, zone=zone)
            return True
        if not await is_free(client):
            await asyncio.sleep(1)  # a duel on the way: the combat loop has it
            continue
        if await client.zone_name() != zone:
            break   # something took him elsewhere (a duel's end, a dialogue)
        every = await sprinter.get_mana_wisps()
        if not noted and (every or time.time() >= looked_until):
            with contextlib.suppress(Exception):
                PLACES.note_wisps(zone, mana=len(every), health=len(await sprinter.get_health_wisps()))
            noted = True
        if not every:
            if time.time() >= looked_until and not taken:
                break   # none in this zone at all
            await asyncio.sleep(10 if taken else 1)  # wisps come back after a while
            continue
        here = await client.body.position()
        wisps = await sprinter.find_safe_entities_from(every)
        if not wisps:
            await asyncio.sleep(10)  # only near mobs now: they move, and wisps come back
            continue
        spots = sorted([spot for spot in [await wisp_spot(wisp) for wisp in wisps] if spot is not None],
                       key=lambda w: w.distance(here))
        if not spots:
            await asyncio.sleep(2)   # every one was gone by the time it was read
            continue
        await client.teleport(spots[0])
        taken += 1
        await asyncio.sleep(1.5)
    emit("mana_run_street_done", zone=zone, mana=mana, wisps=taken)
    return False


async def wisp_spot(wisp):
    """Where a wisp is now, read just before going for it, or None when it is gone: a wisp
    taken already reads as nowhere or as the map's origin (live, 2026-11-29: the jump to such a
    wisp in Krokotopia's hub went for the Spiral door room beside the origin)."""
    with contextlib.suppress(Exception):
        at = await wisp.location()
        if at is not None and not teleport_governor.unread(at):
            return at
    return None


async def take_wisps(client, wisps, most=8) -> int:
    """Teleport to each wisp still there, in turn, while he is free. Returns how many were gone to."""
    taken = 0
    for wisp in wisps[:most]:
        if not await is_free(client):
            break
        at = await wisp_spot(wisp)
        if at is None:
            continue
        await client.teleport(at)
        taken += 1
        await asyncio.sleep(0.4)
    return taken


async def safe_wisps(sprinter, health, maximum, mana, max_mana):
    """The wisps worth taking, away from mobs: health wisps while health is short, mana wisps while mana is."""
    found = []
    if maximum > 0 and health / maximum < RECOVER_UNTIL:
        found += await sprinter.get_health_wisps()
    if max_mana > 0 and mana / max_mana < MANA_RECOVER_UNTIL:
        found += await sprinter.get_mana_wisps()
    return await sprinter.find_safe_entities_from(found) if found else []


def at_home(zone) -> bool:
    """True in his home zone (places.py: where the home teleport lands)."""
    return PLACES.is_home(zone)


def left_home(zone) -> bool:
    """True once he is somewhere (not loading) that is not home."""
    return zone is not None and not PLACES.is_home(zone)


def world_of_home() -> str:
    """The world home lies in ("" while unknown, or for a house, which lies in no world)."""
    return worlds.world_of(PLACES.home())


async def note_home(client, why):
    """The home teleport just put him where he stands: that zone is home, and that spot is where
    a walk out of it starts (places.py)."""
    with contextlib.suppress(Exception):
        await asyncio.sleep(1)   # the arrival spot, once the zone has settled
        zone = await client.zone_name()
        if not zone or await client.is_loading():
            return
        at = await client.body.position()
        if PLACES.learn_home(zone, (at.x, at.y, at.z)):
            emit("home_learned", zone=zone, arrival=[round(at.x), round(at.y), round(at.z)], why=why)


async def go_to_dorm(client, health, why="health_go_to_dorm"):
    """The game's own home teleport: out of wherever this is, into a zone with no mobs. Where it
    lands is home (note_home). Never mid-dungeon (kept_in_dungeon)."""
    recovery["dorm_tried"] = time.time()
    zone = await client.zone_name()
    if await kept_in_dungeon(client, why, zone):
        return
    emit(why, health=health, zone=zone)
    await click_window_by_path(client, DORM_BUTTON, True)
    for _ in range(40):
        await asyncio.sleep(0.5)
        if await client.zone_name() not in (zone, None, "") and not await client.is_loading():
            if zone:   # a change from no zone is a login, not the home teleport (2026-11-28 21:21Z)
                await note_home(client, why)
            break


async def go_to_hub(client, health):
    """The game's own Go To Hub key: to the hub of the world he is in. Where it puts him is
    remembered as the place to rest in that world (places.py)."""
    recovery["dorm_tried"] = time.time()
    zone = await client.zone_name()
    if await kept_in_dungeon(client, "hub", zone):
        return
    emit("health_go_to_hub", health=health, zone=zone)
    await client.send_key(GO_HUB_KEY, 0.1)
    for _ in range(40):
        await asyncio.sleep(0.5)
        now = await client.zone_name()
        if now not in (zone, None, "") and not await client.is_loading():
            if zone:   # as go_to_dorm: from no zone it was a login
                recovery["hub_zone"] = now
                PLACES.learn_hub(worlds.world_of(now), now)
            emit("hub_reached", zone=now)
            break


async def go_to_safety(client, health, from_the_hub_too=False):
    """Out of wherever this is, into a zone with no mobs, without leaving the world he is in:
    home in home's world, the world's hub anywhere else (a wizard whose home is a house always
    goes to the hub). In the hub already he stays (from_the_hub_too: off the map, where only the
    game's teleport helps)."""
    zone = await client.zone_name()
    if PLACES.home_in(worlds.world_of(zone)) or not worlds.world_of(zone):
        await go_to_dorm(client, health)
    elif await taken_out_of_home_world(client) and await go_back_to_home_world(client):
        pass   # a dialogue took him out of his side-quest world (home_world.py): home first
    elif from_the_hub_too or (zone != recovery.get("hub_zone") and not PLACES.is_rest(zone)):
        await go_to_hub(client, health)
    else:
        recovery["dorm_tried"] = time.time()


# --- healing in the world he is in, and back to where he was (heal_here.py) ---------------
# The user, 2026-11-29: "is there a better way to heal rather than going all the way back to the
# dorm, For example if im in krokotopia the dorm is a far way off, maybe make a waypoint every
# time before he goes to the dorm". Before a trip to heal or to buy potions he marks the spot
# with the game's Mark Location, and once he is well (or has his potions) the game's Recall
# brings him back to it. Potions are bought from the vendor of the world he is in.
MARK_KEY, RECALL_KEY = Keycode.PAGE_DOWN, Keycode.PAGE_UP   # Mark Location and Recall (InputBindings.xml)
RECALL_WAIT_SECONDS = 20      # for Recall's loading screen, and for where it put him to show
VENDOR_OFFSETS = ((0, 0), (80, 0), (-80, 0), (0, 80))   # around the vendor, until his prompt shows


async def standing_at(client):
    with contextlib.suppress(Exception):
        at = await client.body.position()
        return (at.x, at.y, at.z)
    return None


async def recall_button(client):
    """(whether the Recall button shows a mark, the seconds left on its cool-down). The first is
    None when the button cannot be read."""
    with contextlib.suppress(Exception):
        button = await get_window_from_path(client.root_window, heal_here.RECALL_BUTTON)
        if button:
            timer = await get_window_from_path(client.root_window, heal_here.RECALL_TIMER)
            left = heal_here.cool_down_seconds(await timer.maybe_text()) if timer else 0
            return (not await button.is_control_grayed()), left
    return None, 0


async def recall_ready(client) -> bool:
    """The Recall button's cool-down is over (a teleport just used starts it; Deimos's potion
    trip waits it out before marking). False when it lasts past RECALL_WAIT_MOST."""
    waited = 0.0
    while True:
        _mark, left = await recall_button(client)
        if left <= 0:
            return True
        if waited >= heal_here.RECALL_WAIT_MOST:
            return False
        step = min(left, 2)
        await asyncio.sleep(step)
        waited += step


async def set_waypoint(client, why, wait=True) -> bool:
    """Mark Location where he stands, checked: marking costs mana, and a first mark turns the
    Recall button on (heal_here.marked). Without either the mark is taken as not made, and no
    Recall follows the trip (a Recall then would go to an older mark, anywhere). `wait`: the
    Recall button's cool-down is waited out first; leaving to heal, he does not wait for it."""
    state["waypoint"] = None
    zone = await client.zone_name()
    if (await recall_button(client))[1] > 0 and not wait:
        emit("waypoint_not_marked", why=why, zone=zone, reason="the Recall cool-down is running")
        return False
    if not await recall_ready(client):
        emit("waypoint_not_marked", why=why, zone=zone, reason="the Recall cool-down did not end")
        return False
    had, _left = await recall_button(client)
    mana, xyz = await client.stats.current_mana(), await standing_at(client)
    await client.send_key(MARK_KEY, 0.1)
    await asyncio.sleep(heal_here.MARK_SETTLE)
    has, _left = await recall_button(client)
    if had and has is False:
        # As Deimos's refill_potions: a press that left no mark where there was one is pressed again.
        await client.send_key(MARK_KEY, 0.1)
        await asyncio.sleep(1.0)
        has, _left = await recall_button(client)
    after = await client.stats.current_mana()
    if xyz is None or not heal_here.marked(mana, after, had, has):
        emit("waypoint_not_marked", why=why, zone=zone, reason="no mana spent and no new mark shown", mana=after)
        return False
    state["waypoint"] = heal_here.waypoint(zone, xyz, why, time.time())
    emit("waypoint_marked", why=why, zone=zone, at=state["waypoint"]["xyz"], mana_before=mana, mana=after)
    return True


async def back_to_waypoint(client, why) -> bool | None:
    """Recall to the waypoint, checked: he must land in its zone near the marked spot. None
    when there is nothing to go back to (no mark, too old, there already, another world)."""
    mark = state.get("waypoint")
    zone, xyz = await client.zone_name(), await standing_at(client)
    skip = heal_here.worth_recalling(mark, zone, xyz, time.time())
    if skip:
        if mark:
            emit("waypoint_left", why=why, reason=skip, zone=zone, mark=mark["zone"])
        state["waypoint"] = None
        return None
    state["waypoint"] = None
    if not await recall_ready(client):
        emit("waypoint_recall_failed", why=why, zone=zone, wanted=mark["zone"], reason="the Recall cool-down did not end")
        return False
    start = zone
    for attempt in range(2):
        await client.send_key(RECALL_KEY, 0.1)
        for _ in range(int(RECALL_WAIT_SECONDS * 2)):
            await asyncio.sleep(0.5)
            if await client.is_loading():
                continue
            zone, xyz = await client.zone_name(), await standing_at(client)
            if heal_here.back_at(mark, zone, xyz):
                emit("waypoint_recalled", why=why, zone=zone, away=round(heal_here.flat(xyz, mark["xyz"])), tries=attempt + 1)
                return True
            if zone not in (start, None, ""):
                break   # Recall took him somewhere else: not pressed again
        if zone != start:
            break
    away = round(heal_here.flat(xyz, mark["xyz"])) if xyz is not None and zone == mark["zone"] else None
    emit("waypoint_recall_failed", why=why, zone=zone, wanted=mark["zone"], away=away, reason="not back at the mark")
    return False


async def heal_trip(client, health):
    """go_to_safety, with the spot marked first so that Recall brings him back once he is well
    (back_from_healing). Not marked where the trip would not move him (home, a hub he rests
    in) or mid-dungeon, where he does not leave (go_to_safety says so)."""
    zone = await client.zone_name()
    staying = PLACES.rest_zones() | {recovery.get("hub_zone")}
    if not mid_dungeon(zone) and not PLACES.is_home(zone) and heal_here.worth_marking(zone, staying):
        await set_waypoint(client, "health", wait=False)   # low on health where mobs are: no waiting about
    await go_to_safety(client, health)


async def back_from_healing(client):
    """Well again after a heal trip: Recall to the spot he left from (heal_trip)."""
    mark = state.get("waypoint")
    if mark and mark.get("why") == "health" and await is_free(client):
        await back_to_waypoint(client, "health")


class VendorUnreached(Exception):
    """The potion vendor of this world could not be got to, or never showed his prompt."""


def vendor_closed(book, zone) -> bool:
    """A vendor's zone he cannot use: walled lately, or paid only without a membership."""
    member = flags.get("member") and not state.get("member_mismatch")
    return zone in set(walled_zones()) or (not member and book.free_to_play(zone) is False)


async def local_vendor(client, zone):
    """The potion vendor to use from `zone` (heal_here.choose_vendor), or None: the game's files
    are not read, or this world has none he can get to."""
    book = spell_training._book()
    vendors = []
    with contextlib.suppress(Exception):
        if book.available():
            vendors = await asyncio.to_thread(book.potion_vendors)
    if not vendors:
        return None
    world = worlds.world_of(zone)
    try:
        return heal_here.choose_vendor(vendors, zone, await standing_at(client), PLACES.hub_of(world) or recovery.get("hub_zone"),
                                       zone_map(zone), lambda z: vendor_closed(book, z), state.setdefault("vendors_unreached", {}),
                                       time.time())
    except Exception as exc:   # noqa: BLE001 - a vendor that cannot be chosen is Deimos's trip, not a failed refill
        emit("potion_vendor_unchosen", zone=zone, error=repr(exc)[:200])
        return None


async def reach_vendor(client, vendor) -> bool:
    """To the vendor's zone, then beside him until his prompt shows, checked by its title."""
    if await client.zone_name() != vendor["zone"] and not await travel_in_world(client, vendor["zone"], "potion_vendor"):
        return False
    spot = vendor["position"]
    with contextlib.suppress(Exception):
        found = await client.get_base_entities_with_name(vendor["npc"])
        if found:
            at = await found[0].location()
            spot = (at.x, at.y, at.z)
    title = ""
    for dx, dy in VENDOR_OFFSETS:
        await client.teleport(XYZ(spot[0] + dx, spot[1] + dy, spot[2]))
        for _ in range(8):   # the prompt can take a moment after landing
            await asyncio.sleep(0.5)
            if await is_visible_by_path(client, npc_range_path):
                break
        else:
            continue
        with contextlib.suppress(Exception):
            window = await get_window_from_path(client.root_window, popup_title_path)
            title = re.sub(r"<[^>]*>", "", str(await window.maybe_text() if window else "")).strip()
        if heal_here.names_vendor(title, vendor):
            emit("potion_vendor_reached", vendor=vendor["name"], zone=vendor["zone"], prompt=title)
            return True
    emit("potion_vendor_missed", vendor=vendor["name"], zone=await client.zone_name(), prompt=title)
    return False


async def local_potion_trip(client, vendor, mark=True, recall=True, original_zone=None):
    """A potion trip in the world he is in: the spot marked (when the caller has not marked it
    itself), to this world's vendor, #63's checked buy, and Recall back to the mark. A mark the
    health guard made on its way out (heal_trip) is kept: Recall then takes him back to where he
    was before both trips, the one spot the game remembers."""
    current = state.get("waypoint")
    if mark and not (current and time.time() - current["at"] <= heal_here.WAYPOINT_KEEP):
        await set_waypoint(client, "potion trip")
    if not await reach_vendor(client, vendor):
        raise VendorUnreached(f"{vendor['name']} in {vendor['zone']}")
    try:
        await bounded_buy_potions(client, recall=False)
    finally:
        if recall:
            if mark:
                await back_to_waypoint(client, "potion trip")
            else:
                await recall_after_buying(client, original_zone)   # to the mark the caller set


# --- the last ways out (last_resort.py) ------------------------------------------------
# The user, 2026-11-28, after 15 minutes in the void beside the dorm: "you gotta fix this thing"
# "if you notice this and nothing is working".
LAST_RESORT = {"history": [], "off_map_since": None, "checked": 0.0, "told": 0.0, "task": None}
LAST_RESORT_SECONDS = {"hub": 30, "dorm": 30, "relog": 150}   # Deimos's logout_and_in has no time limit of its own


def last_resort_running() -> bool:
    task = LAST_RESORT["task"]
    return task is not None and not task.done()


async def stranded_reason(client, clock):
    """Why nothing works any more (last_resort.reason), or None."""
    off_for = 0.0
    _zone, off = await mac_adapter.off_map_distance(client)
    if off is not None and off > last_resort.OFF_MAP:
        if LAST_RESORT["off_map_since"] is None:
            LAST_RESORT["off_map_since"] = clock
        off_for = clock - LAST_RESORT["off_map_since"]
    else:
        LAST_RESORT["off_map_since"] = None
    dead = mac_adapter.DEAD_MOVES
    return last_resort.reason(off_for, dead.count, dead.seconds(clock), state.get("home_exit_streak", 0))


async def check_stranded(client):
    """Every 5 s while questing drives him: when nothing works any more, the last ways out."""
    clock = time.time()
    if clock - LAST_RESORT["checked"] < 5 or last_resort_running():
        return
    LAST_RESORT["checked"] = clock
    if (state.get("phase") != "running" or not flags["questing"] or state.get("side_task") or team_up["joining"]
            or not await is_free(client)):
        LAST_RESORT["off_map_since"] = None
        return
    zone = await client.zone_name()
    if not zone or in_team_up_instance(zone):   # the team waits on him there
        return
    found = await stranded_reason(client, clock)
    if found is not None:
        sign, why = found
        LAST_RESORT["task"] = lifecycle.spawn(contained(take_last_resort(client, why, sign)), name="last resort",
                                              session_level=True)


async def _back_in_world(client, seconds):
    """Wait, at most `seconds`, until he is in the world: a zone, no loading screen, no Play
    button (the character screen). True when he is. On 2026-11-28 (21:21Z) a relog was judged
    9 s after it began, with no zone yet, and the next way out took the login for its own."""
    deadline = time.time() + seconds
    while True:
        with contextlib.suppress(Exception):
            if (await client.zone_name() and not await client.is_loading()
                    and not await is_visible_by_path(client, play_button_path)):
                return True
        if time.time() >= deadline:
            return False
        await asyncio.sleep(1)


async def _where_now(client):
    """((zone, x, y), distance from the zone's map), or (None, None) when unreadable."""
    with contextlib.suppress(Exception):
        zone, off = await mac_adapter.off_map_distance(client)
        here = await client.body.position()
        return (zone, here.x, here.y), off
    return None, None


async def _last_resort_rung(client, rung):
    health = None
    with contextlib.suppress(Exception):
        health = await client.stats.current_hitpoints()
    if rung == "hub":
        await go_to_hub(client, health)
    elif rung == "dorm":
        await go_to_dorm(client, health, why="last_resort_dorm")
    else:
        await deimos_utils.logout_and_in(client)


def replan_after_way_out():
    """Nothing planned before a way out is kept: the zone trips tried, the counts of failed home
    exits and dead moves, the rulebook's failed targets. The first teleport after it waits out
    the cool-down (no chain of jumps right after)."""
    state.pop("travel_tried", None)
    state["home_exit_fails"] = state["home_exit_streak"] = state["dorm_fails"] = 0
    mac_adapter.DEAD_MOVES.reset()
    LAST_RESORT["off_map_since"] = None
    teleport_governor.LEDGER.after_way_out(time.time())


async def take_last_resort(client, why, sign="off_map"):
    """The last ways out for `sign`, in order, until one gets him onto a zone's map (last_resort.py).
    Questing is held and its loops restart first, so nothing planned before moves him
    meanwhile; when the hold ends, questing plans from where he is."""
    clock = time.time()
    zone = await client.zone_name()
    if await kept_in_dungeon(client, "last resort", zone):
        # Every way out here (the hub, the dorm, a relog) leaves the dungeon.
        if clock - LAST_RESORT["told"] > last_resort.RETRY_WINDOW:
            LAST_RESORT["told"] = clock
            notify(f"Your wizard looks stuck ({why}) inside a dungeon. The ways out would lose the dungeon, "
                   "so he stays. He may need a hand.")
        return False
    world = worlds.world_of(zone)
    rungs = last_resort.left_to_try(LAST_RESORT["history"],
                                    last_resort.ladder(sign, at_home(zone), bool(PLACES.home_in(world)) or not world), clock)
    if not rungs:
        emit("last_resort_exhausted", why=why, zone=zone)
        if clock - LAST_RESORT["told"] > last_resort.RETRY_WINDOW:
            LAST_RESORT["told"] = clock
            notify(f"Your wizard is stuck ({why}) and the last ways out did not get him free. He may need a hand.")
        return False
    hold = hold_questing("last_resort", detail=why, task=asyncio.current_task())
    try:
        state["restart_loops"] = {"reason": f"nothing works: {why}"}
        record_incident("stuck", f"Nothing works: {why}; trying {last_resort.WORDS[rungs[0]]}", cause="stranded",
                        sign=sign, action=rungs[0], zone=zone or "", lines=mac_adapter.last_actions())
        notify(f"Your wizard is stuck: {why}. Trying {last_resort.WORDS[rungs[0]]}.")
        await asyncio.sleep(3)   # the loops stop first
        for rung in rungs:
            await _back_in_world(client, LAST_RESORT_SECONDS["relog"])
            before, _off = await _where_now(client)
            emit("last_resort", rung=rung, why=why, sign=sign, zone=before[0] if before else None,
                 at=[round(v) for v in before[1:]] if before else None)
            mac_adapter.trail("last_resort", rung=rung, why=why)
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(_last_resort_rung(client, rung), LAST_RESORT_SECONDS[rung])
            await _back_in_world(client, LAST_RESORT_SECONDS["relog"] if rung == "relog" else 20)
            await asyncio.sleep(2)
            after, off = await _where_now(client)
            ok = last_resort.worked(before, after, off, rung)
            LAST_RESORT["history"].append((time.time(), rung, ok))
            emit("last_resort_done", rung=rung, worked=ok, zone=after[0] if after else None,
                 off_map=None if off is None else round(off))
            mac_adapter.trail("last_resort_done", rung=rung, worked=ok)
            if ok:
                replan_after_way_out()
                return True
        notify(f"Your wizard is still stuck ({why}) after {', '.join(last_resort.WORDS[r] for r in rungs)}. "
               "He may need a hand.")
        return False
    finally:
        release_questing(hold, why="last resort over")


_auto_quest_solo = Quester.auto_quest_solo
WALK_IN_TRANSIT = os.environ.get("ENGINE_WALK_IN_TRANSIT", "1") == "1"
TRANSIT_BY_DOORS = os.environ.get("ENGINE_TRANSIT_BY_DOORS", "1") == "1"   # Teleport mode: door to door (travel_to_quest_zone)
# Passing through a zone: "jump" lands short of each door and walks in; "walk" follows the nav
# graph. It follows the travel mode (travel.py) unless ENGINE_TRANSIT says otherwise.


def home_exit(zone, near):
    """The door out of home `zone` (places.exit_door): one door_map knows (seen, named, or the
    navigator's), else the zone file's door-like volume nearest `near`. It reads the game's zone
    files the first time (door_map caches them), so it is called off the event loop."""
    doors = spell_training._doors()
    known = []
    with contextlib.suppress(Exception):
        known = [door for door in doors.doors(worlds.world_of(zone)) if door["from"] == zone]
    doorish = {}
    with contextlib.suppress(Exception):
        read = doors.zone(zone)
        doorish = read.doorish() if read else {}
    return places.exit_door(zone, known, doorish, near)


async def home_leads_to():
    """The zone home's door leads to: as last walked, else as the door data says, looked up once
    a run off the event loop (None if unknown)."""
    if PLACES.leads_to():
        return PLACES.leads_to()
    home = PLACES.home()
    if not home:
        return None
    if state.get("home_leads_to", ("",))[0] != home:
        out = None
        with contextlib.suppress(Exception):
            out = await asyncio.to_thread(spell_training._doors().exit_from, home)
        state["home_leads_to"] = (home, out["to"] if out else None)
    return state["home_leads_to"][1]


async def leave_dorm(client) -> bool:
    """Walk out of home by its door, as Deimos's navigate_to_ravenwood does after teleporting home.

    Deimos's potion refill begins by teleporting home and waiting for the loading screen. A
    wizard who is already home never gets one and the refill waits forever (seen at level 6,
    the level where Deimos starts buying potions). So nothing of Deimos's runs at home: the
    wizard is walked out of the door first.

    The walk starts from the spot the home teleport put him on (places.py; where he stands until
    the engine has seen one): walking to the door from anywhere else can end outside the room
    (2026-11-23: he stood in the sky past the floor edge and every retry backed him further
    out). The door is the one door_map knows out of home, else the zone file's door-like volume
    nearest that spot, and he walks through it as spell training walks through doors.
    """
    if not await is_free(client):
        return False
    home = await client.zone_name()
    if not at_home(home):
        state["home_exit_fails"] = state["home_exit_streak"] = 0
        return False
    dorm_fails = state.get("dorm_fails", 0)
    if time.time() - state.get("dorm_seen", 0) > 120:
        state["dorm_seen"] = time.time()
    settle = state["dorm_seen"] + teleport_governor.limit("zone_settle") - time.time()
    if settle > 0:
        await asyncio.sleep(settle)  # just arrived: let the zone change finish on the server first
    if dorm_fails >= 2:
        # Still inside after two tries: arrive afresh with the game's own home teleport.
        state["dorm_fails"] = 0
        await click_window_by_path(client, DORM_BUTTON, True)
        reloaded = False
        for _ in range(40):
            await asyncio.sleep(0.5)
            loading = await client.is_loading()
            reloaded = reloaded or loading
            if reloaded and not loading:
                break
        if reloaded:
            await note_home(client, "home teleport at home")
        home = await client.zone_name()
        if not at_home(home):
            return False   # still loading, or somewhere unexpected: the next turn looks again
    start = PLACES.arrival() if PLACES.home() == home else None
    if start is None:
        here = await client.body.position()
        start = (here.x, here.y, here.z)
    door = None
    with contextlib.suppress(Exception):
        door = await asyncio.to_thread(home_exit, home, start)
    emit("leaving_dorm", earlier_failures=dorm_fails, zone=home, volume=(door or {}).get("volume"),
         source=(door or {}).get("source"), start=[round(v) for v in start])
    arrived = home
    if door is not None:
        arrived = await spell_training.Game(client).through_door(door["spot"], home, start)
    if left_home(arrived):
        state["dorm_fails"] = state["home_exit_fails"] = state["home_exit_streak"] = 0
        PLACES.learn_home_exit(home, arrived)
        return True
    state["dorm_fails"] = dorm_fails + 1
    # Not reset by the home teleport above: the stall check counts these (stuck_policy.home_exit_reason).
    state["home_exit_fails"] = state.get("home_exit_fails", 0) + 1
    # Not reset by the stall check either: the last ways out count these (last_resort.py).
    state["home_exit_streak"] = state.get("home_exit_streak", 0) + 1
    emit("leaving_dorm_failed", failures=state["dorm_fails"], in_a_row=state["home_exit_fails"], zone=home,
         why="no door out of home is known" if door is None else "still at home")
    if door is None and not state.get("home_exit_told"):
        state["home_exit_told"] = True
        notify("Your wizard is at home and the engine knows no door out of it. Walk him out once and it will remember.")
    return False


spell_training.configure(emit=emit, state=state, flags=flags, run_dir=os.path.dirname(os.path.abspath(args.events)),
                         dorm_button=DORM_BUTTON, leave_dorm=leave_dorm, home=PLACES)


auto_equip.configure(emit=emit, state=state, flags=flags, run_dir=os.path.dirname(os.path.abspath(args.events)))


async def guarded_auto_quest_solo(self, *args_, **kwargs):
    if at_home(await self.client.zone_name()):
        await leave_dorm(self.client)
        return
    if (state.pop("reset_position", False) and await is_free(self.client)
            and not await kept_in_dungeon(self.client, "restart from the dorm")):
        # Second restart on the same objective: go home (the world's hub outside Wizard
        # City) and come back out, so the next attempt does not start from the spot that
        # led nowhere.
        await go_to_safety(self.client, await self.client.stats.current_hitpoints(), from_the_hub_too=True)
        return
    # Inside a Team Up instance the team is waiting on him and the dorm is not an option:
    # resting there left him standing still after the live test, so the guard stands aside.
    if team_up["joining"]:  # walking to the team's fight; Deimos would teleport him there
        await asyncio.sleep(1)
        return
    if await after_defeat_step(self.client):   # rejoined the team's fight
        return
    # After a defeat the guard runs inside a team's instance too: the team's fight is over or
    # he lost it, and he needs his health back before the next one.
    if ((not in_team_up_instance(await self.client.zone_name()) or recovery.get("after_defeat"))
            and await health_guard(self.client)):
        return
    if await resume_dungeon(self.client):   # back on his feet after a defeat that sent him out
        return
    # A trip to a trainer goes home first: not mid-dungeon (the user: "do not leave mid dungeon").
    if not mid_dungeon(await self.client.zone_name()) and await spell_training.step(self.client):
        return
    # After training, so the trainer's window and the spellbook are never open together.
    if await deck_update.step(self.client):
        return
    # The backpack is a page of the same book as the deck, so one after the other.
    if await auto_equip.step(self.client):
        return
    objective = await read_objective(self.client) or ""
    if await clear_the_way(self.client, objective):   # inside: the enemies in the way first (dungeon.py)
        return
    if WALK_IN_TRANSIT and " in " in objective and not in_objective_zone(await self.client.zone_name(), objective):
        if TRANSIT_BY_DOORS and travel.mode() == "jump" and await is_free(self.client):
            # Teleport mode: one jump per zone on the way, door to door, not one per point of
            # the arrow's path (travel_to_quest_zone).
            if await travel_to_quest_zone(self.client, objective, arrow=True):
                return
        # Only passing through this zone: walk to its doors instead of jumping onto them.
        # Team Up's wrapper may sit on the client: put it back afterwards, not drop it.
        previous_teleport = self.client.__dict__.get("teleport")
        self.client.teleport = walking_teleport(self.client)
        try:
            return await _auto_quest_solo(self, *args_, **kwargs)
        finally:
            if previous_teleport is None:
                self.client.__dict__.pop("teleport", None)
            else:
                self.client.teleport = previous_teleport
    return await _auto_quest_solo(self, *args_, **kwargs)


Quester.auto_quest_solo = guarded_auto_quest_solo

# After each of its quest-step teleports Deimos presses the centre button of any message box that
# is up (its "confirm exit dungeon early"): the Yes of "If you leave a Dungeon you will lose all
# your progress". Mid-dungeon that box gets its No (the user, 2026-11-29: "do not leave mid
# dungeon" "never" "unless he dies").
_handle_questing_zone_change = Quester.handle_questing_zone_change


async def guarded_questing_zone_change(self):
    with contextlib.suppress(Exception):
        text, buttons = await read_message_box(self.client)
        if any(word in (text or "").lower() for word in phrases.DUNGEON_WORDS):
            await note_dungeon_box(self.client, [text])
            if await kept_in_dungeon(self.client, "leave the dungeon box"):
                no = window_policy.pick_button([("", label) for _w, label in buttons])
                if no is not None:
                    await self.client.mouse_handler.click_window(buttons[no][0])
                emit("dungeon_exit_declined", text=text[:120], pressed=buttons[no][1] if no is not None else None)
                return
    return await _handle_questing_zone_change(self)


Quester.handle_questing_zone_change = guarded_questing_zone_change

# Deimos treats "the quest arrow has no position" as a collect quest and searches the
# whole zone by teleporting under it point by point. The arrow can also read empty for
# a moment on an ordinary quest; on 2026-11-22 that sent the wizard on a zone-wide
# search during "Talk To Olivia Dawnwillow" and the client died in the middle of it.
# Objectives that always have an arrow do not start that search.
ARROW_QUEST_PREFIXES = phrases.ARROW_QUEST_PREFIXES
_auto_collect_rewrite = Quester.auto_collect_rewrite
# Off: all three client losses whose last actions are known (2026-11-22 Olivia Dawnwillow,
# 2026-11-23 22:22Z Triton Avenue, 22:41Z Dark Cave) happened inside this search, a second
# or two after one of its grid teleports. Until that is understood the wizard does not do
# it; a quest that truly needs it shows up as a stall instead of a dead client.
ZONE_SEARCH = os.environ.get("ENGINE_ZONE_SEARCH", "slow") != "off"  # ground points only, in the quest's own zone, paused after each jump
SEARCH_ON_FOOT = os.environ.get("ENGINE_SEARCH_ON_FOOT")  # "1" or "0" overrides; unset follows the travel mode


def search_on_foot() -> bool:
    """Whether a collect search walks. It follows the user's travel mode (2026-11-26: with
    Teleport picked he still searched Triton on foot). In hops/jump mode the search's jumps
    are short hops with a pause after each (mac_adapter), not the long runs of jumps that
    lost the client five times on 2026-11-23/24."""
    if SEARCH_ON_FOOT in ("0", "1"):
        return SEARCH_ON_FOOT == "1"
    return travel.mode() == "walk"


COLLECTIBLES = LEARNED.handle("collectibles")


def known_collectibles():
    return COLLECTIBLES.read({})


def remember_collectible(zone, wanted, where):
    known = known_collectibles()
    spots = known.setdefault(f"{zone}|{wanted}", [])
    if all(abs(x - where.x) + abs(y - where.y) > 200 for x, y, _ in spots):
        spots.append([round(where.x, 1), round(where.y, 1), round(where.z, 1)])
        COLLECTIBLES.write(known)


def forget_collectible(zone, wanted, where):
    """A remembered spot where the item turned out not to be: not visited again."""
    known = known_collectibles()
    spots = known.get(f"{zone}|{wanted}", [])
    kept = [s for s in spots if abs(s[0] - where.x) + abs(s[1] - where.y) > 200]
    if len(kept) != len(spots):
        known[f"{zone}|{wanted}"] = kept
        COLLECTIBLES.write(known)


async def visit_known_collectibles(quester, client, walker):
    """Go straight to places where this quest's item has been seen before.

    A search from the zone entrance kept ending in the first duel circle, far from the
    items (2026-11-24: cogs 18,000 units up the street, four trips, none got there).
    """
    wanted = (await quester.get_collect_quest_object_name() or "").strip().lower()
    spots = known_collectibles().get(f"{await client.zone_name()}|{wanted}", [])
    here = await client.body.position()
    for x, y, z in sorted(spots, key=lambda p: (p[0] - here.x) ** 2 + (p[1] - here.y) ** 2):
        if walker.tried.get((round(x / 100), round(y / 100)), 0) > 3:
            continue
        waited = time.time()
        while not await is_free(client) and time.time() - waited < 300:
            await asyncio.sleep(0.5)
        emit("visiting_known_collectible", wanted=wanted, at=[x, y, z])
        mac_adapter.walk_last_stretch = True
        try:
            await type(client).teleport(client, XYZ(x, y, z))
        finally:
            mac_adapter.walk_last_stretch = False
        await asyncio.sleep(3)
        await collect_by_name(quester, client, walker)


class CollectibleTaken(Exception):
    """Ends a zone search early: the item was found by name and picked up."""


class CollectStepHopeless(CollectibleTaken):
    """Ends a zone search early too: this side quest step's checked pickups are past their limits
    (_collect_past_limits) and it is being dropped for another (_collect_step_hopeless)."""


class SearchLeftZone(Exception):
    """Ends a zone search: he is no longer in the zone it was planned for."""


def search_guard(client, zone, teleport, arrived=None):
    """`teleport` for the length of a zone search of `zone`. Once he is in another zone (a door,
    the dorm teleport, a recall), the next move ends the search instead of going to a point
    planned for `zone`. On 2026-11-28 (20:25Z) a search point of Unicorn Way lay in its door to
    the Commons; the search went on there with Unicorn Way's points, then in the dorm, and
    jumped him 27,000 units out into the void. Questing plans again from where he is.
    `arrived`, when given, runs after each move that left him in `zone` (the pickup by name)."""
    async def guarded(xyz, *args, **kwargs):
        now = await client.zone_name()
        if now and now != zone:
            raise SearchLeftZone(now)
        result = await teleport(xyz, *args, **kwargs)
        now = await client.zone_name()
        if now and now != zone:
            raise SearchLeftZone(now)
        if arrived is not None:
            await arrived()
        return result
    return guarded


def search_left(zone, exc):
    mac_adapter.trail("search_left_zone", zone=zone, now=str(exc))
    emit("zone_search_left_zone", zone=zone, now=str(exc))


def _letters(text):
    return "".join(ch for ch in str(text).lower() if ch.isalnum())


def item_named(wanted, names):
    """Whether an object with these names (object name, display name) is the quest's item
    `wanted` ("Dirt Mound"). Object names run the words together ("WC_PetDirtMound"), so
    spaces, underscores and dashes are left out of both before comparing."""
    want = _letters(wanted)
    if len(want) < 3:
        return False
    forms = {want, want[:-1]} if want.endswith("s") and len(want) > 4 else {want}
    return any(form in _letters(name) for name in names if name for form in forms)


COLLECT_SKIP = ("player", "wisp", "duelcircle", "basic positional", "basic ambient", "teleportpad")
COLLECT_NEAR = 200.0        # the item counts as still there within this of where it was seen
COLLECT_REACH = 250.0       # nearer than this he does not jump to it
COLLECT_TRIES = 3           # presses of X with the prompt up, per item
COLLECT_LOOKS = 5           # looks at the item per visit: a look without the prompt is no try
COLLECT_BESIDE = 80.0       # this near (flat) and still no prompt: the game offers him nothing here


async def entity_names(client, entity):
    """[object name, display name] of an entity, as far as they can be read."""
    names = []
    with contextlib.suppress(Exception):
        template = await entity.object_template()
        names.append(str(await template.object_name()))
        with contextlib.suppress(Exception):
            names.append(await client.cache_handler.get_langcode_name(await template.display_name()))
    return names


def collectible_names(wanted, names) -> bool:
    text = " ".join(n for n in names if n).lower()
    return bool(text) and not any(word in text for word in COLLECT_SKIP) and item_named(wanted, names)


async def item_still_there(client, wanted, where):
    """Where the item is now when one by that name is within COLLECT_NEAR of where it was
    seen, else None: gone (picked, despawned) or never a real one ("Are you verifying that when
    he gets to the location that one is there.", the user, 2026-11-28)."""
    for entity in await client.get_base_entity_list():
        if not collectible_names(wanted, await entity_names(client, entity)):
            continue
        with contextlib.suppress(Exception):
            at = await entity.location()
            if travel.flat(at, where) <= COLLECT_NEAR:
                return at
    return None


async def pickup_prompt(client):
    """Whether the game shows the interact prompt (X), looked for for about two seconds ("and
    the pickup button is actually there.", the user, 2026-11-28)."""
    from src.paths import npc_range_path
    for _ in range(20):
        if await is_visible_by_path(client, npc_range_path):
            return True
        await asyncio.sleep(0.1)
    return False


def pet_named(names) -> bool:
    """The game's own object name marks a pet's thing ("WC_PetDirtMound-Cyclops3"): one part
    of it starts with "Pet" and a capital, so "Carpet" or "Petal" do not count."""
    return any(re.search(r"(?:^|[_\-])Pet[A-Z]", str(name or "")) for name in names[:1])


async def pet_windows(client, most=40):
    """Windows whose name holds "pet", with whether each shows: what the game offers for
    playing as the pet, logged so the way to switch can be read off a run."""
    found, pending = [], []
    with contextlib.suppress(Exception):
        pending = [(w, (), 0) for w in await client.root_window.children()]
    while pending and len(found) < most:
        window, path, depth = pending.pop()
        with contextlib.suppress(Exception):
            name = await window.name()
            here = path + (name,)
            if "pet" in name.lower():
                found.append({"path": "/".join(here), "shows": bool(await window.is_visible())})
            if depth < 8:
                pending.extend((c, here, depth + 1) for c in await window.children())
    return found


class SearchTally:
    """What collect_by_name keeps between the points of a search that jumps (a NavWalker
    keeps the same for a search on foot): tries per spot, and whether a pickup is under way."""

    def __init__(self):
        self.tried, self.collecting = {}, False


async def collect_by_name(quester, client, walker):
    """Deimos's matcher misses some collectibles that are right there.

    2026-11-24: a cog lay a few hundred units from the wizard, label "COG" on screen, and
    the search walked past it. Its display name could not be looked up, and the fallback
    compares the whole object name ("...TritonCog...") to "cog" with a threshold it just
    fails. Here an object counts when the quest's item is part of its object name or its
    display name (item_named). Deimos's own pickup also refuses whenever a mob is near
    ("not safe"); this one walks or jumps up and presses X, and a duel on the way is fought.
    """
    wanted = (await quester.get_collect_quest_object_name() or "").strip().lower()
    if len(wanted) < 3:
        return
    for entity in await client.get_base_entity_list():
        names = await entity_names(client, entity)
        if collectible_names(wanted, names):
            where = await entity.location()
            zone = await client.zone_name()
            emit("collectible_found", wanted=wanted, names=names, at=str(where))
            spot = (round(where.x / 100), round(where.y / 100))
            walker.tried[spot] = walker.tried.get(spot, 0) + 1
            if walker.tried[spot] > 3:
                continue
            # Deimos's collect_entity refuses when a mob is anywhere near ("not safe") and
            # these cogs lie beside duel circles, so it never tried. Walk up and press X; a
            # duel on the way is fought by the combat loop and the walk resumes. Each step is
            # checked (the user, 2026-11-28: "VERIFICATION"): the item is still there once he
            # is beside it, the game shows the prompt before X is pressed (else he steps up to
            # it and looks again, which is no try), and the objective moved afterwards.
            before = await read_objective(client)
            walker.collecting = True
            taken, pressed, missing, refused = False, 0, False, False
            try:
                for _look in range(COLLECT_LOOKS):
                    if pressed >= COLLECT_TRIES:
                        break
                    waited = time.time()
                    while not await is_free(client) and time.time() - waited < 300:
                        await asyncio.sleep(0.5)
                    inside = await inside_reason(client, zone) if FIGHT_THROUGH else None
                    if inside and await fight_guards(client, step_key(before) or wanted, (where.x, where.y, where.z), inside):
                        # Inside, the enemies by the item or in the way are fought first, never
                        # jumped past (dungeon.py); the item is tried again afterwards.
                        raise GuardsFirst()
                    here = await client.body.position()
                    if here.distance(where) > COLLECT_REACH:
                        # One jump straight to it. Walking there proved unreliable (ledges,
                        # long graph edges); a single jump is the small risk worth taking.
                        await asyncio.sleep(3)  # not straight out of a duel: that jump was pulled back
                        mac_adapter.walk_last_stretch = True  # land short of it and walk up, as at zone doors
                        try:
                            await type(client).teleport(client, where)
                        finally:
                            mac_adapter.walk_last_stretch = False
                        await asyncio.sleep(4)
                        back = await client.body.position()
                        if back.distance(where) > 600 and await is_free(client):
                            # Landed, then pulled back to where he was: the server does not
                            # have him where the client shows him (seen with him in the void
                            # under Triton Avenue). Nothing works from such a spot; start
                            # over from the dorm, which puts him somewhere real.
                            emit("teleport_snapped_back", target=str(where), now=str(back))
                            state.setdefault("travel_tried", {}).clear()
                            await go_to_safety(client, await client.stats.current_hitpoints(), from_the_hub_too=True)
                            raise CollectibleTaken()
                    here = await client.body.position()
                    now_at = await item_still_there(client, wanted, where)
                    if now_at is None:
                        # Not there: a wrong match, or one gone. Not a failed pickup; the spot is
                        # left alone from now on and forgotten.
                        missing = True
                        emit("collectible_not_there", wanted=wanted, names=names, at=str(where), here=str(here),
                             away=round(here.distance(where)))
                        walker.tried[spot] = 99
                        forget_collectible(zone, wanted, where)
                        break
                    where = now_at
                    if not await pickup_prompt(client):
                        # No prompt: step up to it and look again. Not a pickup try.
                        emit("collectible_no_prompt", wanted=wanted, at=str(where), away=round(here.distance(where)))
                        with contextlib.suppress(Exception):
                            await asyncio.wait_for(client.goto(where.x, where.y), 10)
                        if not await pickup_prompt(client):
                            close = travel.flat(await client.body.position(), where)
                            if close > COLLECT_BESIDE:
                                continue
                            # Right beside it and the game still offers nothing: he cannot take
                            # it as he is (2026-11-28: he stood 4 to 31 units from a dirt mound
                            # for a minute with no prompt, and the user saw no mound at all;
                            # those show only to a wizard playing as his pet). A failed pickup
                            # that was checked, so it counts against the step.
                            pet = pet_named(names)
                            if FIGHT_THROUGH and not pet:
                                # Unless enemies stand by it: then the room is not cleared yet, and
                                # they are fought before it is tried again (dungeon.py). Outside,
                                # where they come back, only a few times per step.
                                inside = await inside_reason(client, zone)
                                if await fight_guards(client, step_key(before) or wanted, (where.x, where.y, where.z),
                                                      inside or "no pickup prompt with enemies near",
                                                      most=None if inside else dungeon.FIGHTS_WITHOUT_PROMPT):
                                    emit("collectible_guarded", wanted=wanted, at=str(where), inside=inside)
                                    raise GuardsFirst()
                            refused = True
                            emit("collectible_no_prompt_beside", wanted=wanted, names=names, at=str(where),
                                 away=round(close), pet=pet)
                            if pet and state.get("pet_windows_logged") != step_key(before):
                                state["pet_windows_logged"] = step_key(before)   # also the notice's hint
                                with contextlib.suppress(Exception):
                                    emit("pet_windows", windows=await pet_windows(client))
                            walker.tried[spot] = 99
                            break
                    remember_collectible(zone, wanted, where)   # there, with its prompt: worth coming back to
                    pressed += 1
                    for _ in range(5):
                        await client.send_key(Keycode.X, 0.1)
                    await asyncio.sleep(2)
                    waited = time.time()
                    while not await is_free(client) and time.time() - waited < 300:
                        await asyncio.sleep(0.5)
                    now = await read_objective(client)
                    if now and before and now != before:
                        taken = True
                        break
            finally:
                walker.collecting = False
            if not missing:
                emit("collectible_tried", taken=taken, pressed=pressed, refused=refused, names=names,
                     at=str(where), objective=(await read_objective(client) or "")[:60])
                note_pickup(objective_key=before, taken=taken, pressed=pressed, refused=refused)
            if taken:
                raise CollectibleTaken()
            if _collect_past_limits(_collect_tally(before)) and await _collect_step_hopeless(client, (before or "").lower()):
                # A side quest's step is dropped now, not after the next stall: on 2026-11-28 the
                # second mound with no prompt was at 23:28 and the step was dropped at 23:41,
                # after a trip to the spell trainer and another visit to a mound found wanting.
                # A main quest's step keeps its search going.
                raise CollectStepHopeless()


class NavWalker:
    """Walks the wizard along the zone's own navigation graph (zone.nav vertices and edges)."""

    def __init__(self, client, vertices, edges):
        self.client, self.vertices = client, vertices
        self.links = {i: set() for i in range(len(vertices))}
        for a, b in edges:
            if a in self.links and b in self.links:
                self.links[a].add(b)
                self.links[b].add(a)
        self.legs, self.skipped, self.started, self.zone = 0, 0, time.time(), None
        self.blocked, self.last_jump, self.jumps = 0, 0.0, 0
        self.on_arrival, self.collecting, self.tried = None, False, {}
        self.until_duel = False   # True: a duel (or anything that is not free) ends the walk (ReachedDuel)

    @classmethod
    async def for_zone(cls, client):
        from src.teleport_math import load_wad, parse_nav_data
        wad = await load_wad(await client.zone_name())
        vertices, edges = parse_nav_data(await wad.get_file("zone.nav"))
        walker = cls(client, vertices, edges)
        walker.zone = await client.zone_name()
        return walker

    def nearest(self, xyz):
        return min(range(len(self.vertices)), key=lambda i: (self.vertices[i].x - xyz.x) ** 2 + (self.vertices[i].y - xyz.y) ** 2)

    goal = None
    _doors = None

    def door_on_the_way(self, here, x, y):
        """The name of a door volume of this zone (from its own volumes.xml) that the straight
        walk from here to (x, y) would pass through, other than the door at the trip's goal;
        None when the way is clear."""
        if self._doors is None:
            self._doors = {}
            with contextlib.suppress(Exception):
                self._doors = {name: spot for name, spot in zone_volumes.volumes(self.zone).items()
                               if zone_volumes.is_door_name(name)}
        for name, (cx, cy, _cz) in self._doors.items():
            if self.goal is not None and ((cx - self.goal.x) ** 2 + (cy - self.goal.y) ** 2) ** 0.5 < 500:
                continue   # the door this trip is meant to take
            if zone_volumes.segment_distance(here.x, here.y, x, y, cx, cy) < DOOR_CLEARANCE:
                return name
        return None

    def route(self, start, goal):
        import heapq
        best, back, queue = {start: 0.0}, {}, [(0.0, start)]
        while queue:
            cost, here = heapq.heappop(queue)
            if here == goal:
                break
            if cost > best.get(here, float("inf")):
                continue
            for other in self.links[here]:
                step = cost + self.vertices[here].distance(self.vertices[other])
                if step < best.get(other, float("inf")):
                    best[other], back[other] = step, here
                    heapq.heappush(queue, (step, other))
        if goal not in back and goal != start:
            return None  # not connected in the graph
        path = [goal]
        while path[-1] != start:
            path.append(back[path[-1]])
        return path[::-1]

    async def leg(self, x, y, z=None):
        if self.until_duel and not await is_free(self.client):
            raise ReachedDuel()
        waited = time.time()
        while not await is_free(self.client) and time.time() - waited < 300:
            await asyncio.sleep(0.5)  # a duel or a dialogue on the way: the other loops handle it
        # The health guard runs between quest steps, and a search is one long step. Leave
        # the search when health is low so the guard can act (2026-11-24: 65 of 675 after
        # a duel, then walked straight into the next one).
        if flags["healthGuard"]:
            maximum = await self.client.stats.max_hitpoints()
            if maximum > 0 and await self.client.stats.current_hitpoints() / maximum < RECOVER_BELOW:
                emit("search_left_for_health", health=await self.client.stats.current_hitpoints())
                raise CollectibleTaken()
        here = await self.client.body.position()
        if ((here.x - x) ** 2 + (here.y - y) ** 2) ** 0.5 < 60:
            return
        before = ((here.x - x) ** 2 + (here.y - y) ** 2) ** 0.5
        door = self.door_on_the_way(here, x, y)
        if door is not None:
            # Walking this leg would cross another door's volume and change zones. Arriving in
            # The Commons from Nightside, the walk to the Ravenwood gate went straight back
            # through the Nightside portal, six times in two minutes, and the client was lost
            # (2026-11-26 09:07Z). Hop over the leg instead.
            mac_adapter.trail("door_skipped", door=door, to=f"({x:.0f},{y:.0f})")
            with contextlib.suppress(Exception):
                await mac_adapter.hop_over(self.client, XYZ(x, y, z if z is not None else here.z))
            self.legs += 1
            return
        mac_adapter.trail("walk", start=f"({here.x:.0f},{here.y:.0f})", to=f"({x:.0f},{y:.0f})")
        await self.client.goto(x, y)
        self.legs += 1
        if not await is_free(self.client):
            return  # pulled into a duel on the way; not the terrain's fault
        now = await self.client.body.position()
        after = ((now.x - x) ** 2 + (now.y - y) ** 2) ** 0.5
        if after > 150 and after > before * 0.6:
            # A wall or a ledge: the graph says the two points connect, the ground disagrees
            # (2026-11-24: fourteen walks into the same ledge). One jump over it, never a run
            # of them.
            self.blocked += 1
            mac_adapter.trail("walk_blocked", left=round(after))
            if time.time() - self.last_jump > teleport_governor.limit("search_jump_gap"):
                self.last_jump = time.time()
                await type(self.client).teleport(self.client, XYZ(x, y, now.z if z is None else z))

    async def walk_to(self, xyz, *_args, **_kwargs):
        if await self.client.zone_name() != self.zone:
            return  # walked through a door: the rest of this search belongs to another zone
        here = await self.client.body.position()
        start = self.nearest(here)
        route = self.route(start, self.nearest(xyz))
        if route is None or self.vertices[start].distance(here) > 1500:
            # No known way there on foot. A straight line across the map ends in walls and
            # doors (2026-11-24: 37,000 units in one leg, out through the Haunted Cave door).
            # One jump takes him into that part of the zone (never several in a row); the
            # points after it are then walked.
            if time.time() - self.last_jump > teleport_governor.limit("search_jump_gap") and await is_free(self.client):
                self.last_jump = time.time()
                self.jumps += 1
                await type(self.client).teleport(self.client, self.vertices[self.nearest(xyz)])
                await asyncio.sleep(3)
            else:
                self.skipped += 1
            return
        for index in route:
            if await self.client.zone_name() != self.zone:
                return
            point = self.vertices[index]
            await self.leg(point.x, point.y, point.z)
        end = self.vertices[self.nearest(xyz)]
        if ((end.x - xyz.x) ** 2 + (end.y - xyz.y) ** 2) ** 0.5 < 900:
            await self.leg(xyz.x, xyz.y)  # the last stretch off the graph, e.g. up to a collectible
        if self.on_arrival and not self.collecting:
            await self.on_arrival()


def navigator_data(name):
    """The lines of one of wizsprinter's traversalData files (zoneMap.txt, displayZones.txt)."""
    key = "navigator_" + name
    if key not in state:
        state[key] = []
        with contextlib.suppress(OSError, ImportError, AttributeError):   # no navigator: no lines
            import wizwalker.extensions.wizsprinter.wiz_navigator as navigator
            path = os.path.join(os.path.dirname(os.path.abspath(navigator.__file__)), "traversalData", name)
            with open(path, encoding="utf-8", errors="replace") as f:
                state[key] = f.readlines()
    return state[key]


def known_travel_zones(zone):
    """The zones of the world `zone` is in that the navigator's map lists."""
    return worlds.travel_zones(navigator_data("zoneMap.txt"), worlds.world_of(zone))


def display_zones():
    """(world, zone, shown name) for the zones quests name. wizsprinter's list lacks some
    (2026-11-26: "The Commons" and Ravenwood are not in it, so "Go To The Commons Smith in The
    Commons" had nowhere to go); those come from the game's own files, the zone's
    gamedata.bin display name (Deimos's entity_collision resolver)."""
    if "display_zones" not in state:
        entries = worlds.parse_display_zones(navigator_data("displayZones.txt"))
        known = {zone for _world, zone, _name in entries}
        zones = set()
        for line in navigator_data("zoneMap.txt"):
            for part in re.split(r"[;\s]+", line.strip()):
                if "/" in part:
                    zones.add(part)
        for zone in sorted(zones - known):
            with contextlib.suppress(Exception):
                shown = zone_volumes.zone_display_name(zone)
                if shown:
                    entries.append((worlds.world_of(zone), zone, shown.lower()))
        state["display_zones"] = entries
    return state["display_zones"]


def in_objective_zone(zone, objective):
    """True when the objective's place ("... in Haunted Cave") is the zone he stands in.

    Inside a building the zone is a numbered part of the street ("WC_HauntedCave_T1"), and
    a building is never only passed through, so every interior counts as the objective's.
    (2026-11-25: Lord Nightshade's cave counted as a street to pass through, and he walked
    into its wall for minutes instead of teleporting to the boss.) Any world's prefix is
    dropped from the zone's name, and its display name counts too ("the oasis" for KT_Hub).
    """
    if "/Interiors/" in (zone or ""):
        return True
    return worlds.zone_named_in(zone, objective, display_zones())


def walking_teleport(client):
    """A stand-in for client.teleport that walks along the zone's navigation graph.

    Used while passing through zones on the way to an objective. Every teleport is a small
    chance of losing the client, and the jumps onto zone doors were the worst of them: on
    r815378 the jump to Olde Town's door killed the client twice running (2026-11-25), and
    three losses on 11-24 came from the jump to Ravenwood's. Walking takes longer and has
    never cost a client. Where the graph has no way there, the jump lands short of the
    target and walks the last stretch.
    """
    walkers = {}

    async def walk(xyz, *_args, **_kwargs):
        zone = await client.zone_name()
        # ENGINE_TRANSIT overrides; otherwise transit follows the travel mode the user picked.
        transit = os.environ.get("ENGINE_TRANSIT") or ("walk" if travel.mode() == "walk" else "jump")
        if transit == "jump":
            # The user's choice (2026-11-25): teleporting is far faster than walking without a
            # mount. The jump lands short of the door it aims at and walks the last steps in,
            # which is what made the Ravenwood door safe on 11-24.
            mac_adapter.walk_last_stretch = True
            try:
                await type(client).teleport(client, xyz)
            finally:
                mac_adapter.walk_last_stretch = False
            # The landing short of a door can fail: twice on 2026-11-25 at the Commons' gate to
            # the Shopping District he ended up against a wall and stayed there. Then the rest
            # of the way is walked along the graph.
            left = await _stranded(client, zone, xyz)
            if left is None:
                return
            if travel.mode() == "jump":
                # Teleport mode: wait, then jump again (the rulebook holds it through the
                # cool-down after a pulled-back landing), and walk only a last stretch. Walking
                # the rest went 2,400 units through Triton Avenue and into a duel 2 s after it
                # (2026-11-28 19:46Z); the user wants no walking unless it is necessary.
                mac_adapter.trail("transit_jumps_again", zone=zone, to=f"({xyz.x:.0f},{xyz.y:.0f})", left=round(left))
                mac_adapter.walk_last_stretch = True
                try:
                    await type(client).teleport(client, xyz)
                finally:
                    mac_adapter.walk_last_stretch = False
                left = await _stranded(client, zone, xyz)
                if left is None:
                    return
                if left > teleport_governor.limit("refused_last_steps"):
                    mac_adapter.trail("transit_left_short", zone=zone, to=f"({xyz.x:.0f},{xyz.y:.0f})", left=round(left))
                    return
            mac_adapter.trail("transit_walks_the_rest", zone=zone, to=f"({xyz.x:.0f},{xyz.y:.0f})")
        try:
            if zone not in walkers:
                walkers[zone] = await NavWalker.for_zone(client)
            walker = walkers[zone]
            here = await client.body.position()
            start = walker.nearest(here)
            route = walker.route(start, walker.nearest(xyz))
            if route is not None and walker.vertices[start].distance(here) <= 1500:
                if state.setdefault("transit_walks", 0) < 5:
                    emit("walking_through", zone=zone, to=[round(xyz.x), round(xyz.y), round(xyz.z)], legs=len(route))
                state["transit_walks"] += 1
                walker.goal = xyz
                for index in route:
                    if await client.zone_name() != zone:
                        return
                    point = walker.vertices[index]
                    await walker.leg(point.x, point.y, point.z)
                if await client.zone_name() == zone:
                    await walker.leg(xyz.x, xyz.y, xyz.z)  # the last steps, into a door if there is one
                return
        except CollectibleTaken:
            return  # health is low: the guard takes over on the next quest step
        except Exception as exc:
            mac_adapter.trail("walk_failed", zone=zone, error=type(exc).__name__)
        mac_adapter.walk_last_stretch = True
        try:
            await type(client).teleport(client, xyz)
        finally:
            mac_adapter.walk_last_stretch = False

    return walk


async def _stranded(client, zone, xyz):
    """How far from `xyz` he was left after a transit jump, or None when he is not stranded:
    through the door, loading, in a duel, or within 600 units of it."""
    try:
        if await client.zone_name() != zone or await client.is_loading() or await client.in_battle():
            return None
        left = (await client.body.position()).distance(xyz)
    except Exception:
        return None
    return left if left > 600 else None


async def travel_to_quest_zone(client, objective, arrow=False):
    """A collect quest has no arrow, so nothing in Deimos's questing leads to its zone.

    wizsprinter's navigator (the one behind Deimos's zone commands) knows the way between
    zones; it is asked for the zone the objective names ("... in Triton Avenue"), looked up
    among the zones of the world he is in. A zone in another world is never asked for: the
    navigator would walk to the Spiral door and use it.

    `arrow`: a step the quest arrow leads, in Teleport mode, only passing through this zone.
    The arrow's path is a point every few thousand units, and each was a jump of its own, held
    by the rulebook and then walked into: five of them in Ravenwood took 2 min 52 s (2026-11-28
    09:08-09:10Z). The navigator jumps once per zone, to the door on the way. An unknown or
    walled place, or a zone off its map, is left to the arrow. True when he changed zones.
    """
    place = objective.split(" in ")[-1].split("(")[0].split("<")[0].strip()
    if not place or time.time() - state.get("travel_tried", {}).get(place, 0) < 300:
        return False
    zone = await client.zone_name()
    if zone not in known_travel_zones(zone):
        if arrow:
            return False
        # From a zone its map does not list (the library, a cave) the navigator presses the
        # go-home key over and over, straight through the loading screen, and the zone
        # change never completes (2026-11-24, twice). Start from the dorm instead (the
        # world's hub outside Wizard City): the way from there is on its map.
        if time.time() - state.get("travel_via_dorm", 0) > 120 and await is_free(client):
            state["travel_via_dorm"] = time.time()
            emit("travel_via_dorm", start=zone)
            await go_to_safety(client, await client.stats.current_hitpoints(), from_the_hub_too=True)
        return
    state.setdefault("travel_tried", {})[place] = time.time()
    target = worlds.zone_for_place(display_zones(), worlds.world_of(zone), place)
    if flags.get("stayInWorld") and target and target != zone and target in walled_zones():
        # A zone known to be behind the paywall: no trip there. The side quest that leads
        # there is dropped for another (2026-11-26: the Colossus Boulevard smith; the trip
        # to its gate got stuck at a door for 3 minutes before the wall was even reached).
        # A step the arrow leads too: on 2026-11-28 "Go To Colossus Boulevard Smith in
        # Colossus Boulevard" was left to the arrow, which led nowhere, and he stood still in
        # Triton Avenue for five minutes.
        emit("travel_to_walled_zone_skipped", place=place, target=target, step="arrow" if arrow else "no arrow")
        await _side_quest_instead(client, after_wall=True)
        return True if arrow else None
    if arrow and (target is None or target == zone or target in walled_zones()):
        state["travel_tried"].pop(place, None)
        return False
    if target is None:
        emit("travel_to_quest_zone_unknown", place=place, zone=zone)
        state["travel_unknown"] = {"place": place, "at": time.time()}
        return
    # Both kinds go door to door with the navigator: a step the arrow leads, and one with no arrow.
    emit("travel_to_quest_zone", place=place, start=zone, target=target, by="doors", step="arrow" if arrow else "no arrow")
    from wizwalker.extensions.wizsprinter.wiz_navigator import toZone
    result = None
    previous_teleport = client.__dict__.get("teleport")  # Team Up's wrapper, if installed
    client.teleport = walking_teleport(client)
    trip = asyncio.create_task(toZone([client], target), name="zone trip")
    try:
        # A duel on the way ends the trip: the navigator waited out the fight and then stood
        # there for 3 minutes until the stall check (2026-11-26, Cyclops Lane -> Triton Avenue).
        started = time.time()
        last_move, last_where, last_zone = time.time(), None, await client.zone_name()
        while not trip.done() and time.time() - started < 600:
            await asyncio.sleep(1)
            with contextlib.suppress(Exception):
                if await client.in_battle():
                    result = "a duel started"
                    break
                where, now_zone = await client.body.position(), await client.zone_name()
                if (now_zone != last_zone or last_where is None or await client.is_loading()
                        or where.distance(last_where) > 50):
                    last_move, last_where, last_zone = time.time(), where, now_zone
                elif time.time() - last_move > 45:
                    # Standing still mid-trip (a door it could not walk into, 2026-11-26
                    # leaving Firecat Alley): end the trip rather than wait for the stall check.
                    result = "stood still for 45 s"
                    break
        if not trip.done():
            trip.cancel()
            with contextlib.suppress(BaseException):
                await asyncio.wait_for(trip, 5)
            lifecycle.retire_unfinished([trip])   # the navigator can swallow the cancel; it may not move him
            result = result or "TimeoutError"
        else:
            with contextlib.suppress(BaseException):
                result = trip.result()
    except (KeyboardInterrupt, Exception) as exc:
        if asyncio.current_task().cancelling():
            trip.cancel()
            raise asyncio.CancelledError() from None
        result = type(exc).__name__
    finally:
        if not trip.done():
            trip.cancel()
        # Also on a cancellation (a stall restart or a stop): left on, every later
        # teleport of the run would walk.
        if previous_teleport is None:
            client.__dict__.pop("teleport", None)
        else:
            client.teleport = previous_teleport
    reached = await client.zone_name() == target
    if not reached:
        # Try again soon rather than after the usual five minutes.
        state["travel_tried"][place] = time.time() - 270
    emit("travel_to_quest_zone_done", place=place, result=result, zone=await client.zone_name())
    return await client.zone_name() != zone


def arrowless_target(objective):
    """"golem court smith" from "Go To Golem Court Smith in Golem Court": who or what a
    Go To / Talk To step names, without its place."""
    text = (objective or "").split("<")[0].strip()
    low = text.lower()
    for prefix in ARROW_QUEST_PREFIXES:
        if low.startswith(prefix):
            text = text[len(prefix):]
            break
    else:
        return ""
    if " in " in text:
        text = text.rsplit(" in ", 1)[0]
    return text.strip().lower()


async def go_to_named(client, objective) -> bool:
    """A Go To / Talk To step with no quest arrow (the Quest Helper is not allowed for that
    quest): find what it names among the zone's objects by their shown names, the game's own
    names (cache_handler), go up to it and, for Talk To, press X. True when it was found.
    Live, 2026-11-26: "Go To Golem Court Smith in Golem Court" had no arrow."""
    target = arrowless_target(objective)
    if len(target) < 3:
        return False
    tried = state.setdefault("named_tried", {})
    if time.time() - tried.get(target, 0) < 60:
        return False
    tried[target] = time.time()
    from thefuzz import fuzz
    me = await client.body.position()
    best = None
    for entity in await client.get_base_entity_list():
        with contextlib.suppress(Exception):
            template = await entity.object_template()
            shown = await client.cache_handler.get_langcode_name(await template.display_name())
            if not shown:
                continue
            score = fuzz.token_sort_ratio(shown.lower(), target)
            if target in shown.lower() or shown.lower() in target:
                score = max(score, 90)
            if score < 80:
                continue
            where = await entity.location()
            key = (score, -me.distance(where))
            if best is None or key > best[0]:
                best = (key, shown, where)
    if best is None:
        # Not an object: a named spot of the zone (a "Go To" volume in the zone's own files).
        zone = await client.zone_name()
        spots = zone_volumes.volumes(zone)
        name = zone_volumes.best_match(target, spots)
        if name is None:
            emit("named_target_not_found", target=target, zone=zone, volumes=len(spots))
            return False
        x, y, z = spots[name]
        where = XYZ(x, y, z)
        emit("named_spot", target=target, found=name, at=str(where))
        d = max(me.distance(where), 1.0)
        short = XYZ(where.x + (me.x - where.x) * 200 / d, where.y + (me.y - where.y) * 200 / d, where.z)
        before = await read_objective(client) or ""
        await client.teleport(short)
        await asyncio.sleep(1.5)
        if (await client.body.position()).distance(short) > 400:
            # The jump was undone (2026-11-26, The Commons' smith: landed back where it
            # started). Walk there along the zone's paths instead.
            emit("named_spot_walk", target=target)
            # Nothing moves him for a while after a refused jump (the rulebook's refusal_settle).
            await asyncio.sleep(max(0.0, teleport_governor.LEDGER.settle_left(time.time())))
            with contextlib.suppress(Exception):
                await asyncio.wait_for(travel.walk(client, short, mac_adapter.trail), 120)
        with contextlib.suppress(Exception):
            await client.goto(where.x, where.y)   # walked in, so the volume's Enter event fires
        await asyncio.sleep(3)
        if (await read_objective(client) or "") == before:
            # Not reached on foot (a fence or a step between, 2026-11-26 at The Commons'
            # smith): stand on the spot itself, then step off it and back on.
            emit("named_spot_retry", target=target, at=str(await client.body.position()))
            await client.teleport(where)
            await asyncio.sleep(1.5)
            with contextlib.suppress(Exception):
                await client.goto(where.x + 60, where.y)
                await client.goto(where.x, where.y)
            await asyncio.sleep(2)
        return True
    _, shown, where = best
    emit("named_target", target=target, found=shown, at=str(where))
    d = max(me.distance(where), 1.0)
    stand = XYZ(where.x + (me.x - where.x) * 150 / d, where.y + (me.y - where.y) * 150 / d, where.z)
    await client.teleport(stand)
    await asyncio.sleep(2)
    if objective.lower().startswith("talk "):
        # Stand in front of the NPC, never on top: standing inside Abner K. Doodle the talk
        # prompt never showed and the step stood still for 15 minutes (2026-11-26 08:28Z).
        for gap in (90, 60):
            if await is_visible_by_path(client, ["WorldView", "NPCRangeWin"]):
                break
            here = await client.body.position()
            d = max(here.distance(where), 1.0)
            near = XYZ(where.x + (here.x - where.x) * gap / d, where.y + (here.y - where.y) * gap / d, where.z)
            with contextlib.suppress(Exception):
                await client.goto(near.x, near.y)
            await asyncio.sleep(1)
        prompt = await is_visible_by_path(client, ["WorldView", "NPCRangeWin"])
        emit("named_talk", target=target, prompt=prompt)
        if not prompt:
            FINDER_DEAD_ENDS.learn(target, "no talk prompt next to them")
            if flags.get("stayInWorld") and not state.get("side_quest_lock"):
                # Nothing to do here: look for another quest now rather than after a stall.
                state["side_quest_tried"] = 0
                lifecycle.spawn(_side_quest_instead(client), name="side quest instead")
        await client.send_key(Keycode.X, 0.1)   # harmless without the prompt
        await asyncio.sleep(3)
    else:
        with contextlib.suppress(Exception):
            await client.goto(where.x, where.y)   # a Go To step completes by arriving
    return True


# A search that comes back within ZONE_SEARCH_QUICK_SECONDS found nothing it could use. On
# 2026-11-26 (10:44Z) "Practice Photomancy in Golem Court", a camera quest, restarted the search
# every 8 s, each time with a 4,800-unit jump between the same two spots, until the client was
# lost. A real search walks the zone for minutes, and a collect step's text changes with each
# item ("(1 of 3)").
ZONE_SEARCH_QUICK_SECONDS = 30
ZONE_SEARCH_QUICK_REPEATS = 3


async def _search_keeps_restarting(client, objective) -> bool:
    """True once the search has come straight back ZONE_SEARCH_QUICK_REPEATS times on this step;
    a side quest step is then dropped for another (stuck_doctor's way out)."""
    quick = state.setdefault("zone_search_quick", {"key": None, "last": 0.0, "count": 0})
    key, now_t = step_key(objective), time.time()
    if quick["key"] == key and now_t - quick["last"] < ZONE_SEARCH_QUICK_SECONDS:
        quick["count"] += 1
    else:
        quick.update(key=key, count=0)
    quick["last"] = now_t
    if quick["count"] < ZONE_SEARCH_QUICK_REPEATS:
        return False
    if state.get("zone_search_given_up") != key:
        state["zone_search_given_up"] = key
        side = bool(flags.get("stayInWorld"))
        words = "the zone search kept coming straight back on this step" + ("; dropping it for another side quest" if side else "")
        emit("zone_search_given_up", objective=objective[:100], searches=quick["count"] + 1)
        record_incident("stuck", "Stuck: " + words, cause="search_loop", action="switch_side_quest" if side else "none",
                        zone=await client.zone_name() or "", objective=objective[:120], lines=mac_adapter.last_actions())
        notify(f"Your wizard could not work out \u201c{objective.split('<')[0].strip()[:80]}\u201d: {words}.")
        if side and not state.get("doctor_task"):
            state["doctor_task"] = lifecycle.spawn(contained(doctor_action(
                client, {"cause": "search_loop", "action": "switch_side_quest", "words": words}, objective)), name="search given up",
                session_level=True)
    return True


# A collect step he cannot do is dropped (a side quest's, for another side quest; given-up steps
# are kept a day, never for good) once this many pickups with the prompt up did not count, or
# this many searches of the zone took nothing. The user, 2026-11-28, on "Collect Dirt Mound in
# Cyclops Lane": "seems like it can't do it or something" "its still been stuck on it".
COLLECT_GIVE_UP_FAILED = 3
COLLECT_GIVE_UP_NO_PROMPT = 2    # beside one with no prompt at all: the game does not offer it to him
COLLECT_GIVE_UP_SEARCHES = 2


def _collect_tally(objective):
    tally = state.setdefault("collect_tally", {"key": None, "failed": 0, "empty": 0, "refused": 0})
    key = step_key(objective or "")
    if tally["key"] != key:
        tally.update(key=key, failed=0, empty=0, refused=0)
    tally.setdefault("refused", 0)
    return tally


def _collect_past_limits(tally) -> str:
    """Why this collect step is past its limits, or "" while it is not."""
    if tally.get("refused", 0) >= COLLECT_GIVE_UP_NO_PROMPT:
        return f"he stood beside it {tally['refused']} times and the game showed no pickup prompt"
    if tally["failed"] >= COLLECT_GIVE_UP_FAILED:
        return f"{tally['failed']} checked pickups did not count"
    if tally["empty"] >= COLLECT_GIVE_UP_SEARCHES:
        return f"{tally['empty']} searches of the zone picked nothing up"
    return ""


def note_pickup(objective_key, taken, pressed, refused=False):
    """One item tried by name (collect_by_name): counted against its step when X was pressed
    with the prompt up and the objective did not move, or when he stood beside it and the game
    showed no prompt at all (`refused`)."""
    tally = _collect_tally(objective_key)
    if taken:
        tally.update(failed=0, empty=0, refused=0)
    elif pressed or refused:
        tally["failed"] += 1
        tally["refused"] += 1 if refused else 0


async def note_search_done(client, objective):
    """A zone search ended: one that left the step where it was counts against it. `objective`
    is the lowered text the search began with; the step moved when the tracker shows another."""
    with contextlib.suppress(Exception):
        now = (await read_objective(client) or "").lower()
        if not now:
            return
        tally = _collect_tally(objective)
        if now != objective:
            tally.update(failed=0, empty=0, refused=0)
        else:
            tally["empty"] += 1


async def _collect_step_hopeless(client, objective) -> bool:
    """True once this collect step is past its limits (_collect_past_limits: refused, failed or
    empty searches): a side quest's step is then dropped for another side quest (stuck_doctor's way out, as for
    a search that keeps coming straight back). A main quest's step cannot be dropped: the user
    is told once and the searches go on."""
    tally = _collect_tally(objective)
    why = _collect_past_limits(tally)
    if not why:
        return False
    key = tally["key"]
    if state.get("collect_given_up") == key:
        return bool(state.get("collect_given_up_side"))
    facts = {}
    with contextlib.suppress(Exception):
        facts = await tracked_quest_facts(client)
    mainline = facts.get("mainline")
    side = mainline is False or (mainline is None and bool(flags.get("stayInWorld")))
    state["collect_given_up"], state["collect_given_up_side"] = key, side
    if state.get("pet_windows_logged") == key:
        why += "; the game names it a pet's thing, which may need playing as the pet (not done yet)"
    words = why + ("; dropping it for another side quest" if side else "; it is a main quest step, so he keeps looking")
    emit("collect_step_given_up", objective=objective[:100], failed=tally["failed"], empty=tally["empty"],
         refused=tally["refused"], side=side)
    record_incident("stuck", "Stuck: " + words, cause="collect_hopeless", action="switch_side_quest" if side else "none",
                    zone=await client.zone_name() or "", objective=objective[:120], lines=mac_adapter.last_actions())
    notify(f"Your wizard could not do \u201c{objective.split('<')[0].strip()[:80]}\u201d: {words}.")
    if side and not state.get("doctor_task"):
        state["doctor_task"] = lifecycle.spawn(contained(doctor_action(
            client, {"cause": "collect_hopeless", "action": "switch_side_quest", "words": words}, objective)),
            name="collect step given up", session_level=True)
    return side


async def guarded_auto_collect_rewrite(self, client):
    objective = (await read_objective(client) or "").lower()
    plain_defeat = objective.startswith(phrases.DEFEAT + " ") and f" {phrases.COLLECT} " not in objective
    zone = await client.zone_name() or ""
    # "WC_Triton" in "... in Triton Avenue", "KT_Hub" by its name "the oasis"; a building of
    # the street is not the street.
    in_quest_zone = worlds.zone_named_in(zone, objective, display_zones(), numbered_parts=False)
    if objective.startswith(ARROW_QUEST_PREFIXES) and in_quest_zone and await is_free(client):
        # This step has no arrow (the search only runs then); find what it names here.
        with contextlib.suppress(Exception):
            if await asyncio.wait_for(go_to_named(client, objective), 180):
                await asyncio.sleep(2)
                return
    if objective.startswith(ARROW_QUEST_PREFIXES) or plain_defeat or not ZONE_SEARCH or not in_quest_zone:
        # Deimos searches whatever zone the wizard stands in; searching Ravenwood for
        # cogs that lie in Triton Avenue only adds risk.
        if state.get("search_skip_reported") != (objective, zone):
            state["search_skip_reported"] = (objective, zone)
            emit("zone_search_skipped", objective=objective, zone=zone, in_quest_zone=in_quest_zone)
        if ZONE_SEARCH and not in_quest_zone and " in " in objective and not plain_defeat:
            # Also a "Go To"/"Talk To" step: this search only runs when the game gives no
            # quest arrow (the Quest Helper is not allowed for that quest), so nothing else
            # leads him to its zone (2026-11-26: "Go To Golem Court Smith in Golem Court"
            # left him standing in the Commons).
            await travel_to_quest_zone(client, objective)
        await asyncio.sleep(2)
        return
    if await _search_keeps_restarting(client, objective) or await _collect_step_hopeless(client, objective):
        await asyncio.sleep(5)
        return
    emit("zone_search", objective=objective, zone=zone)
    # Experiment and precaution in one: the losses came a second or two after a search
    # jump, with the scan of everything nearby started at once. Let the place load first.
    # Five client losses in a row happened a few jumps into this search, whatever the points
    # and the pace (2026-11-23/24). So the search does not jump at all: for its duration the
    # client's teleport is replaced by walking along the zone's navigation graph, the way a
    # player would cover the street. Slower, and nothing a player's client is not built for.
    if not search_on_foot():
        # With teleports made by direct placement (mac_adapter, 2026-11-24) the search jumps
        # again, onto ground points only and with a pause after each jump.
        mac_adapter.after_teleport_pause = teleport_governor.limit("search_pause")
        started = time.time()
        previous_teleport = client.__dict__.get("teleport")
        # The pickup by name runs at each point too, as on foot. Without it a search that jumps
        # had only Deimos's matcher and pickup: on 2026-11-28 he reached Cyclops Lane twice on
        # "Collect Dirt Mound" and nothing was ever found or tried.
        tally = SearchTally()

        async def pick_up_here():
            if not tally.collecting:
                await collect_by_name(self, client, tally)
        client.teleport = search_guard(client, zone, client.teleport, arrived=pick_up_here)
        try:
            await collect_by_name(self, client, tally)  # it may already be in sight
            await visit_known_collectibles(self, client, tally)
            return await _auto_collect_rewrite(self, client)
        except CollectibleTaken:
            return
        except SearchLeftZone as exc:
            search_left(zone, exc)
            return
        finally:
            await note_search_done(client, objective)
            mac_adapter.after_teleport_pause = 0.0
            if previous_teleport is None:
                client.__dict__.pop("teleport", None)
            else:
                client.teleport = previous_teleport
            emit("zone_search_done", on_foot=False, seconds=round(time.time() - started))
    walker = await NavWalker.for_zone(client)
    walker.on_arrival = lambda: collect_by_name(self, client, walker)
    # Another wrapper may already sit on this client (Team Up installs one); it is put
    # back afterwards rather than dropped along with the walker.
    previous_teleport = client.__dict__.get("teleport")
    client.teleport = search_guard(client, zone, walker.walk_to)
    try:
        await collect_by_name(self, client, walker)  # it may already be in sight
        await visit_known_collectibles(self, client, walker)
        return await _auto_collect_rewrite(self, client)
    except CollectibleTaken:
        return
    except SearchLeftZone as exc:
        search_left(zone, exc)
        return
    finally:
        await note_search_done(client, objective)
        if previous_teleport is None:
            client.__dict__.pop("teleport", None)
        else:
            client.teleport = previous_teleport
        emit("zone_search_done", on_foot=True, legs=walker.legs, blocked=walker.blocked, jumps=walker.jumps, unreachable=walker.skipped, seconds=round(time.time() - walker.started))


# The search visits each point 550 units under the ground "to avoid pull / detection".
# Under this runtime a wizard below the map is exactly where the client is fragile, so
# the points are raised by the same amount and the search stays on the surface.
_get_zone_chunks = Quester.get_zone_chunks


async def surface_zone_chunks(self):
    """Search points that are real walkable ground.

    Deimos lays a grid over the zone's bounding box at height 0 and teleports to every cell,
    most of which are off the map. Each of the client losses whose last actions are known
    came a second or two after one of those jumps. Here every cell is replaced by the
    zone's own navigation point nearest to it, cells with no ground nearby are dropped,
    and the list is ordered so each jump is to the nearest point not yet visited.
    """
    from src.teleport_math import parse_nav_data
    cells = await _get_zone_chunks(self)
    zone = await self.client.zone_name()
    wad = await self.load_wad(zone)
    vertices, _ = parse_nav_data(await wad.get_file("zone.nav"))
    # Not in a zone door: a point there is a trip through it (teleport_governor's door_clearance).
    # On 2026-11-28 (20:25Z) one in Unicorn Way's door took him to the Commons mid-search.
    doors, clear, by_doors = [], teleport_governor.limit("door_clearance"), 0
    with contextlib.suppress(Exception):
        doors = [(cx, cy) for name, (cx, cy, _cz) in zone_volumes.volumes(zone).items() if zone_volumes.is_door_name(name)]
    points = []
    for cell in cells:
        near = min(vertices, key=lambda v: (v.x - cell.x) ** 2 + (v.y - cell.y) ** 2, default=None)
        if near is None or ((near.x - cell.x) ** 2 + (near.y - cell.y) ** 2) ** 0.5 > 3200:
            continue
        if any(((near.x - dx) ** 2 + (near.y - dy) ** 2) ** 0.5 <= clear for dx, dy in doors):
            by_doors += 1
            continue
        if all(near.distance(other) > 800 for other in points):
            points.append(near)
    ordered, here = [], await self.client.body.position()
    while points:
        nearest = min(points, key=lambda v: v.distance(here))
        points.remove(nearest)
        ordered.append(nearest)
        here = nearest
    emit("zone_search_points", cells=len(cells), on_ground=len(ordered), by_doors=by_doors)
    return [XYZ(point.x, point.y, point.z + 550) for point in ordered]  # Deimos subtracts 550 again


Quester.get_zone_chunks = surface_zone_chunks


Quester.auto_collect_rewrite = guarded_auto_collect_rewrite


# Deimos's potion refill has four waits with no limit: the teleport home, the vendor's
# shop opening, the potion count going up (it never does without the gold for one), and
# the recall afterwards (it never happens without a mark). On 2026-11-22 the wizard stood
# at the vendor pressing Fill All and Buy until the engine was stopped by hand. The trip
# now gets a time limit, and after a failed trip potions are left alone for a while.
POTION_TRIP_SECONDS = 120
LOCAL_POTION_TRIP_SECONDS = 240   # this world's vendor: the navigator's way to his zone, the buy, and Recall
POTION_RETRY_SECONDS = 20 * 60
POTION_GOLD_STEP = 100
POTION_MEMORY = LEARNED.handle("potion-backoff")
_refill_potions = deimos_utils.refill_potions
# Where Deimos's potion trip ends: the zone its refill_potions checks for before setting a mark
# (read from Deimos's own code, places.zones_in, so the route and this check always agree).
POTION_HUB = next(iter(places.zones_in(_refill_potions)), None)

# What a potion costs. The user, 2026-11-28: "can it not just check to see if gold > price of
# potions". Deimos never looks: it walks to the vendor with whatever gold he has (13 gold on
# 2026-11-27, 39 the next morning) and presses Buy until something stops it. The price is not in
# the game's data files (Root.wad has the vendor's PotionShopBehavior and the shop's strings, no
# amount); the vendor's window shows it, in costNumber, for the fill picked with Fill One or Fill
# All (the window's controls, as potion_trip_gave_up listed them on 2026-11-27: fillonepotion,
# fillallpotions, costNumber, buyAction, exit). So it is read there at every visit and kept for
# the wizard's level (the learned store "potion-price"). Before a trip his gold (game memory) is
# held against it, and with less than one potion's price no trip is made; at the vendor each
# Buy is held against the price on the window the same way. The price goes with his level: one
# read at a lower level stands until the next visit reads the new one.
POTION_PRICE = LEARNED.handle("potion-price")
POTION_FILL_ONE_PATH = potion_shop_base_path + ["fillonepotion"]
POTION_COST_PATH = potion_shop_base_path + ["costNumber"]


class PotionsUnaffordable(Exception):
    """At the vendor, his gold was less than the price on the window: nothing was bought."""


class PotionsNotBought(Exception):
    """The window showed a price he could pay (or none at all), and Buy brought no potion."""


def shown_amount(text) -> int | None:
    """The amount in a shop label: "<center>1,250</center>" -> 1250. None when it shows none."""
    found = re.search(r"\d[\d,]*", re.sub(r"<[^>]*>", "", str(text or "")))
    return int(found.group().replace(",", "")) if found else None


def known_potion_price(level) -> int | None:
    """The least one potion costs at `level`, from the vendor's window. None: never seen yet."""
    record = POTION_PRICE.read(None)
    try:
        price, seen_at = int(record["price"]), int(record["level"])
    except (TypeError, KeyError, ValueError):
        return None
    if price <= 0 or level is None or seen_at > level:
        return None
    return price


def learn_potion_price(level, price, source):
    """Keep what one potion costs at `level`. Each visit writes it again, so it stays fresh."""
    if level is None or price is None or price <= 0:
        return
    old = POTION_PRICE.read(None) or {}
    POTION_PRICE.write({"level": int(level), "price": int(price)})
    if (old.get("level"), old.get("price")) != (int(level), int(price)):
        emit("potion_price_seen", level=int(level), price=int(price), source=source)


def tell_potions_unaffordable(gold, price, level, where, bought=0):
    """Log that he could not pay for a potion. The check runs on every questing pass, so the
    log says it once while he stays short of the same price, and again once he has been able
    to pay or the price has changed."""
    if where == "before the trip" and state.get("potions_short") == (level, price):
        return
    state["potions_short"] = (level, price)
    emit("potion_buy_skipped", gold=gold, price=price, level=level, where=where, bought=bought)


async def potion_shortfall(client):
    """(gold, price, level) when his gold is less than the price of one potion last seen at his
    level or below, else None (he can pay, or no price has been seen yet)."""
    level = await client.stats.reference_level()
    price = known_potion_price(level)
    if price is None:
        return None
    gold = await client.stats.current_gold()
    return (gold, price, level) if gold < price else None


async def bounded_refill_potions(client, mark=False, recall=True, original_zone=None):
    if time.time() < state.get("potions_retry_at", 0):
        return
    if await kept_in_dungeon(client, "potion trip"):
        return   # the trip leaves for a vendor
    price_known = False
    with contextlib.suppress(Exception):
        short = await potion_shortfall(client)
        if short is not None:
            tell_potions_unaffordable(*short, where="before the trip")
            return
        price_known = known_potion_price(await client.stats.reference_level()) is not None
        if price_known:
            state["potions_short"] = None
    # With no price seen yet: a trip that failed for lack of gold is not repeated until there is
    # clearly more gold. The amount is kept in a file so a restart of the engine does not forget it.
    if not price_known:
        with contextlib.suppress(Exception):
            short_at = POTION_MEMORY.read({}).get("gold")
            if short_at is not None and await client.stats.current_gold() < short_at + POTION_GOLD_STEP:
                state["potions_retry_at"] = time.time() + 60
                return
    before = await client.stats.potion_charge()
    started_in = await client.zone_name()
    # Outside the world of Deimos's vendor, this world's own (heal_here.py): Deimos's trip goes
    # home to the dorm and through Ravenwood to the Commons from anywhere (2026-11-29 03:14Z, from
    # Krokotopia). In that world his trip is kept as it is.
    vendor = None if worlds.same_world(started_in, POTION_HUB) else await local_vendor(client, started_in)
    if vendor is None and started_in == POTION_HUB:
        recall = False  # as Deimos's own auto_potions_force_buy does: there is nowhere to recall to
    emit("potion_trip", potions=before, zone=started_in, recall=recall,
         **({"vendor": vendor["name"], "vendor_zone": vendor["zone"]} if vendor else {}))
    limit = LOCAL_POTION_TRIP_SECONDS if vendor else POTION_TRIP_SECONDS
    state["potion_trip_from"] = None
    if vendor is None and mark and recall:
        xyz = await standing_at(client)
        if xyz is not None:
            state["potion_trip_from"] = heal_here.waypoint(started_in, xyz, "potion trip", time.time())
    try:
        # The potion shop and its boxes are the trip's (window_policy.Owners): no closer touches them.
        with window_policy.OWNERS.holding("potion trip", seconds=limit + 30):
            trip = (local_potion_trip(client, vendor, mark=mark, recall=recall, original_zone=original_zone) if vendor
                    else _refill_potions(client, mark=mark, recall=recall, original_zone=original_zone))
            await asyncio.wait_for(trip, limit)
        emit("potion_trip_done", potions=await client.stats.potion_charge())
        POTION_MEMORY.write(None)
        return
    except VendorUnreached as exc:
        # Nothing bought: this vendor is passed over for a while (heal_here.VENDOR_UNREACHED_FOR),
        # so the next pass tries another, or Deimos's trip once this world has none left.
        state.setdefault("vendors_unreached", {})[heal_here.vendor_key(vendor)] = time.time()
        emit("potion_vendor_unreached", vendor=vendor["name"], zone=vendor["zone"], at=await client.zone_name(), error=str(exc)[:160])
        await back_to_waypoint(client, "potion trip")
        state["potions_retry_at"] = time.time() + 60
        return
    except PotionsUnaffordable:
        # Nothing bought, the price was on the window and he is back where the trip began (or
        # tried). potion_shortfall keeps him from going again until his gold reaches the price;
        # if the price could not be kept (his level unread), the wait after a failed trip does.
        POTION_MEMORY.write(None)
        with contextlib.suppress(Exception):
            if known_potion_price(await client.stats.reference_level()) is not None:
                return
        state["potions_retry_at"] = time.time() + POTION_RETRY_SECONDS
        return
    except (asyncio.TimeoutError, KeyboardInterrupt, PotionsNotBought) as exc:
        # buy_potions turns every failure, a cancellation included, into KeyboardInterrupt.
        if asyncio.current_task().cancelling():
            raise asyncio.CancelledError() from None
        failure, detail = type(exc).__name__, str(exc)[:160]
    state["potions_retry_at"] = time.time() + POTION_RETRY_SECONDS
    seen = {"failure": failure, **({"error": detail} if detail else {})}
    with contextlib.suppress(Exception):
        seen.update(potions=await client.stats.potion_charge(), max=await client.stats.potion_max(),
                    gold=await client.stats.current_gold(), zone=await client.zone_name(),
                    shop_open=await is_visible_by_path(client, potion_shop_base_path))
    with contextlib.suppress(Exception):
        shop = await get_window_from_path(client.root_window, potion_shop_base_path)
        if shop:
            seen["shop_windows"] = [await child.name() for child in await shop.children()][:30]
    with contextlib.suppress(Exception):
        await asyncio.wait_for(exit_menus(client, [potion_exit_path]), 10)
    if seen.get("potions", 1) < 1 and "gold" in seen:
        POTION_MEMORY.write({"gold": seen["gold"]})
    emit("potion_trip_gave_up", retry_in_minutes=POTION_RETRY_SECONDS // 60, needs_gold_above=seen.get("gold", 0) + POTION_GOLD_STEP, **seen)
    if vendor is not None:
        if recall:
            await back_to_waypoint(client, "potion trip")   # nothing to go back to if the trip's own finally did
    elif mark and recall and not worlds.same_world(await client.zone_name(), started_in):
        # The trip left another world for the potion vendor's and stopped before Deimos's
        # Recall. Without it he would stay in that world, and only the Spiral door leads back.
        await recall_to_mark(client, started_in)


async def recall_to_mark(client, wanted):
    """The game's Recall (Page Up): back to the mark the potion trip set in `wanted`'s world."""
    for _ in range(3):
        zone = await client.zone_name()
        await client.send_key(Keycode.PAGE_UP, 0.1)
        for _ in range(40):
            await asyncio.sleep(0.5)
            if await client.zone_name() not in (zone, None) and not await client.is_loading():
                break
        if worlds.same_world(await client.zone_name(), wanted):
            emit("potion_trip_recalled", zone=await client.zone_name())
            return True
    emit("potion_trip_recall_failed", zone=await client.zone_name(), wanted=wanted)
    return False


POTION_BUY_SECONDS = 30  # at the vendor; the walk there is covered by the trip limit


async def open_potion_shop(client):
    """The vendor's window, opened with X as Deimos does (the trip's limit bounds the presses)."""
    while not await is_visible_by_path(client, potion_shop_base_path):
        await client.send_key(Keycode.X, 0.1)
    await asyncio.sleep(0.5)


async def close_potion_shop(client):
    while await is_visible_by_path(client, potion_shop_base_path):
        await click_window_by_path(client, potion_exit_path, True)
        await asyncio.sleep(0.125)


async def shown_cost(client, fill_path):
    """Pick a fill (Fill One or Fill All) and read what the window says it costs. None: unread."""
    await click_window_by_path(client, fill_path, True)
    await asyncio.sleep(0.25)
    window = await get_window_from_path(client.root_window, POTION_COST_PATH)
    return shown_amount(await window.maybe_text()) if window else None


async def pick_potion_fill(client, gold, missing, level):
    """Pick the fill he can pay for, in the open shop: (fill path or None, the price shown).

    Fill All when his gold covers it, else Fill One when it covers one potion, else None. The
    price of one potion seen on the way is kept for his level. A price the window does not
    show is no reason to stop: the fill is tried as Deimos does, and the potion count tells."""
    cost_all = await shown_cost(client, potion_fill_all_path)
    if missing <= 1:
        learn_potion_price(level, cost_all, "shop")
    if cost_all is None or gold >= cost_all:
        return potion_fill_all_path, cost_all
    cost_one = cost_all if missing <= 1 else await shown_cost(client, POTION_FILL_ONE_PATH)
    learn_potion_price(level, cost_one, "shop")
    if cost_one is None or gold >= cost_one:
        return POTION_FILL_ONE_PATH, cost_one
    return None, cost_one


async def checked_buy_potions(client, recall=True, original_zone=None):
    """Deimos's buy_potions (fill the bottle, drink one there, fill it again, then Recall), with
    his gold held against the price on the vendor's window before every Buy.

    He buys what he can pay for, all the missing potions or one at a time, and stops when he
    cannot pay for the next one. Deimos pressed Fill All and Buy until the count went up, which
    without the gold it never does (2026-11-27 18:04: two potions bought, one drunk, and Buy
    pressed for the rest of the trip's two minutes with 13 gold). Having bought none he still
    recalls, then raises PotionsUnaffordable."""
    await asyncio.sleep(1.0)
    maximum = await client.stats.potion_max()
    level = await client.stats.reference_level()
    bought, short = 0.0, None
    for round_ in range(2):
        while short is None and await client.stats.potion_charge() < maximum:
            charge, gold = await client.stats.potion_charge(), await client.stats.current_gold()
            await open_potion_shop(client)
            fill, cost = await pick_potion_fill(client, gold, maximum - charge, level)
            if fill is None:
                await close_potion_shop(client)
                short = (gold, cost)
                tell_potions_unaffordable(gold, cost, level, where="at the vendor", bought=round(bought, 2))
                break
            await click_window_by_path(client, potion_buy_path, True)
            await asyncio.sleep(0.25)
            await close_potion_shop(client)
            after = await client.stats.potion_charge()
            if after <= charge:
                if not bought:
                    raise PotionsNotBought(f"{gold} gold, {cost} shown, {charge} potions before and after")
                short = (gold, cost)   # he keeps the ones bought before; Buy brought no more
                break
            bought += after - charge
            spent = gold - await client.stats.current_gold()   # what each potion cost him
            if spent > 0 and float(after - charge).is_integer():
                learn_potion_price(level, spent // int(after - charge), "spent")
            await asyncio.sleep(0.5)
        if round_ == 1 or await client.stats.potion_charge() < 1:
            break
        # As Deimos does: drink one at the vendor, then fill the bottle again. One he could not
        # buy back is drunk only if he needs it (health or mana short of where the guard lets go).
        price = known_potion_price(level)
        refill = short is None and (price is None or await client.stats.current_gold() >= price)
        if refill or not vitals_restored(*await vitals(client)):
            await click_window_by_path(client, potion_usage_path, True)
            await asyncio.sleep(3.0)
        if not refill:
            break
    if recall:
        await recall_after_buying(client, original_zone)
    if not bought and short is not None:
        raise PotionsUnaffordable(*short)


async def recall_after_buying(client, original_zone, tries=3):
    """The end of Deimos's buy_potions: Recall (Page Up) to the mark the trip set, unless the
    trip never left `original_zone`. Deimos presses until the zone changes; here `tries` times."""
    zone = await client.zone_name()
    if original_zone == zone:
        return
    for _ in range(tries):
        await client.send_key(Keycode.PAGE_UP, 0.1)
        await client.send_key(Keycode.PAGE_UP, 0.1)
        try:
            await deimos_utils.safe_wait_for_zone_change(client, name=zone, handle_hooks_if_needed=True)
        except Exception:  # noqa: BLE001  (Deimos retries on LoadingScreenNotFound)
            continue
        await check_potion_trip_landing(client)
        return
    emit("potion_trip_recall_failed", zone=zone, wanted=original_zone)


async def check_potion_trip_landing(client):
    """Where Deimos's Recall put him, held against where the trip began (bounded_refill_potions
    keeps it): the mark is Deimos's, so only the place is known, not that the mark was made."""
    began = state.pop("potion_trip_from", None)
    if not began:
        return
    for _ in range(20):
        if not await client.is_loading():
            break
        await asyncio.sleep(0.5)
    zone, xyz = await client.zone_name(), await standing_at(client)
    back = heal_here.back_at(began, zone, xyz)
    emit("potion_trip_recalled", zone=zone, back_at_start=back,
         away=round(heal_here.flat(xyz, began["xyz"])) if xyz is not None and zone == began["zone"] else None)


async def bounded_buy_potions(client, recall=True, original_zone=None):
    try:
        await asyncio.wait_for(checked_buy_potions(client, recall, original_zone=original_zone), POTION_BUY_SECONDS)
    except (PotionsUnaffordable, PotionsNotBought, asyncio.TimeoutError, asyncio.CancelledError):
        raise
    except Exception as exc:  # noqa: BLE001
        # As Deimos's buy_potions does with any failure at the vendor: the trip ends, and
        # bounded_refill_potions logs it as one that gave up.
        raise PotionsNotBought(f"{type(exc).__name__}: {exc}") from exc


deimos_utils.buy_potions = bounded_buy_potions
deimos_utils.refill_potions = bounded_refill_potions
questing_module.refill_potions = bounded_refill_potions


class UpstreamInterrupt(Exception):
    """Deimos raised KeyboardInterrupt from inside one of the loops."""


async def contained(loop):
    """Keep a KeyboardInterrupt raised by Deimos inside the task that raised it.

    asyncio lets KeyboardInterrupt straight out of the event loop. When that happened
    during a stop, the engine died with every hook still in the game client, and the
    game had to be restarted before anything could attach again.
    """
    try:
        return await loop
    except KeyboardInterrupt as exc:
        if asyncio.current_task().cancelling():
            raise asyncio.CancelledError() from None
        raise UpstreamInterrupt("Deimos raised KeyboardInterrupt") from exc


async def cancel_all(tasks, patience=20.0) -> bool:
    """Cancel and wait. Deimos has bare `except:` blocks that can swallow one cancellation, so ask again."""
    pending = {task for task in tasks if not task.done()}
    deadline = time.time() + patience
    while pending and time.time() < deadline:
        for task in pending:
            task.cancel()
        _, pending = await asyncio.wait(pending, timeout=2)
    for task in tasks:
        if task.done() and not task.cancelled():
            task.exception()  # looked at, so asyncio does not log it as never retrieved
    lifecycle.retire_unfinished(pending)   # what would not stop may no longer act (lifecycle.py)
    return not pending


# "Stuck" is decided by the watchdog and acted on by the session: every loop is started
# afresh, not questing alone, because the wait that never ends can be in any of them.
# The limits and the escalation (restart the loops, then the game) are in stuck_policy.py.
STUCK_SHOWN_SECONDS = 20
STUCK_RESTARTS_BEFORE_FAILED = stuck_policy.RESTARTS_BEFORE_FAILED
stuck = {"text": None, "failed": False, "at": 0.0, "count": 0, "objective": None, "game_restarts": 0}


def notify(text):
    """A line for the front end to show as a macOS notification."""
    state["notice"] = {"id": time.time(), "text": text}


def game_log_path():
    """The client's own log, in the Bin folder of the install the running client was started
    from (wizwalker's get_wiz_install, which the session points at the client with Deimos's
    override_wiz_install_using_handle). None when no install is known."""
    with contextlib.suppress(Exception):
        from wizwalker.utils import get_wiz_install
        return os.path.join(str(get_wiz_install()), "Bin", "WizardClient.log")
    return None


def keep_game_log():
    """The game starts a new log at every launch, so the end of a dead client's log is saved first."""
    path = game_log_path()
    if not path:
        return None
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 400_000))
            tail = f.read()
        name = "lost-" + time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + ".log"
        with open(os.path.join(os.path.dirname(os.path.abspath(args.events)), name), "wb") as out:
            out.write(tail)
        with contextlib.suppress(Exception):
            LEARNED.keep_lost_logs()   # the newest copies only (state_store.LOST_LOGS)
        return name
    except OSError:
        return None


QUIET_REALM = os.environ.get("ENGINE_QUIET_REALM", "1") == "1"
REALM_LOAD = phrases.REALM_LOAD


async def go_to_quiet_realm(client):
    """Once per login: move to the least crowded realm on the list, or the last one.

    The steps are Deimos's own (its multi-client questing sends everyone to one realm):
    the spell book's Realms page, a realm button, Go To Realm. Asked for by the user on
    2026-11-24: fewer players around means fewer popups and less loading on arrival.
    """
    from src.paths import check_spellbook_open_path, close_spellbook_path
    if not await is_free(client):
        return
    started = time.time()
    while not await is_visible_by_path(client, check_spellbook_open_path) and time.time() - started < 10:
        await client.send_key(Keycode.ESC, 0.1)
        await asyncio.sleep(0.4)
    seen = []
    try:
        for _ in range(3):
            with contextlib.suppress(ValueError):
                await client.mouse_handler.click_window_with_name("RealmsButton")
            await asyncio.sleep(0.3)
        for index in range(0, 24):
            for button in await client.root_window.get_windows_with_name(f"btnRealm{index}"):
                if not await button.is_visible():
                    continue
                texts = []
                pending = [button]
                while pending and len(texts) < 6:
                    window = pending.pop()
                    with contextlib.suppress(Exception):
                        text = (await window.maybe_text()).replace("<center>", "").replace("</center>", "").strip()
                        if text:
                            texts.append(text)
                    with contextlib.suppress(Exception):
                        pending.extend(await window.children())
                seen.append((index, button, " | ".join(texts)))
        if not seen:
            emit("quiet_realm", result="no realm buttons found")
            return

        def load(entry):
            words = entry[2].lower()
            return next((rank for rank, word in enumerate(REALM_LOAD) if word in words), len(REALM_LOAD))

        known = [entry for entry in seen if load(entry) < len(REALM_LOAD)]
        choice = min(known, key=lambda entry: (load(entry), -entry[0])) if known else seen[-1]
        emit("quiet_realm", realms=[(i, t) for i, _, t in seen], chosen=choice[0], chosen_text=choice[2])
        for _ in range(3):
            await client.mouse_handler.click_window(choice[1])
            await asyncio.sleep(0.2)
        for _ in range(3):
            if await client.is_loading():
                break
            with contextlib.suppress(ValueError):
                await client.mouse_handler.click_window_with_name("btnGoToRealm")
            await asyncio.sleep(0.6)
        await asyncio.sleep(2)
        waited = time.time()
        while await client.is_loading() and time.time() - waited < 60:
            await asyncio.sleep(0.25)
    finally:
        with contextlib.suppress(Exception):
            if await is_visible_by_path(client, close_spellbook_path):
                await click_window_by_path(client, close_spellbook_path, True)


TEAM_UP_BUTTON = ["WorldView", "NPCRangeWin", "imgBackground", "TeamUpButton"]  # Deimos src/paths.py


async def watch_team_up(client, key_name):
    """Runs before every key. Reports a sigil that offers Team Up (Tools/Probes/probe_team_up.py
    can hold the X that enters it, for a test)."""
    if key_name != "X" or not await is_visible_by_path(client, TEAM_UP_BUTTON):
        return
    spot = (await client.zone_name(), await read_objective(client))
    if state.get("team_up_seen") != spot:
        state["team_up_seen"] = spot
        emit("team_up_available", zone=spot[0], objective=(spot[1] or "")[:80])
        notify("A Team Up sigil is in front of your wizard.")


mac_adapter.before_key = watch_team_up


def request_stop(reason):
    if state["stop"] is None:
        state["stop"] = reason
        emit("stop_requested", reason=reason)


async def init_client_attrs(client):
    """Deimos._init_client_attrs for a solo client."""
    client.combat_status = flags["combat"]
    apply_questing(client)
    client.sigil_status = False
    client.auto_pet_status = False
    client.feeding_pet_status = False
    client.use_team_up = False
    client.dance_hook_status = False
    client.entity_detect_combat_status = False
    client.invincible_combat_timer = False
    client.just_entered_combat = None
    client.just_left_combat = False
    client.helper_clients = []
    client.client_being_helped = None
    client.original_location_before_combat = None
    client.duel_circle_joinable = True
    client.in_solo_zone = False
    client.wizard_name = None
    client.character_level = await client.stats.reference_level()
    client.discard_duplicate_cards = True
    client.kill_minions_first = False
    client.automatic_team_based_combat = False
    client.latest_drops = ""
    client.combat_config = default_config
    client.use_potions = flags["potions"]
    client.buy_potions = flags["potions"]
    client.client_to_follow = None
    client.in_combat = False
    install_team_up(client)


# Team Up or Solo for dungeons and bosses (team_up_rules.py). Not in Deimos: its questing always
# presses X at a sigil, and its use_team_up setting is read only by Auto Sigil farming
# (src/sigil.py). With Team Up picked (the default), a sigil is entered through the game's Team
# Up button once per objective, and again after a loss there. If no team forms within
# team_up_wait_seconds() the queue is left and he goes in alone. With Solo he never queues.
# Deimos's own team_up waits for a team forever.
TEAM_UP_CONFIRM = ["WorldView", "TeamUpConfirmationWindow", "TeamUpConfirmationBackground", "TeamUpButton"]
# How long he waits for a team: settings["teamUpWaitMinutes"], 7 minutes unless the user says
# otherwise (2026-11-29: "make it so he waits in team up for like 7 minutes ... alot of these
# dungeons and side quests are just too hard to do solo"). It was 5.
TEAM_UP_WAIT_MOST = (1, 30)   # minutes the control file may set


def wait_minutes(value):
    """A Team Up wait from the app ("7") or a number, as the app's string, or None if it is none."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        minutes = float(value)
    except ValueError:
        return None
    return f"{minutes:g}" if TEAM_UP_WAIT_MOST[0] <= minutes <= TEAM_UP_WAIT_MOST[1] else None


settings["teamUpWaitMinutes"] = wait_minutes(args.team_up_wait_minutes) or "7"


def team_up_wait_seconds() -> float:
    return 60.0 * float(wait_minutes(settings.get("teamUpWaitMinutes")) or 7)


def team_up_wait_words() -> str:
    minutes = team_up_wait_seconds() / 60
    return f"{minutes:g} minute" + ("" if minutes == 1 else "s")
TEAM_UP_ARMED_FOR = team_up_rules.ARMED_FOR
TEAM_UP_JOIN_FIGHT_FOR = 180
team_up = {"armed": None, "waiting": False, "status": None, "instance": None, "task": None,
           "joining": False, "largest_team": None, "sigil": None, "tried": set(),
           "spent": set(),  # objectives Team Up already had its one try on
           "queue_open": False, "queue_zone": None}  # the game's queue is up (team_up_queue_guard)
if args.team_up_lost_to:
    # A loss under an engine that came before this one (the main run hands the game over
    # right after losing to a boss). Arms Team Up exactly as note_duel_outcome would have.
    team_up["armed"] = {"objective": args.team_up_lost_to, "at": time.time(), "zone": None}


def in_team_up_instance(zone) -> bool:
    """True while the wizard is still inside the instance a Team Up loaded him into."""
    if team_up["instance"] and zone not in (team_up["instance"], None):
        emit("team_up_instance_left", instance=team_up["instance"], zone=zone)
        team_up["instance"] = None
    return bool(team_up["instance"]) and zone == team_up["instance"]


# --- inside a dungeon or a small room: the enemies in the way are fought (dungeon.py) ------------
# The user, 2026-11-29: "dungeons are interesting he tries to teleport and skip the enemies even
# though you can't"; "he telelported inside the building and then didn't fight the enemies tried
# to take the book"; "it was just a building he entered"; "the room is small".
FIGHT_THROUGH = os.environ.get("ENGINE_FIGHT_THROUGH", "1") == "1"
INSIDE = dungeon.Inside()
GUARDS = dungeon.GuardTally()
FOUNTAINS = LEARNED.handle("fountains")
DUNGEON_WATCH_SECONDS = 1.0
ROOM_LOOK_SECONDS = 20.0     # a small room or building with no enemies seen yet is looked at this long
GUARD_STEPS = 6              # looks (and steps forward) once beside an enemy, for its duel to start
GUARD_ARRIVE = 300.0         # this near an enemy he steps into its circle instead of walking on
DEFEAT_FIGHT_NEAR = 1500.0   # live enemies this near the spot of a lost team duel: the team still fights
AFTER_DEFEAT_FOR = 600       # a defeat older than this is not acted on any more
FOUNTAIN_MOST = 8000.0       # a fountain farther than this is not gone to
FOUNTAIN_REACH = 150.0       # he stands this near a fountain to use it
FOUNTAIN_WAIT = 4.0          # after using one, before his health is read again
REST_INSIDE_PATIENCE = 60    # resting inside with no health coming back, before he leaves for safety
WAY_CLEAR_SECONDS = 5        # a way to the same goal found clear is looked at again after this


class GuardsFirst(CollectibleTaken):
    """The item's guards are fought before it is tried again: this pickup ends, the step goes on."""


class ReachedDuel(Exception):
    """A walk ended in a duel, a dialogue or a loading screen (NavWalker.until_duel)."""


def note_dungeon(event):
    if event:
        kind, data = event
        emit(kind, **data)


def team_instance(zone) -> bool:
    """He is with the team a Team Up loaded him in with: in its instance (without
    in_team_up_instance's clearing), or in a zone of the same dungeon past its inner doors."""
    if not zone:
        return False
    return team_up.get("instance") == zone or (INSIDE.holds(zone) and INSIDE.why == "team up")


def spiral_door_room(zone) -> bool:
    """A world's Spiral door room (the navigator's ZONEDOOR zones: KT_WorldTeleporter,
    WC_Ravenwood_Teleporter...), which is never a dungeon."""
    if "spiral_rooms" not in state:
        rooms = set()
        with contextlib.suppress(Exception):
            rooms = set(worlds.spiral_door_zones(navigator_data("uniqueObjectLocations.txt")).values())
        state["spiral_rooms"] = rooms
    return bool(zone) and zone in state["spiral_rooms"]


def defeated_lately() -> bool:
    """A lost duel he has not got back from yet (note_duel_outcome, after_defeat_step)."""
    return bool(state.get("after_defeat") or recovery.get("after_defeat"))


DUNGEON_STAY_SAY_SECONDS = 60   # one dungeon_stay line per way out per minute


def mid_dungeon(zone) -> bool:
    """He is in a dungeon: the one dungeon.Inside holds, or the Team Up instance."""
    return bool(zone) and (INSIDE.holds(zone) or team_instance(zone))


async def kept_in_dungeon(client, what, zone=None) -> bool:
    """True when `what` (the dorm, the hub key, a relog, a world trip, a potion trip...) would take
    him out of the dungeon he is in, and so is not done. The user, 2026-11-29: "do not leave mid
    dungeon" "never" "unless he dies". After a defeat he may leave; walking out through the
    dungeon's own exit is never stopped."""
    with contextlib.suppress(Exception):
        zone = zone or await client.zone_name()
    if not mid_dungeon(zone) or defeated_lately():
        return False
    said = state.setdefault("dungeon_stay_said", {})
    if time.time() - said.get(what, 0) >= DUNGEON_STAY_SAY_SECONDS:
        said[what] = time.time()
        emit("dungeon_stay", what=what, zone=zone, why=INSIDE.why if INSIDE.holds(zone) else "team up")
    return True


async def dungeon_key_veto(client, key):
    """mac_adapter.key_veto: the go-home and go-to-hub keys are not pressed mid-dungeon, whoever
    presses them (Deimos's questing and wizsprinter's navigator press them too)."""
    return "mid-dungeon" if await kept_in_dungeon(client, f"key {key}") else None


mac_adapter.key_veto = dungeon_key_veto


async def zone_size(zone):
    """The span of the zone's walking map (dungeon.zone_span), read once per zone off the event
    loop and logged (zone_size), so the small-room line can be checked against real zones."""
    spans = state.setdefault("zone_spans", {})
    if zone and zone not in spans:
        spans[zone] = None
        with contextlib.suppress(Exception):
            spans[zone] = await asyncio.to_thread(dungeon.zone_span, zone)
        span = spans[zone]
        emit("zone_size", zone=zone, span=None if span is None else round(span),
             inside=dungeon.enclosed_here(zone, span, team_instance(zone), spiral_door_room(zone)),
             spiral_door=spiral_door_room(zone) or None)
    return spans.get(zone)


async def inside_reason(client, zone=None):
    """Why he counts as inside where he is (dungeon.inside_why), or None."""
    zone = zone or await client.zone_name()
    return dungeon.inside_why(zone, await zone_size(zone), INSIDE, team_instance(zone), spiral_door_room(zone))


async def dungeon_watch_loop(client):
    """Follows the zones he is in for dungeon.Inside (held through a dungeon's inner doors). It
    only reads where he is.

    A step into a small room or a building starts a dungeon only once enemies are seen in it:
    the zone is looked at for ROOM_LOOK_SECONDS (enemies can show a moment after the load), and
    with none it counts as open (live, 2026-11-29: Krokotopia's Spiral door room, 4,845 units
    across and with no enemies, was taken for a dungeon)."""
    previous, looking = None, (None, 0.0)
    while True:
        await asyncio.sleep(DUNGEON_WATCH_SECONDS)
        try:
            if await client.is_loading():
                continue
            zone = await client.zone_name()
            if not zone or zone == previous:
                continue
            if looking[0] != zone:
                looking = (zone, time.time())
            span, passage, team = await zone_size(zone), spiral_door_room(zone), team_instance(zone)
            mobs = None
            if not INSIDE.active and dungeon.enclosed_here(zone, span, team, passage) in ("small room", "building"):
                mobs = len(await live_mobs(client))
                if not mobs and time.time() - looking[1] < ROOM_LOOK_SECONDS:
                    continue   # looked at again in a moment
            here = dungeon.enclosed_here(zone, span, team, passage, mobs)
            note_dungeon(INSIDE.moved(zone, previous, here, home=at_home(zone), now=time.time()))
            previous = zone
        except asyncio.CancelledError:
            raise
        except Exception:
            continue


async def note_dungeon_box(client, texts):
    """The game's "If you leave a Dungeon you will lose all your progress" (or any box that names a
    dungeon): where he is, is one."""
    if any(word in " ".join(texts).lower() for word in phrases.DUNGEON_WORDS):
        with contextlib.suppress(Exception):
            note_dungeon(INSIDE.enter(await client.zone_name(), "dungeon warning", now=time.time()))


async def live_mobs(client):
    """[(key, (x, y, z), entity)] of the live enemies in the zone: Deimos's get_mobs (an NPC
    behaviour marked hostile), as dungeon.py takes them."""
    out = []
    with contextlib.suppress(Exception):
        for mob in await SprintyClient(client).get_mobs():
            with contextlib.suppress(Exception):
                at = await mob.location()
                spot = (at.x, at.y, at.z)
                out.append((dungeon.mob_key(spot), spot, mob))
    return out


async def quest_goal(client):
    """Where the quest arrow points, as (x, y, z), or None when it gives no place."""
    with contextlib.suppress(Exception):
        at = await client.quest_position.position()
        if abs(at.x) + abs(at.y) + abs(at.z) > 1:
            return (at.x, at.y, at.z)
    return None


async def position_of(client):
    here = await client.body.position()
    return (here.x, here.y, here.z)


async def zone_walker(client):
    """A NavWalker for the zone he is in, kept while he stays there, or None (no walking map)."""
    zone = await client.zone_name()
    kept = state.get("guard_walker")
    if kept is not None and kept.zone == zone:
        return kept
    walker = None
    with contextlib.suppress(Exception):
        walker = await NavWalker.for_zone(client)
        walker.until_duel = True
    state["guard_walker"] = walker
    return walker


async def walk_to_spot(client, at, how="walk", short=None):
    """Go to `at` on foot along the zone's walking map: after a jump that lands `short` of it when
    `how` is "jump" (dungeon.landing_short: never past it). A duel on the way ends the walk."""
    if how == "jump":
        landing = dungeon.landing_short(await position_of(client), at, short)
        if landing is not None:
            with contextlib.suppress(Exception):
                await type(client).teleport(client, XYZ(*landing))
            await asyncio.sleep(2)
    if not await is_free(client):
        return
    walker = await zone_walker(client)
    with contextlib.suppress(ReachedDuel, CollectibleTaken):   # a duel, or health low (NavWalker.leg)
        if walker is not None:
            await walker.walk_to(XYZ(*at))
        else:
            await client.goto(at[0], at[1])


async def walk_up_to(client, at, how="walk") -> bool:
    """Up to the enemy standing at `at` until its duel starts (walk_to_spot, then steps forward into
    its circle). True once he is in a duel: checked, not assumed."""
    await walk_to_spot(client, at, how)
    for _ in range(GUARD_STEPS):
        if await client.in_battle():
            return True
        if not await is_free(client):
            await asyncio.sleep(0.5)
            continue
        if dungeon.flat(await position_of(client), at) > GUARD_ARRIVE:
            with contextlib.suppress(Exception):
                await client.goto(at[0], at[1])
        else:
            await client.send_key(Keycode.W, 0.1)
        await asyncio.sleep(0.4)
    return await client.in_battle()


async def fight_guards(client, step, goal, why, most=None) -> bool:
    """Go and fight the nearest enemy guarding `goal` or standing in the way to it (dungeon.guards).
    True when he went for one, whether a duel started or not (each try is logged as it turned out);
    False when no guard is left, or this step has had its fights (most, else dungeon.FIGHTS_PER_STEP)."""
    me = await position_of(client)
    mobs = await live_mobs(client)
    found = dungeon.guards(me, goal, [(key, at) for key, at, _ in mobs], skip=GUARDS.skip(step))
    if not found:
        return False
    if not GUARDS.may_fight(step, most):
        if GUARDS.tell_once(step):
            emit("guards_left_alone", step=step[:80], why=why, fights=GUARDS.fights(step), left=len(found))
        return False
    key, at = found[0]
    names = [""]
    for other, spot, entity in mobs:
        if other == key and spot == at:
            names = await entity_names(client, entity) or [""]
            break
    zone = await client.zone_name()
    how = dungeon.how_to_reach(me, at, teammates=team_instance(zone))
    emit("guard_first", why=why, step=step[:80], mob=names[-1], zone=zone, away=round(dungeon.flat(me, at)),
         to_goal=None if goal is None else round(dungeon.flat(at, goal)), left=len(found), how=how)
    if await walk_up_to(client, at, how):
        GUARDS.fought(step)
        emit("guard_fight", step=step[:80], mob=names[-1], fights=GUARDS.fights(step))
    else:
        GUARDS.missed(step, key)
        emit("guard_not_engaged", step=step[:80], mob=names[-1], away=round(dungeon.flat(await position_of(client), at)))
    return True


async def clear_the_way(client, objective) -> bool:
    """Before Deimos's quest step jumps onto the arrow: inside (dungeon.inside_why), the nearest enemy
    near the arrow's goal or in the way there is fought first. True when he went for one (questing
    looks again after the duel); False when the way is clear, he is outside, or the arrow gives no
    place (then the pickup's own check covers it: collect_by_name)."""
    if not FIGHT_THROUGH or not await is_free(client):
        return False
    zone = await client.zone_name()
    why = await inside_reason(client, zone)
    if not why:
        return False
    goal = await quest_goal(client)
    if goal is None:
        return False
    if flags["healthGuard"] and not team_instance(zone) and vitals_low(*await vitals(client)):
        return False   # the health guard first
    look = (zone, round(goal[0] / 100), round(goal[1] / 100))
    clear = state.get("way_clear")
    if clear and clear[0] == look and time.time() - clear[1] < WAY_CLEAR_SECONDS:
        return False   # looked a moment ago: reading every enemy each second is not needed
    went = await fight_guards(client, step_key(objective) or zone, goal, why)
    state["way_clear"] = None if went else (look, time.time())
    return went


# --- after a defeat (dungeon.after_defeat) --------------------------------------------------------
# The user, 2026-11-29: "please make it so that if he gets defeated he rejoins or he walks to the
# life fountain or something"; "idk if this is something he can always find".

async def drink_potion(client, why) -> bool:
    """One potion outside a duel, checked: True when his health or mana rose."""
    with contextlib.suppress(Exception):
        if await client.stats.potion_charge() < 1:
            return False
        before = await vitals(client)
        await deimos_utils.use_potion(client)
        await asyncio.sleep(2)
        after = await vitals(client)
        emit("potion_drunk", health=after[0], mana=after[2], potions_left=await client.stats.potion_charge(), why=why)
        return after[0] > before[0] or after[2] > before[2]
    return False


async def after_defeat_step(client) -> bool:
    """Once after a lost duel (note_duel_outcome left a note): where he came back decides
    (dungeon.after_defeat). Rejoin the team's fight when it still goes on in the dungeon; else the
    health guard gets him back on his feet, inside a team's instance too, before the quest goes on.
    True when it acted (questing looks again next turn)."""
    pending = state.get("after_defeat")
    if not pending or not await is_free(client):
        return False
    state.pop("after_defeat", None)
    if time.time() - pending["at"] > AFTER_DEFEAT_FOR:
        return False
    zone = await client.zone_name()
    health, maximum, mana, max_mana = await vitals(client)
    still_inside = bool(pending["inside"]) and (zone == pending["zone"] or INSIDE.holds(zone))
    mobs = await live_mobs(client) if still_inside else []
    spot = pending.get("spot")
    fight_going = spot is not None and any(dungeon.flat(at, spot) <= DEFEAT_FIGHT_NEAR for _k, at, _e in mobs)
    potions = 0
    with contextlib.suppress(Exception):
        potions = await client.stats.potion_charge()
    plan = dungeon.after_defeat(still_inside, pending["teamed"], fight_going, health, maximum, potions)
    emit("defeat_plan", do=plan["do"], why=plan["why"], potion_first=plan["potion_first"], zone=zone,
         at=[round(v) for v in await position_of(client)], health=health, max=maximum, mana=mana,
         still_inside=still_inside, teamed=pending["teamed"], fight_going=fight_going, potions=potions)
    if plan["do"] == "rejoin":
        if plan["potion_first"]:
            await drink_potion(client, "before rejoining the team's fight")
        team_up["joining"] = True
        try:
            joined = await join_team_fight(client, True)
        finally:
            team_up["joining"] = False
        emit("defeat_rejoined", joined=joined)
        if joined:
            return True
    recovery["after_defeat"] = True   # the health guard runs even inside a team's instance
    if pending["inside"] and not still_inside:
        # Sent out of the dungeon: once his health is back, the game's own Resume Instance button
        # (HUD, as Deimos's leader questing uses it) takes him back to where he was.
        state["resume_dungeon"] = {"zone": pending["zone"], "at": time.time(), "tries": 0}
    return False


RESUME_INSTANCE = ["WorldView", "windowHUD", "compassAndTeleporterButtons", "ResumeInstanceButton"]
RESUME_FOR = 1800   # a dungeon left this long ago is not gone back to
RESUME_TRIES = 2


async def resume_dungeon(client) -> bool:
    """After a defeat that sent him out of a dungeon and once the health guard is done: press the
    HUD's Resume Instance button and check that it took him back in (the zone changed). True when
    it acted. The user, 2026-11-29: "if he gets defeated he rejoins"."""
    pending = state.get("resume_dungeon")
    if not pending or recovery["active"] or recovery.get("after_defeat") or not await is_free(client):
        return False
    zone = await client.zone_name()
    if (time.time() - pending["at"] > RESUME_FOR or pending["tries"] >= RESUME_TRIES or zone == pending["zone"]
            or INSIDE.holds(zone)):
        state.pop("resume_dungeon", None)   # back in already, or too late
        return False
    if not await is_visible_by_path(client, RESUME_INSTANCE):
        state.pop("resume_dungeon", None)
        emit("defeat_resume_none", zone=zone, dungeon=pending["zone"])
        return False
    pending["tries"] += 1
    await click_window_by_path(client, RESUME_INSTANCE, True)
    changed = None
    for _ in range(40):
        await asyncio.sleep(0.5)
        now = await client.zone_name()
        if now not in (zone, None, "") and not await client.is_loading():
            changed = now
            break
    emit("defeat_resumed" if changed else "defeat_resume_failed", zone=zone, now=changed, dungeon=pending["zone"],
         tries=pending["tries"])
    if changed:
        state.pop("resume_dungeon", None)
        note_dungeon(INSIDE.enter(changed, "resumed after a defeat", outside=zone, now=time.time()))
    return True


async def use_fountain(client) -> bool:
    """The nearest fountain in this zone that is not known to give nothing, with no enemy in the
    way: go up to it, press X when the game offers it, and check that health or mana rose
    (dungeon.fountain_healed). Each verdict is kept (the fountains store). True when it healed him.
    Whether the game has a fountain that heals in a zone is not known ahead: one that did nothing
    is not tried again, and the guard goes on with the other ways."""
    zone = await client.zone_name()
    me = await position_of(client)
    known = FOUNTAINS.read({}) or {}
    mobs = [(key, at) for key, at, _ in await live_mobs(client)]
    best = None
    with contextlib.suppress(Exception):
        for entity in await client.get_base_entity_list():
            names = await entity_names(client, entity)
            if not dungeon.fountain_named(names):
                continue
            at = await entity.location()
            spot = (at.x, at.y, at.z)
            key = dungeon.fountain_key(zone, spot)
            if (known.get(key) or {}).get("heals") is False:
                continue
            away = dungeon.flat(me, spot)
            if away > FOUNTAIN_MOST or dungeon.guards(me, spot, mobs, radius=dungeon.REST_CLEAR):
                continue
            if best is None or away < best[0]:
                best = (away, spot, key, names)
    if best is None:
        return False
    away, spot, key, names = best
    emit("fountain_found", zone=zone, names=names, away=round(away))
    inside = await inside_reason(client, zone)
    await walk_to_spot(client, spot, "walk" if inside or away <= teleport_governor.limit("guard_walk_most") else "jump", short=FOUNTAIN_REACH)
    if not await is_free(client):
        return False   # a duel on the way: the guard looks again afterwards
    before = await vitals(client)
    prompt = await pickup_prompt(client)
    if prompt:
        await client.send_key(Keycode.X, 0.1)
    await asyncio.sleep(FOUNTAIN_WAIT)
    after = await vitals(client)
    healed = dungeon.fountain_healed((before[0], before[2]), (after[0], after[2]), after[1], after[3])
    known[key] = {"heals": healed, "names": [str(n) for n in names[:2]], "prompt": prompt}
    FOUNTAINS.write(known)
    emit("fountain_used", zone=zone, names=names, healed=healed, prompt=prompt, health=after[0], mana=after[2],
         away=round(dungeon.flat(await position_of(client), spot)))
    return healed


async def rest_inside(client, zone, health, mana) -> bool:
    """Inside a dungeon, leaving for safety loses it: True (he rests where he is) when no enemy
    stands near him (dungeon.rest_here)."""
    why = await inside_reason(client, zone)
    if not why:
        return False
    mobs = [(key, at) for key, at, _ in await live_mobs(client)]
    if not dungeon.rest_here(await position_of(client), mobs):
        emit("health_rest_inside_refused", zone=zone, why=why, health=health, mana=mana)
        return False
    recovery["resting_inside"] = True
    emit("health_rest_inside", zone=zone, why=why, health=health, mana=mana)
    return True


async def join_team_fight(client, teammates):
    """After a Team Up loads in, go to the fight instead of waiting at the entrance.

    Live test 2026-11-23: the team loaded into Bastilla Gravewynd's instance and the wizard stood
    at the entrance until the user walked him in. Teammates usually start the duel at the
    boss; touching that duel circle joins it.

    With other wizards in the team, he walks there, as the user asked: teleporting in front of
    real players gives the bot away.

    2026-11-29, a building with a group: two straight walks got him nowhere, and the third try
    jumped onto the quest arrow, the bookcase, past the enemies standing around it ("he waited
    like a minute and then tpd to the bookcase"). Now the target is the nearest enemy in the way to
    the arrow (dungeon.guards), else the nearest enemy; the arrow only once no enemy is left in the
    zone. He walks along the zone's walking map. A jump only ever lands short of an enemy, never
    past it: alone for a long way, or after two walks that did not move him.
    """
    team_up["status"] = "Walking to the Team Up fight" if teammates else "Going to the fight"
    started = time.time()
    attempt, stuck = 0, 0
    while time.time() - started < TEAM_UP_JOIN_FIGHT_FOR and state["stop"] is None and (questing_running() or team_up.get("test")):
        if await client.in_battle():
            emit("team_up_fight_joined", seconds=round(time.time() - started), attempts=attempt)
            return True
        if not await is_free(client):
            await asyncio.sleep(0.5)
            continue
        attempt += 1
        me = await position_of(client)
        mobs = [(key, at) for key, at, _ in await live_mobs(client)]
        goal = await quest_goal(client)
        target, via = None, "closest mob"
        found = dungeon.guards(me, goal, mobs) if goal is not None else []
        if found:
            target, via = found[0][1], "enemy in the way"
        elif mobs:
            target = min((at for _key, at in mobs), key=lambda at: dungeon.flat(at, me))
        elif goal is not None:
            target, via = goal, "quest marker"
        how = "jump" if stuck >= 2 else dungeon.how_to_reach(me, target, teammates) if target else "walk"
        if target is not None:
            with contextlib.suppress(Exception):
                await walk_up_to(client, target, how)
        moved = dungeon.flat(await position_of(client), me) > 100
        stuck = 0 if moved else stuck + 1
        emit("team_up_go_to_fight", attempt=attempt, via=via, how=how, moved=moved,
             away=None if target is None else round(dungeon.flat(me, target)))
        await asyncio.sleep(1.5)
    emit("team_up_fight_not_found", seconds=round(time.time() - started), attempts=attempt)
    return False


async def note_duel_outcome(client, before):
    """Called after every duel. A loss sends the wizard out of the instance with almost no health."""
    for _ in range(30):  # a loss is followed by a loading screen out of the dungeon
        if not await client.is_loading():
            break
        await asyncio.sleep(0.5)
    await asyncio.sleep(1)
    health = await client.stats.current_hitpoints()
    maximum = await client.stats.max_hitpoints()
    zone = await client.zone_name()
    lost = health <= max(1, maximum * 0.05) or (zone not in (before["zone"], None) and health < maximum * 0.5)
    if not lost:
        return
    team_up["armed"] = {"objective": before["objective"], "at": time.time(), "zone": zone}
    team_up["tried"].clear()
    team_up["landing_failures"] = 0
    team_up["spent"].discard(objective_key(before["objective"]))
    emit("duel_lost", objective=before["objective"], zone_before=before["zone"], zone_after=zone,
         health=health, team_up_armed=team_up_enabled())
    # Where he came back, checked, for after_defeat_step: rejoin the team's fight or recover first.
    here = None
    with contextlib.suppress(Exception):
        here = [round(v) for v in await position_of(client)]
    state["after_defeat"] = {"at": time.time(), "zone": before["zone"], "spot": before.get("at"),
                             "inside": before.get("inside"), "teamed": bool(before.get("teamed"))}
    emit("defeat_respawn", zone=zone, at=here, zone_before=before["zone"], sent_out=zone != before["zone"],
         health=health, max=maximum, inside_before=before.get("inside"), teamed=bool(before.get("teamed")))


def trail_team_up(kind, **data):
    with contextlib.suppress(Exception):
        mac_adapter.trail("team_up_" + kind, **data)


def objective_key(objective) -> str:
    return team_up_rules.objective_key(objective)


def team_up_armed_for(objective):
    return team_up_rules.armed_for(team_up["armed"], objective, time.time())


def team_up_enabled() -> bool:
    """Team Up, not Solo, is picked for dungeons and bosses."""
    return team_up_rules.enabled(flags)


def team_up_due(objective, entering=False) -> bool:
    """See team_up_rules.due: Team Up's one try per objective, or the rematch after a loss on it."""
    return team_up_rules.due(flags, team_up["armed"], team_up["spent"], objective, time.time(), entering)


def team_up_spend(objective):
    """One Team Up try per objective in Always mode: queued, no button, or a duel came first.
    A loss on it clears this (note_duel_outcome), so the rematch tries Team Up again."""
    if objective:
        team_up["spent"].add(objective_key(objective))


async def team_up_windows(client):
    """Names of visible windows that mention Team Up, for the log: the cancel path is unverified."""
    names = []
    with contextlib.suppress(Exception):
        pending = [client.root_window]
        while pending and len(names) < 40:
            window = pending.pop()
            for child in await window.children():
                if not await child.is_visible():
                    continue
                name = await child.name()
                if "team" in name.lower():
                    names.append(name)
                pending.append(child)
    return names


TEAM_COUNT = re.compile(r"\b([1-4])\s*/\s*([2-4])\b")


async def team_up_texts(client):
    """Text of every visible window inside a window whose name mentions Team Up."""
    texts = []
    with contextlib.suppress(Exception):
        pending = [(w, False) for w in await client.root_window.children()]
        seen = 0
        while pending and seen < 600:
            window, teamed = pending.pop()
            seen += 1
            if not await window.is_visible():
                continue
            teamed = teamed or "team" in (await window.name()).lower()
            if teamed:
                with contextlib.suppress(Exception):
                    text = (await window.maybe_text()).strip()
                    if text:
                        texts.append(text)
            pending.extend((c, teamed) for c in await window.children())
    return texts


async def team_up_count(client):
    """(joined, size) from the game's Team Up window, such as 1/4, or None if it shows none."""
    for text in await team_up_texts(client):
        match = TEAM_COUNT.search(text.replace("<center>", "").replace("</center>", ""))
        if match:
            return int(match.group(1)), int(match.group(2))
    return None


TEAM_UP_QUEUE_WINDOW = "TeamUpMainWindow"     # the queue's panel (live, 2026-11-29), under WorldView
TEAM_UP_CANCEL_BUTTON = "CancelTeamUpButton"  # its Cancel; CloseTeamUpButton only hides the panel
TEAM_UP_LEAVE_TRIES = 3
TEAM_UP_LEAVE_SETTLE = 1.5    # seconds after a press before the queue is looked at again
TEAM_UP_BOX_WAIT = 0.5        # between looks for the game's "Are you sure?" box (six looks)


async def team_up_leave_button(client):
    """The queue's way out, as (window, name, label), or None when no Team Up window offers one.

    The whole window tree is walked, as team_up_texts walks it: the queue's panel sits under
    WorldView, and the old search looked only at the root's own children, so after 5 minutes
    at the Sunken City door on 2026-11-29 it found nothing to press (left_with null) while
    TeamUpMainWindow showed CancelTeamUpButton, and he went in still queued. CancelTeamUpButton
    first, then any button inside a Team Up window whose name or label says cancel, leave or
    quit. Never its Close: that only hides the panel, and the queue would look gone."""
    found = []
    with contextlib.suppress(Exception):
        pending = [(window, False) for window in await client.root_window.children()]
        seen = 0
        while pending and seen < 800:
            window, teamed = pending.pop()
            seen += 1
            if not await window.is_visible():
                continue
            name = await window.name() or ""
            if name == "WizardChatBox":
                continue   # the chat's Team Up channel filter is no queue
            teamed = teamed or "team" in name.lower()
            if teamed and window_policy.is_button(name):
                label = await window_sweep.read_text(window, name)
                words = window_policy.name_words(name) + window_policy.said(label).split()
                if name == TEAM_UP_CANCEL_BUTTON:
                    return window, name, label
                if "close" not in words and any(word in words for word in phrases.TEAM_UP_LEAVE):
                    found.append((window, name, label))
            pending.extend((child, teamed) for child in await window.children())
    return found[0] if found else None


async def team_up_queued(client) -> bool:
    """True while the game shows the Team Up queue: its panel's way out, or its count of wizards."""
    return await team_up_leave_button(client) is not None or await team_up_count(client) is not None


def team_up_cancel_asked(window) -> bool:
    """The game's "Team Up! Are you sure you want to cancel Team Up?" box (phrases.py)."""
    words = window_policy.said(" ".join(window.texts))
    return any(phrase in words for phrase in phrases.TEAM_UP_CANCEL_ASKED)


async def answer_team_up_cancel_box(client):
    """Press Yes on the game's "Are you sure you want to cancel Team Up?" box, and only on it.
    window_policy hands Team Up boxes to the Team Up code, and no closer presses Yes: this is
    the one place that does, for the Team Up code's own question. The label pressed, or None."""
    for _ in range(6):
        found = await read_box(client)
        if found is not None:
            _tree, window = found
            if not team_up_cancel_asked(window):
                return None
            for handle, (name, label) in zip(window.handles, window.buttons):
                if window_policy.said(label) in phrases.TEAM_UP_CANCEL_YES:
                    await client.mouse_handler.click_window(handle)
                    emit("window_closed", by="team up", window_kind=window_policy.TEAM_UP, rule="team_up_cancel",
                         window=window.key, button=name, label=label, text=" ".join(window.texts)[:200])
                    return label
            return None
        await asyncio.sleep(TEAM_UP_BOX_WAIT)
    return None


async def leave_team_up_queue(client, why="") -> dict:
    """Leave the Team Up queue and check that it is gone (the user, 2026-11-29: "make sure he
    cancels the teamup if he goes in"). Presses the queue's Cancel, answers the game's "Are you
    sure?" with Yes, and looks again; up to TEAM_UP_LEAVE_TRIES times. Returns {"left": True
    when the queue is gone, "button", "confirmed", "tries"}; the user is told when it stays."""
    outcome = {"left": False, "button": None, "confirmed": None, "tries": 0}
    for attempt in range(TEAM_UP_LEAVE_TRIES):
        leave = await team_up_leave_button(client)
        if leave is None:
            outcome["left"] = not await team_up_queued(client)
            if outcome["left"] or attempt:
                break
            await asyncio.sleep(TEAM_UP_LEAVE_SETTLE)   # a count but no button yet: once more
            continue
        outcome["tries"] = attempt + 1
        outcome["button"] = leave[1]
        await client.mouse_handler.click_window(leave[0])
        await asyncio.sleep(TEAM_UP_BOX_WAIT)
        outcome["confirmed"] = await answer_team_up_cancel_box(client) or outcome["confirmed"]
        await asyncio.sleep(TEAM_UP_LEAVE_SETTLE)
        if not await team_up_queued(client):
            outcome["left"] = True
            break
    team_up["queue_open"] = not outcome["left"]
    emit("team_up_queue_left" if outcome["left"] else "team_up_queue_not_left", why=why, **outcome)
    if not outcome["left"]:
        record_incident("team up", "The Team Up queue would not close", why=why, button=outcome["button"],
                        windows=await team_up_windows(client), lines=mac_adapter.last_actions())
        notify("Your wizard could not leave the Team Up queue. Press Cancel on the Team Up window, "
               "or Team Up may pull him out of where he is.")
    return outcome


async def start_team_up(client, original_send_key) -> bool:
    """Press the sigil's Team Up button and hand the wait to a background task.

    Returns at once, like the X press it replaces. Deimos's sigil step presses X and then
    waits for a loading screen; in the live test of 2026-11-23 the X press was held until
    the team had already loaded in, so that wait never ended and questing hung (the wizard
    stood in the instance until the user walked him to the fight). Now the loading screen
    comes while Deimos is watching for it, whether a team forms or he enters alone.
    """
    if team_up["waiting"] or team_up.get("starting"):
        return True  # live run 8: the button watcher and the walk-up both pressed it at once
    team_up["starting"] = True  # set before the first await, so a second caller sees it
    try:
        return await _start_team_up(client, original_send_key)
    finally:
        team_up["starting"] = False


async def _start_team_up(client, original_send_key) -> bool:
    zone = await client.zone_name()
    current = await read_objective(client)
    after_loss = team_up["armed"] is not None and (team_up.get("test") or team_up_armed_for(current))
    objective = team_up["armed"]["objective"] if after_loss else current
    team_up_spend(objective)
    await click_window_by_path(client, TEAM_UP_BUTTON, True)
    await asyncio.sleep(0.5)
    if await is_visible_by_path(client, TEAM_UP_CONFIRM):
        await click_window_by_path(client, TEAM_UP_CONFIRM, True)
    if after_loss:
        team_up["armed"] = None  # one try per loss: if it fails he enters alone, and a second loss arms it again
    team_up.update(waiting=True, status="Waiting for a Team Up", queue_open=True, queue_zone=zone)
    if team_up.get("test"):
        notify("Team Up test: your wizard is waiting for a team.")
    elif after_loss:
        notify("Your wizard lost to this boss, so he joined Team Up for the rematch. He goes in alone if no team "
               f"forms in {team_up_wait_words()}.")
    else:
        notify(f"Your wizard joined Team Up for this fight. He goes in alone if no team forms in {team_up_wait_words()}.")
    emit("team_up_queue", zone=zone, objective=objective, windows=await team_up_windows(client),
         reason="after a loss" if after_loss else "always first")
    team_up["task"] = lifecycle.spawn(contained(team_up_wait(client, zone, original_send_key)), name="team_up_wait",
                                      session_level=True)
    return True


async def team_up_wait(client, zone, original_send_key):
    """Wait for the team to load in, then make sure he reaches the fight; or give up and enter alone."""
    started = time.time()
    last_count, texts_logged = None, False
    team_up["largest_team"] = None
    wait = team_up_wait_seconds()
    limit = wait * (2 if team_up.get("test") else 1)
    try:
        while time.time() - started < limit:
            # The tracker in the app shows how full the team is (user, 2026-11-23: "1/4").
            count = await team_up_count(client)
            if count:
                team_up["largest_team"] = max(team_up.get("largest_team") or 0, count[0])
            if count != last_count:
                last_count = count
                emit("team_up_count", joined=count[0] if count else None, size=count[1] if count else None)
            if count is None and not texts_logged and time.time() - started > 3:
                texts_logged = True  # the count's window is not known yet: log what Team Up shows
                emit("team_up_texts", texts=(await team_up_texts(client))[:20])
            left_s = max(0, int(wait - (time.time() - started)))
            team_up["status"] = (f"Team Up: {count[0]}/{count[1]} wizards" if count else "Waiting for a Team Up") + \
                f" · going in alone in {left_s // 60}:{left_s % 60:02d}"
            if state["stop"] is not None or not (questing_running() or team_up.get("test")) or not team_up_enabled():
                left = await leave_team_up_queue(client, why="questing stopped")
                emit("team_up_cancelled", waited=round(time.time() - started), left_with=left["button"], left=left["left"])
                return
            if await client.is_loading() or await client.zone_name() not in (zone, None):
                while await client.is_loading():
                    await asyncio.sleep(0.2)
                await asyncio.sleep(TEAM_UP_SOLO_CHECK_AFTER)
                if await team_up_queued(client):
                    # In, with the queue still up: he went in on his own (a team's teleport
                    # ends the queue). Left alone, Team Up pulls him out once a team forms (live,
                    # 2026-11-29, Sunken City: the user pressed Cancel by hand).
                    left = await leave_team_up_queue(client, why="he went in on his own")
                    emit("team_up_entered_alone", zone=await client.zone_name(), waited=round(time.time() - started),
                         left=left["left"])
                    return
                team_up["queue_open"] = False
                team_up["instance"] = await client.zone_name()
                # The team's dungeon, held through its inner doors (dungeon.Inside): team_up's own
                # instance ends at the first door in (2026-11-29, the Sunken City tower).
                note_dungeon(INSIDE.enter(team_up["instance"], "team up", outside=zone, now=time.time()))
                emit("team_up_joined", zone=team_up["instance"], waited=round(time.time() - started),
                     health=await client.stats.current_hitpoints())
                # A Team Up only loads once others have joined, so there are always teammates.
                # The count read in the queue is not the team size (live run 8 showed 1/3,
                # then 1/2, and he still loaded in with a team), so it is not used here.
                # With teammates, questing is held (it would teleport) and he walks to their fight.
                teammates = True
                team_up["joining"] = teammates
                try:
                    await join_team_fight(client, teammates)
                finally:
                    team_up["joining"] = False
                return
            await asyncio.sleep(0.5)
        left = await leave_team_up_queue(client, why="no team formed")
        emit("team_up_gave_up", waited=round(time.time() - started), left_with=left["button"], left=left["left"],
             confirmed=left["confirmed"], windows=await team_up_windows(client))
        if team_up.get("test"):
            return  # a test only wants a team fight; no solo run
        notify(f"No Team Up formed in {team_up_wait_words()}, so your wizard is going in alone.")
        await asyncio.sleep(1)
        if await client.zone_name() == zone and await is_free(client):
            await original_send_key(Keycode.X, 0.1)  # the solo entry Deimos is still waiting for
            await asyncio.sleep(3)
            sigil = team_up.get("sigil")
            if sigil and await is_free(client) and not await client.is_loading():
                await client.goto(sigil.x, sigil.y)  # a walk-in sigil: X does nothing, stepping on it does
    finally:
        team_up.update(waiting=False, status=None, task=None)


TEAM_UP_SOLO_CHECK_AFTER = 3.0   # seconds after a loading screen before the queue is looked for
TEAM_UP_GUARD_SECONDS = 3.0


async def team_up_queue_guard(client):
    """A queue left open after the wait ended (its Cancel failed, or he went in some other way):
    once he is somewhere else than where he queued, it is left, and checked gone. Team Up would
    otherwise pull him out of the dungeon he went into alone (the user, 2026-11-29: "make sure he
    cancels the teamup if he goes in")."""
    if not team_up.get("queue_open") or team_up["waiting"] or team_up.get("starting") or team_up["joining"]:
        return
    if not questing_running() or await client.is_loading():
        return
    if not await team_up_queued(client):
        team_up["queue_open"] = False   # it ended by itself
        return
    zone = await client.zone_name()
    if zone and zone != team_up.get("queue_zone"):
        await leave_team_up_queue(client, why="he went in while still queued")


SIGIL_NEAR = 450        # a teleport ending this close to a sigil is a teleport onto it
SIGIL_STOP_SHORT = 380  # where he lands instead, then walks in
SIGIL_STEP = 60
SIGIL_LAST_STEP = 40       # closer than this he is on the sigil: whatever it does, it does
SIGIL_LANDING_SLACK = teleport_governor.limit("pulled_back_from")   # a landing farther off than this was undone by the game
TEAM_UP_LANDING_RETRY = teleport_governor.limit("cool_down")       # seconds before another Team Up landing after one was undone


async def sigils_near(client, xyz, radius=SIGIL_NEAR):
    """Sigil objects within radius of xyz, nearest first (Tools/Probes/probe_tp.py lists them by name)."""
    found = []
    for entity in await client.get_base_entity_list():
        with contextlib.suppress(Exception):
            name = await (await entity.object_template()).object_name()
            if "sigil" not in name.lower():
                continue
            where = await entity.location()
            distance = where.distance(xyz)
            if distance <= radius:
                found.append((distance, name, where))
    return [(name, where) for _, name, where in sorted(found, key=lambda f: f[0])]


async def names_near(client, xyz, radius=700):
    """Object names around a spot, nearest first: to learn what an entrance is called."""
    found = []
    for entity in await client.get_base_entity_list():
        with contextlib.suppress(Exception):
            where = await entity.location()
            distance = where.distance(xyz)
            if distance <= radius:
                found.append((round(distance), await (await entity.object_template()).object_name()))
    return sorted(found)[:15]


async def team_up_button_loop(client):
    """Press Team Up the moment its button shows while a Team Up is due, however he got there;
    and leave a queue still open once he has gone in elsewhere (team_up_queue_guard)."""
    while True:
        await asyncio.sleep(0.2)
        if time.time() - team_up.get("guarded_at", 0) >= TEAM_UP_GUARD_SECONDS:
            team_up["guarded_at"] = time.time()
            with contextlib.suppress(Exception):
                await team_up_queue_guard(client)
        with contextlib.suppress(Exception):
            if (team_up_enabled() and questing_running() and not team_up["waiting"]
                    and await is_visible_by_path(client, TEAM_UP_BUTTON)
                    and team_up_due(await read_objective(client)) and await is_free(client)):
                emit("team_up_button_seen", zone=await client.zone_name())
                await start_team_up(client, client._team_up_original_send_key)


async def approach_sigil_for_team_up(client, original_teleport, original_send_key, sigil_name, sigil):
    """Land short of a boss sigil and walk up to it, pressing Team Up as soon as it shows.

    Live test 2026-11-24: questing teleported the wizard straight onto Foulgaze's sigil inside an
    Olde Town interior. Walk-in sigils start the duel on contact, so X was never pressed and
    Team Up never had a chance; he lost alone again. Returns True once queued.
    """
    here = await client.body.position()
    gap = here.distance(sigil)
    if gap > SIGIL_STOP_SHORT:
        scale = SIGIL_STOP_SHORT / gap  # the point on the line from the sigil back towards him
        landing = XYZ(sigil.x + (here.x - sigil.x) * scale, sigil.y + (here.y - sigil.y) * scale, sigil.z)
        await original_teleport(landing)
        await asyncio.sleep(1)
        if await client.in_battle() or await client.is_loading():
            return "skip"
        landed = await client.body.position()
        if landed.distance(landing) > SIGIL_LANDING_SLACK:
            # Live run 7 (2026-11-24): a 36,000-unit jump across Triton Avenue was undone by the
            # game, and walking from there got nowhere. Do not walk, do not give up on this
            # entrance, and do not jump again at once: a retried refused jump froze the client.
            emit("team_up_landing_failed", sigil=sigil_name, wanted=round(gap), off_by=round(landed.distance(landing)))
            team_up["landing_failed_at"] = time.time()
            team_up["landing_failures"] = team_up.get("landing_failures", 0) + 1
            return "skip"
    emit("team_up_sigil_approach", sigil=sigil_name, start=round((await client.body.position()).distance(sigil)))
    for _ in range(20):
        if await client.is_loading():
            # Live run 6 (2026-11-24): from the Shopping District the quest marker is the Olde
            # Town gate, so walking up to it changes zone. That is not the boss: stay armed.
            emit("team_up_sigil_no_button", sigil=sigil_name, reason="zone changed")
            return False
        if await client.in_battle():
            emit("team_up_sigil_no_button", sigil=sigil_name, reason="duel started")
            team_up["armed"] = None
            team_up_spend(await read_objective(client))
            return False
        if await is_visible_by_path(client, TEAM_UP_BUTTON):
            emit("team_up_sigil_button", sigil=sigil_name,
                 distance=round((await client.body.position()).distance(sigil)))
            return await start_team_up(client, original_send_key)
        gap = (await client.body.position()).distance(sigil)
        if gap < SIGIL_LAST_STEP or gap > SIGIL_STOP_SHORT + SIGIL_LANDING_SLACK:
            break  # there, or pushed far off: never walk a long way towards it
        step = min(SIGIL_STEP, gap - SIGIL_LAST_STEP + 5) / gap
        here = await client.body.position()
        await client.goto(here.x + (sigil.x - here.x) * step, here.y + (sigil.y - here.y) * step)
        await asyncio.sleep(0.4)
    emit("team_up_sigil_no_button", sigil=sigil_name, reason="walked up and no Team Up button showed")
    if sigil_name == "quest marker":
        # A quest marker can be a gate or an NPC rather than the boss's entrance: remember it
        # and stay armed for the real entrance.
        team_up["tried"].add(marker_key(await client.zone_name(), sigil))
    else:
        team_up["armed"] = None  # this sigil has no Team Up: go in alone rather than walk up again
        team_up_spend(await read_objective(client))
    return False


def marker_key(zone, where):
    return (zone, round(where.x / 100), round(where.y / 100))


def install_team_up(client):
    """Use Team Up instead of entering a boss sigil alone, when Team Up is picked (team_up_rules.due).

    Questing either presses X at a sigil (Bastilla Gravewynd) or teleports straight onto a
    walk-in sigil (Foulgaze). Both are intercepted while Team Up is due for the objective.
    """
    if getattr(client, "_team_up_installed", False):
        return
    original = client.send_key
    original_teleport = client.teleport

    async def teleport(xyz, *a, **kw):
        if team_up["waiting"] and not team_up.get("joining"):
            trail_team_up("teleport_held", reason="waiting in the Team Up queue")
            return None  # leaving the sigil would lose the queue
        if (team_up_enabled() and questing_running() and not team_up["joining"]
                and not await client.in_battle()):
            with contextlib.suppress(Exception):
                objective = await read_objective(client)
                if team_up_due(objective):
                    near = await sigils_near(client, xyz)
                    if not near and not in_team_up_instance(await client.zone_name()):
                        # Foulgaze (2026-11-24): no "sigil" object, but the user saw Team Up
                        # there. Doors and other entrances show the button too, so treat
                        # a teleport onto the quest marker the same way.
                        with contextlib.suppress(Exception):
                            marker = await client.quest_position.position()
                            if (marker.distance(xyz) < SIGIL_NEAR
                                    and marker_key(await client.zone_name(), marker) not in team_up["tried"]):
                                near = [("quest marker", marker)]
                                emit("team_up_nearby", names=await names_near(client, marker))
                    if near and team_up.get("landing_failures", 0) >= 2:
                        near = []  # twice undone: leave the way there to questing's own teleport
                    if near and time.time() - team_up.get("landing_failed_at", 0) < TEAM_UP_LANDING_RETRY:
                        # The last landing near it was undone: questing's own pace decides the
                        # next try, and no extra jump is added here.
                        trail_team_up("teleport_held", reason="last Team Up landing was undone")
                        return None
                    if near:
                        name, where = near[0]
                        team_up["sigil"] = where
                        result = await approach_sigil_for_team_up(client, original_teleport, original, name, where)
                        if result:
                            return None
                        if await client.in_battle() or await client.is_loading():
                            return None
        return await original_teleport(xyz, *a, **kw)

    client.teleport = teleport
    client._team_up_original_send_key = original

    async def send_key(*a, **kw):
        key = kw.get("key", a[0] if a else None)
        if key == Keycode.X and team_up_enabled() and questing_running() and not team_up["waiting"]:
            with contextlib.suppress(Exception):
                if (team_up_due(await read_objective(client), entering=True)
                        and await is_visible_by_path(client, TEAM_UP_BUTTON) and await is_free(client)):
                    if await start_team_up(client, original):
                        return None
        if key == Keycode.X and team_up["waiting"]:
            return None  # queued: a second X would enter the sigil alone
        return await original(*a, **kw)

    client.send_key = send_key
    client._team_up_installed = True


async def in_combat_loop(client):
    while True:
        # A read can fail for a moment while a zone loads. Counted as a loop failure it
        # restarted every loop, and five of those in ten minutes stop the engine.
        with contextlib.suppress(Exception):
            client.in_combat = await client.in_battle()
        await asyncio.sleep(0.1)


def make_battle(client):
    """Stock Deimos combat, or the damage-aware layer on top of it (smart_combat.py)."""
    if flags.get("smartCombat"):
        try:
            import smart_combat
            config = smart_combat.smart_config(client.combat_config, default_config)
            return smart_combat.SmartCombat(client, StrCombatConfigProvider(config), True,
                                            on_decision=lambda event, **data: emit(event, **data),
                                            mode=settings["combatMode"])
        except Exception as exc:
            emit("smart_combat_unavailable", error=repr(exc))
    return SprintyCombat(client, StrCombatConfigProvider(client.combat_config), True)


async def report_combat_reads(client):
    """Once per duel, at the first planning phase: what the engine can read of the hand and the
    members. A new client build can move what these reads depend on (2026-11-25: every card
    read empty on r815378), and this is where it shows first."""
    from wizwalker.combat import CombatHandler
    reader = CombatHandler(client)
    for _ in range(120):
        await asyncio.sleep(0.5)
        try:
            cards = await reader.get_cards()
            if not cards:
                continue
            hand = []
            for card in cards:
                entry = {}
                for key, read in (("name", card.name), ("castable", card.is_castable), ("enchanted", card.is_enchanted)):
                    try:
                        entry[key] = await asyncio.wait_for(read(), 3)
                    except BaseException as exc:  # noqa: BLE001
                        if isinstance(exc, asyncio.CancelledError):
                            raise
                        entry[key] = f"error: {type(exc).__name__}"
                with contextlib.suppress(Exception):
                    window = card._spell_window
                    entry["bytes1200"] = (await window.read_bytes(await window.read_base_address() + 1200, 24)).hex()
                hand.append(entry)
            members = []
            for member in await reader.get_members():
                entry = {}
                for key, read in (("name", member.name), ("health", member.health), ("max", member.max_health),
                                  ("pips", member.normal_pips), ("power", member.power_pips), ("client", member.is_client)):
                    try:
                        entry[key] = await asyncio.wait_for(read(), 3)
                    except BaseException as exc:  # noqa: BLE001
                        if isinstance(exc, asyncio.CancelledError):
                            raise
                        entry[key] = f"error: {type(exc).__name__}"
                members.append(entry)
            emit("combat_reads", hand=hand, members=members, scans=mac_adapter.scan_reports[-6:])
            return
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            emit("combat_reads_failed", error=repr(exc)[:200], scans=mac_adapter.scan_reports[-6:])
            return
    emit("combat_reads", hand=[], members=[], scans=mac_adapter.scan_reports[-6:], note="no card windows in 60 s",
         tree=await describe_duel_windows(client))


# Written for the r815378 update that moved the cards (2026-11-25). Every duel it reads
# about forty spots in each card window twice a second, so it runs only when asked for:
# ENGINE_CARD_TIMELINE=1.
CARD_TIMELINE = os.environ.get("ENGINE_CARD_TIMELINE") == "1"


async def card_timeline(client, seconds=90):
    """Every half second for the first 90 s of a duel: the hand and the first card as the
    engine sees them, written down whenever something changes; and once, while the planning
    window is up, everything under it with its type. Shows where the cards really are.
    A duel that ends sooner still reports what was seen."""
    rows = []
    try:
        await _card_timeline_rows(client, seconds, rows)
    finally:
        emit("card_timeline", rows=rows)


async def _card_timeline_rows(client, seconds, rows):
    from wizwalker.memory.memory_objects.spell import DynamicGraphicalSpell
    started, last, planning_dumped = time.time(), None, False
    while time.time() - started < seconds and len(rows) < 40:
        await asyncio.sleep(0.5)
        try:
            hand = card = None
            for candidate in await client.root_window.get_windows_with_name("Hand"):
                first = await candidate.get_child_by_name("Card1")
                if first:
                    hand, card = candidate, first
                    break
            row = {"hand": hex(int(await hand.flags())) if hand else None}
            if card is not None:
                base = await card.read_base_address()
                row.update(card1=hex(int(await card.flags())),
                           at1104=hex(await card.read_value_from_offset(1104, Primitive.int64)))
                spells = []
                for offset in range(1000, 1320, 8):
                    pointer = await card.read_typed(base + offset, Primitive.int64)
                    if 0x10000 < pointer < 0x7FFFFFFFFFFF:
                        with contextlib.suppress(Exception):
                            template = await DynamicGraphicalSpell(card.hook_handler, pointer).spell_template()
                            name = await template.name() if template else None
                            if name and len(name) < 60 and name.isprintable():
                                spells.append([offset, name])
                row["spells_at"] = spells[:4]
            planning = await client.root_window.get_windows_with_name("PlanningPhase")
            if planning:
                row["planning"] = hex(int(await planning[0].flags()))
                if not planning_dumped and int(await planning[0].flags()) & 1:
                    planning_dumped = True
                    emit("planning_windows", windows=await window_listing(planning[0]))
            if row != last:
                last = row
                rows.append(dict(row, t=round(time.time() - started, 1)))
        except Exception as exc:
            rows.append({"t": round(time.time() - started, 1), "error": repr(exc)[:80]})


async def window_listing(window, depth=0, out=None):
    """Name, type and flags of everything under a window, two hundred at most."""
    out = [] if out is None else out
    if depth > 12 or len(out) >= 200:
        return out
    with contextlib.suppress(Exception):
        for child in await window.children():
            if len(out) >= 200:
                break
            with contextlib.suppress(Exception):
                out.append([depth, await child.name(), await child.maybe_read_type_name(), hex(int(await child.flags()))])
            await window_listing(child, depth + 1, out)
    return out


async def describe_duel_windows(client):
    """What the window tree holds when no card can be read: where the hand went."""
    from wizwalker.constants import Primitive
    summary = {"root": None, "windows": 0, "card_windows": [], "named": {}}
    try:
        summary["root"] = hex(await client.root_window.read_base_address())
        everything = []
        await mac_adapter._windows_below(client.root_window, lambda w: _always(), everything)
        summary["windows"] = len(everything)
        for window in everything:
            try:
                name = await window.name()
                kind = await window.maybe_read_type_name()
            except Exception:
                continue
            if name in ("Hand", "PlanningPhase", "SpellSelection", "CombatantControl") or kind == "CombatPlanningPhaseWindow":
                summary["named"].setdefault(name, []).append([kind, int(await window.flags())])
            if kind == "SpellCheckBox" and len(summary["card_windows"]) < 10:
                summary["card_windows"].append([name, int(await window.flags()),
                                                hex(await window.read_value_from_offset(1104, Primitive.int64))])
    except Exception as exc:
        summary["error"] = repr(exc)[:160]
    return summary


async def _always():
    return True


async def combat_loop(client):
    while True:
        await asyncio.sleep(1)
        while not (flags["combat"] and await client.in_battle()):
            await asyncio.sleep(1)
        if await client.in_battle():
            logger.debug(f"Client {client.title} in combat, handling combat.")
            before = {"zone": await client.zone_name(), "objective": state.get("quest_objective")}
            with contextlib.suppress(Exception):
                # For a defeat: where the duel was, and whether it was inside and with a team.
                before.update(at=await position_of(client), inside=await inside_reason(client, before["zone"]),
                              teamed=team_instance(before["zone"]))
            emit("combat_start", health=await client.stats.current_hitpoints(), position=str(await client.body.position()))
            battle = make_battle(client)
            report = asyncio.create_task(report_combat_reads(client))
            timeline = asyncio.create_task(card_timeline(client)) if CARD_TIMELINE else None
            try:
                await battle.wait_for_combat()
            finally:
                report.cancel()
                if timeline is not None:
                    timeline.cancel()
            emit("combat_end", health=await client.stats.current_hitpoints())
            with contextlib.suppress(Exception):
                await note_duel_outcome(client, before)


async def dialogue_loop(client):
    while True:
        try:
            if flags["dialogue"] and await is_visible_by_path(client, advance_dialog_path):
                if await is_visible_by_path(client, decline_quest_path) and not flags["sideQuests"]:
                    await client.send_key(key=Keycode.ESC)
                    await asyncio.sleep(0.1)
                    await client.send_key(key=Keycode.ESC)
                else:
                    await client.send_key(key=Keycode.SPACEBAR)
        except (asyncio.CancelledError, KeyboardInterrupt):
            raise
        except Exception:
            await asyncio.sleep(0.5)  # a window read during a zone load; same reason as in_combat_loop
        await asyncio.sleep(0.1)


QUEST_MENU = ["WorldView", "NPCServicesWin"]
# This client's spell trainer names its button ExitButton; Deimos's path ends in Exit.
TRAINER_EXIT = cancel_spell_vendor[:-1] + ["ExitButton"]
SHOP_EXITS = (exit_recipe_shop_path, exit_equipment_shop_path, cancel_spell_vendor, exit_snack_shop_path,
              exit_reagent_shop_path, exit_tc_vendor, potion_exit_path, TRAINER_EXIT)
# Every window the engine knows how to close that can be left open over the world: the shops,
# the spell book (Esc opens it on its settings page; the realm switch and the deck update use
# it), the friends list and the pet level-up boxes (Deimos's paths).
MENU_EXITS = SHOP_EXITS + (close_spellbook_path, close_real_friend_list_button_path, exit_true_friend_window,
                           exit_pet_leveled_up_button_path, exit_won_pet_leveled_up_path,
                           exit_skipped_pet_leveled_up_path)


async def quest_menu_loop(client):
    """Some NPCs open a menu of several quests (Sergeant Muldoon offers three streets).

    Deimos only closes that menu, and only in its multi-client path; solo it waits there
    forever. Here the first option is chosen. If an option opens a shop instead of a
    conversation, the shop is closed with Deimos's own exit paths and that option is not
    chosen again.
    """
    not_quests = set()
    while True:
        await asyncio.sleep(0.5)
        if not flags["dialogue"] or state.get("side_task"):
            continue  # a side task (spell training, deck update) is using the NPC or its menu itself
        try:
            if not await is_visible_by_path(client, QUEST_MENU):
                continue
            menu = await get_window_from_path(client.root_window, QUEST_MENU)
            options = []
            for button in await menu.get_windows_with_name("OptionButton"):
                if await button.is_visible():
                    options.append((button, (await button.maybe_text()).strip()))
            choice = next(((b, t) for b, t in options if t and t not in not_quests), None)
            if choice is None:
                await click_window_by_path(client, cancel_multiple_quest_menu_path, True)
                emit("quest_menu_closed", options=[t for _, t in options])
                await asyncio.sleep(2)
                continue
            emit("quest_menu_choice", chosen=choice[1], options=[t for _, t in options])
            await client.mouse_handler.click_window(choice[0])
            await asyncio.sleep(2)
            if not await is_visible_by_path(client, advance_dialog_path):
                for path in SHOP_EXITS:
                    if await is_visible_by_path(client, path):
                        not_quests.add(choice[1])
                        await exit_menus(client, SHOP_EXITS)
                        emit("quest_menu_option_was_a_shop", option=choice[1])
                        break
        except Exception:
            continue


async def questing_loop(client):
    client.character_level = await client.stats.reference_level()
    while True:
        await asyncio.sleep(1)
        if client.questing_status:
            logger.debug(f"Client {client.title} - Handling questing.")
            questing = Quester(client, [client], None)
            await questing.auto_quest(False, False)


# Which window is what, and which button may be pressed on it, is window_policy.py's: the
# closers below only find windows and carry out its decisions. Every press is logged as
# window_closed with the closer ("by") and the rule that fired.
OWNERS = window_policy.OWNERS


def follow_window_owners(client):
    """The states that hold the game's windows on purpose (window_policy.Owners). Called at each
    session start with that session's client; each hold has a time limit unless noted."""
    OWNERS.follow("side task", lambda: state.get("side_task"), seconds=900)   # spell training, deck, equip
    OWNERS.follow("stuck recovery", lambda: recovery["active"], seconds=900)  # rest and potion trips
    OWNERS.follow("team up", lambda: team_up["waiting"] or bool(team_up["status"]), seconds=1800)
    OWNERS.follow("team up test", lambda: bool(state.get("team_up_test")) and not state["team_up_test"].done())
    OWNERS.follow("world trip", lambda: state.get("world_trip"), seconds=600)   # it uses the Spiral map
    # The player with the game in front and questing off may have opened a menu or a box.
    OWNERS.follow("the player", lambda: client.is_foreground and not flags["questing"],
                  kinds=(window_policy.SHOP, window_policy.REWARD, window_policy.BOX, window_policy.UNKNOWN,
                         window_policy.TUTORIAL))


owners_of = {"client": None}


def ensure_window_owners(client):
    """follow_window_owners once per client (each session has its own)."""
    if owners_of["client"] is not client:
        owners_of["client"] = client
        follow_window_owners(client)


def idle_seconds() -> float:
    return time.time() - state.get("progress_at", time.time())


def note_close(by, window, decision, **details):
    """Log one press with the closer and the rule that fired (window_policy.decide)."""
    name, label = window.buttons[decision.button] if decision.button is not None else ("", "")
    emit("window_closed", by=by, window_kind=decision.kind, rule=decision.rule, window=window.key or window.name,
         button=name, label=label, text=" ".join(window.texts)[:200], **details)


async def press(client, window, decision, by, **details) -> str:
    """Press the button decision names, log it, and return its label (or name)."""
    await client.mouse_handler.click_window(window.handles[decision.button])
    note_close(by, window, decision, **details)
    name, label = window.buttons[decision.button]
    return label or name


async def read_box(client):
    """The message box that is up, as (tree, window_policy.Window), or None."""
    boxes = [box for box in await client.root_window.get_windows_with_name("MessageBoxModalWindow")
             if await box.is_visible()]
    if not boxes:
        return None
    tree = await window_sweep.snapshot(boxes[0], name="MessageBoxModalWindow")
    return tree, window_policy.read_tree(tree, "MessageBoxModalWindow")


box_seen = window_policy.Tracker()   # when each message box (by its text and buttons) was first seen


def box_key(window) -> str:
    return "MessageBoxModalWindow:" + " ".join(window.texts)[:80] + "|" + ",".join(label for _, label in window.buttons)


async def answer_box(client, by, idle=None, first_seen=None, owners=OWNERS):
    """Answer the message box that is up as window_policy decides now. Returns (window, decision,
    pressed label or None), or None when no box is up. A wall in a box also stops questing there.
    owners=None for a caller that answers on purpose (the trip home, the stall doctor): holds are
    for other closers."""
    found = await read_box(client)
    if found is None:
        box_seen.seen(set())
        return None
    tree, window = found
    key = box_key(window)
    box_seen.seen({key})
    await note_dungeon_box(client, window.texts)
    clock = time.time()
    decision = window_policy.decide(window, now=clock, first_seen=box_seen.since(key) if first_seen is None else first_seen,
                                    idle=idle_seconds() if idle is None else idle, owners=owners, popup=True)
    pressed = None
    if decision.action == window_policy.PRESS:
        pressed = await press(client, window, decision, by)
    if decision.kind == window_policy.WALL:
        # The game's own words for an area that wants a membership or crowns: questing ends here.
        await stop_at_membership_wall(client, "message box", text=" ".join(window.texts), button=pressed,
                                      buttons=list(window.buttons))
    elif box_seen.record_due(key, decision, clock):
        record_unknown_window(window, tree, decision, clock - box_seen.since(key, clock))
    return window, decision, pressed


def record_unknown_window(window, tree, decision, seconds):
    """A window no rule answers, up for a minute: its tree goes to the run folder in the fixture
    format (Tests/EngineTests/fixtures/windows), so the next fixture writes itself."""
    record = window_policy.record(window, tree, decision, seconds)
    folder = os.path.join(os.path.dirname(args.stop), "unknown-windows")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", window.key or window.name or "window").strip("-")[:60] or "window"
    path = os.path.join(folder, f"{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{slug}.json")
    with contextlib.suppress(Exception):
        os.makedirs(folder, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(record, f, indent=1)
    emit("window_unknown", window=window.key or window.name, window_kind=decision.kind, seconds=round(seconds),
         texts=list(window.texts[:4]), buttons=list(window.buttons[:8]), file=os.path.basename(path))


TUTORIAL_LOOK_SECONDS = 3     # how often the top windows are looked at for a tutorial, tip or help page
TUTORIAL_SETTLE_SECONDS = 1.5  # after a press, before the window is looked at again
TUTORIAL_FRESH_LOOKS = 10     # every this many looks, every top window is read afresh
tutorial_steps = window_policy.TutorialSteps()
tutorial_seen = window_policy.Tracker()   # when each one was first seen, for the unknown-window record
tutorial_cache = {}                       # top windows read at the last look (not the tutorials)
windows_logged = set()                    # top windows already logged as window_appeared this run


async def _tutorials_now(client, fresh=False):
    """The tutorial, tip and help windows open over the world now, as [(key, tree, Window)].

    Every top window is looked at (window_sweep.look): a tutorial is found by its name or by its
    Next button, not from a list. The tutorials themselves are read afresh at every look, since
    a page turned is the same window saying something else. A top window that is neither the
    normal screen nor known to a rule is logged once when it first appears (window_appeared), so
    a box no closer answers shows up in the log even before it is recorded as unknown."""
    if fresh:
        tutorial_cache.clear()
    looked = await window_sweep.look(client.root_window, tutorial_cache)
    found = []
    for key, tree, window in looked:
        kind = window_policy.classify(window)
        if kind == window_policy.TUTORIAL and not (key.startswith("WorldView/") or window_policy.tutorial_named(window.name)):
            # A page known only by its Next button counts over the world only, never on the
            # login or character screens (their lists have pages of their own).
            kind = window_policy.UNKNOWN
        if kind == window_policy.TUTORIAL:
            tutorial_cache.pop(key, None)
            found.append((key, tree, window))
        if kind in (window_policy.TUTORIAL, window_policy.UNKNOWN) and key not in windows_logged:
            windows_logged.add(key)
            emit("window_appeared", window=key, window_kind=kind, texts=[t[:80] for t in window.texts[:3]],
                 buttons=list(window.buttons[:8]))
    return found


async def _looked_again(client, key):
    """The window at `key` read afresh, or None when it is no longer open."""
    for found_key, _tree, window in await _tutorials_now(client):
        if found_key == key:
            return window
    for found_key, _tree, window in await window_sweep.look(client.root_window):
        if found_key == key:
            return window   # still open, though no longer a tutorial
    return None


async def step_through_tutorials(client, by="tutorial closer", force=False) -> int:
    """Step through every tutorial, tip and help page over the world (window_policy.TUTORIAL):
    Next while each press turns the page, then its Close, Exit or X; SKIP TUTORIAL never. The
    user, 2026-11-29, after a tutorial sat on screen with nothing pressing it: "either hit next and
    then close", for all of them, not that one only.

    Each press is checked with a fresh look (the user's rule: check that every action took): a
    Next that changed nothing counts as missed and the close button is tried after two, a close
    that left the window up is tried three times, and then the window is left alone for an hour
    and the user is told. Not in a duel, a loading screen or a dialogue (their loops click there),
    and not away from the world. Returns how many windows were closed."""
    clock = time.time()
    if state.get("tutorials_busy") or (not force and clock - state.get("tutorials_looked", 0) < TUTORIAL_LOOK_SECONDS):
        return 0   # the loop and the sweep never step through the same window at once
    state["tutorials_looked"] = clock
    looks = state["tutorial_looks"] = state.get("tutorial_looks", 0) + 1
    if away.get("place", "world") != "world" or not await is_free(client):
        return 0
    state["tutorials_busy"] = True
    try:
        ensure_window_owners(client)
        found = await _tutorials_now(client, fresh=force or looks % TUTORIAL_FRESH_LOOKS == 0)
        keys = {key for key, _tree, _window in found}
        tutorial_steps.open_now(keys)
        tutorial_seen.seen(keys, clock)
        closed = 0
        for key, tree, window in found:
            with contextlib.suppress(Exception):
                closed += await _step_through(client, key, tree, window, by)
        return closed
    finally:
        state["tutorials_busy"] = False


async def _step_through(client, key, tree, window, by) -> int:
    """step_through_tutorials for one window; 1 when it was closed."""
    pages = 0
    for _ in range(window_policy.TUTORIAL_PAGES + window_policy.TUTORIAL_CLOSE_TRIES + 4):
        clock = time.time()
        if not tutorial_steps.may_act(key, clock) or not await is_free(client):
            return 0
        decision = window_policy.decide(window, now=clock, first_seen=tutorial_seen.since(key, clock),
                                        idle=idle_seconds(), owners=OWNERS, next_spent=tutorial_steps.next_spent(key))
        if decision.action != window_policy.PRESS:
            if tutorial_seen.record_due(key, decision, clock):
                record_unknown_window(window, tree, decision, clock - tutorial_seen.since(key, clock))
            return 0
        await press(client, window, decision, by)
        await asyncio.sleep(TUTORIAL_SETTLE_SECONDS)
        after = await _looked_again(client, key)
        outcome = window_policy.after_press(window, after)
        verdict = tutorial_steps.note(key, decision.rule, outcome)
        if decision.rule == "tutorial_next" and outcome != "nothing":
            pages += 1
        if verdict == "closed":
            state["changed_at"] = time.time()   # a tutorial out of the way is progress
            emit("tutorial_closed", window=key, by=by, pages=pages, last=decision.rule,
                 text=" ".join(window.texts)[:120])
            return 1
        if verdict == "stuck":
            words = " ".join(window.texts)[:80]
            emit("tutorial_stuck", window=key, by=by, pages=pages, buttons=list(window.buttons[:8]), text=words)
            record_incident("windows", "A tutorial or tip would not close", window=key, text=words,
                            buttons=list(window.buttons[:8]), lines=mac_adapter.last_actions())
            notify(f"A tutorial or tip is on screen that the engine could not close: “{words}”. "
                   "It is left alone for an hour.")
            return 0
        if after is None or window_policy.classify(after) != window_policy.TUTORIAL:
            return 0   # it became something else: the other closers answer it
        if outcome == "nothing" and decision.rule == "tutorial_next":
            emit("tutorial_next_missed", window=key, by=by, misses=tutorial_steps.windows.get(key, {}).get("misses"))
        window = after
    return 0


async def close_social_panels(client):
    """Answer visible endorsement and friend request panels (not message boxes: the post-Team Up
    "endorse a wizard" panel and friend request panels, user 2026-11-23: get them off the screen
    whenever they appear). Panels are found by name (window_policy.SOCIAL_NAME_PARTS)."""
    pending = [(w, 0) for w in await client.root_window.children()]
    while pending:
        window, depth = pending.pop()
        if not await window.is_visible():
            continue
        name = await window.name()
        if window_policy.classify(window_policy.Window(name=name)) == window_policy.SOCIAL:
            tree = await window_sweep.snapshot(window, name=name)
            panel = window_policy.read_tree(tree, name)
            decision = window_policy.decide(panel, owners=OWNERS, idle=idle_seconds(), popup=True)
            if decision.action == window_policy.PRESS:
                await press(client, panel, decision, "social panel")
            elif window_policy.no_rule(decision) and name not in seen_panels:
                seen_panels.add(name)
                record_unknown_window(panel, tree, decision, 0)
            continue
        if depth < 3:
            pending.extend((c, depth + 1) for c in await window.children())


seen_panels = set()


# Deimos's paths (src/paths.py spiral_door_teleport_path, spiral_door_exit_path).
SPIRAL_MAP_GO = ["WorldView", "", "messageBoxBG", "ControlSprite", "teleportButton"]
SPIRAL_MAP_EXIT = ["WorldView", "", "messageBoxBG", "ControlSprite", "cancelButton"]


async def close_spiral_map(client) -> bool:
    """Close the Spiral Map with its Exit button when the engine is the one travelling.

    The engine never uses the Spiral door itself, so the map is never used. On 2026-11-25 it
    was left open with Krokotopia picked after an X at the Spiral door. While the user travels with
    questing off, the map is theirs and is left alone (unless the engine pressed X just now)."""
    if not questing_running() and time.time() - mac_adapter.last_key_at("X") > 15:
        return False
    owner = OWNERS.owner(window_policy.BOX)
    if owner:
        return False   # the trip to the chosen world (world_trip) and side tasks use the map
    if not await is_visible_by_path(client, SPIRAL_MAP_GO):
        return False
    await click_window_by_path(client, SPIRAL_MAP_EXIT)
    emit("window_closed", by="spiral map", window_kind=window_policy.BOX, rule="spiral_map", window="WorldView/messageBoxBG",
         button="cancelButton", label="", text="")
    return True


async def check_membership_wall(client) -> bool:
    """Close the game's pay-to-play window if one is up; True when it was a membership wall,
    which ends questing (worlds.py). Only No Thanks or Cancel is ever pressed on it."""
    wall = await worlds.find_wall(client.root_window)
    if wall is None:
        return False
    hunting = state.get("hunt_task") is not None and not state["hunt_task"].done()
    kind = window_policy.WALL if wall["area"] and not hunting else window_policy.UPSELL
    rule = kind if wall["decline"] is not None else window_policy.NO_SAFE_BUTTON
    if not wall["area"] or hunting:
        # (During the NPC hunt a pay-to-play panel is an NPC's offer, not the quest's way into a
        # paid area: on 2026-11-26 at 15:05Z, Ravenwood's training point buyback NPC put up a
        # crowns panel and the engine stopped as if at a membership wall.)
        # Another offer (energy, castles): closed like any box, at most every half minute.
        if time.time() - state.get("upsell_closed_at", 0) > 30:
            state["upsell_closed_at"] = time.time()
            if wall["decline"] is not None:
                await client.mouse_handler.click_window(wall["decline"])
            emit("window_closed", by="wall check", window_kind=kind, rule=rule, window=wall["panel"],
                 button=wall["decline_name"] or "", label="", text=" ".join(wall["texts"])[:200])
        return False
    if wall["decline"] is not None:
        await client.mouse_handler.click_window(wall["decline"])
        emit("window_closed", by="wall check", window_kind=kind, rule=rule, window=wall["panel"],
             button=wall["decline_name"], label="", text=" ".join(wall["texts"])[:200])
    await stop_at_membership_wall(client, "window", text=" ".join(wall["texts"]), button=wall["decline_name"],
                                  panel=wall["panel"], buttons=wall["buttons"])
    return True


async def stop_at_membership_wall(client, source, text="", button=None, **details):
    """The game wants a membership or crowns for the area the quest leads into: questing stops
    here, nothing is bought, and the user is told where."""
    if state.get("membership_wall"):
        return
    zone, objective = await client.zone_name(), (await read_objective(client) or "")
    place = worlds.wall_place(text) or objective.split("<")[0].strip() or zone
    if flags.get("member") and not state.get("member_mismatch"):
        # The toggle says member, the game says otherwise: the game is right, and the user is told.
        state["member_mismatch"] = True
        emit("member_toggle_mismatch", place=place, source=source)
        notify(f"The game asked for a membership at “{place}” though the Membership toggle is on. "
               "Treating this account as without one until the toggle is turned off and on.")
    with contextlib.suppress(Exception):
        walled_zone = worlds.zone_for_place(display_zones(), worlds.world_of(zone), place)
        if walled_zone:
            WALLED_ZONES.learn(walled_zone, f"a membership wall ({source}) on the way to {place}")
    if questing_running() and flags.get("stayInWorld") and await _side_quest_instead(client, after_wall=True):
        # Side quests in Wizard City (user, 2026-11-26): a side quest that leads behind the
        # paywall (Colossal Trouble -> Colossus Boulevard) is dropped for another one.
        emit("membership_wall_skipped", source=source, zone=zone, objective=objective[:120], place=place,
             closed_with=button, **details)
        return
    state["membership_wall"] = place
    hold_questing("membership_wall", detail=place)   # until the stop below; the switch stays the user's
    emit("membership_wall", source=source, zone=zone, objective=objective[:120], place=place,
         text=worlds.plain(text)[:300], closed_with=button, **details)
    # The user's wording (2026-11-26): "like you have hit a wall ... membership paywall", since
    # they will then either get a membership or start on side quests.
    notify(f"Membership paywall reached at “{place}”. Questing stopped and nothing was bought. "
           "Get a membership or switch to side quests.")
    with contextlib.suppress(Exception):
        # Not left beside the gate among mobs with no engine attached: they pull a wizard
        # who stands still into duels.
        if await is_free(client) and await SprintyClient(client).get_mobs():
            await asyncio.wait_for(go_to_safety(client, await client.stats.current_hitpoints()), 60)
    request_stop(f"membership wall: {place}")


async def popup_loop(client):
    """Answer pop-ups as window_policy.py decides: decline invitations, press a lone OK, accept
    quest offers, close the paywall with No Thanks, Reconnect after "Unable to find your zone".

    A message box is modal: while it is up the game ignores hotkeys and the HUD buttons, so the
    dorm button and the spell book did nothing (2026-11-23, and the Quest Finder's box on
    2026-11-26). A box the policy leaves alone is logged once as window_left_alone.
    """
    reported = None
    ensure_window_owners(client)
    while True:
        await asyncio.sleep(1)
        with contextlib.suppress(Exception):
            await close_social_panels(client)
        with contextlib.suppress(Exception):
            if await close_spiral_map(client):
                if questing_running():
                    await refuse_other_world()
                await asyncio.sleep(2)
                continue
        if questing_running() and flags.get("stayInWorld") and time.time() - state.get("world_checked", 0) >= 5:
            state["world_checked"] = time.time()
            with contextlib.suppress(Exception):
                if await taken_out_of_home_world(client) and await go_back_to_home_world(client):
                    pass   # home first: side quests are wanted in the world he was taken from
                elif await objective_outside_world(client):
                    # The game tracks the main quest again after each side quest; with the
                    # main quest in another world he walked back to the Spiral door every
                    # time (user, 2026-11-26: "switch off the main quest"). Switch at once.
                    emit("objective_outside_world", objective=(await read_objective(client) or "")[:80])
                    await _side_quest_instead(client)
                elif (activity := await tracked_quest_activity(client)) in UNDOABLE_ACTIVITIES:
                    # A fishing, gardening, crafting or pet quest: not something the engine
                    # plays, so it is set aside like a walled one and another is tracked.
                    emit("activity_quest_skipped", activity=activity, objective=(await read_objective(client) or "")[:80])
                    await _side_quest_instead(client, after_wall=True, keep=True,
                                              why=f"it is a {activity} quest, which the engine does not play")
        if time.time() - state.get("wall_checked", 0) >= 2:
            state["wall_checked"] = time.time()
            with contextlib.suppress(Exception):
                if await check_membership_wall(client):
                    continue
        try:
            answered = await answer_box(client, "message box")
            if answered is None:
                reported = None
                continue
            window, decision, pressed = answered
            if pressed:
                reported = None
                await asyncio.sleep(5 if decision.rule == "reconnect" else 1)
            elif decision.action == window_policy.LEAVE and (window.texts, window.buttons) != reported:
                reported = (window.texts, window.buttons)
                emit("window_left_alone", by="message box", window_kind=decision.kind, rule=decision.rule,
                     owner=decision.owner, text=" ".join(window.texts)[:200], buttons=list(window.buttons))
        except Exception:
            continue


async def tutorial_loop(client):
    """Tutorials, tips and help pages, every TUTORIAL_LOOK_SECONDS (step_through_tutorials). A loop
    of its own, so stepping through a long tutorial never keeps popup_loop from a message box."""
    while True:
        await asyncio.sleep(TUTORIAL_LOOK_SECONDS)
        with contextlib.suppress(Exception):
            await step_through_tutorials(client)


LOOPS = (in_combat_loop, combat_loop, dialogue_loop, quest_menu_loop, popup_loop, questing_loop, team_up_button_loop,
         tutorial_loop, dungeon_watch_loop)


async def deck_idle_loop(client):
    """Deck updates while questing is switched off; with questing on, the questing loop runs them."""
    await deck_update.idle_loop(client, questing_running)


LOOPS += (deck_idle_loop,)


async def auto_equip_loop(client):
    """Auto equip while Questing is off. With Questing on it runs between quest steps instead
    (guarded_auto_quest_solo), so a backpack visit and a teleport never overlap."""
    while True:
        await asyncio.sleep(3)
        if not questing_running():
            await auto_equip.step(client)


LOOPS += (auto_equip_loop,)
# Notes each door he walks through, so spell training can find its way to trainers later.
LOOPS += (spell_training.door_watch_loop,)
# Counts the wisps where he arrives, so the mana run knows where to look (places.py).
LOOPS += (wisp_survey_loop,)


def start_loops(client):
    """A new generation of loops (lifecycle.py): from now on only these, and what they start, may act."""
    return lifecycle.spawn_generation((loop.__name__, contained(loop(client))) for loop in LOOPS)


async def restart_loops(client, tasks, why):
    """Stop questing, combat and dialogue wherever each is waiting and start all of them again.
    A loop that will not stop is retired, not left running next to the new ones: Deimos can
    swallow a cancellation, and two questing loops then drove the wizard at once."""
    lifecycle.gate.retire_loops()   # the old loops, and all they started, may no longer act
    stopped = await cancel_all(tasks)
    retired = [task for task in tasks if not task.done()]
    if retired:
        stacks = lifecycle.describe(retired)
        emit("loops_retired", tasks=[task.get_name() for task in retired], stacks=stacks)
        record_incident("engine", "Loops that would not stop were retired", reason=why.get("reason", ""), lines=stacks)
    released = mac_adapter.release_stuck_modifiers(False, background_seconds=0.0)
    recovery.update(active=False, left_the_street=False)
    closed = None
    with contextlib.suppress(Exception):
        # A shop left open keeps the wizard "not free", and every loop then waits on it.
        closed = [path[-1] for path in MENU_EXITS if await is_visible_by_path(client, path)]
        if closed:
            await asyncio.wait_for(exit_menus(client, MENU_EXITS), 15)
    if why.get("attempt") == 2 and not (await read_objective(client) or "").lower().startswith(phrases.COLLECT + " "):
        # (not on a collect quest: those have no arrow to lead him back from the dorm)
        state["reset_position"] = True  # same objective twice: start from the dorm instead of from here
    apply_questing(client)
    client.combat_status = flags["combat"]
    emit("loops_restarted", every_loop_stopped=stopped, closed_windows=closed, leftovers=len(lifecycle.leftovers()),
         released_keys=[hex(k) for k in released], **why)
    return start_loops(client)


STALL_LOOK_MOST = 5.0   # the most one look at the stall clocks counts as paused (the watch looks every second or so)


def pause_quest_clocks(keys, gap, clock):
    """Move these clocks on by `gap` seconds, so that time does not count, without starting them over."""
    for key in keys:
        state[key] = min(clock, state.get(key, clock) + gap)


async def watch_for_stall(client, now):
    """Decide whether the wizard is stuck and ask the session to restart the loops."""
    if "read_error" in now:
        return
    clock = time.time()
    looked, state["stall_looked_at"] = state.get("stall_looked_at", clock), clock
    gap = max(0.0, min(clock - looked, STALL_LOOK_MOST))   # since the last look, at most a few seconds
    if team_up["waiting"]:  # standing still at the sigil for the Team Up wait (7 minutes) is expected
        state["progress_at"] = state["quest_progress_at"] = state["objective_since"] = clock
        return
    if last_resort_running():   # the last ways out are under way: no second recovery beside them
        # Paused, not started over: on 2026-11-28 six of them on one collect step started the
        # quest clocks over each time, and 27 minutes without progress were never a stall.
        state["progress_at"] = clock
        pause_quest_clocks(("quest_progress_at", "objective_since"), gap, clock)
        return
    place = await client.body.position()
    round_number = None
    if now.get("battle"):
        with contextlib.suppress(Exception):
            round_number = await client.duel.round_num()
    mark = (now.get("zone"), now.get("objective"), now.get("battle"), now.get("health"), round_number,
            recovery["active"], round(place.x / 50), round(place.y / 50), tuple(sorted(flags.items())), quest_holds.names())
    if mark != state.get("progress_mark"):
        state["progress_mark"] = mark
        state["progress_at"] = state["changed_at"] = clock
        quest_holds.progress(clock)   # a hold's limit counts time with no progress
        if stuck["text"] and not stuck["failed"] and clock - stuck["at"] > STUCK_SHOWN_SECONDS:
            stuck["text"] = None
    objective = now.get("objective") or state.get("quest_objective")  # the tracker reads empty while a zone loads
    if objective != state.get("quest_objective") or not flags["questing"]:
        state["objective_since"] = clock  # fights and healing do not reset this one
    if objective != state.get("quest_objective"):
        stuck["game_restarts"] = 0
        stuck.update(text=None, failed=False, count=0)
    if objective != state.get("quest_objective") or not flags["questing"]:
        state["quest_objective"] = objective
        state["quest_progress_at"] = clock
    elif now.get("battle") or recovery["active"]:
        # A duel or a trip to heal pauses the circling clock; it no longer starts it over, nor the
        # count of stalls. On 2026-11-28 duels every few minutes on "Collect Dirt Mound in
        # Cyclops Lane" kept doing both, so the step was never flagged, let alone dropped.
        pause_quest_clocks(("quest_progress_at",), gap, clock)
    # Watched whenever the user's switch is on, paused or not (holds.py): with the engine's
    # pauses written into the switch, a hunt that hung was never noticed.
    watching = flags["questing"] or (now.get("battle") and flags["combat"])
    if not watching:
        state["progress_at"] = state["quest_progress_at"] = state["objective_since"] = clock
        return
    late = quest_holds.overdue(clock)
    stuck_home = stuck_policy.home_exit_reason(state.get("home_exit_fails", 0))
    if quest_holds and not late and not stuck_home:
        # A pause within its limit is expected (the hunt between rounds, a trip to another
        # world): its limit is the watch meanwhile, and the quest clocks start when it ends.
        state["progress_at"] = state["quest_progress_at"] = state["objective_since"] = clock
        return
    idle = clock - state.setdefault("progress_at", clock)
    circling = clock - state.setdefault("quest_progress_at", clock)
    looping = clock - state.setdefault("objective_since", clock)
    reason = stuck_home or (holds.overdue_reason(late, clock) if late
                            else stuck_policy.stuck_reason(idle, circling, looping, flags["questing"]))
    if reason is None:
        return
    if stuck_home:
        state["home_exit_fails"] = 0   # counted afresh for the next stall
    if late:
        # Past its limit: the pause is ended (its task stopped), and the stall is handled below
        # like any other: incident, diagnosis, the way out that fits, restarted loops.
        await end_overdue_holds(late, reason)
    # The fight loop's own tally on the objective (from when a fight started "count" over).
    if reason.endswith("fights included") and objective == stuck["objective"]:
        stuck["count"] = max(stuck["count"], stuck.get("loop_count", 0))
    stuck["count"] = stuck["count"] + 1 if objective == stuck["objective"] else 1
    stuck["loop_count"] = stuck["count"] if reason.endswith("fights included") else stuck.get("loop_count", 0)
    failed = stuck["count"] > STUCK_RESTARTS_BEFORE_FAILED
    was_failed = stuck["failed"]
    stuck.update(objective=objective, at=clock, failed=failed,
                 text="Still stuck after several restarts. He may need a hand." if failed
                 else "Stuck, restarting questing, combat and dialogue")
    state["progress_at"] = state["quest_progress_at"] = state["objective_since"] = clock
    # What stopped him, before anything is restarted (stuck_doctor.py; user, 2026-11-26: "figure
    # out if he gets stuck what happened" "and how he can get back").
    diagnosis = {"cause": "unknown", "action": "restart_loops", "words": reason}
    facts = {}
    with contextlib.suppress(Exception):
        facts = await asyncio.wait_for(stall_facts(client, now, reason, stuck["count"]), 10)
        diagnosis = stuck_doctor.diagnose(facts)
    emit("stuck_diagnosed", cause=diagnosis["cause"], action=diagnosis["action"], words=diagnosis["words"],
         stalls=stuck["count"], zone=now.get("zone"), objective=(objective or "")[:100])
    record_incident("stuck", "Stuck: " + diagnosis["words"], cause=diagnosis["cause"], action=diagnosis["action"],
                    reason=reason, stalls=stuck["count"], zone=now.get("zone") or "", objective=(objective or "")[:120],
                    **{k: facts[k] for k in FACTS_LOGGED if k in facts}, lines=mac_adapter.last_actions())
    action = stuck_policy.escalation(stuck["count"], flags["restartFrozenGame"] and bool(state.get("autoLogin")),
                                     stuck["game_restarts"])
    if action == "restart_game" and await kept_in_dungeon(client, "game restart", now.get("zone")):
        action = "give_up"   # a restart of the game leaves the dungeon: the loops restart and the user is told
    if action == "restart_game":
        # Restarting questing, combat and dialogue did not help, so the game itself is closed
        # and automatic login starts it again (the user's "Restart the game" setting).
        stuck["game_restarts"] += 1
        stuck.update(count=0, failed=False, loop_count=0, text="Stuck, restarting the game")
        ended = False
        with contextlib.suppress(Exception):
            ended = screen_watch.terminate_client(client.window_handle)
        emit("stuck_game_restarted", reason=reason, ok=ended, game_restarts=stuck["game_restarts"],
             zone=now.get("zone"), objective=now.get("objective"))
        where = (objective or "").split("<")[0].strip() or "his current objective"
        notify(f"Your wizard stayed stuck on \u201c{where}\u201d after {STUCK_RESTARTS_BEFORE_FAILED} restarts, so the game is being restarted."
               if ended else "Your wizard is stuck and the game could not be restarted. He may need a hand.")
        return
    state["restart_loops"] = {"reason": reason, "attempt": stuck["count"], "seconds": round(max(idle, circling, looping))}
    where = (objective or "").split("<")[0].strip() or "his current objective"
    if failed and not was_failed:
        notify(f"Your wizard is still stuck on \u201c{where}\u201d after {STUCK_RESTARTS_BEFORE_FAILED} restarts "
               f"({diagnosis['words']}). He may need a hand.")
    elif not failed:
        notify(f"Your wizard got stuck on \u201c{where}\u201d: {diagnosis['words']}.")
    emit("stalled", zone=now.get("zone"), objective=now.get("objective"), battle=now.get("battle"),
         failed=failed, **state["restart_loops"])
    if diagnosis["action"] != "restart_loops" and not now.get("battle") and not state.get("doctor_task"):
        # The way out that fits the cause, once the loops have restarted. (Side questing's
        # "switch side quests if it cannot progress" is one of them: a side quest step that
        # stalls twice is dropped for another.)
        state["doctor_task"] = lifecycle.spawn(contained(doctor_action(client, diagnosis, objective)), name="stuck doctor",
                                               session_level=True)


async def end_overdue_holds(late, reason):
    """Stop the task behind each hold past its limit and take the hold off. The task is
    retired first (lifecycle.py), so even one that swallows the cancel can no longer move
    the wizard once questing goes on."""
    for hold in late:
        stopped = True
        if hold.task is not None and not hold.task.done():
            lifecycle.retire(hold.task)
            stopped = await cancel_all([hold.task], patience=10)
        release_questing(hold, why="past its limit")
        # The stall below writes the incident (its reason names the pause).
        emit("questing_hold_overdue", hold=hold.name, reason=hold.reason, seconds=round(time.time() - hold.since),
             limit=hold.limit, task_stopped=stopped, stall=reason)


STALLS_BEFORE_NEW_SIDE_QUEST = 2
# What the incident log keeps of a stall's facts (stuck_doctor.py), besides the last actions.
FACTS_LOGGED = ("world", "home_world", "goal_worlds", "goal_zones", "mainline", "activity", "box_text", "box_buttons",
                "windows", "loading", "dialogue", "dead_end", "finder_empty", "place_unknown", "stay_in_world")


async def read_message_box(client):
    """(text, [(window, label)]) of the message box that is up, or ("", [])."""
    found = await read_box(client)
    if found is None:
        return "", []
    _tree, window = found
    return " ".join(window.texts), [(handle, label or name) for handle, (name, label) in zip(window.handles, window.buttons)]


async def tracked_quest_facts(client) -> dict:
    """The tracked quest's mainline flag and the zones of its open goals (quest data)."""
    out = {}
    with contextlib.suppress(Exception):
        registry = await client.character_registry()
        quest = (await (await client.quest_manager()).quest_data()).get(await registry.active_quest_id())
        if quest is not None:
            with contextlib.suppress(Exception):
                out["mainline"] = bool(await quest.mainline())
            zones = []
            for goal in (await quest.goal_data()).values():
                with contextlib.suppress(Exception):
                    if not await goal.goal_status():
                        zone = await goal.goal_destination_zone()
                        if zone:
                            zones.append(zone)
            out["goal_zones"] = zones
            out["goal_worlds"] = sorted({worlds.world_of(z) for z in zones if worlds.world_of(z)})
    return out


async def stall_facts(client, now, reason, stalls) -> dict:
    """What the game shows at a stall, for stuck_doctor.diagnose and the incident log."""
    zone = now.get("zone") or await client.zone_name() or ""
    objective = now.get("objective") or state.get("quest_objective") or ""
    facts = {"zone": zone, "world": worlds.world_of(zone), "home_world": home_world_name(),
             "stay_in_world": bool(flags.get("stayInWorld")), "questing": bool(flags["questing"] or state.get("hunt_task")),
             "battle": bool(now.get("battle")), "objective": objective, "reason": reason, "stalls": stalls}
    with contextlib.suppress(Exception):
        facts["loading"] = bool(await client.is_loading())
    with contextlib.suppress(Exception):
        facts["dialogue"] = bool(await is_visible_by_path(client, advance_dialog_path))
    with contextlib.suppress(Exception):
        facts.update(await tracked_quest_facts(client))
    with contextlib.suppress(Exception):
        facts["activity"] = await tracked_quest_activity(client)
    with contextlib.suppress(Exception):
        text, buttons = await read_message_box(client)
        if text or buttons:
            facts["box_text"], facts["box_buttons"] = text[:200], [label for _window, label in buttons]
    with contextlib.suppress(Exception):
        facts["windows"] = [w["name"] for w in await window_sweep.open_windows(client.root_window)]
    target = arrowless_target(objective)
    facts["dead_end"] = bool(target and target in finder_dead_ends())
    facts["finder_empty"] = time.time() - state.get("finder_empty_at", 0) < 600
    unknown = state.get("travel_unknown") or {}
    if unknown.get("place") and time.time() - unknown.get("at", 0) < 900 and unknown["place"] in step_key(objective):
        facts["place_unknown"] = unknown["place"]
    return facts


async def doctor_action(client, diagnosis, objective):
    """Carry out stuck_doctor's way out, after the loops have restarted."""
    try:
        await asyncio.sleep(3)
        action = diagnosis["action"]
        emit("stuck_action", action=action, cause=diagnosis["cause"])
        if action in ("close_box", "accept_quest", "decline_box"):
            # The box has been up for a whole stall, so it no longer lingers: the policy's
            # answer now (a lone OK, a quest's Accept, or a No/Cancel kind of button).
            await answer_box(client, "stall doctor", idle=window_policy.SWEEP_IDLE_SECONDS,
                             first_seen=time.time() - window_policy.LINGER_SECONDS, owners=None)
        elif action == "report_box":
            notify("A message box is waiting for an answer the engine does not give: "
                   f"\u201c{(diagnosis.get('words') or '')[:120]}\u201d. He may need a hand.")
        elif action == "close_windows":
            if await menu_left_open(client):
                await close_open_windows(client)
        elif action == "go_home":
            state["home_return_tried"] = 0
            await go_back_to_home_world(client)
        elif action == "switch_side_quest":
            await _switch_after_stall(client, objective)
        elif action == "find_quest":
            state["side_quest_tried"] = 0
            await _side_quest_instead(client, after_wall=True, why="no quest was tracked")
        elif action == "reset_position":
            state["reset_position"] = True
    finally:
        state["doctor_task"] = None


GIVEN_UP = LEARNED.handle("given-up-steps")


def step_key(objective) -> str:
    """An objective without its layout tags, for comparing."""
    return (objective or "").split("<")[0].strip().lower()


def given_up_steps() -> list:
    """Side quest steps dropped after stalls. The hunt counted the one just dropped as a new
    quest when the game tracked it again (2026-11-26 10:17Z, "Read The History of Magic")."""
    return _load_json(GIVEN_UP, [])


async def _switch_after_stall(client, objective):
    try:
        await asyncio.sleep(3)   # the loops restart first
        emit("side_quest_given_up", objective=(objective or "")[:100], stalls=stuck["count"])
        GIVEN_UP.learn(step_key(objective), f"stalled {stuck['count']} times")
        target = arrowless_target(objective or "")
        if target:   # if the Quest Finder sent him here, it is a dead end too
            FINDER_DEAD_ENDS.learn(target, "a step that led to them stalled")
        if await _side_quest_instead(client, after_wall=True, why=f"its step stalled {stuck['count']} times"):
            stuck.update(count=0, failed=False, loop_count=0)
    finally:
        state["side_quest_after_stall"] = None


async def read_objective(client):
    with contextlib.suppress(Exception):
        window = await get_window_from_path(client.root_window, quest_name_path)
        if window:
            return (await window.maybe_text()).replace("<center>", "").replace("</center>", "").strip()
    return None


async def watchdog(client):
    last = {}
    first_objective = None
    deadline = time.time() + args.max_minutes * 60 if args.max_minutes > 0 else float("inf")
    while state["stop"] is None:
        if os.path.exists(args.stop):
            request_stop("stop file")
            break
        read_control(client)
        with contextlib.suppress(Exception):
            await world_state.sample(client)  # scenes, popups, dialogue: for the waits before teleports and side tasks
        released = mac_adapter.release_stuck_modifiers(client.is_foreground)
        if released:
            emit("released_stuck_modifiers", keys=[hex(k) for k in released])
        if time.time() - state.get("underground_checked", 0) > 3:
            state["underground_checked"] = time.time()
            with contextlib.suppress(Exception):
                # Not while a side task is placing the wizard: inside the Fire school the zone's
                # navigation points sit 450 units above the floor, so the wizard standing at
                # the door read as "under the map", was lifted out of the room, and the trip
                # to the professor and this rescue then moved him against each other (2026-11-24).
                if await is_free(client) and not state.get("side_task") and not last_resort_running():
                    lifted = await mac_adapter.rescue_if_underground(client)
                    if lifted is not None:
                        emit("lifted_from_under_the_map", to_height=round(lifted.z, 1))
                    elif await mac_adapter.off_the_map(client) and time.time() - state.get("off_map_rescue", 0) > 60:
                        # Off the edge of the map: no teleport works from there, the game's own
                        # dorm teleport does (its Go To Hub outside Wizard City).
                        state["off_map_rescue"] = time.time()
                        emit("off_the_map", zone=await client.zone_name(), at=str(await client.body.position()))
                        await go_to_safety(client, await client.stats.current_hitpoints(), from_the_hub_too=True)
        if time.time() > deadline:
            request_stop("time limit")
            break
        try:
            now = {
                "zone": await client.zone_name(),
                "objective": await read_objective(client),
                "battle": await client.in_battle(),
                "health": await client.stats.current_hitpoints(),
            }
        except Exception as exc:
            now = {"read_error": repr(exc)[:120]}
        # No world stops questing (the user, 2026-11-26: "just keep going until he hits a
        # membership wall"). A new world is only written down.
        world = worlds.world_of(now.get("zone"))
        if world and world != state.get("world"):
            if state.get("world"):
                emit("world_changed", before=state["world"], after=world, zone=now["zone"])
            with contextlib.suppress(Exception):
                note_world(state.get("world"), world)
            state["world"] = world
        if "read_error" not in now:
            with contextlib.suppress(Exception):
                write_status(zone=now["zone"], objective=now["objective"], battle=now["battle"], health=now["health"],
                             maxHealth=await client.stats.max_hitpoints(), mana=await client.stats.current_mana(),
                             level=await client.stats.reference_level())
        if now.get("objective"):
            first_objective = first_objective or now["objective"]
            if args.until_objective_changes and now["objective"] != first_objective and now["objective"].split("(")[0] != first_objective.split("(")[0]:
                hold_questing("objective_changed")
                emit("objective_changed", before=first_objective, after=now["objective"])
                request_stop("objective changed")
        where = "world"
        with contextlib.suppress(Exception):
            where = await check_where_he_is(client, now)
        if where in ("character", "login"):
            # Not in the world: the stall clocks would only restart loops that have nothing to do.
            state["progress_at"] = state["quest_progress_at"] = state["objective_since"] = time.time()
        else:
            with contextlib.suppress(Exception):
                await watch_for_stall(client, now)
            with contextlib.suppress(Exception):
                await check_stranded(client)
        with contextlib.suppress(Exception):
            await act_on_screen(client)
        changed = {k: v for k, v in now.items() if last.get(k) != v}
        if changed:
            emit("state", foreground=client.is_foreground, **changed)
            last = now
        await asyncio.sleep(0.5)


screen = screen_watch.Watch()
login = {"credentials": None}  # kept in memory only, for logging in again after a kick to the login screen
away = {"place": "world", "since": 0.0, "attempts": 0, "last": 0.0, "checked": 0.0, "windows": []}


sweep = window_policy.Tracker()
sweep_cache = {}          # top windows read at the last look (window_sweep.look)
SWEEP_LOOK_SECONDS = 15   # how often every top window is looked at while he makes progress


async def menu_left_open(client):
    """What is left open over the world while nothing holds it (window_policy.Owners), or None.

    First the windows the engine knows by path (MENU_EXITS), then a shopGUI window (the bank),
    then every other top window, which window_policy.decide judges: a menu or unknown window
    with a safe close button counts once he has made no progress for 30 s (on 2026-11-26 the bank
    sat open and nothing knew it). Every top window is looked at at least every 15 s, so one that
    no rule answers is recorded after a minute (record_unknown_window)."""
    ensure_window_owners(client)
    owner = OWNERS.owner(window_policy.SHOP)
    for name, seconds in OWNERS.take_overdue():
        emit("window_hold_expired", owner=name, seconds=seconds)
    if owner or not await is_free(client):
        away["windows"] = []
        return None
    for path in MENU_EXITS:
        if await is_visible_by_path(client, path):
            away["windows"] = []
            return path[-2] or path[-1]
    if await shop_window_exit(client):
        away["windows"] = []
        return "shopGUI"
    clock, idle = time.time(), idle_seconds()
    if idle < window_policy.SWEEP_IDLE_SECONDS and clock - state.get("sweep_looked", 0) < SWEEP_LOOK_SECONDS:
        return None if not away["windows"] else away.get("menu")
    state["sweep_looked"] = clock
    if idle >= window_policy.SWEEP_IDLE_SECONDS:
        sweep_cache.clear()   # he is not getting anywhere: read every window afresh before closing any
    looked = await window_sweep.look(client.root_window, sweep_cache)
    open_for = sweep.seen({key for key, _tree, _window in looked}, clock)
    candidates = []
    for key, tree, window in looked:
        if key == "MessageBoxModalWindow":
            continue   # popup_loop answers message boxes every second (answer_box)
        decision = window_policy.decide(window, now=clock, first_seen=sweep.since(key, clock), idle=idle, owners=OWNERS)
        if decision.kind in (window_policy.WALL, window_policy.UPSELL):
            continue   # check_membership_wall answers these, and stops questing at a wall
        if decision.kind == window_policy.TUTORIAL:
            continue   # step_through_tutorials steps through these, and checks each press
        if decision.action == window_policy.PRESS and sweep.may_press(key, clock):
            candidates.append({"key": key, "window": window, "decision": decision})
        elif sweep.record_due(key, decision, clock):
            record_unknown_window(window, tree, decision, open_for.get(key, 0))
    away["windows"] = candidates
    away["menu"] = f"{candidates[0]['key']} ({round(open_for.get(candidates[0]['key'], 0))} s)" if candidates else None
    return away["menu"]


async def close_open_windows(client):
    """Close what menu_left_open found: the known exits, a shopGUI window's exit (the bank), then
    each swept window's button as window_policy decides on a fresh read."""
    sweep_cache.clear()
    state["sweep_looked"] = 0
    await menu_left_open(client)   # the windows read again now, not as they were at the last look
    await asyncio.wait_for(exit_menus(client, MENU_EXITS), 15)
    exit_button = await shop_window_exit(client)
    if exit_button is not None:
        await client.mouse_handler.click_window(exit_button)
        emit("window_closed", by="sweep", window_kind=window_policy.SHOP, rule="left_open", window="WorldView/shopGUI",
             button="exit", label="", text="")
    for found in away.get("windows") or []:
        with contextlib.suppress(Exception):
            await press(client, found["window"], found["decision"], "sweep")
        if sweep.press(found["key"]):
            emit("window_left_alone", by="sweep", window_kind=found["decision"].kind, rule="three_presses",
                 window=found["key"], text=" ".join(found["window"].texts)[:200])
        await asyncio.sleep(0.5)
    away["windows"], away["menu"] = [], None
    with contextlib.suppress(Exception):
        await step_through_tutorials(client, by="sweep", force=True)


# The bank (and other "shopGUI" windows) keep their exit button at different depths. On
# 2026-11-26 walking through the dorm bumped into the bank chest and opened it; nothing closed
# it, and questing waited behind it until the user noticed.
SHOP_GUI = ["WorldView", "shopGUI"]


async def shop_window_exit(client):
    """The visible button that closes an open shopGUI window (the bank's included), or None."""
    shop = await get_window_from_path(client.root_window, SHOP_GUI)
    if not shop or not await shop.is_visible():
        return None
    window = window_policy.read_tree(await window_sweep.snapshot(shop, name="shopGUI"), "WorldView/shopGUI")
    choice = window_policy.pick_button(window.buttons)
    return window.handles[choice] if choice is not None else None


async def check_where_he_is(client, now):
    """Every few seconds: is he in the world? If the game left him at the character screen, the
    login screen, a menu or unreadable, act on it (idle_policy.py). Returns the place."""
    clock = time.time()
    if clock - away["checked"] < 3:
        return away["place"]
    away["checked"] = clock
    play = login_box = False
    menu = None
    with contextlib.suppress(Exception):
        play = await is_visible_by_path(client, play_button_path)
    if not play:
        with contextlib.suppress(Exception):
            login_box = await autologin._visible_named(client, "loginName") is not None
    readable = "read_error" not in now
    if not (play or login_box) and readable:
        with contextlib.suppress(Exception):
            menu = await menu_left_open(client)
    where = idle_policy.place(play, login_box, menu is not None, readable)
    if where != away["place"]:
        was = away["place"]
        away.update(place=where, since=clock, attempts=0, last=0.0)
        emit("place_changed", place=where, was=was, menu=menu)
        if where == "world" and was in ("character", "login"):
            # Back in the world after the game sent him out of it: the loops start over.
            state["restart_loops"] = {"reason": f"back in the world after the {was} screen"}
        return where
    auto = bool(login["credentials"])
    action = idle_policy.next_step(where, clock - away["since"], away["attempts"], clock - away["last"], auto,
                                   flags["restartFrozenGame"] and auto)
    if action is None:
        return where
    away["attempts"] += 1
    away["last"] = clock
    seconds = round(clock - away["since"])
    emit("out_of_world_action", place=where, action=action, seconds=seconds, attempt=away["attempts"],
         menu=menu)
    if action == "press_play":
        # 2026-11-25 23:29Z: after "Unable to find your zone on server" the Reconnect button led
        # to the character screen, and he sat there with every loop waiting (found by the user).
        if away["attempts"] == 1:
            notify("Your wizard was sent back to the character screen. Pressing Play.")
        emit("pressing_play", again=True, waited=seconds)
        await click_window_by_path(client, play_button_path, True)
    elif action == "close_menus":
        if away["attempts"] == 1:
            notify(f"A window was left open over the game ({menu}). Closing it.")
        await close_open_windows(client)
    elif action == "relogin":
        notify("The game went back to the login screen. Logging in again.")
        ok = False
        with contextlib.suppress(Exception):
            ok = await autologin.fill_login(client, login["credentials"], emit, lambda: os.path.exists(args.stop), timeout=15)
        if not ok:
            # The relaunch logs in from scratch.
            emit("relogin_failed_restarting_game", ok=screen_watch.terminate_client(client.window_handle))
    elif action == "restart_game":
        ended = screen_watch.terminate_client(client.window_handle)
        emit("out_of_world_game_restarted", place=where, ok=ended)
        notify(("Your wizard was stuck at the character screen" if where == "character"
                else "The game stopped answering") + (", so the game is being restarted." if ended
                                                      else " and the game could not be restarted. He may need a hand."))
    elif action == "tell_user":
        notify({"character": "Your wizard is at the character screen and Play did not get him in. He may need a hand.",
                "login": "The game is at the login screen. Log in (or turn on automatic login) so the engine can carry on.",
                "unreadable": "The engine cannot read the game any more. It may need restarting."}[where])
    return where


async def act_on_screen(client):
    """Follow up on what the app's screen watchdog saw. See screen_watch.py."""
    report = screen_watch.read_report(args.screen_report)
    if report is None or state["phase"] != "running":
        return
    clock = time.time()
    # Team Up windows (its queue has a Cancel button) and whatever a feature holds are left to
    # them: window_policy's kinds and holds, as for every other closer.
    ensure_window_owners(client)
    closed = await screen_watch.handle_popup(client, report, screen, emit, notify, now=clock, idle=idle_seconds(),
                                             owners=OWNERS)
    if closed:
        state["changed_at"] = clock  # a cleared pop-up is progress
        seen = (report.get("popup") or {}).get("text") or ""
        if worlds.is_wall_text(seen):
            # The screen watchdog read the membership wall ("upsell") and closed it first.
            await stop_at_membership_wall(client, "screen", text=seen, button=closed)
    idle = clock - state.get("changed_at", clock)
    verdict = screen.freeze_verdict(report, idle, flags["restartFrozenGame"] and bool(state.get("autoLogin")))
    if verdict is None:
        return
    frozen = round(float(report.get("frozenSeconds") or 0))
    emit("screen_" + verdict, frozen_seconds=frozen, engine_idle_seconds=round(idle))
    if verdict == "notice":
        notify(f"The game screen has not changed for {frozen} seconds. It may have frozen.")
    elif verdict == "restart":
        ended = screen_watch.terminate_client(client.window_handle)
        emit("frozen_client_closed", ok=ended)
        notify("The game froze for 3 minutes, so it was closed and is being started again." if ended
               else "The game looks frozen and could not be closed. It may need a hand.")


async def sweep_crash_dialogs():
    """For the engine's whole life: close Wine's crash box for the game whenever it shows."""
    while True:
        with contextlib.suppress(Exception):
            screen_watch.close_crash_dialogs(emit)
        await asyncio.sleep(5)


WALLED_QUESTS = LEARNED.handle("walled-side-quests")


def walled_quests() -> list:
    """Side quests not to track: the ones the Quest Helper will not follow or that tracking does
    not change (kept until the verdict expires, state_store.py), and the ones dropped in this run
    while the same world is chosen (dropped_quests).

    Until 2026-11-28 every drop was kept: a side quest dropped after a stall, at the paywall or
    because its step led out of the world was never tracked again, and 17 of the user's Wizard
    City quests sat behind the Quest Finder ("I have a bunch of wcity quests but it chose the
    quest finder instead"). The user's rule: skip other-world quests only while a world is
    chosen, and do not make paywall skips permanent either.

    With the Membership toggle on, a quest set aside for the paywall counts again (user,
    2026-11-29: "im gonna get a membership"): the game lets a member in, unless it showed a
    wall anyway (member_mismatch)."""
    member = flags.get("member") and not state.get("member_mismatch")
    kept = [name for name, why in WALLED_QUESTS.reasons().items() if not (member and paywall_reason(why))]
    return kept + [name for name in dropped_quests() if name not in kept]


def paywall_reason(why) -> bool:
    """True for a quest set aside because it led to the membership wall."""
    return "membership" in (why or "").lower() or "paywall" in (why or "").lower()


def dropped_quests() -> list:
    """Side quests dropped in this run while the world chosen now was chosen."""
    world = chosen_world_label() or ""
    return [name for name, where in state.get("dropped_quests", {}).items() if where == world]


def drop_quest(name, why):
    """Pass over a side quest for the rest of this run, in the world chosen now."""
    state.setdefault("dropped_quests", {})[name] = chosen_world_label() or ""
    emit("side_quest_dropped", quest=name, why=why, world=chosen_world_label() or "the world he is in")


HOME_WORLD = LEARNED.handle("home-world")
WORLD_LIST = os.path.join(os.path.dirname(args.stop), "worlds.json")
# The worlds offered in the app's world list, in the game's own story order (OrderedWorlds.lang):
# the first story arc's five for now (user, 2026-11-26: "for now just focus on everything act 1").
FIRST_ARC_WORLDS = 5


def world_list() -> list:
    """[(key, name)] of the worlds side questing can be pointed at: the game's ordered worlds
    (Root.wad's OrderedWorlds.lang and WorldNames.lang) that the navigator has a Spiral door
    for, first arc only."""
    if "world_list" not in state:
        found = []
        with contextlib.suppress(Exception):
            doors = worlds.spiral_door_zones(navigator_data("uniqueObjectLocations.txt"))
            found = worlds.ordered_worlds(zone_volumes.lang_table("OrderedWorlds"), zone_volumes.lang_table("WorldNames"),
                                          set(doors))[:FIRST_ARC_WORLDS]
        state["world_list"] = found
    return state["world_list"]


def world_keys() -> list:
    return [key for key, _name in world_list()]


def write_world_list():
    """run/worlds.json, for the app's world menu next to "Side quests in this world only"."""
    with contextlib.suppress(Exception):
        tmp = WORLD_LIST + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"worlds": [{"key": key, "name": name} for key, name in world_list()]}, f)
        os.replace(tmp, WORLD_LIST)


def chosen_world() -> str:
    """The world picked in the app's menu ("" for the world he is in)."""
    return settings.get("stayWorld") or ""


def staying_in_world() -> bool:
    """Side quests in this world only, with the engine in charge of where he goes (questing,
    the hunt for new quests or a trip to the chosen world, which turn questing off while they run)."""
    return bool(flags.get("stayInWorld") and (flags["questing"] or state.get("hunt_task") or state.get("world_trip")))


def home_world_name() -> str:
    """The world side questing belongs in: the one chosen in the app, else the one a dialogue
    took him out of (home_world.py), else "" (wherever he is)."""
    return chosen_world() or (home_world.load(HOME_WORLD) or {}).get("home", "")


def world_words(world) -> str:
    """"Wizard City" for "WizardCity": the game's own name when it has one."""
    shown = dict(world_list()).get(world) if world else None
    return shown or quest_book.world_from_zone((world or "") + "/").title() or "another world"


def chosen_world_label():
    """The chosen world as the quest book writes it ("krokotopia"), or None for the book's own."""
    return world_words(chosen_world()).lower() if chosen_world() else None


def note_world(before, after):
    """Keep the pull record (home_world.py) with each new world the main loop sees."""
    record = home_world.load(HOME_WORLD)
    if chosen_world():
        new = None   # a chosen world is home whatever took him where
    elif before is None:
        new = home_world.at_start(record, after)
    elif staying_in_world():
        new = home_world.after_change(record, before, after)
    else:
        new = None   # the player, or the main quest across worlds, chose this one
    if new == record:
        return
    home_world.save(HOME_WORLD, new)
    if new:
        emit("taken_out_of_home_world", home=new["home"], into=new["into"])
    else:
        emit("home_world_record_cleared", home=record["home"], world=after)


async def close_info_box(client) -> str:
    """Answer the message box that is up as window_policy decides (the game ignores the dorm
    button while one is up). Returns its text when a button was pressed, else ""."""
    answered = await answer_box(client, "trip home", owners=None)
    if not answered or not answered[2]:
        return ""
    await asyncio.sleep(1)
    return " ".join(answered[0].texts) or "a message box"


async def taken_out_of_home_world(client) -> bool:
    """True when side questing belongs in another world than the one he is in."""
    if not staying_in_world():
        return False
    world = worlds.world_of(await client.zone_name() or "")
    if not world:
        return False   # loading: not judged
    if chosen_world():
        return world != chosen_world()
    return home_world.away(home_world.load(HOME_WORLD), world)


async def go_back_to_home_world(client) -> bool:
    """Take him to the world side questing belongs in: home for home's world, home and then the
    Spiral door for any other (user, 2026-11-26: "use the dorm and then ..."; "what if
    I want krokotopia"). True while that is under way (or was just tried)."""
    home = home_world_name()
    if not home or state.get("home_return_busy"):
        return bool(home)
    if state.get("world_trip"):
        return True
    if await kept_in_dungeon(client, "back to the home world"):
        return True   # after the dungeon
    state["home_return_busy"] = True
    try:
        zone = await client.zone_name()
        if time.time() - state.get("home_return_tried", 0) < 60 or not await is_free(client):
            return True   # just sent, or busy (a duel, a dialogue): the next look tries again
        state["home_return_tried"] = time.time()
        # While any message box is up the game ignores the dorm button (2026-11-26 10:05Z: the
        # Quest Finder's "no available quests" box was still up and two dorm clicks did nothing).
        await close_info_box(client)   # logged as window_closed
        into = worlds.world_of(zone or "")
        if state.get("world_trip_wait_zone"):
            if state["world_trip_wait_zone"] == zone:
                return False   # a dungeon he is finishing first (world_trip)
            state["world_trip_wait_zone"] = None
        if home != world_of_home():
            if world_trip_paused(home):
                return False   # trips there failed: side quests where he is for now
            state["world_trip"] = home
            state["world_trip_task"] = lifecycle.spawn(contained(world_trip(client, home)), name="world trip",
                                                       session_level=True)
            return True
        if state.get("home_return_told") != into:
            state["home_return_told"] = into
            notify(f"Your wizard is in {world_words(into)}; his side quests are in {world_words(home)}. Taking him there.")
        await go_to_dorm(client, await client.stats.current_hitpoints(), why="home_world_return")
        return True
    finally:
        state["home_return_busy"] = False


SPIRAL_MAP = ["WorldView", "", "messageBoxBG"]   # the Spiral door's world map (SPIRAL_MAP_GO's parents)
WORLD_TRIP_TRIES = 3       # trips in a row before side questing goes on where he is for a while
WORLD_TRIP_PAUSE = 600


def world_trip_paused(world) -> bool:
    """True after WORLD_TRIP_TRIES failed trips to `world`, for WORLD_TRIP_PAUSE seconds: side
    questing then goes on where he is (the user: never stop on a failure)."""
    tries = state.setdefault("world_trip_tries", {})
    if tries.get(world, 0) < WORLD_TRIP_TRIES:
        return False
    if time.time() - state.get("world_trip_failed_at", 0) > WORLD_TRIP_PAUSE:
        tries[world] = 0
        return False
    return True


async def world_trip(client, world):
    """To `world` through home's world: home (from any world), out of it, the navigator to the
    zone of that world's Spiral door (wizsprinter's uniqueObjectLocations.txt), the door, the
    world's button on its map ("wbtn" + the world's key, as the game names them) and Teleport.
    Questing waits meanwhile (a hold, holds.py) and comes back on whatever ends the trip."""
    if await kept_in_dungeon(client, "world trip"):
        return
    mine = hold_questing("world_trip", detail=world_words(world), task=asyncio.current_task())
    tries = state.setdefault("world_trip_tries", {})
    tries[world] = tries.get(world, 0) + 1

    async def in_a_dungeon() -> bool:
        """"If you leave a Dungeon you will lose all your progress in the Dungeon...": No, and the
        trip waits until he is out of it (2026-11-26 10:37Z, Golem Tower)."""
        text, buttons = "", []
        with contextlib.suppress(Exception):
            text, buttons = await read_message_box(client)
        if "dungeon" not in text.lower():
            return False
        await note_dungeon_box(client, [text])
        no = window_policy.pick_button([("", label) for _w, label in buttons])
        if no is not None:
            await client.mouse_handler.click_window(buttons[no][0])
        state["world_trip_wait_zone"] = started_in
        tries[world] -= 1
        emit("world_trip_waits", world=world, name=world_words(world), why="in a dungeon; the trip starts once he is out",
             zone=started_in)
        return True

    async def fail(why):
        if await in_a_dungeon():
            return
        state["world_trip_failed_at"] = time.time()
        emit("world_trip_failed", world=world, name=world_words(world), why=why, zone=await client.zone_name(), attempt=tries[world])
        if tries[world] >= WORLD_TRIP_TRIES:
            notify(f"Your wizard could not get to {world_words(world)} ({why}). He does side quests where he is "
                   f"and tries again in {WORLD_TRIP_PAUSE // 60} minutes.")

    started_in = await client.zone_name() or ""
    try:
        emit("world_trip", world=world, name=world_words(world), zone=started_in, attempt=tries[world])
        if tries[world] == 1:
            notify(f"Taking your wizard to {world_words(world)} for its side quests: home, then the Spiral door.")
        here = await client.zone_name() or ""
        doors = worlds.spiral_door_zones(navigator_data("uniqueObjectLocations.txt"))
        start_door = doors.get(world_of_home(), "")
        if worlds.world_of(here) != world_of_home() or (here != start_door and spell_training._doors().route(here, start_door) is None):
            # Any world's home teleport leads home, and from a zone with no known doors to the
            # Spiral door (a building, a cave, a dungeon) home is the way out.
            await close_info_box(client)
            await go_to_dorm(client, await client.stats.current_hitpoints(), why="world_trip_dorm")
            if await in_a_dungeon():
                return
        for _ in range(60):
            if not await client.is_loading():
                break
            await asyncio.sleep(0.5)
        if at_home(await client.zone_name()):
            await asyncio.sleep(3)
            await leave_dorm(client)
            for _ in range(80):
                if left_home(await client.zone_name()) and not await client.is_loading():
                    break
                await asyncio.sleep(0.5)
        here = await client.zone_name() or ""
        spot = worlds.spiral_door_spot(navigator_data("uniqueObjectLocations.txt"), worlds.world_of(here))
        if spot is None:
            return await fail("no Spiral door known in " + world_words(worlds.world_of(here)))
        x, y, z, door_zone = spot
        if here != door_zone:
            # The doors spell training walks (door_map.py: named doors, the navigator's gates and
            # doors seen). wizsprinter's navigator, asked for the Spiral door's room from
            # Ravenwood, went out to the Commons instead and stood there (2026-11-26 10:30Z).
            here = await _through_doors(client, here, door_zone)
        if here != door_zone:
            from wizwalker.extensions.wizsprinter.wiz_navigator import toZone
            previous_teleport = client.__dict__.get("teleport")
            client.teleport = walking_teleport(client)
            try:
                await asyncio.wait_for(toZone([client], door_zone), 300)
            except Exception as exc:  # noqa: BLE001
                emit("world_trip_navigator", error=type(exc).__name__)
            finally:
                if previous_teleport is None:
                    client.__dict__.pop("teleport", None)
                else:
                    client.teleport = previous_teleport
            await asyncio.sleep(3)
        if await client.zone_name() != door_zone:
            return await fail("did not reach the Spiral door's room")
        if not await _open_spiral_map(client, x, y, z):
            return await fail("the Spiral door's map did not open")
        if not await _pick_world_on_map(client, world):
            with contextlib.suppress(Exception):
                await click_window_by_path(client, SPIRAL_MAP_EXIT)
            return await fail("the world is not on the Spiral door's map")
        await click_window_by_path(client, SPIRAL_MAP_GO)
        for _ in range(120):
            await asyncio.sleep(0.5)
            if worlds.world_of(await client.zone_name() or "") == world and not await client.is_loading():
                emit("world_trip_done", world=world, name=world_words(world), zone=await client.zone_name())
                tries[world] = 0
                return
        return await fail("no arrival after Teleport")
    finally:
        state["world_trip"] = None
        state["home_return_tried"] = time.time()
        release_questing(mine)


async def _through_doors(client, here, goal) -> str:
    """Walk the known doors from `here` to `goal` (door_map.py, as spell training does); the zone
    he ends in."""
    doors = spell_training._doors()
    route = doors.route(here, goal) or []
    game = spell_training.Game(client)
    for door in route:
        if door["from"] != here:
            break
        arrived = await game.through_door(door["spot"], here, doors.front(door))
        emit("world_trip_door", zone=here, to=door["to"], arrived=arrived, source=door["source"])
        if arrived != door["to"]:
            break
        here = arrived
    return await client.zone_name() or here


async def _spiral_door_here(client):
    """Where the Spiral door stands in this zone: the game object named for the Universe
    Teleport (each door room's own data says "Universe Teleport instance"), or None."""
    for entity in await client.get_base_entity_list():
        with contextlib.suppress(Exception):
            name = (await entity.object_name() or "").lower()
            if "universe" in name and "teleport" in name:
                return await entity.location()
    return None


async def _open_spiral_map(client, x, y, z) -> bool:
    """Stand at the Spiral door and press X until its world map shows. The door is looked up
    in the zone; the navigator's spot for it is the fallback."""
    if await is_visible_by_path(client, SPIRAL_MAP_GO):
        return True
    door = None
    with contextlib.suppress(Exception):
        door = await _spiral_door_here(client)
    if door is not None:
        here = await client.body.position()
        d = max(((here.x - door.x) ** 2 + (here.y - door.y) ** 2) ** 0.5, 1.0)
        x, y, z = door.x + (here.x - door.x) * 150 / d, door.y + (here.y - door.y) * 150 / d, door.z
    emit("spiral_door_approach", found=door is not None, at=f"({x:.0f},{y:.0f},{z:.0f})")
    with contextlib.suppress(Exception):
        await client.teleport(XYZ(x, y, z))
    await asyncio.sleep(2)
    for _ in range(5):
        if not await is_visible_by_path(client, ["WorldView", "NPCRangeWin"]):
            with contextlib.suppress(Exception):
                await client.goto(x, y)
            await asyncio.sleep(1)
        await client.send_key(Keycode.X, 0.1)
        for _ in range(6):
            await asyncio.sleep(0.5)
            if await is_visible_by_path(client, SPIRAL_MAP_GO):
                return True
    return False


async def _map_windows(client, name) -> list:
    """Visible windows called `name` inside the Spiral door's map."""
    found = []
    top = await get_window_from_path(client.root_window, SPIRAL_MAP)
    pending = [top] if top else []
    while pending and len(found) < 20:
        window = pending.pop()
        for child in await window.children():
            with contextlib.suppress(Exception):
                if not await child.is_visible():
                    continue
                if await child.name() == name:
                    found.append(child)
                pending.append(child)
    return found


async def _pick_world_on_map(client, world) -> bool:
    """Click the world's own button on the map ("wbtnKrokotopia"), turning pages as needed."""
    for _page in range(6):
        buttons = await _map_windows(client, "wbtn" + world)
        if buttons:
            await client.mouse_handler.click_window(buttons[0])
            await asyncio.sleep(0.6)
            return True
        pages = await _map_windows(client, "rightButton")
        if not pages:
            return False
        await client.mouse_handler.click_window(pages[0])
        await asyncio.sleep(0.6)
    return False


async def tracked_goal_worlds(client) -> set:
    """The worlds of the tracked quest's open goals, from the game's own quest data (each goal
    carries its destination zone, e.g. "Krokotopia/KT_Pyramid/KT_AltarOfKings"); empty when
    unreadable. The quest text alone said "Altar of Kings", which no zone list spells that
    way, so the main quest was not recognised as another world's (2026-11-26 08:23Z)."""
    worlds_found = set()
    with contextlib.suppress(Exception):
        registry = await client.character_registry()
        active = await registry.active_quest_id()
        quests = await (await client.quest_manager()).quest_data()
        quest = quests.get(active)
        if quest is not None:
            for goal in (await quest.goal_data()).values():
                with contextlib.suppress(Exception):
                    if await goal.goal_status():
                        continue   # done
                    zone = await goal.goal_destination_zone()
                    if zone:
                        worlds_found.add(worlds.world_of(zone))
    return worlds_found


UNDOABLE_ACTIVITIES = stuck_doctor.UNDOABLE_ACTIVITIES   # fishing, gardening, crafting, pet, photomancy


def activity_in_words(objective) -> str:
    """The activity a step's text or icon names (phrases.ACTIVITY_WORDS), or "". The objective is
    read with its tags, so an icon's file name (<image;Art_Quest_Photomancy.dds>) counts too."""
    lowered = (objective or "").lower()
    return next((word for word in phrases.ACTIVITY_WORDS if word in lowered), "")


async def tracked_quest_activity(client) -> str:
    """The tracked quest's activity type from the game's quest data ("fishing", "gardening",
    "crafting", "pet", "spell"), or from the step's words and icon ("photomancy"), or "" for an
    ordinary quest or when unreadable. The engine plays none of those activities: the Quest
    Finder's Lucky Hookline gave "Catch Frost Dekoi", a fishing quest, and questing could only
    stand there (2026-11-26 08:51Z). "Practice Photomancy in Golem Court", a camera quest,
    restarted the zone search every 8 s until the client was lost (10:44Z the same day); the
    quest data has no activity type for it, so its step is known by its words."""
    with contextlib.suppress(Exception):
        named = activity_in_words(await read_objective(client))
        if named:
            return named
    with contextlib.suppress(Exception):
        registry = await client.character_registry()
        quest = (await (await client.quest_manager()).quest_data()).get(await registry.active_quest_id())
        if quest is not None:
            kind = (await quest.activity_type()).name
            return "" if kind == "not_activity" else kind
    return ""


async def objective_outside_world(client) -> bool:
    """True when the tracked objective names a place that is not a zone of the world he is in."""
    here_world = worlds.world_of(await client.zone_name() or "")
    goal_worlds = await tracked_goal_worlds(client)
    if goal_worlds and here_world:
        return here_world not in goal_worlds
    objective = await read_objective(client) or ""
    if " in " not in objective:
        return False
    place = objective.split(" in ")[-1].split("(")[0].split("<")[0].strip()
    zone = await client.zone_name() or ""
    if not place or not zone:
        return False
    world = worlds.world_of(zone)
    if worlds.zone_for_place(display_zones(), world, place) is not None:
        return False
    # Known in some other world's zones: outside. Unknown everywhere (an interior): not judged.
    return any(worlds.zone_for_place(display_zones(), w, place) is not None
               for w in {worlds.world_of(z) for z in display_zones()} if w != world)


async def _side_quest_instead(client=None, after_wall=False, why=None, keep=False):
    """Track another side quest of this world; True when one is tracked (or was, moments ago).

    The Spiral map can be closed twice in a row while the book is being read: on
    2026-11-26 05:42Z the second call found the first one busy, stopped the engine, and the
    side quest it had just picked was never played. So a call waits for one in progress,
    and a switch made in the last 30 s counts for the calls right after it."""
    for _ in range(120):
        if not state.get("side_quest_lock"):
            break
        await asyncio.sleep(0.5)
    if time.time() - state.get("side_quest_switched", 0) < 30 or state.get("hunt_task"):
        return True   # just switched, or out finding new quests: no stop
    first = client or next(iter(state.get("clients", [])), None)
    if first is not None and await taken_out_of_home_world(first) and await go_back_to_home_world(first):
        # Taken to another world by a dialogue: its Quest Finder has nothing for him
        # (2026-11-26, Grizzleheim). Home first; the side quest is picked there.
        return True
    if not after_wall and time.time() - state.get("side_quest_tried", 0) < 30:
        return False
    state["side_quest_lock"] = True
    state["side_quest_tried"] = time.time()
    try:
        for client in ([client] if client else state.get("clients", [])[:1]):
            before = await read_objective(client) or ""
            read: list = []
            refused: list = []
            finder: list = []
            picked = await asyncio.wait_for(quest_book.track_side_quest(
                client, world=chosen_world_label(), skip=walled_quests(), skip_tracked=True, seen_out=read,
                refused_out=refused, finder_out=finder), 90)
            if refused:
                emit("quest_helper_refused", quests=refused)
            if finder:
                # "There are no available quests in this world.": the box is closed and the
                # hunt below looks for quests NPC by NPC (it used to be asked again every
                # minute, the box left up).
                emit("quest_finder_empty", zone=await client.zone_name())
                state["finder_empty_at"] = time.time()
            if True:  # a tracked side quest that led here (a paywall or another world) is out of reach,
                # and one the Quest Helper refuses cannot be followed
                for name in refused:   # cannot be followed: kept
                    WALLED_QUESTS.learn(name, "the Quest Helper would not follow it")
                tracked = [e["name"] for e in read if e.get("active") and not e["main"]]
                # The book does not always mark the tracked quest (2026-11-28: five drops after
                # stalls left no trace, and the wizard went round the same five quests for
                # 10 hours): the one the engine itself picked last is dropped too.
                if state.get("side_quest_picked") and state["side_quest_picked"] not in tracked:
                    tracked.append(state["side_quest_picked"])
                for name in tracked:
                    if name in refused:
                        continue
                    if keep:   # a quest the engine cannot play (fishing...) stays set aside
                        WALLED_QUESTS.learn(name, why)
                    else:   # dropped for this run only (user, 2026-11-28)
                        drop_quest(name, why or ("it led behind the membership wall" if after_wall
                                                 else "it led out of this world"))
            if picked:
                for _ in range(6):   # the helper takes a moment to show the new quest
                    await asyncio.sleep(1)
                    now = await read_objective(client) or ""
                    if now != before:
                        break
                if picked.get("finder") and arrowless_target(now) in finder_dead_ends():
                    # The Quest Finder points at someone who cannot be talked to (no talk
                    # prompt next to him): Wizard City's book is used up for now.
                    emit("quest_finder_dead_end", objective=now[:80])
                    picked = None
            if picked:
                if now and now == before:
                    # The click did not change the tracked quest: no switch, so no pretending.
                    emit("side_quest_not_tracked", quest=picked["name"], objective=now[:80])
                    if not picked.get("finder"):   # the game's Quest Finder is never written off
                        WALLED_QUESTS.learn(picked["name"], "tracking it did not change the quest he follows")
                    return False
                state["side_quest_switched"] = time.time()
                state["side_quest_picked"] = None if picked.get("finder") else picked["name"]
                why = (why[:1].upper() + why[1:] if why else "That quest leads behind the membership paywall" if after_wall
                       else "The main quest leads to another world")
                # Which quest replaces it and how it was found, in one line (user, 2026-11-27:
                # the log said the quest led out of the world, not what he picked instead or why).
                how = ("the game's Quest Finder picked it" if picked.get("finder")
                       else f"the next side quest the quest book lists under {picked.get('world') or 'this world'}")
                emit("side_quest_instead", quest=picked["name"], zone=picked["world"], was=before[:80],
                     now=(now or "")[:80], how=how, why=why)
                notify(f"{why}. Doing the side quest “{picked['name']}” instead.")
                return True
            emit("no_side_quest_left", was=before[:80],
                 how="no side quest left in the book and the Quest Finder had none: asking NPCs for new ones")
            # None left in the book: go and find new ones (user, 2026-11-26).
            if not state.get("hunt_task"):
                state["hunt_task"] = lifecycle.spawn(run_side_quest_hunt(client), name="side quest hunt",
                                                     session_level=True)
            return True
    except Exception as exc:  # noqa: BLE001
        emit("side_quest_instead_failed", error=type(exc).__name__)
    finally:
        state["side_quest_lock"] = False
    return False


FINDER_DEAD_ENDS = LEARNED.handle("finder-dead-ends")


def finder_dead_ends() -> list:
    """Who a "Talk To" step named but showed no talk prompt next to (2026-11-26: the Quest
    Finder sent the wizard to Abner K. Doodle in The Commons, who had nothing to say)."""
    return _load_json(FINDER_DEAD_ENDS, [])


NPC_VISITS = LEARNED.handle("npc-visits")
HUNT_SKIP = LEARNED.handle("hunt-skip-zones")   # zones whose trip ended off the map
WALLED_ZONES = LEARNED.handle("walled-zones")


def walled_zones() -> list:
    """Zones met behind the membership wall, skipped by trips and the hunt; none with the
    Membership toggle on (the game lets a member in everywhere)."""
    return [] if flags.get("member") and not state.get("member_mismatch") else _load_json(WALLED_ZONES, [])
HUNT_NPC_SECONDS = 25   # per NPC: the walk up, the talk, any quest menu and the dialogue


def _load_json(store, default):
    """A learned-data store in the shape its old file had: the keys in force of a list of
    verdicts, or a record's value (state_store.Learned.load)."""
    with contextlib.suppress(Exception):
        return store.load(default)
    return default


def _save_json(store, value):
    """Learn every key of a list, or replace a record (state_store.Learned.save). Never empties
    a store: it is written whole to a new file that is then swapped in."""
    with contextlib.suppress(Exception):
        store.save(value)


async def identify_wizard(client):
    """His own learned data (walled zones and quests, dead ends, who the hunt talked to, the way
    home) is kept per wizard, in a folder named by a hash of the game's id for him, never his
    name (state_store.py). The id is the one spell training keys its records by."""
    character = None
    with contextlib.suppress(Exception):
        character = await client.client_object.global_id_full()
    emit("learned_data", **LEARNED.set_wizard(character))
    PLACES.reload()   # his home, hubs and wisps (places.py)


async def _zone_npcs(client):
    me = await client.body.position()
    rows = []
    for e in await client.get_base_entity_list():
        with contextlib.suppress(Exception):
            template = await e.object_template()
            if not template or not await template.display_name():
                continue
            behaviors = []
            for b in await e.inactive_behaviors():
                with contextlib.suppress(Exception):
                    behaviors.append(await b.read_type_name())
            loc = await e.location()
            rows.append(((await template.object_name(), loc), behaviors))
    found = [(name, loc) for (name, loc), _ in quest_book.quest_npc_candidates(rows)]
    return sorted(found, key=lambda r: me.distance(r[1]))


async def _talk_to(client, name, loc):
    """Go up to an NPC and press X; the dialogue and quest-menu loops take any quest offered
    (side quests on). Any shop or trainer window it opens is closed, never bought from."""
    here = await client.body.position()
    d = max(here.distance(loc), 1.0)
    stand = XYZ(loc.x + (here.x - loc.x) * 120 / d, loc.y + (here.y - loc.y) * 120 / d, loc.z)
    await client.teleport(stand)
    await asyncio.sleep(1.5)
    if not await is_visible_by_path(client, ["WorldView", "NPCRangeWin"]):
        with contextlib.suppress(Exception):
            await client.goto(loc.x, loc.y)
        await asyncio.sleep(1)
    if not await is_visible_by_path(client, ["WorldView", "NPCRangeWin"]):
        emit("hunt_npc_out_of_reach", npc=name)
        return
    await client.send_key(Keycode.X, 0.1)
    started = time.time()
    await asyncio.sleep(2)
    while time.time() - started < HUNT_NPC_SECONDS:
        busy = (await is_visible_by_path(client, advance_dialog_path) or await is_visible_by_path(client, QUEST_MENU))
        if not busy:
            break
        await asyncio.sleep(1)
    with contextlib.suppress(Exception):
        exit_button = await shop_window_exit(client)
        if exit_button is not None:
            await client.mouse_handler.click_window(exit_button)
        await asyncio.wait_for(exit_menus(client, MENU_EXITS), 10)
        sweep_module = globals().get("window_sweep")   # PR "close any menu"; absent before it
        for window in (await sweep_module.open_windows(client.root_window) if sweep_module else []):
            await client.mouse_handler.click_window(window["button"][0])
            emit("window_closed", by="npc hunt", window_kind=window["kind"], rule="left_open", window=window["key"],
                 button=window["button"][1], label=window["button"][2], text=" ".join(window["texts"])[:200])


async def hunt_side_quests(client) -> bool:
    """Talk to every NPC of this world's free zones that he has not talked to at this level,
    until one gives a quest (the tracked objective changes). True when one did.

    The book had no Wizard City side quest left (2026-11-26). The user: switch to a new side
    quest, and do every quest in Wizard City, found from the game, not a hard-coded list."""
    if await kept_in_dungeon(client, "side quest hunt"):
        return False
    level = await client.stats.reference_level()
    visits = _load_json(NPC_VISITS, {})
    if visits.get("level") != level:
        # A new level can unlock new quests. NPCs whose talk took him to another world are
        # never talked to again, at any level.
        visits = {"level": level, "talked": [], "never": visits.get("never", [])}
    talked = set(visits["talked"]) | set(visits.get("never", []))
    walled = set(walled_zones()) | set(_load_json(HUNT_SKIP, []))
    start = await client.zone_name()
    world = worlds.world_of(start)
    zones = [start] + [z for z in known_travel_zones(start) if z != start and z not in walled]
    before = await read_objective(client) or ""
    emit("hunt_side_quests", zones=len(zones), talked=len(talked), level=level)
    for zone in zones:
        if worlds.world_of(zone) != world:
            continue
        if await client.zone_name() != zone:
            here = await client.zone_name() or ""
            if here not in known_travel_zones(here):
                # The navigator cannot start from a zone its map does not list: on 2026-11-26
                # (13:55Z) the trip to the Duel Arena ended in its tutorial arena, and every
                # later zone was "unreached" for an hour. The dorm is the way back onto the map.
                emit("hunt_off_the_map", zone=here)
                await _back_onto_the_map(client)
            from wizwalker.extensions.wizsprinter.wiz_navigator import toZone
            with contextlib.suppress(Exception):
                await asyncio.wait_for(toZone([client], zone), 300)
            await asyncio.sleep(5)
            arrived = await client.zone_name() or ""
            if arrived != zone and arrived and arrived not in known_travel_zones(arrived):
                # The trip ended somewhere off the map (the Duel Arena put him in its tutorial
                # arena, 2026-11-26): that zone is not hunted again.
                HUNT_SKIP.learn(zone, f"the trip there ended in {arrived}, off the map")
                emit("hunt_zone_skipped_from_now", zone=zone, arrived=arrived)
            if arrived != zone:
                emit("hunt_zone_unreached", zone=zone)
                continue
        for name, loc in await _zone_npcs(client):
            key = f"{zone}|{name}"
            if key in talked or state["stop"] is not None:
                continue
            if await client.in_battle():
                return False   # combat takes over; the hunt starts again afterwards
            talked.add(key)
            visits["talked"] = sorted(talked)
            _save_json(NPC_VISITS, visits)
            emit("hunt_npc", zone=zone, npc=name)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(_talk_to(client, name, loc), HUNT_NPC_SECONDS + 20)
            taken_to = await _world_after_talk(client)
            if taken_to and taken_to != world:
                # His talk took the wizard to another world (2026-11-26: Baldur Goldpaws in
                # Olde Town sends players to Grizzleheim). Never again; back home, and on with
                # the next zone (this zone's NPC positions are no use from the dorm).
                visits["never"] = sorted(set(visits.get("never", [])) | {key})
                _save_json(NPC_VISITS, visits)
                emit("hunt_npc_changed_world", zone=zone, npc=name, world=taken_to)
                home_world.save(HOME_WORLD, home_world.after_change(home_world.load(HOME_WORLD), world, taken_to))
                await _home_for_the_hunt(client)
                break
            now = await read_objective(client) or ""
            known = {step_key(before), step_key(state.get("quest_objective"))} | set(given_up_steps())
            if now and step_key(now) not in known:
                emit("side_quest_found", npc=name, zone=zone, objective=now[:100])
                notify(f"Picked up a new quest: “{now.split('<')[0][:80]}”.")
                return True
    emit("hunt_side_quests_done", talked=len(talked))
    return False


async def _through_a_tutorial(client) -> int:
    """Press NEXT on the game's tutorial window until it is gone; how many presses. While a
    tutorial plays the HUD (and its dorm button) is hidden: on 2026-11-26 the hunt walked into the
    Duel Arena and the "Advanced Combat" lesson held him there for an hour. SKIP TUTORIAL is never
    pressed: it asks whether to quit the game."""
    with OWNERS.holding("tutorial lesson", seconds=600, kinds=(window_policy.TUTORIAL,)):
        # The tutorial closer would close the lesson's last page, which says what to walk up to.
        return await _through_a_lesson(client)


async def _through_a_lesson(client) -> int:
    presses = 0
    for _ in range(40):
        found = None
        with contextlib.suppress(Exception):
            for window in await client.root_window.get_windows_with_name("TutorialWindow"):
                if await window.is_visible():
                    for button in await window.get_windows_with_name("NextButton"):
                        if await button.is_visible():
                            found = button
                            break
                if found:
                    break
        if found is None:
            break
        await client.mouse_handler.click_window(found)
        presses += 1
        await asyncio.sleep(1.5)
        while await client.in_battle():   # a lesson duel: the combat loop plays it
            await asyncio.sleep(2)
    if presses:
        emit("tutorial_stepped_through", presses=presses, zone=await client.zone_name())
    with contextlib.suppress(Exception):
        await _do_what_the_tutorial_asks(client)
    return presses


async def _tutorial_text(client) -> str:
    for window in await client.root_window.get_windows_with_name("TutorialWindow"):
        if await window.is_visible():
            for text in await window.get_windows_with_name("MessageText"):
                return (await text.maybe_text() or "").strip()
    return ""


async def _do_what_the_tutorial_asks(client):
    """"Approach the puppet, and we shall begin your lesson.": walk up to what the tutorial names
    (found among the zone's objects by that word) and let the lesson duel run. Up to 3 lessons."""
    for _ in range(3):
        text = await _tutorial_text(client)
        match = phrases.TUTORIAL_APPROACH.search(text.lower())
        if not match:
            return
        word = match.group(1)
        target = None
        for entity in await client.get_base_entity_list():
            with contextlib.suppress(Exception):
                names = " ".join(filter(None, [await entity.object_name() or "", await entity.display_name() or ""])).lower()
                if word in names:
                    target = await entity.location()
                    break
        emit("tutorial_approach", word=word, found=target is not None)
        if target is None:
            return
        await client.goto(target.x, target.y)
        for _ in range(30):   # the lesson duel starts on contact
            if await client.in_battle():
                break
            await asyncio.sleep(1)
        while await client.in_battle():
            await asyncio.sleep(2)
        await asyncio.sleep(3)
        for _ in range(20):   # its closing words
            if not await _tutorial_text(client):
                break
            for window in await client.root_window.get_windows_with_name("NextButton"):
                if await window.is_visible():
                    await client.mouse_handler.click_window(window)
            await asyncio.sleep(1.5)


async def _back_onto_the_map(client):
    """Home, then out of its door: a zone the navigator's map lists."""
    with contextlib.suppress(Exception):
        await _through_a_tutorial(client)
    with contextlib.suppress(Exception):
        await close_info_box(client)
    before = await client.zone_name()
    await go_to_dorm(client, await client.stats.current_hitpoints(), why="hunt_via_dorm")
    for _ in range(60):
        if at_home(await client.zone_name()) and not await client.is_loading():
            break
        await asyncio.sleep(0.5)
    if await client.zone_name() == before:
        # The dorm button does nothing here (the Duel Arena's tutorial arena, 2026-11-26): walk
        # out through the nearest of the zone's own doors (its volumes.xml) instead.
        with contextlib.suppress(Exception):
            here = await client.body.position()
            doors = sorted(((x - here.x) ** 2 + (y - here.y) ** 2, name, (x, y, z))
                           for name, (x, y, z) in zone_volumes.volumes(before).items() if zone_volumes.is_door_name(name))
            for _distance, name, spot in doors[:2]:
                arrived = await spell_training.Game(client).through_door(spot, before)
                emit("hunt_door_out", zone=before, volume=name, arrived=arrived)
                if arrived != before:
                    break
    if at_home(await client.zone_name()):
        await asyncio.sleep(3)
        await leave_dorm(client)
        for _ in range(80):
            if left_home(await client.zone_name()) and not await client.is_loading():
                break
            await asyncio.sleep(0.5)


async def _world_after_talk(client) -> str:
    """The world he is in once any loading screen the talk started is over ("" if unknown)."""
    for _ in range(60):
        with contextlib.suppress(Exception):
            if not await client.is_loading() and await client.zone_name():
                return worlds.world_of(await client.zone_name())
        await asyncio.sleep(0.5)
    return ""


async def _home_for_the_hunt(client):
    """Back from the world an NPC's talk took him to, and out of home, for the next zone."""
    for _ in range(3):
        if not await taken_out_of_home_world(client):
            break
        state["home_return_tried"] = 0
        if not await go_back_to_home_world(client):
            return   # a home world the home teleport does not lead to
        await asyncio.sleep(3)
    if at_home(await client.zone_name()):
        await asyncio.sleep(3)
        await leave_dorm(client)
        for _ in range(60):
            if left_home(await client.zone_name()) and not await client.is_loading():
                break
            await asyncio.sleep(0.5)


async def _book_or_finder(client) -> bool:
    """One more look at the quest book and the Quest Finder; True when a new quest is tracked."""
    before = await read_objective(client) or ""
    picked = await asyncio.wait_for(quest_book.track_side_quest(client, world=chosen_world_label(), skip=walled_quests(),
                                                                skip_tracked=True), 90)
    if not picked:
        return False
    await asyncio.sleep(3)
    now = await read_objective(client) or ""
    if picked.get("finder") and arrowless_target(now) in finder_dead_ends():
        return False
    return bool(now) and now != before and step_key(now) not in given_up_steps()


HUNT_RETRY_SECONDS = 600


async def run_side_quest_hunt(client):
    """Questing waits while the hunt runs and resumes on a new quest. When no NPC of the
    world's free zones has one at this level, the engine does not stop (user, 2026-11-26: "it
    shouldnt stop", "diagnose whats wrong and fix the issue or switch to a new side quest"):
    it looks at the book, the Quest Finder and the NPCs again every 10 minutes, and a new
    level opens new quests. Questing comes back on whatever ends the hunt (a hold, holds.py: the
    user's switch is never touched, and switching questing off ends the hunt too)."""
    mine = hold_questing("side_quest_hunt", task=asyncio.current_task())
    told = False
    try:
        while state["stop"] is None:
            found = False
            try:
                found = await hunt_side_quests(client)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                emit("hunt_failed", error=type(exc).__name__)
            if found:
                return
            with contextlib.suppress(Exception):
                if await client.in_battle():
                    return
            if not told:
                told = True
                emit("world_side_quests_done")
                notify("Every side quest this world's free areas offer at this level is done or out of reach. "
                       "Checking again every 10 minutes; a new level opens new quests.")
            # Standing still on purpose: the hold's limit covers the wait, then counts as before.
            quest_holds.renew(mine.name, time.time(), limit=HUNT_RETRY_SECONDS + holds.limit_of(mine.name))
            await asyncio.sleep(HUNT_RETRY_SECONDS)
            quest_holds.renew(mine.name, time.time(), limit=holds.limit_of(mine.name))
            with contextlib.suppress(Exception):
                if await _book_or_finder(client):
                    emit("side_quest_found_on_retry", objective=(await read_objective(client) or "")[:80])
                    return
    finally:
        if state.get("hunt_task") is asyncio.current_task():   # not a newer hunt's
            state["hunt_task"] = None
        release_questing(mine)


async def refuse_other_world(*_args, **_kwargs):
    """Stand-in for Spiral door navigation: the engine never uses the Spiral door itself.
    Questing carries on in any world the player takes the wizard to.

    With side quests on, a Wizard City side quest from the quest book is tracked instead and
    questing goes on (user, 2026-11-26: "side quests in wcity for now"). It stops only when
    the book has none left."""
    if questing_running() and flags.get("stayInWorld") and await _side_quest_instead():
        return
    hold_questing("spiral_door")   # until the stop below; the switch stays the user's
    if state["stop"] is None:
        notify("The next quest step is in another world. Your wizard stopped at the Spiral door; "
               "take him through it and press Start to carry on questing there.")
    request_stop("next objective needs the Spiral door, which the engine does not use itself")
    return True


async def refuse_navigator_world_change(p, destination_world, *_args, **_kwargs):
    """wizsprinter's navigator, asked for a zone in another world, walks to the Spiral door
    and uses it (goToNewWorld). The engine only asks for zones in his own world; should
    anything else ask, it stops here instead of crossing."""
    emit("navigator_world_change_refused", world=destination_world, zone=await p.zone_name())
    await refuse_other_world()
    raise RuntimeError("the engine does not use the Spiral door")


def single_instance():
    """Two engines would both try to patch the same client. Returns a handle to keep, or None.
    A handle to a mutex another engine holds is closed again: kept, it would keep the mutex
    in existence after that engine exits, and a second try could never succeed."""
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, "WizardModeMacEngine")
    if not handle:
        return None
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return None
    return handle


# The last engine can still be ending when Start is pressed again (its final status is written
# before its process is gone; lifecycle.EXIT_DEADLINE_SECONDS at most), so its lock is waited for.
SINGLE_INSTANCE_WAIT_SECONDS = 25


def _waiting_for_last_engine(seconds):
    if not lifecycle.other_engine_reporting(args.status, RUN["runId"]):
        state["phase"] = "waiting for the last engine to exit"
        write_status()


def _another_engine():
    """Said once, in a form the app reads: a status with stopCode "another_engine", unless
    that other engine is still writing the status file itself (the app reads it from there)."""
    emit("engine_error", error=lifecycle.ANOTHER_ENGINE)
    record_incident("engine", "Not started: " + lifecycle.ANOTHER_ENGINE)
    state["stop"] = lifecycle.ANOTHER_ENGINE
    if not lifecycle.other_engine_reporting(args.status, RUN["runId"]):
        state["phase"] = "stopped"
        write_status()


def _report_leftovers(lines):
    """The process is ending with tasks that would not stop (lifecycle.finish / arm_exit)."""
    with contextlib.suppress(Exception):
        print("exit_with_leftovers", lines, flush=True)
    record_incident("engine", "The engine ended its process; these tasks would not stop", lines=lines)


async def wait_for_world(client, credentials):
    """At the login or character screen the hooks have nothing to report yet. Like Deimos,
    wait however long it takes for a wizard to be in the world. Returns False if the client went away."""
    handler = client.hook_handler
    needed = ("player_struct", "player_stat_struct", "current_client", "current_root_window", "current_render_context")
    started = time.time()
    pressed_play = 0.0
    gone_since = None
    while True:
        ready = 0
        for name in needed:
            with contextlib.suppress(Exception):
                if await handler.read_typed(handler._base_addrs[name], Primitive.int64) != 0:
                    ready += 1
        if ready == len(needed):
            return True
        if os.path.exists(args.stop):
            request_stop("stop file")
            return False
        if not client_alive(client):
            gone_since = gone_since or time.time()
            if time.time() - gone_since > 10:
                return False
            await asyncio.sleep(1)
            continue
        gone_since = None
        # With automatic login the character screen's Play button is pressed at once. Without it,
        # after a minute: the user pressed Start, so a wizard sitting at the character screen
        # is one left there (2026-11-25), not one being picked.
        if credentials or time.time() - started > 60:
            with contextlib.suppress(Exception):
                if time.time() - pressed_play > 10 and await is_visible_by_path(client, play_button_path):
                    emit("pressing_play")
                    pressed_play = time.time()
                    await click_window_by_path(client, play_button_path, True)
            if credentials and pressed_play == 0.0 and time.time() - started > 120:
                state["no_relaunch"] = True
                request_stop("automatic login did not reach the character screen; check the saved login")
                return False
        state["phase"] = "waiting for a wizard to enter the world"
        write_status()
        await asyncio.sleep(1)


def client_alive(client) -> bool:
    """The process can outlive its window after a crash, so both are checked."""
    return client.is_running() and bool(ctypes.windll.user32.IsWindow(client.window_handle))


async def session(credentials) -> str:
    """One attach-run-detach cycle. Returns "stopped" or "client lost"."""
    state["phase"] = "waiting for the game"
    launched_at = None
    while True:
        handles = utils.get_all_wizard_handles()
        if handles:
            break
        write_status()
        if os.path.exists(args.stop):
            request_stop("stop file")
            return "stopped"
        if credentials and launched_at is None:
            removed = autologin.remove_dead_clients()
            emit("starting_client", removed_dead_clients=removed)
            state["phase"] = "starting the game and logging in"
            # Detached, so the game does not hold the launcher's output pipe (lifecycle.py).
            lifecycle.call_detached(utils.start_instance)
            launched_at = time.time()
        if launched_at is not None and time.time() - launched_at > 120:
            state["no_relaunch"] = True
            request_stop("the game client did not start")
            return "stopped"
        await asyncio.sleep(1)
    with contextlib.suppress(Exception):
        override_wiz_install_using_handle()
    client = Client(handles[0])
    state["clients"] = [client]
    clear_holds(holds.START, "new session")   # a hold's task did not outlive the last detach
    state["mouse_held"] = False
    # Left over from a client that died on a loading screen, it would make the first
    # loading screen of the relaunched client look 90 s old and end that client too.
    state.pop("loading_since", None)
    tasks = []
    guard = None
    lost = False
    # From here until the detach this session's code may act; nothing from an earlier one can.
    lifecycle.gate.open_session()
    try:
        state["phase"] = "attaching"
        write_status()
        for attempt in range(8):
            try:
                await client.activate_hooks(wait_for_ready=False)
                break
            except ValueError as exc:
                # A client that has just started has a window before its main module is
                # loaded ("module not found"). Nothing was written yet; wait and try again.
                if "module not found" not in str(exc) or attempt == 7:
                    raise
                emit("attach_waiting_for_module", attempt=attempt + 1)
                await asyncio.sleep(4)
        # Deimos switches the background mouse hook on and off around every click.
        # Each switch rewrites running code, so here it goes on once and stays on.
        await client.mouse_handler.__aenter__()
        state["mouse_held"] = True
        # Parked: the player's own mouse works in the game except during an engine click.
        await client.hook_handler.write_mouse_position(mac_adapter.PARKED, mac_adapter.PARKED)
        if launched_at is not None:
            # We started this client, so it is showing its own login screen.
            state["phase"] = "starting the game and logging in"
            write_status()
            if not await autologin.fill_login(client, credentials, emit, lambda: os.path.exists(args.stop)):
                state["no_relaunch"] = True
                request_stop("automatic login could not fill the login screen; log in by hand, then press Start again")
                return "stopped"
        if not await wait_for_world(client, credentials):
            lost = not client_alive(client)
            return "client lost" if lost and state["stop"] is None else "stopped"
        await asyncio.sleep(2)
        await init_client_attrs(client)
        await identify_wizard(client)
        with contextlib.suppress(Exception):
            emit("ground_height_seeded", ok=await mac_adapter.seed_ground_height(client))
        state["phase"] = "running"
        emit("engine_start", zone=await client.zone_name(), objective=await read_objective(client), level=client.character_level,
             health=await client.stats.current_hitpoints(), mana=await client.stats.current_mana(), foreground=client.is_foreground,
             stayWorld=settings["stayWorld"], **flags)
        write_world_list()   # the app's world menu (game data, first arc)
        if QUIET_REALM and launched_at is not None:
            # Only after a login this engine made itself: an attach to a game the player
            # already has open leaves the realm alone.
            with contextlib.suppress(Exception):
                await asyncio.sleep(5)
                await asyncio.wait_for(go_to_quiet_realm(client), 90)
        with contextlib.suppress(Exception):
            # Logged in somewhere off the map (a run that ended there): out through the dorm
            # before anything else moves him.
            if await is_free(client) and await mac_adapter.off_the_map(client):
                state["off_map_rescue"] = time.time()
                emit("off_the_map", zone=await client.zone_name(), at=str(await client.body.position()), at_start=True)
                await go_to_safety(client, await client.stats.current_hitpoints(), from_the_hub_too=True)
        tasks = start_loops(client)
        guard = lifecycle.spawn(contained(watchdog(client)), name="watchdog")
        if TEST_AID is not None and not state.get("team_up_test"):
            # Kept under the key the window and travel rules already watch for a test.
            state["team_up_test"] = lifecycle.spawn(contained(TEST_AID(client, globals())), name="team_up_test",
                                                    session_level=True)
        failures = []
        gone_since = None
        while not guard.done():
            if not client_alive(client):
                gone_since = gone_since or time.time()
                if time.time() - gone_since > 5:
                    lost = True
                    kept = keep_game_log()
                    mac_adapter.note_client_lost(gone_since)
                    emit("client_lost", last_actions=mac_adapter.last_actions(), game_log_kept=kept)
                    record_incident("game", "The game client was lost", zone=state.get("last_zone", ""),
                                    objective=state.get("last_objective", ""), game_log=kept,
                                    lines=mac_adapter.last_actions())
                    guard.cancel()
                    break
            else:
                gone_since = None
            # A zone change that never finishes (the server dropped the connection) shows a
            # loading screen for good. Nothing recovers that client; end it so it is relaunched.
            with contextlib.suppress(Exception):
                if await client.is_loading():
                    state.setdefault("loading_since", time.time())
                    if time.time() - state["loading_since"] > LOADING_LIMIT_SECONDS:
                        state.pop("loading_since", None)
                        emit("stuck_on_loading_screen", seconds=LOADING_LIMIT_SECONDS, game_log_kept=keep_game_log())
                        notify("The game was stuck on a loading screen. Restarting it.")
                        screen_watch.terminate_process(client.process_id)
                else:
                    state.pop("loading_since", None)
            restart = state.pop("restart_loops", None)
            for task in tasks:
                if task.done() and not task.cancelled() and task.exception() is not None:
                    exc = task.exception()
                    if not client_alive(client):
                        break  # the loss check above reports it
                    emit("task_error", task=task.get_name(), error=repr(exc)[:300],
                         trace="".join(traceback.format_exception(exc))[-1800:])
                    failures = [t for t in failures if time.time() - t < 600] + [time.time()]
                    if len(failures) > MAX_LOOP_FAILURES:
                        request_stop("the engine's loops keep failing")
                    else:
                        restart = restart or {"reason": f"{task.get_name()} failed: {type(exc).__name__}"}
                    break
            if restart and state["stop"] is None and client_alive(client):
                tasks = await restart_loops(client, tasks, restart)
            await asyncio.sleep(0.25)
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await guard
        if lost:
            return "client lost"
        # Never leave the wizard mid-duel with nobody choosing cards, or with a
        # dialogue box half read. The combat and dialogue loops are still running here.
        state["phase"] = "stopping"
        write_status()
        client.questing_status = False
        # questing_status only stops the next quest step. The step under way keeps
        # teleporting and could walk him into a duel after the check below, and the detach
        # would then leave him mid-duel. So questing itself is stopped first, and with it
        # everything else that travels (a zone trip questing started, TRAVELLING_TASKS):
        # retired, none of them can move him while the duel or dialogue settles, even if it
        # swallows the cancellation.
        questing = [task for task in tasks if task.get_name() == "questing_loop"]
        for task in questing + [state.get(name) for name in TRAVELLING_TASKS]:
            if task:
                lifecycle.retire(task)
        await cancel_all(questing)
        for _ in range(3):
            if flags["combat"]:
                waited = time.time()
                while await client.in_battle() and time.time() - waited < 600:
                    await asyncio.sleep(1)
            if flags["dialogue"]:
                waited = quiet = time.time()
                while time.time() - quiet < 3 and time.time() - waited < 90:
                    if await is_visible_by_path(client, advance_dialog_path):
                        quiet = time.time()
                    await asyncio.sleep(0.2)
                emit("dialogue_settled", seconds=round(time.time() - waited, 1))
            if not (flags["combat"] and await client.in_battle()):
                break  # a mob can pull him in while the dialogue settles
        return "stopped"
    except Exception as exc:
        if not client_alive(client):
            mac_adapter.note_client_lost()
            emit("client_lost", error=repr(exc)[:200], last_actions=mac_adapter.last_actions())
            record_incident("game", "The game client was lost (read error)", error=repr(exc)[:200],
                            lines=mac_adapter.last_actions())
            lost = True
            return "client lost"
        emit("engine_error", error=repr(exc)[:300], trace=traceback.format_exc()[-1800:])
        if state["stop"] is None:
            state["stop"] = f"engine error: {type(exc).__name__}"
        return "stopped"
    finally:
        # Whatever happened above, the hooks come out of the client. BaseException on
        # purpose: a cancellation arriving here must not skip the detach. The watchdog, a
        # Team Up test and the side-quest tasks are stopped too: after an error in the loop
        # above they were left running, and the watchdog could still press Play or close
        # menus after the detach. A side-quest hunt would go on with the old client after a
        # relaunch.
        retired_earlier = lifecycle.leftovers()   # loops replaced by a restart that never ended
        lifecycle.gate.close_session()   # nothing still running may move him once we detach
        try:
            for task in retired_earlier:
                task.cancel()   # asked once more, not waited for: they cannot act
            await cancel_all(tasks + [task for task in [guard, team_up.get("task")] + [state.get(name) for name in TRAVELLING_TASKS]
                                      if task])
        except BaseException as exc:  # noqa: BLE001
            emit("shutdown_interrupted", error=repr(exc)[:200])
        try:
            if not lost and client_alive(client):
                if state.get("mouse_held"):
                    with contextlib.suppress(Exception):
                        await client.mouse_handler.__aexit__(None, None, None)
                with contextlib.suppress(Exception):
                    emit("engine_stop", reason=state["stop"], zone=await client.zone_name(),
                         objective=await read_objective(client), health=await client.stats.current_hitpoints())
        finally:
            detached = False
            if not lost and client_alive(client):
                try:
                    await client.close()
                    detached = True
                except BaseException as exc:  # noqa: BLE001
                    emit("detach_failed", error=repr(exc)[:300])
            emit("closed", game_running=client_alive(client), detached=detached)


# Tasks beside the loops that move the wizard about. They outlive a restart of the loops
# (lifecycle.spawn(session_level=True)), are retired as a Stop begins and cancelled at the detach.
# A test aid from Tools/Probes (probe_team_up.py) runs inside a session: the probe starts this
# file with runpy and passes TEST_AID, a coroutine function called once as TEST_AID(client,
# globals()). The app passes none.
TEST_AID = globals().get("TEST_AID")
TRAVELLING_TASKS = ("hunt_task", "side_quest_after_stall", "team_up_test", "doctor_task", "world_trip_task")
MAX_RELAUNCHES_PER_HOUR = 3
MAX_LOOP_FAILURES = 5  # in ten minutes
LOADING_LIMIT_SECONDS = 90


async def main():
    # Every task is tracked and scoped, and every action asks the gate (lifecycle.py).
    lifecycle.install()
    lifecycle.gate.enforce()
    questing_module.spiral_door_with_quest = refuse_other_world
    Quester.new_world_doors = refuse_other_world
    import wizwalker.extensions.wizsprinter.wiz_navigator as navigator
    navigator.goToNewWorld = refuse_navigator_world_change
    state["mutex"] = await lifecycle.acquire_single_instance(single_instance, SINGLE_INSTANCE_WAIT_SECONDS,
                                                             _waiting_for_last_engine)
    if state["mutex"] is None:
        # Another engine's status file is left alone while it writes it: writing "stopped"
        # there made the app think that engine had stopped.
        _another_engine()
        lifecycle.arm_exit(_report_leftovers)
        return
    state_store.own_logs()   # this engine alone starts new parts of events.jsonl and actions.log
    # Automatic deck updating keeps its own settings and status files next to the events file.
    deck_update.configure(emit, state, os.path.dirname(os.path.abspath(args.events)))
    world_state.configure(trail=mac_adapter.trail)
    credentials = autologin.read_credentials_from_stdin() if args.credentials_stdin else None
    state["autoLogin"] = credentials is not None
    login["credentials"] = credentials
    relaunches = []
    sweeper = lifecycle.spawn(sweep_crash_dialogs(), name="crash dialogs")
    HEARTBEAT.start()
    try:
        while True:
            outcome = await session(credentials)
            if outcome != "client lost" or state["stop"] is not None:
                break
            if not credentials:
                state["stop"] = "the game closed"
                break
            if state.get("no_relaunch"):
                state["stop"] = "the game closed during login; not starting it again"
                break
            now = time.time()
            relaunches = [t for t in relaunches if now - t < 3600]
            if len(relaunches) >= MAX_RELAUNCHES_PER_HOUR:
                state["stop"] = "the game closed too often; not starting it again"
                break
            relaunches.append(now)
            recovery["active"] = False
            emit("relaunching", attempt=len(relaunches))
            await asyncio.sleep(8)
    finally:
        sweeper.cancel()
        HEARTBEAT.stop()   # also after an error: a status that kept changing would read as alive
        # The hooks are out. From here the process ends within lifecycle.EXIT_DEADLINE_SECONDS,
        # even if a task swallows its cancellation: asyncio.run waited for such a task for
        # good, and the engine kept the lock the next Start needs.
        lifecycle.arm_exit(_report_leftovers)
    state["phase"] = "stopped"
    write_status()
    await lifecycle.finish(_report_leftovers)


def run():
    """Start the engine: log to stdout and run main() until it stops."""
    logger.remove()
    logger.add(sys.stdout, level=os.environ.get("ENGINE_LOG_LEVEL", "INFO"), format="{time:HH:mm:ss} {level} {message}")
    asyncio.run(main())


if __name__ == "__main__":   # also under Tools/Probes/probe_team_up.py, which runs this file as __main__
    run()
