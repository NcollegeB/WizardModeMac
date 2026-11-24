"""Automatic gear: wear the best of what the wizard already owns (not in Deimos).

Whenever the backpack's contents or the wizard's level change, every hat, robe, pair of
boots, wand, athame, amulet and ring he carries is compared with what he wears
(`gear_chooser.py`, using the stats in the game's own data files, `gear_data.py`). If
something he may wear is clearly better, the engine opens the backpack, selects it and
presses Equip, then checks in the client's memory that it is now worn.

It never buys, sells, trashes or feeds anything, never touches decks, pets or mounts, and
only ever presses two things in the backpack: an item's row and the Equip button.

What keeps the wrong thing from being worn:
- an item is chosen only if its level and school requirements are understood and met;
- the row to select is found by the item's name, and nothing is pressed when no row carries it;
- after every press of Equip the worn items are read back from memory, and a slot that
  cannot be brought to the chosen item is put back to what was worn before;
- nothing is pressed while a duel, a dialogue or a loading screen is up, or with a mob close by;
- a plan that failed is not tried again until the backpack or the level changes.

Dry run (the default) works out the plan and reports it without opening the backpack.

`Game` is the only part that touches the client; the rest runs against a stand-in in
Tests/EngineTests.
"""
import asyncio
import contextlib
import json
import os
import time

import gear_chooser
import gear_data
from gear_chooser import Owned

CHECK_EVERY = 15.0       # seconds between looks at the backpack's contents
RETRY_AFTER = 300.0      # after a visit that went wrong
MAX_FAILURES = 3         # per backpack state
VISIT_SECONDS = 120.0    # under the engine's 180 s "nothing changed" limit
MOB_DISTANCE = 1500.0
ROWS_PER_PAGE = 8
MAX_PAGES = 12
RECORD_FILE = "auto-equip.json"
CACHE_FILE = "gear-cache.json"
SCHOOL_IDS = {2343174: "Fire", 72777: "Ice", 83375795: "Storm", 2448141: "Myth", 2330892: "Life",
              78318724: "Death", 1027491821: "Balance"}

_engine = {"emit": lambda kind, **data: None, "state": {}, "flags": {}, "run_dir": None}
_run = {"checked": 0.0, "note": "", "settled": None, "planned": None, "failures": {}, "left_open": False,
        "library": None, "said": set(), "waiting_since": None}
_sleep = asyncio.sleep
_now = time.time


def configure(emit, state, flags, run_dir):
    """Called once by engine.py."""
    _engine.update(emit=emit, state=state, flags=flags, run_dir=run_dir)
    _run.update(checked=0.0, note="", settled=None, planned=None, failures={}, left_open=False, library=None,
                said=set(), waiting_since=None)


def status() -> dict:
    """Extra fields for the status file."""
    return {"autoEquipNote": _run["note"]}


def _emit(kind, **data):
    # Logging never stops a visit: the engine's emit prints, and the runtime's console cannot
    # print every character an item name may hold.
    try:
        _engine["emit"](kind, **data)
    except Exception:
        pass
    if kind in ("auto_equip_start", "auto_equip_done", "gear_equipped", "gear_equip_failed", "gear_row"):
        with contextlib.suppress(Exception):
            import mac_adapter
            mac_adapter.trail(kind, **{key: data[key] for key in ("slot", "item", "row", "page", "why", "equipped") if data.get(key) is not None})


def _note(text):
    _run["note"] = text


def _say_once(key, kind, note=None, **data):
    if key not in _run["said"]:
        _run["said"].add(key)
        _emit(kind, **data)
        if note:
            _note(note)


def library():
    if _run["library"] is None:
        cache = os.path.join(_engine["run_dir"], CACHE_FILE) if _engine["run_dir"] else None
        _run["library"] = gear_data.GearLibrary(cache_file=cache)
    return _run["library"]


def _record(body):
    """The last plan and what came of it, for whoever looks into a run afterwards."""
    if not _engine["run_dir"]:
        return
    path = os.path.join(_engine["run_dir"], RECORD_FILE)
    with contextlib.suppress(OSError, TypeError, ValueError):
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(body, f, indent=1, sort_keys=True, default=str)
        os.replace(path + ".tmp", path)


