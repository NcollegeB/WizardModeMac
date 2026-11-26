"""Read the quest book and, if asked, make one quest the tracked one (the quest helper's arrow),
as a player does by clicking it in the book (Deimos's select_quest_from_questbook clicks its goal line). The engine's questing follows the tracked quest.

usage: Tools/DeimosRuntime/run-engine.sh Tools/Probes/probe_select_quest.py [side [TEXT]]
       no argument   list the quests the book shows
       side          track the first Wizard City side quest
       side TEXT     ...whose name, goal or zone contains TEXT
Goes home through the dorm first when the wizard is outside Wizard City. Prints RESULT.
"""
import asyncio, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import mac_adapter
from wizwalker import XYZ, Keycode, utils
from wizwalker.client import Client
from src.utils import click_window_by_path, get_window_from_path, is_visible_by_path

BOOK = ["WorldView", "DeckConfiguration", "wndQuestList"]
SORT_MAIN_AND_SIDE = BOOK + ["QuestLogMainlineAndSideButton"]
NEXT_PAGE = BOOK + ["btnNextPage"]
DORM = "WizardCity/Interiors/WC_Housing_Dorm_Interior"
DORM_BUTTON = ["WorldView", "windowHUD", "compassAndTeleporterButtons", "GotoDormButton"]
QUEST_NAME = ["WorldView", "windowHUD", "QuestHelperHud", "ElementWindow", "", "txtGoalName"]


def clean(text):
    for tag in ("<center>", "</center>"):
        text = (text or "").replace(tag, "")
    return text.split("<")[0].strip()


async def text_at(c, path):
    window = await get_window_from_path(c.root_window, path)
    if not window:
        return ""
    try:
        return clean(await window.maybe_text())
    except Exception:
        return ""


async def entry(c, i):
    base = BOOK + [f"wndQuestInfo{i}", "questInfoWindow", "wndQuestInfo"]
    if not await is_visible_by_path(c, base):
        return None
    return {"i": i, "name": await text_at(c, base + ["txtName"]), "world": await text_at(c, base + ["txtWorld"]),
            "zone": await text_at(c, base + ["txtZone"]), "goal": await text_at(c, base + ["txtGoal"]),
            "main": await is_visible_by_path(c, base + ["LeftMainline"]),
            "active": await is_visible_by_path(c, base + ["imgActiveQuest"]), "activate": base + ["txtGoal"]}


async def wait_zone_change(c, before, seconds=60):
    for _ in range(seconds * 4):
        await asyncio.sleep(0.25)
        zone = await c.zone_name()
        if zone not in (before, None) and not await c.is_loading():
            await asyncio.sleep(3)
            return zone
    return await c.zone_name()


async def main():
    want = sys.argv[1] if len(sys.argv) > 1 else None
    match = " ".join(sys.argv[2:]).lower()
    c = Client(utils.get_all_wizard_handles()[0])
    mac_adapter.set_trail_file(probe_setup.evidence_file("probe-actions.log"))
    outcome = "listed"
    try:
        await c.activate_hooks(wait_for_ready=False)
        await c.mouse_handler.__aenter__()
        for _ in range(60):
            await asyncio.sleep(0.5)
            try:
                if await c.root_window.children() and await c.zone_name():
                    break
            except Exception:
                pass
        await asyncio.sleep(2)
        zone = await c.zone_name()
        print("zone", zone, "| tracked:", await text_at(c, QUEST_NAME), flush=True)
        if want == "side" and not zone.startswith("WizardCity/"):
            await click_window_by_path(c, DORM_BUTTON, True)
            zone = await wait_zone_change(c, zone)
            print("dorm button ->", zone, flush=True)
        for _ in range(8):  # open the book
            if await is_visible_by_path(c, BOOK):
                break
            await c.send_key(Keycode.Q, 0.1)
            await asyncio.sleep(0.8)
        if not await is_visible_by_path(c, BOOK):
            outcome = "quest_book_did_not_open"
            return
        if await is_visible_by_path(c, SORT_MAIN_AND_SIDE):
            await click_window_by_path(c, SORT_MAIN_AND_SIDE)
            await asyncio.sleep(0.8)
        chosen, seen = None, []
        for page in range(6):
            for i in range(4):
                e = await entry(c, i)
                if not e or (e["name"], e["goal"]) in [(s["name"], s["goal"]) for s in seen]:
                    continue
                seen.append(e)
                print(f"  page {page} #{i} {'MAIN' if e['main'] else 'side'}{' (tracked)' if e['active'] else ''}: "
                      f"{e['name']} | {e['world']} / {e['zone']} | {e['goal']}", flush=True)
                if (want == "side" and chosen is None and not e["main"] and "wizard city" in (e["world"] + " " + e["zone"]).lower()
                        and (not match or match in (e["name"] + " " + e["goal"] + " " + e["zone"]).lower())):
                    chosen = (page, e)
            if chosen or not await is_visible_by_path(c, NEXT_PAGE):
                break
            await click_window_by_path(c, NEXT_PAGE)
            await asyncio.sleep(0.8)
        if want == "side":
            if not chosen:
                outcome = "no_wizard_city_side_quest_matched"
            else:
                page, e = chosen
                for _ in range(5):  # Deimos's select_quest_from_questbook clicks the goal line, five times
                    if await is_visible_by_path(c, e["activate"]):
                        await click_window_by_path(c, e["activate"])
                    await asyncio.sleep(0.2)
                await asyncio.sleep(1.5)
                outcome = f"tracked {e['name']} | {e['goal']}"
        for _ in range(6):  # close the book
            if not await is_visible_by_path(c, BOOK):
                break
            await c.send_key(Keycode.Q, 0.1)
            await asyncio.sleep(0.8)
        await asyncio.sleep(1)
        print("tracked now:", await text_at(c, QUEST_NAME), flush=True)
    except Exception as exc:
        import traceback
        outcome = f"error:{type(exc).__name__}"
        print(traceback.format_exc()[-1500:], flush=True)
    finally:
        print(f"RESULT {outcome}", flush=True)
        try:
            await c.mouse_handler.__aexit__(None, None, None)
        except Exception:
            pass
        await c.close()
        print("detached", flush=True)


asyncio.run(main())
