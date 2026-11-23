"""Headless Deimos for one wizard on the official Mac client.

The loop bodies below are the single-client paths of Deimos.py v3.14.1
(combat_loop, dialogue_loop, questing_loop, is_client_in_combat_loop) with the
GUI, hotkeys and multi-client branches removed. Decisions are made by the
unmodified Quester, SprintyCombat and combat config from the pinned source.

usage: engine.py --events out.jsonl --stop stopfile [--questing] [--combat] [--dialogue]
                 [--no-side-quests] [--until-objective-changes] [--max-minutes N]

Differences from Deimos on Windows, all intentional for this user:
- one client only, no speedhack, no potion buying;
- questing stops instead of using a Spiral door or leaving Wizard City.
"""
import argparse
import asyncio
import contextlib
import json
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bootstrap  # noqa: E402,F401
import mac_adapter  # noqa: E402,F401

from loguru import logger  # noqa: E402
from wizwalker import Keycode, utils  # noqa: E402
from wizwalker.client import Client  # noqa: E402
from wizwalker.extensions.wizsprinter.sprinty_combat import SprintyCombat  # noqa: E402

import src.questing as questing_module  # noqa: E402
from src.config_combat import StrCombatConfigProvider, default_config  # noqa: E402
from src.paths import advance_dialog_path, decline_quest_path, quest_name_path  # noqa: E402
from src.questing import Quester  # noqa: E402
from src.utils import get_window_from_path, is_visible_by_path, override_wiz_install_using_handle  # noqa: E402

WORLD = "WizardCity/"

parser = argparse.ArgumentParser()
parser.add_argument("--events", required=True)
parser.add_argument("--stop", required=True)
parser.add_argument("--questing", action="store_true")
parser.add_argument("--combat", action="store_true")
parser.add_argument("--dialogue", action="store_true")
parser.add_argument("--no-side-quests", action="store_true")
parser.add_argument("--until-objective-changes", action="store_true")
parser.add_argument("--max-minutes", type=float, default=30)
args = parser.parse_args()

EVENTS = open(args.events, "a", encoding="utf-8")
state = {"stop": None}


def emit(kind, **data):
    now = time.time()
    data.update(kind=kind, t=time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + f".{int(now * 1000) % 1000:03d}Z")
    EVENTS.write(json.dumps(data, sort_keys=True, default=str) + "\n")
    EVENTS.flush()
    print(kind, {k: v for k, v in data.items() if k not in ("kind", "t")}, flush=True)


def request_stop(reason):
    if state["stop"] is None:
        state["stop"] = reason
        emit("stop_requested", reason=reason)


async def init_client_attrs(client):
    """Deimos._init_client_attrs for a solo client."""
    client.combat_status = args.combat
    client.questing_status = args.questing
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
    client.use_potions = False
    client.buy_potions = False
    client.client_to_follow = None
    client.in_combat = False


async def in_combat_loop(client):
    while True:
        client.in_combat = await client.in_battle()
        await asyncio.sleep(0.1)


async def combat_loop(client):
    while True:
        await asyncio.sleep(1)
        while not await client.in_battle():
            await asyncio.sleep(1)
        if await client.in_battle():
            logger.debug(f"Client {client.title} in combat, handling combat.")
            emit("combat_start", health=await client.stats.current_hitpoints(), position=str(await client.body.position()))
            battle = SprintyCombat(client, StrCombatConfigProvider(client.combat_config), True)
            await battle.wait_for_combat()
            emit("combat_end", health=await client.stats.current_hitpoints())


async def dialogue_loop(client, side_quest_status):
    while True:
        if await is_visible_by_path(client, advance_dialog_path):
            if await is_visible_by_path(client, decline_quest_path) and not side_quest_status:
                await client.send_key(key=Keycode.ESC)
                await asyncio.sleep(0.1)
                await client.send_key(key=Keycode.ESC)
            else:
                await client.send_key(key=Keycode.SPACEBAR)
        await asyncio.sleep(0.1)


async def questing_loop(client):
    client.character_level = await client.stats.reference_level()
    while True:
        await asyncio.sleep(1)
        if client.questing_status:
            logger.debug(f"Client {client.title} - Handling questing.")
            questing = Quester(client, [client], None)
            await questing.auto_quest(False, False)