def signature(level, raw) -> tuple:
    """Changes whenever a new look at the gear is worth it: a level gained, an item gained,
    lost, put on or taken off."""
    return (level, tuple(sorted((entry["gid"], entry["template"], bool(entry["worn"])) for entry in raw)))


def _look_up(raw) -> list:
    """Owned items for everything the data files know as an item. Reads files; run off the loop."""
    found, books = [], library()
    for entry in raw:
        item = books.item(entry["template"])
        if item is not None:
            found.append(Owned(gid=entry["gid"], item=item, equipped=bool(entry["worn"])))
    books.save_cache()
    return found


# --- the step the engine calls ----------------------------------------------------------------

async def step(client) -> bool:
    """True when this turn went to the backpack (questing skips its own turn). Never raises."""
    if not _engine["flags"].get("autoEquip"):
        return False
    if _now() - _run["checked"] < CHECK_EVERY:
        return False
    _run["checked"] = _now()
    try:
        return await _step(Game(client))
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        _say_once(("error", repr(exc)[:80]), "auto_equip_error", error=repr(exc)[:300])
        return False


async def _step(game) -> bool:
    flags = _engine["flags"]
    if _run["left_open"]:
        # The last visit was cut short (the engine restarts its loops when it thinks the
        # wizard is stuck) before the backpack could be closed.
        with contextlib.suppress(Exception):
            _run["left_open"] = not await asyncio.wait_for(game.close_backpack(), 15)
    if _engine["state"].get("side_task") or not await game.free():
        return False  # another side task (spell training, a deck update) has a window open
    zone = await game.zone()
    if not zone or not zone.startswith("WizardCity/"):
        return False
    level = await game.level()
    raw = await game.raw_items()
    if not raw:
        _say_once("no items", "auto_equip_no_items", note="Auto equip is waiting: the wizard's items could not be read.")
        return False
    dry_run = bool(flags.get("autoEquipDryRun", True))
    # What was decided for this backpack, level and mode stands until one of them changes
    # (switching the dry run off must act on a plan the dry run only reported).
    mark = (signature(level, raw), dry_run)
    if mark == _run["settled"]:
        return False
    school_id, school = await game.school()
    if school is None:
        _say_once(("school", school_id), "auto_equip_unknown_school", school_id=school_id,
                  note="Auto equip is off: the wizard's school could not be read.")
        return False
    if not library().available():
        _say_once("no data", "auto_equip_no_game_data", note="Auto equip is off: the game's data files were not found.")
        return False
    health = await game.max_health()
    owned = await asyncio.to_thread(_look_up, raw)
    found = gear_chooser.plan(owned, level, school, health)
    if mark != _run["planned"]:
        _run["planned"] = mark
        _emit("gear_plan", dryRun=dry_run, items=len(raw), gear=len(owned), **gear_chooser.plan_json(found))
    if not found.swaps:
        _run["settled"] = mark
        _note("Best gear is already on")
        return False
    if dry_run:
        _run["settled"] = mark
        _emit("auto_equip_would", swaps=[gear_chooser.swap_json(swap) for swap in found.swaps])
        _note("Dry run: would equip " + gear_chooser.describe(found))
        _record({"at": _now(), "dryRun": True, "plan": gear_chooser.plan_json(found)})
        return False
    failure = _run["failures"].get(mark)
    if failure and (failure["count"] >= MAX_FAILURES or _now() - failure["at"] < RETRY_AFTER):
        if failure["count"] >= MAX_FAILURES:
            _run["settled"] = mark
        return False
    if await game.book_open():
        return False  # the player has the backpack or the spell book open; not ours to use or close
    if await game.mobs_near(MOB_DISTANCE):
        if _run["waiting_since"] is None:
            _run["waiting_since"] = _now()
            _note("Better gear found; waiting for a spot with no monsters close by to put it on")
        return False
    _run["waiting_since"] = None

    names = [swap.new.owned.item.name for swap in found.swaps]
    _emit("auto_equip_start", zone=zone, level=level, swaps=[gear_chooser.swap_json(swap) for swap in found.swaps])
    _note("Putting on " + ", ".join(names))
    _engine["state"]["side_task"] = "auto equip"
    outcome = {"opened": False, "why": "the visit took too long", "results": []}
    try:
        outcome = await asyncio.wait_for(_visit(game, found), VISIT_SECONDS)
    except asyncio.TimeoutError:
        pass
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # a failed read mid-visit must not take the calling loop down
        outcome["why"] = f"error: {exc!r}"[:200]
    finally:
        # A cancellation can arrive here a second time, in the middle of closing the window.
        # Whatever happens, the side-task mark comes off.
        _run["left_open"] = True
        try:
            _run["left_open"] = not await asyncio.wait_for(game.close_backpack(), 15)
        except Exception:
            pass
        finally:
            _engine["state"]["side_task"] = None
    _settle(mark, found, outcome)
    return True


