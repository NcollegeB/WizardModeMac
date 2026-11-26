"""A look at the wizard's gear and at the backpack window. Changes nothing that is worn.

Prints what the engine reads from memory (every item carried and worn, with its template),
what the game's data files say about each, and what the chooser would put on. Then it opens
the backpack in the background, prints the window as the client lays it out, visits each gear
tab, points at and selects rows (selecting is all it does: the Equip button is never
pressed), and closes the backpack again. Refuses to run while an engine is attached, and
restores every hook.

usage: Tools/DeimosRuntime/run-engine.sh Engine/probe_gear.py [--no-window] [--out FILE]
"""
import asyncio, contextlib, ctypes, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bootstrap  # noqa
import mac_adapter  # noqa
from wizwalker import utils
from wizwalker.client import Client
from src.utils import get_window_from_path, override_wiz_install_using_handle
import auto_equip
import gear_chooser
import gear_data

_spells = gear_data.GearLibrary()


def library_spell(template):
    return _spells.spell(template)

GAME_LOG = r"C:\ProgramData\KingsIsle Entertainment\Wizard101\Bin\WizardClient.log"
TABS = ("Deck", "Hat", "Robe", "Shoes", "Weapon", "Athame", "Amulet", "Ring")


OUT = None
if "--out" in sys.argv:
    OUT = open(sys.argv[sys.argv.index("--out") + 1], "w", encoding="utf-8")


def say(*parts):
    line = " ".join(str(part) for part in parts)
    if OUT is not None:
        OUT.write(line + "\n")
        OUT.flush()
    with contextlib.suppress(Exception):
        print(line.encode("ascii", "replace").decode(), flush=True)


def client_is_crashing() -> bool:
    with contextlib.suppress(OSError):
        with open(GAME_LOG, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 6000))
            return b"EXCEPT:" in f.read()
    return False


async def describe(window) -> str:
    name, kind, visible, text, rect, tip = "?", "?", None, "", None, ""
    with contextlib.suppress(Exception):
        name = await window.name()
    with contextlib.suppress(Exception):
        kind = await window.maybe_read_type_name()
    with contextlib.suppress(Exception):
        visible = await window.is_visible()
    with contextlib.suppress(Exception):
        text = (await window.maybe_text() or "").replace("\n", " | ")[:90]
    with contextlib.suppress(Exception):
        tip = (await window.tip() or "").replace("\n", " | ")[:60]
    with contextlib.suppress(Exception):
        r = await window.scale_to_client()
        rect = f"({r.x1},{r.y1})-({r.x2},{r.y2})"
    return (("" if visible else "(hidden) ") + f"{name} [{kind}] {rect}" + (f" text={text!r}" if text.strip() else "")
            + (f" tip={tip!r}" if tip.strip() else ""))


async def dump(window, budget, depth=6, indent=1, hidden_children=False):
    for child in await window.children():
        if budget[0] <= 0:
            return
        with contextlib.suppress(Exception):
            line = await describe(child)
            budget[0] -= 1
            say("  " * indent + line)
            if depth > 1 and (hidden_children or not line.startswith("(hidden)")):
                await dump(child, budget, depth - 1, indent + 1, hidden_children)


async def snapshot(c) -> dict:
    """Every visible window two levels below the root and below WorldView, by address."""
    seen = {}
    pending = [(c.root_window, "root", 0)]
    while pending:
        window, path, depth = pending.pop()
        with contextlib.suppress(Exception):
            for child in await window.children():
                with contextlib.suppress(Exception):
                    if not await child.is_visible():
                        continue
                    name = await child.name()
                    here = f"{path}/{name}"
                    seen[await child.read_base_address()] = (here, child)
                    limit = 4 if "DeckConfiguration" in here or "InventorySpellbookPage" in here else 2
                    if depth < limit:
                        pending.append((child, here, depth + 1))
    return seen


async def show_new(c, before, label):
    after = await snapshot(c)
    fresh = [(path, window) for address, (path, window) in after.items() if address not in before]
    gone = [path for address, (path, _w) in before.items() if address not in after]
    say(f"    {label}: {len(fresh)} new visible windows, {len(gone)} gone")
    for path, window in fresh[:25]:
        say("      +", path, "::", await describe(window))
        with contextlib.suppress(Exception):
            await dump(window, [40], depth=5, indent=5)
    for path in gone[:10]:
        say("      -", path)
    return after