async def read_objective(client):
    with contextlib.suppress(Exception):
        window = await get_window_from_path(client.root_window, quest_name_path)
        if window:
            return (await window.maybe_text()).replace("<center>", "").replace("</center>", "").strip()
    return None


async def watchdog(client):
    last = {}
    first_objective = None
    deadline = time.time() + args.max_minutes * 60
    while state["stop"] is None:
        if os.path.exists(args.stop):
            request_stop("stop file")
            break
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
        if now.get("zone") and not now["zone"].startswith(WORLD):
            client.questing_status = False
            request_stop(f"left Wizard City: {now['zone']}")
        if now.get("objective"):
            first_objective = first_objective or now["objective"]
            if args.until_objective_changes and now["objective"] != first_objective and now["objective"].split("(")[0] != first_objective.split("(")[0]:
                client.questing_status = False
                emit("objective_changed", before=first_objective, after=now["objective"])
                request_stop("objective changed")
        changed = {k: v for k, v in now.items() if last.get(k) != v}
        if changed:
            emit("state", foreground=client.is_foreground, **changed)
            last = now
        await asyncio.sleep(0.5)


async def refuse_other_world(*_args, **_kwargs):
    """Stand-in for Spiral door navigation: this user stays in Wizard City."""
    for client in state.get("clients", []):
        client.questing_status = False
    request_stop("next objective needs the Spiral door; stopping inside Wizard City")
    return True


async def main():
    questing_module.spiral_door_with_quest = refuse_other_world
    Quester.new_world_doors = refuse_other_world
    override_wiz_install_using_handle()
    client = Client(utils.get_all_wizard_handles()[0])
    state["clients"] = [client]
    tasks = []
    try:
        await client.activate_hooks(wait_for_ready=True, timeout=20)
        await init_client_attrs(client)
        emit("engine_start", zone=await client.zone_name(), objective=await read_objective(client), level=client.character_level,
             health=await client.stats.current_hitpoints(), mana=await client.stats.current_mana(), foreground=client.is_foreground,
             questing=args.questing, combat=args.combat, dialogue=args.dialogue)
        tasks.append(asyncio.create_task(in_combat_loop(client)))
        if args.combat:
            tasks.append(asyncio.create_task(combat_loop(client)))
        if args.dialogue:
            tasks.append(asyncio.create_task(dialogue_loop(client, not args.no_side_quests)))
        if args.questing:
            tasks.append(asyncio.create_task(questing_loop(client)))
        guard = asyncio.create_task(watchdog(client))
        while not guard.done():
            for task in tasks:
                if task.done() and task.exception() is not None:
                    exc = task.exception()
                    emit("task_error", error=repr(exc)[:300], trace="".join(traceback.format_exception(exc))[-1800:])
                    request_stop("engine task failed")
            await asyncio.sleep(0.25)
        await guard
        # Never leave the wizard mid-duel with nobody choosing cards, or with a
        # dialogue box half read. The combat and dialogue loops are still running here.
        if args.combat:
            waited = time.time()
            while await client.in_battle() and time.time() - waited < 600:
                await asyncio.sleep(1)
        if args.dialogue:
            waited = quiet = time.time()
            while time.time() - quiet < 3 and time.time() - waited < 90:
                if await is_visible_by_path(client, advance_dialog_path):
                    quiet = time.time()
                await asyncio.sleep(0.2)
            emit("dialogue_settled", seconds=round(time.time() - waited, 1))
    finally:
        for task in tasks:
            task.cancel()
        with contextlib.suppress(Exception):
            await asyncio.gather(*tasks, return_exceptions=True)
        with contextlib.suppress(Exception):
            emit("engine_stop", reason=state["stop"], zone=await client.zone_name(), objective=await read_objective(client),
                 health=await client.stats.current_hitpoints())
        await client.close()
        emit("closed", game_running=client.is_running())


logger.remove()
logger.add(sys.stdout, level=os.environ.get("ENGINE_LOG_LEVEL", "INFO"), format="{time:HH:mm:ss} {level} {message}")
asyncio.run(main())