def _settle(mark, found, outcome):
    done = [r for r in outcome["results"] if r["result"] == "equipped"]
    failed = [r for r in outcome["results"] if r["result"] != "equipped"]
    whole = outcome["opened"] and not failed and len(done) == len(found.swaps)
    why = outcome.get("why") or next((r.get("why") for r in failed), None)
    if whole:
        _run["failures"].pop(mark, None)
        _note("Equipped " + ", ".join(r["item"] for r in done))
    else:
        failure = _run["failures"].get(mark)
        _run["failures"] = {mark: {"count": (failure["count"] if failure else 0) + 1, "at": _now()}}
        _note((("Equipped " + ", ".join(r["item"] for r in done) + ". ") if done else "") + f"Auto equip did not finish: {why}")
    # Wearing something new changes the signature, so the next look plans afresh either way.
    _emit("auto_equip_done", opened=outcome["opened"], why=why, results=outcome["results"],
          equipped=[r["item"] for r in done], complete=whole)
    _record({"at": _now(), "dryRun": False, "plan": gear_chooser.plan_json(found), "outcome": outcome})


# --- one visit to the backpack ------------------------------------------------------------------

async def _visit(game, found) -> dict:
    outcome = {"opened": False, "why": None, "results": []}
    released = await game.prepare()
    if released:
        _emit("auto_equip_released_keys", keys=released)
    if not await game.open_backpack():
        outcome["why"] = "the backpack did not open" + (" while a message box is on screen" if await game.message_box() else "")
        return outcome
    outcome["opened"] = True
    for swap in found.swaps:
        if _engine["state"].get("stop") or not await game.free():
            outcome["why"] = "interrupted"
            break
        result = await _equip_one(game, swap)
        outcome["results"].append(result)
        if result["result"] == "equipped":
            _emit("gear_equipped", slot=swap.slot, item=swap.new.owned.item.name, replaced=swap.old.owned.item.name if swap.old else None,
                  gain=round(swap.gain, 2), row=result.get("row"), page=result.get("page"), presses=result.get("presses"))
        else:
            _emit("gear_equip_failed", slot=swap.slot, item=swap.new.owned.item.name, why=result.get("why"), restored=result.get("restored"))
            if result.get("stop"):
                outcome["why"] = result.get("why")
                break
    return outcome


async def _worn_in_slot(game, slot, by_gid):
    """gid of the item worn in `slot` now (None for an empty slot), read from memory."""
    for entry in await game.raw_items() or []:
        if entry["worn"] and entry["gid"] in by_gid and by_gid[entry["gid"]] == slot:
            return entry["gid"]
    return None


async def _press_and_read(game, slot, by_gid, before):
    """Press Equip and wait for the worn item in this slot to change. Returns the gid worn after."""
    await game.press_equip()
    worn = before
    for _ in range(12):
        await _sleep(0.25)
        worn = await _worn_in_slot(game, slot, by_gid)
        if worn != before:
            break
    return worn