async def button_state(window) -> dict:
    note = {}
    if window is None:
        return {"missing": True}
    for key, read in (("visible", window.is_visible), ("greyed", window.is_control_grayed), ("alpha", window.alpha),
                      ("checked", window.maybe_checked)):
        with contextlib.suppress(Exception):
            value = await read()
            note[key] = round(value, 2) if isinstance(value, float) else value
    with contextlib.suppress(Exception):
        note["text"] = (await window.maybe_text() or "")[:40]
    with contextlib.suppress(Exception):
        note["tip"] = (await window.tip() or "")[:60]
    with contextlib.suppress(Exception):
        note["flags"] = str(await window.flags())
    return note


async def main():
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "WizardModeMacEngine")
    if not mutex or ctypes.windll.kernel32.GetLastError() == 183:
        say("an engine is attached to the game; stop it first")
        return
    await asyncio.sleep(3)  # an engine that has just detached may have left the client dying
    if client_is_crashing():
        say("the game's log ends in a crash report; not attaching")
        return
    handles = utils.get_all_wizard_handles()
    if not handles:
        say("the game is not running")
        return
    override_wiz_install_using_handle()
    c = Client(handles[0])
    game = auto_equip.Game(c)
    held = False
    opened = False
    try:
        await c.activate_hooks(wait_for_ready=True, timeout=15)
        await c.mouse_handler.__aenter__()
        held = True
        await c.hook_handler.write_mouse_position(mac_adapter.PARKED, mac_adapter.PARKED)
        say("foreground:", c.is_foreground, "zone:", await c.zone_name(), "duel:", await c.in_battle(), "free:", await game.free())
        school_id, school = await game.school()
        level, health = await game.level(), await game.max_health()
        say("level:", level, "school:", school, "school id:", school_id, "max health:", health)
        say("mob close by:", await game.mobs_near(auto_equip.MOB_DISTANCE))
        say("wizard totals:", json.dumps(await game.wizard_stats(), sort_keys=True))
        for name, offset in (("damage %", 352), ("flat damage", 376), ("accuracy %", 400), ("pierce %", 424), ("resist %", 448),
                             ("flat resist", 472), ("critical", 664), ("block", 688)):
            with contextlib.suppress(Exception):
                values = await game._floats(c.stats, offset)
                say(f"  {name} by school:", None if values is None else [round(v, 4) for v in values[:12]])
        for name in ("dmg_bonus_percent_all", "dmg_bonus_flat_all", "acc_bonus_percent_all", "ap_bonus_percent_all", "dmg_reduce_percent_all",
                     "dmg_reduce_flat_all", "critical_hit_rating_all", "block_rating_all", "power_pip_bonus_percent_all", "bonus_hitpoints",
                     "base_hitpoints", "bonus_mana", "base_mana"):
            with contextlib.suppress(Exception):
                say(f"  {name}:", await getattr(c.stats, name)())

        say("--- items from memory")
        for entry in await game.describe_items():
            say(" ", json.dumps(entry, sort_keys=True, default=str))
        raw = await game.raw_items()
        say("  usable entries:", None if raw is None else len(raw))
        cards = await game.deck_cards()
        say("--- the deck he wears, from memory:", None if cards is None else
            {f"{(library_spell(template) or {}).get('name') or template}": count for template, count in cards.items()})
        raw = raw or []
        with contextlib.suppress(Exception):
            equipment = await c.client_object.try_get_equipment_behavior()
            for slot in await equipment.slot_list():
                say("  worn slot:", await slot.item_id(), await slot.item_slot_name_id())
        with contextlib.suppress(Exception):
            say("  backpack space:", await c.backpack_space())

        say("--- what the data files say")
        started = time.time()
        library = gear_data.GearLibrary()
        say("  game data:", library.game_data)
        owned = []
        for entry in raw:
            item = library.item(entry["template"])
            if item is None:
                say(f"  {entry['template']}: no item file")
                continue
            owned.append(gear_chooser.Owned(gid=entry["gid"], item=item, equipped=entry["worn"]))
            say(f"  {'worn' if entry['worn'] else 'pack'} {item.slot or '-':7} {item.name!r} [{item.object_name}] "
                f"{gear_chooser.describe_stats(item)}; needs {gear_chooser.describe_requirements(item.requirements) or 'nothing'}")
        say(f"  read in {time.time() - started:.2f} s")
        found = gear_chooser.plan(owned, level, school, health)
        say("--- the chooser")
        say(json.dumps(gear_chooser.plan_json(found), indent=1))
        say("plan:", gear_chooser.describe(found))

        if "--no-window" in sys.argv:
            return
        if not await game.free() or await c.in_battle():
            say("the wizard is in a duel, a dialogue or a loading screen; the backpack is left alone")
            return
        if await game.backpack_open():
            say("the backpack is already open; leaving it alone")
            return
        for box in await c.root_window.get_windows_with_name("MessageBoxModalWindow"):
            if await box.is_visible():
                say("a message box is on screen; the backpack is left alone")
                return
        say("modifier keys released:", await game.prepare())
        await asyncio.sleep(1.0)
        before = await snapshot(c)
        started = time.time()
        opened = True
        say("--- opening the backpack:", await game.open_backpack(), f"after {time.time() - started:.1f} s")
        page = await game.page()
        if page is None:
            say("no backpack page; visible windows now:")
            await show_new(c, before, "after B")
            return
        parents = [await parent.name() for parent in await page.get_parents()]
        say("page under:", "/".join(parents))
        book = (await page.get_parents())[-1] if parents else page
        say("--- the open window")
        await dump(await page.parent() or page, [500], depth=7, hidden_children=False)
        say("--- hidden parts of the page, by name")
        for child in await page.children():
            with contextlib.suppress(Exception):
                if not await child.is_visible():
                    say("   ", await describe(child))

        for index, tab in enumerate(TABS):
            say(f"--- tab {tab}")
            say("  clicked:", await game.show_slot(tab))
            for name in ("PageNumber", "inventorySpace", f"Tab_{tab}", "Tab_All", "leftscroll", "rightscroll"):
                found_windows = await page.get_windows_with_name(name)
                say(f"  {name}:", json.dumps(await button_state(found_windows[0] if found_windows else None), default=str))
            for name in ("fist", "lock0", "lock1", "crowns0", "crowns1", "pvp0", "rental0", "crafted0"):
                for window in await page.get_windows_with_name(name):
                    say("   ", await describe(window))
            say("  rows as the engine reads them:", json.dumps(await game.rows(), default=str))
            rows = await game.row_points()
            say("  row points:", rows)
            say("  equip button before any click:", json.dumps(await game.equip_button_state(), default=str))
            base = await snapshot(c)
            for row, point in enumerate(rows[: 8 if index == 0 else 4]):
                await c.mouse_handler.set_mouse_position(*point)
                await asyncio.sleep(0.7)
                base_after = await show_new(c, base, f"row {row} pointed at")
                await c.hook_handler.write_mouse_position(mac_adapter.PARKED, mac_adapter.PARKED)
                await c.mouse_handler.click(*point)
                await asyncio.sleep(0.5)
                say(f"    row {row} selected; equip button:", json.dumps(await game.equip_button_state(), default=str))
                for name in ("Trash_Item", "Lock_Item", "Socket_Item", "btnFeedPet", "QuickSell_Item"):
                    found_windows = await page.get_windows_with_name(name)
                    state = await button_state(found_windows[0] if found_windows else None)
                    say(f"      {name}:", json.dumps({k: state.get(k) for k in ("visible", "greyed", "alpha", "tip")}, default=str))
                await show_new(c, base_after, f"row {row} after the click")
                base = await snapshot(c)
        say("--- worn after the look (must be unchanged):",
            sorted(entry["gid"] for entry in await game.raw_items() if entry["worn"]) == sorted(entry["gid"] for entry in raw if entry["worn"]))
    finally:
        with contextlib.suppress(Exception):
            if opened:
                say("closing the backpack:", await game.close_backpack())
        with contextlib.suppress(Exception):
            await c.hook_handler.write_mouse_position(mac_adapter.PARKED, mac_adapter.PARKED)
        if held:
            with contextlib.suppress(Exception):
                await c.mouse_handler.__aexit__(None, None, None)
        await c.close()
        say("closed; game running:", c.is_running())


asyncio.run(main())