def plain(text) -> str:
    """Window text without its markup ("<center>Cap of Vigor</center>" -> "cap of vigor")."""
    out, depth = [], 0
    for ch in text or "":
        if ch == "<":
            depth += 1
        elif ch == ">" and depth:
            depth -= 1
        elif not depth:
            out.append(ch)
    return " ".join("".join(out).split()).casefold()


def name_match(texts, name) -> int:
    """2 when one of a row's texts is the item's name, 1 when one contains it, else 0."""
    wanted = plain(name)
    pieces = [plain(text) for text in texts]
    if not wanted:
        return 0
    if wanted in pieces:
        return 2
    return 1 if any(wanted in piece for piece in pieces) else 0


async def _survey(game, slot):
    """Every row of this slot's tab: [(page, row, texts)], first page first. None if the tab is not there."""
    if not await game.show_slot(slot):
        return None
    await game.first_page()
    seen = []
    for page in range(MAX_PAGES):
        for entry in await game.rows():
            seen.append((page, entry["row"], entry["texts"]))
        if not await game.next_page():
            break
    return seen


async def _press_rows(game, slot, target, by_gid, places):
    """Select each (page, row) in turn and press Equip until `target` is worn; memory says
    what each press put on. Returns (worn now, row, page, presses)."""
    presses, current = 0, None
    for page, row in places:
        if not await game.free() or not await game.backpack_open():
            break
        if page != current:
            await game.first_page()
            for _ in range(page):
                await game.next_page()
            current = page
        before = await _worn_in_slot(game, slot, by_gid)
        if before == target:
            return before, None, None, presses
        await game.select_row(row)
        if not await game.equip_ready():
            continue
        worn = await _press_and_read(game, slot, by_gid, before)
        presses += 1
        _emit("gear_row", slot=slot, page=page, row=row, before=before, worn=worn, wanted=target)
        if worn == target:
            return worn, row, page, presses
    return await _worn_in_slot(game, slot, by_gid), None, None, presses


async def _put_on(game, slot, target, name, by_gid):
    """Put `target` on. Rows are found by the item's name; if the rows show no text at all,
    every row is tried in turn and memory decides. Returns (worn, row, page, presses, why)."""
    seen = await _survey(game, slot)
    if seen is None:
        return await _worn_in_slot(game, slot, by_gid), None, None, 0, f"the {slot} tab was not found in the backpack"
    readable = any(texts for _page, _row, texts in seen)
    if readable:
        ranked = sorted(((name_match(texts, name), page, row) for page, row, texts in seen), key=lambda found: (-found[0], found[1], found[2]))
        places = [(page, row) for match, page, row in ranked if match]
        if not places:
            _emit("gear_rows_seen", slot=slot, wanted=name, rows=[[page, row, texts[:3]] for page, row, texts in seen][:40])
            return await _worn_in_slot(game, slot, by_gid), None, None, 0, f"no row on the {slot} tab is named {name}"
    else:
        places = [(page, row) for page, row, _texts in seen]
    worn, row, page, presses = await _press_rows(game, slot, target, by_gid, places)
    why = None if worn == target else f"{name} could not be put on from the {slot} tab"
    return worn, row, page, presses, why


async def _equip_one(game, swap) -> dict:
    slot, target = swap.slot, swap.new.owned.gid
    name = swap.new.owned.item.name
    original = swap.old.owned.gid if swap.old else None
    by_gid = {}
    for entry in await game.raw_items() or []:
        item = library().item(entry["template"])
        if item is not None and item.slot == slot:
            by_gid[entry["gid"]] = slot
    if target not in by_gid:
        return {"slot": slot, "item": name, "result": "failed", "why": "the item is no longer in the backpack"}
    worn, row, page, presses, why = await _put_on(game, slot, target, name, by_gid)
    if worn == target:
        return {"slot": slot, "item": name, "result": "equipped", "row": row, "page": page, "presses": presses}
    # Leave the slot as it was before this visit touched it.
    restored = worn == original
    if not restored and original is not None and await game.backpack_open() and await game.free():
        worn, _row, _page, more, _why = await _put_on(game, slot, original, swap.old.owned.item.name, by_gid)
        presses += more
        restored = worn == original
    return {"slot": slot, "item": name, "result": "failed", "presses": presses, "restored": restored, "stop": not restored,
            "why": why + ("" if restored else "; the slot could not be put back as it was")}


# --- the game -----------------------------------------------------------------------------------

BOOK_PATH = ["WorldView", "DeckConfiguration"]
PAGE_NAME = "InventorySpellbookPage"
PAGE_PATH = BOOK_PATH + [PAGE_NAME]
MESSAGE_BOX = "MessageBoxModalWindow"
BACKPACK_BUTTON = "btnBackpack"


async def _named(window, *names):
    """First window below `window` carrying one of the names."""
    for name in names:
        found = await window.get_windows_with_name(name)
        if found:
            return found[0]
    return None


class Game:
    """Everything auto equip reads from or does to the client."""

    def __init__(self, client):
        self.client = client
        self.ours = False

    # reading -------------------------------------------------------------------------------

    async def free(self) -> bool:
        from src.utils import is_free
        return await is_free(self.client)

    async def zone(self):
        return await self.client.zone_name()

    async def level(self) -> int:
        return await self.client.stats.reference_level()

    async def max_health(self) -> int:
        return await self.client.stats.max_hitpoints()

    async def school(self):
        school_id = await self.client.stats.school_id()
        return school_id, SCHOOL_IDS.get(school_id)

    async def _list(self, behavior, offset) -> list:
        """A shared linked list of objects, with a limit on its length: a wrong offset on a
        new client build must read as "nothing", not as a walk through the whole heap."""
        from wizwalker.constants import Primitive
        from wizwalker.memory.memory_objects.core_object import CoreObject
        size = await behavior.read_value_from_offset(offset + 8, Primitive.int32)
        if not 0 <= size <= 2000:
            raise ValueError(f"item list length reads {size}")
        head = await behavior.read_value_from_offset(offset, Primitive.int64)
        node = await behavior.read_typed(head, Primitive.int64)
        out = []
        for _ in range(size):
            address = await behavior.read_typed(node + 16, Primitive.int64)
            if address:
                out.append(CoreObject(behavior.hook_handler, address))
            node = await behavior.read_typed(node, Primitive.int64)
        return out

    async def raw_items(self):
        """[{"gid", "template", "worn"}] for everything worn and carried, or None if unreadable."""
        try:
            player = self.client.client_object
            equipment = await player.try_get_equipment_behavior()
            inventory = await player.try_get_inventory_behavior()
            if equipment is None or inventory is None:
                return None
            out = []
            for behavior, offset, worn in ((equipment, 120, True), (inventory, 112, False)):
                for thing in await self._list(behavior, offset):
                    gid = await thing.global_id_full()
                    template = await thing.template_id_full()
                    if gid and 0 < template < 2 ** 32:
                        out.append({"gid": gid, "template": template, "worn": worn})
            return out
        except Exception:
            return None

    async def describe_items(self) -> list:
        """Everything the two lists hold, unfiltered and with the template's own name: for the probe."""
        player = self.client.client_object
        out = []
        for getter, offset, worn in ((player.try_get_equipment_behavior, 120, True), (player.try_get_inventory_behavior, 112, False)):
            behavior = await getter()
            if behavior is None:
                out.append({"worn": worn, "error": "no behavior"})
                continue
            try:
                things = await self._list(behavior, offset)
            except Exception as exc:
                out.append({"worn": worn, "error": repr(exc)[:120]})
                continue
            for thing in things:
                entry = {"worn": worn}
                for key, read in (("gid", thing.global_id_full), ("template", thing.template_id_full)):
                    with contextlib.suppress(Exception):
                        entry[key] = await read()
                with contextlib.suppress(Exception):
                    template = await thing.object_template()
                    entry["object"] = await template.object_name()
                    entry["templateId"] = await template.template_id()
                out.append(entry)
        return out

    async def mobs_near(self, distance) -> bool:
        try:
            from src.sprinty_client import SprintyClient
            here = await self.client.body.position()
            for mob in await SprintyClient(self.client).get_mobs():
                if (await mob.location()).distance(here) < distance:
                    return True
        except Exception:
            pass  # the checks before every click still apply
        return False

    async def message_box(self) -> bool:
        with contextlib.suppress(Exception):
            for window in await self.client.root_window.get_windows_with_name(MESSAGE_BOX):
                if await window.is_visible():
                    return True
        return False

    # the backpack window ---------------------------------------------------------------------

    async def page(self):
        """The backpack page if it is on screen."""
        from src.utils import get_window_from_path
        with contextlib.suppress(Exception):
            book = await get_window_from_path(self.client.root_window, BOOK_PATH)
            if not book or not await book.is_visible():
                return None
            page = await get_window_from_path(book, [PAGE_NAME]) or await _named(book, PAGE_NAME)
            if page and await page.is_visible():
                return page
        return None

    async def backpack_open(self) -> bool:
        return await self.page() is not None

    async def book_open(self) -> bool:
        """The spell book on any of its pages; the backpack is one of them."""
        from src.utils import get_window_from_path
        with contextlib.suppress(Exception):
            book = await get_window_from_path(self.client.root_window, BOOK_PATH)
            return bool(book) and await book.is_visible()
        return False

    async def _wait_page(self, shown, seconds) -> bool:
        deadline = time.time() + seconds
        while time.time() < deadline:
            if await self.backpack_open() == shown:
                return True
            await _sleep(0.2)
        return await self.backpack_open() == shown

    async def prepare(self) -> list:
        """A modifier key stuck down inside the runtime makes the game ignore every key sent
        to it; clear it before pressing B."""
        with contextlib.suppress(Exception):
            import mac_adapter
            return [hex(key) for key in mac_adapter.release_stuck_modifiers(False, background_seconds=0.0)]
        return []

    async def _tap(self, key):
        """Exactly one key-down and one key-up: B toggles, so a repeated key-down must not happen."""
        from wizwalker import utils
        with contextlib.suppress(Exception):
            import mac_adapter
            mac_adapter.trail("key", key=key.name, tap=True)
        utils._send_keydown(self.client.window_handle, key)
        await _sleep(0.04)
        utils._send_keyup(self.client.window_handle, key)

    async def _click(self, window):
        await self.client.mouse_handler.click_window(window)

    async def open_backpack(self) -> bool:
        from wizwalker import Keycode
        if await self.backpack_open():
            return True
        self.ours = True
        await self._tap(Keycode.B)
        if await self._wait_page(True, 3.0):
            await _sleep(0.6)  # the page fills in a moment after it appears
            return True
        with contextlib.suppress(Exception):
            # The same thing by mouse: the backpack button in the corner of the screen.
            for button in await self.client.root_window.get_windows_with_name(BACKPACK_BUTTON):
                if await button.is_visible():
                    await self._click(button)
                    break
        if await self._wait_page(True, 3.0):
            await _sleep(0.6)
            return True
        return False

    async def close_backpack(self) -> bool:
        """True when the backpack is closed, or was never opened by this object."""
        from wizwalker import Keycode
        from src.utils import get_window_from_path
        if not self.ours and not _run["left_open"]:
            return True
        for attempt in range(3):
            if not await self.backpack_open():
                break
            with contextlib.suppress(Exception):
                book = await get_window_from_path(self.client.root_window, BOOK_PATH)
                close = await _named(book, "Close_Button") if book and attempt == 1 else None
                if close is not None:
                    await self._click(close)
                else:
                    await self._tap(Keycode.B)
            await self._wait_page(False, 2.0)
        closed = not await self.backpack_open()
        self.ours = not closed
        with contextlib.suppress(Exception):
            import mac_adapter
            await self.client.hook_handler.write_mouse_position(mac_adapter.PARKED, mac_adapter.PARKED)
        return closed

    async def show_slot(self, slot) -> bool:
        """Show only this slot's items. True when the tab was there to click."""
        page = await self.page()
        tab = await _named(page, f"Tab_{slot}") if page else None
        if tab is None or not await tab.is_visible():
            return False
        await self._click(tab)
        await _sleep(0.7)
        return True

    async def _page_numbers(self):
        page = await self.page()
        label = await _named(page, "PageNumber") if page else None
        text = ""
        with contextlib.suppress(Exception):
            text = (await label.maybe_text() or "").replace("<center>", "").replace("</center>", "").strip()
        parts = text.split("/")
        if len(parts) == 2 and parts[0].strip().isdigit() and parts[1].strip().isdigit():
            return int(parts[0]), int(parts[1])
        return 1, 1

    async def _turn(self, name) -> bool:
        page = await self.page()
        button = await _named(page, name) if page else None
        if button is None or not await button.is_visible():
            return False
        await self._click(button)
        await _sleep(0.6)
        return True

    async def next_page(self) -> bool:
        current, total = await self._page_numbers()
        return current < total and await self._turn("rightscroll")

    async def first_page(self):
        for _ in range(MAX_PAGES):
            if (await self._page_numbers())[0] <= 1 or not await self._turn("leftscroll"):
                return

    async def row_points(self) -> list:
        """Where each of the page's eight rows is on screen, for a page whose rows cannot be
        found as windows: each row has a lock marker at its left end and a crowns marker at
        its right end (lock0..7, crowns0..7 in GUI/InventorySpellbookPage.gui), and is clicked
        midway between the two."""
        page = await self.page()
        points = []
        if page is None:
            return points
        for row in range(ROWS_PER_PAGE):
            left, right = await _named(page, f"lock{row}"), await _named(page, f"crowns{row}")
            if left is None or right is None:
                break
            a, b = await left.scale_to_client(), await right.scale_to_client()
            points.append((int((a.x2 + b.x1) / 2), int((a.y1 + a.y2) / 2)))
        return points

    async def rows(self) -> list:
        """The rows on this page: [{"row": 0..7, "texts": [...]}].

        The client makes one window per listed item, named Item_1 .. Item_8 (the game's own
        equipment tutorial, Scripts/Tutorials/Equipment/TutorialEquipment.lua, points its
        arrow at "Item_1"). The texts are whatever the row and the windows inside it show."""
        page = await self.page()
        self._row_windows, out = {}, []
        if page is None:
            return out
        for number in range(1, ROWS_PER_PAGE + 1):
            window = await _named(page, f"Item_{number}")
            if window is None or not await window.is_visible():
                continue
            texts, pending = [], [window]
            while pending and len(texts) < 8:
                current = pending.pop(0)
                with contextlib.suppress(Exception):
                    text = (await current.maybe_text() or "").strip()
                    if text and plain(text):
                        texts.append(text[:80])
                with contextlib.suppress(Exception):
                    pending.extend(await current.children())
            self._row_windows[number - 1] = window
            out.append({"row": number - 1, "texts": texts})
        if not out:
            out = [{"row": row, "texts": []} for row in range(len(await self.row_points()))]
        return out

    async def select_row(self, row):
        window = getattr(self, "_row_windows", {}).get(row)
        if window is not None:
            await self._click(window)
        else:
            points = await self.row_points()
            if row >= len(points):
                return
            await self.client.mouse_handler.click(*points[row])
        await _sleep(0.5)

    async def _equip_button(self):
        page = await self.page()
        return await _named(page, "Equip_Item") if page else None

    async def equip_button_state(self) -> dict:
        button, note = await self._equip_button(), {}
        if button is None:
            return {"missing": True}
        for key, read in (("visible", button.is_visible), ("greyed", button.is_control_grayed), ("alpha", button.alpha)):
            with contextlib.suppress(Exception):
                value = await read()
                note[key] = round(value, 2) if isinstance(value, float) else value
        with contextlib.suppress(Exception):
            note["tip"] = (await button.tip() or "")[:60]
        return note

    async def equip_ready(self) -> bool:
        state = await self.equip_button_state()
        return bool(state.get("visible")) and not state.get("greyed")

    async def press_equip(self):
        button = await self._equip_button()
        if button is not None:
            await self._click(button)
