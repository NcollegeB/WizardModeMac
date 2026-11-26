"""Automatic gear: wear the best of what the wizard already owns (not in Deimos).

Whenever the backpack's contents or the wizard's level change, every hat, robe, pair of
boots, wand, athame, amulet and ring he carries is compared with what he wears
(`gear_chooser.py`, using the stats in the game's own data files, `gear_data.py`). If
something he may wear is clearly better, the engine opens the backpack, selects it and
presses Equip, then checks in the client's memory that it is now worn.

It never buys, sells, trashes or feeds anything and never touches pets or mounts. In the
backpack it only ever presses an item's row and the Equip button (and answers the game's
own question when a deck goes on, see below).

Decks (asked for on 2026-11-25) are compared by damage, then card room, then treasure card
slots (gear_chooser), and swapped so that his cards are not lost:
- before the swap, the cards in the deck he wears are read from memory;
- a deck that is still empty makes the game ask "Would you like to copy the spells from your
  old deck to your empty deck?" (GUI2.lang, "Equipping Empty Deck"); that is answered Yes;
- afterwards the new deck's cards are read from memory. Every card of the old deck must be
  there, as far as the new deck's own limits allow;
- if they are not (the new deck was not empty, or the question did not come), the cards are
  copied through the deck page (deck_update.copy_into_worn_deck), and if that fails too the
  old deck goes back on. The old deck keeps its own cards all along, so nothing is lost;
- then the deck update is asked to look again (it fills the extra room if it is on).

What keeps the wrong thing from being worn:
- an item is chosen only if its level and school requirements are understood and met;
- the row to select is found by the item's name, and nothing is pressed when no row carries it;
- after every press of Equip the worn items are read back from memory, and a slot that
  cannot be brought to the chosen item is put back to what was worn before;
- the wizard's own totals (health, mana, damage, resist, accuracy, pierce, critical, block,
  power pip chance), as the game reports them, are saved before and after every swap. A swap
  stays only if the totals are worth more afterwards; if they are worth less, or nothing
  moved though the item's stats said it should, the old item goes back on and the new one
  is not tried again;
- any other box the game shows after Equip is answered No and logged;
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
from gear_data import DECK

CHECK_EVERY = 15.0       # seconds between looks at the backpack's contents
RETRY_AFTER = 300.0      # after a visit that went wrong
MAX_FAILURES = 3         # per backpack state
VISIT_SECONDS = 120.0    # under the engine's 180 s "nothing changed" limit
MOB_DISTANCE = 1500.0
ROWS_PER_PAGE = 8
MAX_PAGES = 12
RECORD_FILE = "auto-equip.json"
DECK_COPY_FILE = "auto-equip-deck.json"   # a deck swap whose cards are still being copied
DECK_PRESS_TICKS = 40    # a quarter second each: how long a deck press may take, the copy question included
DECK_SETTLE_TICKS = 4    # after a deck is on, how long a question about its cards may take to come
CARDS_SECONDS = 8.0      # how long the copied cards are given to show up in memory
COPY_SECONDS = 75.0      # copying through the deck page
COPY_TRIES = 3           # interrupted copies before the old deck goes back on
COPY_QUESTION = "copy the spells from your old deck"
CACHE_FILE = "gear-cache.json"
SCHOOL_IDS = {2343174: "Fire", 72777: "Ice", 83375795: "Storm", 2448141: "Myth", 2330892: "Life",
              78318724: "Death", 1027491821: "Balance"}
SCHOOL_ORDER = ("Fire", "Ice", "Storm", "Myth", "Life", "Death", "Balance")   # the order of the game's per-school stat lists

_engine = {"emit": lambda kind, **data: None, "state": {}, "flags": {}, "run_dir": None}
_run = {"checked": 0.0, "note": "", "settled": None, "planned": None, "failures": {}, "left_open": False,
        "library": None, "said": set(), "waiting_since": None, "rejected": {}, "deck_copy": None, "boxes": []}
STATS_SETTLE_SECONDS = 6.0   # how long the game's totals are given to follow a swap
_sleep = asyncio.sleep
_now = time.time


def configure(emit, state, flags, run_dir):
    """Called once by engine.py."""
    _engine.update(emit=emit, state=state, flags=flags, run_dir=run_dir)
    _run.update(checked=0.0, note="", settled=None, planned=None, failures={}, left_open=False, library=None,
                said=set(), waiting_since=None, rejected={}, deck_copy=_load_deck_copy(), boxes=[])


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
    if kind in ("auto_equip_start", "auto_equip_done", "gear_equipped", "gear_equip_failed", "gear_row", "gear_undone",
                "gear_box", "gear_deck_copied", "gear_deck_restored"):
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


def _load_deck_copy():
    if not _engine["run_dir"]:
        return None
    with contextlib.suppress(OSError, ValueError, TypeError):
        with open(os.path.join(_engine["run_dir"], DECK_COPY_FILE), encoding="utf-8") as f:
            body = json.load(f)
        if isinstance(body, dict) and body.get("new"):
            body["target"] = {int(k): v for k, v in (body.get("target") or {}).items()}
            body["old_cards"] = {int(k): v for k, v in (body.get("old_cards") or {}).items()}
            return body
    return None


def _store_deck_copy(pending):
    """Kept in a file too, so an engine restart in the middle of a copy finishes it."""
    _run["deck_copy"] = pending
    if not _engine["run_dir"]:
        return
    path = os.path.join(_engine["run_dir"], DECK_COPY_FILE)
    with contextlib.suppress(OSError, TypeError, ValueError):
        if pending is None:
            if os.path.exists(path):
                os.remove(path)
            return
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(pending, f, sort_keys=True, default=str)
        os.replace(path + ".tmp", path)


def _tell_deck(reason) -> bool:
    """Ask the deck update to look at the deck again; it does nothing while it is switched off."""
    try:
        import deck_update
        deck_update.request_rebuild(reason)
        return True
    except Exception:
        return False


def _deck_update_busy() -> bool:
    try:
        import deck_update
        return bool(deck_update._run.get("busy"))
    except Exception:
        return False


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
    if _engine["state"].get("side_task") or _deck_update_busy() or not await game.idle_in_world():
        return False  # another side task has a window open, or a scene or popup is on
    zone = await game.zone()
    if not zone:
        return False  # between zones; any world will do once he is in one (Krokotopia and on)
    if _run["deck_copy"]:
        # A deck went on and his cards are not all in it yet: that comes before anything else.
        if await game.book_open() or await game.mobs_near(MOB_DISTANCE):
            return False
        _engine["state"]["side_task"] = "auto equip"
        try:
            await _finish_deck_copy(game)
        finally:
            _engine["state"]["side_task"] = None
        return True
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
    # An item taken off again because the game showed no gain from it is not offered twice.
    owned = [entry for entry in owned if entry.equipped or entry.gid not in _run["rejected"]]
    found = gear_chooser.plan(owned, level, school, health)
    if mark != _run["planned"]:
        _run["planned"] = mark
        _emit("gear_plan", dryRun=dry_run, items=len(raw), gear=len(owned), totals=await game.wizard_stats(),
              rejected=sorted(_run["rejected"]), **gear_chooser.plan_json(found))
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
    if _run["deck_copy"] and not _run["left_open"]:
        _engine["state"]["side_task"] = "auto equip"
        try:
            await _finish_deck_copy(game)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _emit("gear_deck_copy_error", error=repr(exc)[:300])
        finally:
            _engine["state"]["side_task"] = None
    return True


def _settle(mark, found, outcome):
    done = [r for r in outcome["results"] if r["result"] == "equipped"]
    undone = [r for r in outcome["results"] if r["result"] == "undone"]
    failed = [r for r in outcome["results"] if r["result"] not in ("equipped", "undone")]
    whole = outcome["opened"] and not failed and len(done) + len(undone) == len(found.swaps)
    why = outcome.get("why") or next((r.get("why") for r in failed), None)
    before, after = outcome.get("statsBefore") or {}, outcome.get("statsAfter") or {}
    changes = gear_chooser.totals_changes(before, after, found.school)
    said = []
    if done:
        said.append("Equipped " + ", ".join(r["item"] for r in done) + (": " + ", ".join(changes) if changes else ""))
        deck = next((r for r in done if r["slot"] == DECK), None)
        if deck and deck.get("copiedBy") == "the game":
            said.append(f"His cards were copied into {deck['item']}")
        elif deck and deck.get("copiedBy") == "pending":
            said.append(f"Copying his cards into {deck['item']}")
    if undone:
        said.append("Took off again (the game showed no gain): " + ", ".join(r["item"] for r in undone))
    if whole:
        _run["failures"].pop(mark, None)
    else:
        failure = _run["failures"].get(mark)
        _run["failures"] = {mark: {"count": (failure["count"] if failure else 0) + 1, "at": _now()}}
        said.append(f"Auto equip did not finish: {why}")
    _note(". ".join(said))
    # Wearing something new changes the signature, so the next look plans afresh either way.
    _emit("auto_equip_done", opened=outcome["opened"], why=why, results=outcome["results"],
          equipped=[r["item"] for r in done], undone=[r["item"] for r in undone], complete=whole,
          statsBefore=before, statsAfter=after, changes=changes,
          damageBefore=before.get("damage"), damageAfter=after.get("damage"))
    _record({"at": _now(), "dryRun": False, "plan": gear_chooser.plan_json(found), "outcome": outcome, "changes": changes,
             "damageBefore": before.get("damage"), "damageAfter": after.get("damage")})


# --- one visit to the backpack ------------------------------------------------------------------

async def _visit(game, found) -> dict:
    outcome = {"opened": False, "why": None, "results": [], "statsBefore": await game.wizard_stats(), "statsAfter": None}
    released = await game.prepare()
    if released:
        _emit("auto_equip_released_keys", keys=released)
    if not await game.open_backpack():
        outcome["why"] = "the backpack did not open" + (" while a message box is on screen" if await game.message_box() else "")
        return outcome
    outcome["opened"] = True
    try:
        # The deck last: its cards may still need copying through the deck page, which can
        # only open once the backpack is closed.
        for swap in sorted(found.swaps, key=lambda swap: swap.slot == DECK):
            if _engine["state"].get("stop") or not await game.free():
                outcome["why"] = "interrupted"
                break
            name = swap.new.owned.item.name
            if swap.slot == DECK:
                result = await _swap_deck(game, swap, found.school)
            else:
                before = await game.wizard_stats()
                result = await _equip_one(game, swap)
                if result["result"] == "equipped":
                    await _check_gain(game, swap, found.school, before, result)
            outcome["results"].append(result)
            if result["result"] == "equipped":
                _emit("gear_equipped", slot=swap.slot, item=name, replaced=swap.old.owned.item.name if swap.old else None,
                      gain=round(swap.gain, 2), row=result.get("row"), page=result.get("page"), presses=result.get("presses"),
                      verdict=result.get("verdict"), changes=result.get("changes"),
                      **({key: result.get(key) for key in ("cardsBefore", "cardsAfter", "copiedBy", "room")} if swap.slot == DECK else {}))
            elif result["result"] == "undone":
                _emit("gear_undone", slot=swap.slot, item=name, why=result.get("why"), restored=result.get("restored"),
                      verdict=result.get("verdict"), changes=result.get("changes"))
            else:
                _emit("gear_equip_failed", slot=swap.slot, item=name, why=result.get("why"), restored=result.get("restored"))
            if result.get("stop"):
                outcome["why"] = result.get("why")
                break
    finally:
        with contextlib.suppress(Exception):
            outcome["statsAfter"] = await game.wizard_stats()
    return outcome


async def _deck_spells(cards) -> dict:
    """{spell template id: {"name", "school"}} from the game's files, for the cards of a deck."""
    books = library()
    return await asyncio.to_thread(lambda: {template: books.spell(template) for template in cards or {}})


async def _wait_for_cards(game, target, room):
    """The worn deck's cards once they cover `target`, or as they are after CARDS_SECONDS."""
    now, waited = await game.deck_cards(), 0.0
    while copy_shortfall(target, room, now) and waited < CARDS_SECONDS:
        await _sleep(0.5)
        waited += 0.5
        now = await game.deck_cards()
    return now


def _names(cards) -> dict:
    """{template id: copies} -> {"Ghoul": 3, ...} for logs, with the ids the files do not name."""
    books = library()
    out = {}
    for template, count in (cards or {}).items():
        spell = books.spell(template) if books is not None else None
        out[(spell or {}).get("name") or str(template)] = count
    return out


async def _swap_deck(game, swap, school) -> dict:
    """Put a better deck on without losing his cards (see the module text)."""
    name = swap.new.owned.item.name
    old_cards = await game.deck_cards()
    if old_cards is None:
        return {"slot": DECK, "item": name, "result": "failed",
                "why": "the cards in the deck he wears could not be read, so the deck was not changed"}
    spells = await _deck_spells(old_cards)
    target, room = copy_target(old_cards, swap.new.owned.item.deck, spells, school)
    _run["boxes"] = []
    result = await _equip_one(game, swap)
    result["room"] = list(swap.new.room)
    if result["result"] != "equipped":
        return result
    asked = [box for box in _run["boxes"] if box["slot"] == DECK and COPY_QUESTION in box["caption"]]
    now = await _wait_for_cards(game, target, room)
    result.update(cardsBefore=_names(old_cards), cardsAfter=_names(now), copyQuestion=[box["answer"] for box in asked])
    if not copy_shortfall(target, room, now):
        result["copiedBy"] = "the game" if any(box["answer"] == "yes" for box in asked) else "nothing needed"
        _emit("gear_deck_copied", item=name, by=result["copiedBy"], cards=result["cardsAfter"])
        _tell_deck(f"deck changed to {name}")
        return result
    # The deck is on but his cards are not all in it. They are copied through the deck page
    # once the backpack is closed (_finish_deck_copy); the old deck still holds them.
    pending = {"new": swap.new.owned.gid, "newName": name, "old": swap.old.owned.gid if swap.old else None,
               "oldName": swap.old.owned.item.name if swap.old else None, "old_cards": old_cards, "target": target,
               "room": room, "names": {spells[t]["name"]: n for t, n in target.items() if spells.get(t)},
               "unnamed": [t for t in target if not spells.get(t)], "tries": 0}
    _store_deck_copy(pending)
    result["copiedBy"] = "pending"
    return result


async def _worn_deck(game):
    """gid of the deck worn now, or None."""
    for entry in await game.raw_items() or []:
        item = library().item(entry["template"]) if entry["worn"] else None
        if item is not None and item.slot == DECK:
            return entry["gid"]
    return None


async def _finish_deck_copy(game) -> dict:
    """The new deck is on and his cards are not all in it yet: copy them through the deck
    page. If that cannot be done, the old deck, which still holds them, goes back on."""
    pending = _run["deck_copy"]
    if await _worn_deck(game) != pending["new"]:
        # Someone changed decks since (by hand, between two runs of the engine): the copy
        # belongs to a deck that is not worn, and the page would change the wrong deck.
        _store_deck_copy(None)
        _emit("gear_deck_copy_dropped", item=pending["newName"], why="another deck is worn now")
        return {"copied": False, "why": "another deck is worn now"}
    why, interrupted = None, False
    if pending["unnamed"]:
        why = "some of his cards could not be named from the game's files"
    else:
        try:
            await asyncio.wait_for(game.copy_cards(pending["names"], f"deck changed to {pending['newName']}"), COPY_SECONDS)
        except asyncio.TimeoutError:
            why = "copying through the deck page took too long"
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            interrupted = type(exc).__name__ == "Interrupted"
            why = str(exc)[:200] or type(exc).__name__
    now = await _wait_for_cards(game, pending["target"], pending["room"])
    if not copy_shortfall(pending["target"], pending["room"], now):
        _store_deck_copy(None)
        _emit("gear_deck_copied", item=pending["newName"], by="the deck page", cards=_names(now))
        _note(f"Equipped {pending['newName']} and copied his cards into it")
        _tell_deck(f"deck changed to {pending['newName']}")
        return {"copied": True}
    pending["tries"] += 1
    if interrupted and pending["tries"] < COPY_TRIES:
        _store_deck_copy(pending)
        _note(f"{pending['newName']} is on; copying his cards into it was interrupted ({why}) and will go on")
        return {"copied": False, "again": True, "why": why}
    restored = await _restore_old_deck(game, pending)
    _run["rejected"][pending["new"]] = "his cards could not be copied into it"
    _store_deck_copy(None)
    why = why or "his cards did not all arrive in the new deck"
    _emit("gear_deck_restored", item=pending["newName"], back=pending["oldName"], restored=restored, why=why,
          missing=[[str(t), want, have] for t, want, have in copy_shortfall(pending["target"], pending["room"], now)][:20])
    _note(f"Put {pending['oldName']} back on: {why}" if restored else
          f"{pending['newName']} is on without all his cards and {pending['oldName']} could not be put back: {why}")
    return {"copied": False, "restored": restored, "why": why}


async def _restore_old_deck(game, pending) -> bool:
    """Put the old deck back on and check its cards are all still there."""
    if pending["old"] is None:
        return False
    if not await game.open_backpack():
        return False
    try:
        by_gid = await _slot_gids(game, DECK)
        _run["boxes"] = []
        worn, _row, _page, _presses, _why = await _put_on(game, DECK, pending["old"], pending["oldName"], by_gid)
    finally:
        await game.close_backpack()
    if worn != pending["old"]:
        return False
    now = await _wait_for_cards(game, pending["old_cards"], 0)
    return not copy_shortfall(pending["old_cards"], 0, now)


async def _check_gain(game, swap, school, before, result):
    """The user's check (2026-11-24): save the wizard's totals before and after, so it is
    known for sure that something went up. A swap the game's own numbers do not bear out
    is undone and the item is not offered again."""
    expects = gear_chooser.measurable(swap.new.owned.item, school) or bool(swap.old and gear_chooser.measurable(swap.old.owned.item, school))
    after = await game.wizard_stats()
    waited = 0.0
    while expects and before and after == before and waited < STATS_SETTLE_SECONDS:
        await _sleep(0.25)   # the totals follow a moment after the item is on
        waited += 0.25
        after = await game.wizard_stats()
    verdict, gain = gear_chooser.judge(before, after, expects)
    changes = gear_chooser.totals_changes(before or {}, after or {}, school)
    result.update(verdict=verdict, measuredGain=gain, changes=changes, statsBefore=before, statsAfter=after,
                  damageBefore=(before or {}).get("damage"), damageAfter=(after or {}).get("damage"))
    _emit("gear_stats", slot=swap.slot, item=swap.new.owned.item.name, verdict=verdict, measuredGain=gain, expectedGain=round(swap.gain, 2),
          changes=changes, before=before, after=after, damageBefore=result["damageBefore"], damageAfter=result["damageAfter"])
    if verdict not in ("worse", "no gain"):
        return
    name = swap.new.owned.item.name
    _run["rejected"][swap.new.owned.gid] = verdict
    by_gid = await _slot_gids(game, swap.slot)
    if swap.old is not None:
        worn, _row, _page, _presses, _why = await _put_on(game, swap.slot, swap.old.owned.gid, swap.old.owned.item.name, by_gid)
        restored = worn == swap.old.owned.gid
    else:
        restored = await _take_off(game, swap.slot, swap.new.owned.gid, name, by_gid)
    why = (f"the game's totals were worth less with {name} on" if verdict == "worse"
           else f"nothing in the game's totals went up with {name} on")
    result.update(result="undone", why=why + ("" if restored else "; the slot could not be put back as it was"),
                  restored=restored, stop=not restored)


async def _take_off(game, slot, gid, name, by_gid) -> bool:
    """Take off an item that went into an empty slot: Equip on a worn item's row takes it off."""
    seen = await _survey(game, slot) or []
    places = [(page, row) for page, row, texts, worn in seen if worn and name_match(texts, name)]
    for page, row in places[:1]:
        await game.first_page()
        for _ in range(page):
            await game.next_page()
        await game.select_row(row)
        if await game.equip_ready():
            await _press_and_read(game, slot, by_gid, gid)
    return await _worn_in_slot(game, slot, by_gid) is None


async def _slot_gids(game, slot) -> dict:
    by_gid = {}
    for entry in await game.raw_items() or []:
        item = library().item(entry["template"])
        if item is not None and item.slot == slot:
            by_gid[entry["gid"]] = slot
    return by_gid


async def _worn_in_slot(game, slot, by_gid):
    """gid of the item worn in `slot` now (None for an empty slot), read from memory."""
    for entry in await game.raw_items() or []:
        if entry["worn"] and entry["gid"] in by_gid and by_gid[entry["gid"]] == slot:
            return entry["gid"]
    return None


async def _press_and_read(game, slot, by_gid, before):
    """Press Equip and wait for the worn item in this slot to change. Returns the gid worn after.
    A box the game shows meanwhile is answered (box_choice)."""
    await game.press_equip()
    worn, settled = before, 0
    for _ in range(DECK_PRESS_TICKS if slot == DECK else 12):
        await _sleep(0.25)
        box = await game.read_box()
        if box is not None:
            await _answer_box(game, slot, box)
            settled = 0
            continue
        worn = await _worn_in_slot(game, slot, by_gid)
        if worn != before:
            settled += 1
            if slot != DECK or settled >= DECK_SETTLE_TICKS:  # a deck can ask about its cards right after it is on
                break
    return worn


async def _answer_box(game, slot, box):
    button, answer, why = box_choice(slot, box)
    _run["boxes"].append({"slot": slot, "caption": plain(box.get("caption")), "answer": answer})
    _emit("gear_box", slot=slot, title=plain(box.get("title")), caption=plain(box.get("caption"))[:200],
          buttons=[[name, plain(text), bool(visible)] for name, text, visible in box.get("buttons", [])],
          pressing=button, answer=answer, why=why)
    if button:
        await game.press_box_button(button)
    else:
        await game.dismiss_box()
    await _sleep(0.5)


def copy_target(old_cards, deck, spells, school) -> tuple:
    """({spell template id: copies}, room): what the new deck should hold after his old deck's
    cards are copied into it, as far as its own limits allow, and how many cards it holds."""
    own, other = gear_chooser.deck_copies(deck or {}, school)
    target = {}
    for template, count in (old_cards or {}).items():
        spell_school = str((spells.get(template) or {}).get("school") or "")
        if not spell_school:
            cap = min(own, other)
        elif spell_school.casefold() == str(school or "").casefold():
            cap = own
        else:
            cap = other
        target[template] = min(int(count), cap) if cap > 0 else int(count)
    return target, int((deck or {}).get("maxSpells") or 0)


def copy_shortfall(target, room, now) -> list:
    """[(template id, wanted, held)] for every card of the old deck the new one holds fewer of
    than it should; [] when nothing is missing. When the new deck cannot hold them all, it
    must at least be full of them (which ones the game keeps is its own choice)."""
    if now is None:
        return [("unreadable", sum(target.values()), 0)]
    if room and sum(target.values()) > room:
        held = sum(min(now.get(template, 0), count) for template, count in target.items())
        return [] if held >= room else [("total", room, held)]
    return [(template, count, now.get(template, 0)) for template, count in sorted(target.items()) if now.get(template, 0) < count]


def box_choice(slot, box) -> tuple:
    """(button to press or None, "yes"/"no", why) for a box the game shows after Equip."""
    shown = [(name, plain(text)) for name, text, visible in (box or {}).get("buttons", []) if visible]
    yes = next((name for name, text in shown if text == "yes"), None)
    no = next((name for name, text in shown if text in ("no", "cancel", "not now", "close")), None)
    if slot == DECK and COPY_QUESTION in plain((box or {}).get("caption")):
        if yes:
            return yes, "yes", "the game offers to copy his cards into the empty deck"
        return no, "no", "the copy question's Yes button could not be read"
    return no, "no", "a box auto equip does not expect"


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
    """Every row of this slot's tab: [(page, row, texts, worn)], first page first. None if the tab is not there."""
    if not await game.show_slot(slot):
        return None
    await game.first_page()
    seen = []
    for page in range(MAX_PAGES):
        for entry in await game.rows():
            seen.append((page, entry["row"], entry["texts"], bool(entry.get("worn"))))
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
    readable = any(texts for _page, _row, texts, _worn in seen)
    if readable:
        # A row marked as worn is never pressed: Equip on it would take that item off. (Two
        # copies of one item show the same name; the worn copy carries the mark.)
        ranked = sorted(((name_match(texts, name), page, row) for page, row, texts, worn in seen if not worn),
                        key=lambda found: (-found[0], found[1], found[2]))
        places = [(page, row) for match, page, row in ranked if match]
        if not places:
            _emit("gear_rows_seen", slot=slot, wanted=name, rows=[[page, row, texts[:3], worn] for page, row, texts, worn in seen][:40])
            return await _worn_in_slot(game, slot, by_gid), None, None, 0, f"no row on the {slot} tab is named {name}"
    else:
        places = [(page, row) for page, row, _texts, _worn in seen]
    worn, row, page, presses = await _press_rows(game, slot, target, by_gid, places)
    why = None if worn == target else f"{name} could not be put on from the {slot} tab"
    return worn, row, page, presses, why


async def _equip_one(game, swap) -> dict:
    slot, target = swap.slot, swap.new.owned.gid
    name = swap.new.owned.item.name
    original = swap.old.owned.gid if swap.old else None
    by_gid = await _slot_gids(game, slot)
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

    async def idle_in_world(self) -> bool:
        """Free, with no cinematic, conversation or popup for the last few seconds."""
        if not await self.free():
            return False
        import world_state
        return await world_state.settled(self.client, world_state.UI_QUIET_SECONDS)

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
                    # The low half is the template id the data files use; the high half is
                    # the same for every item (seen live: 2304).
                    template = await thing.template_id_full() & 0xFFFFFFFF
                    if gid and template:
                        out.append({"gid": gid, "template": template, "worn": worn})
            return out
        except Exception:
            return None

    async def _pointers(self, behavior, offset, most) -> list:
        """The objects of a shared linked list, with a limit on its length."""
        from wizwalker.constants import Primitive
        size = await behavior.read_value_from_offset(offset + 8, Primitive.int32)
        if not 0 <= size <= most:
            raise ValueError(f"list length reads {size}")
        head = await behavior.read_value_from_offset(offset, Primitive.int64)
        node = await behavior.read_typed(head, Primitive.int64)
        out = []
        for _ in range(size):
            address = await behavior.read_typed(node + 16, Primitive.int64)
            if address:
                out.append(address)
            node = await behavior.read_typed(node, Primitive.int64)
        return out

    async def deck_cards(self):
        """{spell template id: copies} in the deck worn now, from memory: {} when no deck is worn
        or it is empty, None when it cannot be read. A deck item carries a BasicDeckBehavior
        whose spell list (+0x78) holds SpellData entries: template id +0x48, copies +0x50
        (wizwalker's deck_behavior.py; read live on r814545 by the deck update's probe)."""
        from wizwalker.constants import Primitive
        try:
            equipment = await self.client.client_object.try_get_equipment_behavior()
            if equipment is None:
                return None
            for thing in await self._list(equipment, 120):
                behavior = await thing.search_behavior_by_name(gear_data.DECK_BEHAVIOR)
                if not behavior:
                    continue
                cards = {}
                for address in await self._pointers(behavior, 120, 200):
                    template = await behavior.read_typed(address + 72, Primitive.uint32)
                    copies = await behavior.read_typed(address + 80, Primitive.uint32)
                    if template and 0 < copies <= 64:
                        cards[template] = cards.get(template, 0) + copies
                return cards
            return {}
        except Exception:
            return None

    async def _box_window(self):
        from src.utils import get_window_from_path
        for path in ([MESSAGE_BOX], ["WorldView", MESSAGE_BOX]):
            with contextlib.suppress(Exception):
                box = await get_window_from_path(self.client.root_window, path)
                if box and await box.is_visible():
                    return box
        return None

    async def read_box(self):
        """A message box on screen: {"title", "caption", "buttons": [(name, text, visible)]}, or None.
        The names are the game's own (GUI/MessageBoxWindow.gui, as spell training found them)."""
        window = await self._box_window()
        if window is None:
            return None

        async def text(name):
            with contextlib.suppress(Exception):
                found = await _named(window, name)
                return (await found.maybe_text() or "") if found else ""
            return ""

        buttons = []
        for name in ("leftButton", "centerButton", "rightButton"):
            with contextlib.suppress(Exception):
                for button in await window.get_windows_with_name(name):
                    label = ""
                    with contextlib.suppress(Exception):
                        label = await button.maybe_text() or ""
                    buttons.append((name, label, bool(await button.is_visible())))
        return {"title": await text("TitleText"), "caption": await text("CaptionText"), "buttons": buttons}

    async def press_box_button(self, name):
        window = await self._box_window()
        button = await _named(window, name) if window else None
        if button is not None:
            await self._click(button)

    async def dismiss_box(self):
        """Esc, which cancels a box whose buttons cannot be read."""
        from wizwalker import Keycode
        await self._tap(Keycode.ESC)

    async def copy_cards(self, names, reason):
        """Make the worn deck hold `names` ({card name: copies}) through the deck page."""
        import deck_update
        return await deck_update.copy_into_worn_deck(self.client, names, reason)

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

    async def _floats(self, stats, offset):
        """A vector of floats inside the stats object, with a limit on its length."""
        import struct
        from wizwalker.constants import Primitive
        start = await stats.read_value_from_offset(offset, Primitive.int64)
        end = await stats.read_value_from_offset(offset + 8, Primitive.int64)
        count = (end - start) // 4
        if not start or not 0 < count <= 64:
            return None
        return list(struct.unpack(f"<{count}f", await stats.read_bytes(start, count * 4)))

    async def wizard_stats(self) -> dict:
        """The wizard's own totals as the game holds them, for his school: what the character
        sheet shows. Anything that cannot be read, or reads as nonsense, is left out."""
        stats, out = self.client.stats, {}
        index = SCHOOL_ORDER.index((await self.school())[1]) if (await self.school())[1] in SCHOOL_ORDER else None

        def sane(value, low, high):
            return isinstance(value, (int, float)) and value == value and low <= value <= high

        for key, read in (("health", stats.max_hitpoints), ("mana", stats.max_mana)):
            with contextlib.suppress(Exception):
                value = await read()
                if sane(value, 1, 1000000):
                    out[key] = int(value)
        # key: (per-school vector offset, all-schools reader, shown as a percent, averaged over the seven schools)
        table = {"damage": (352, stats.dmg_bonus_percent_all, True, False), "flatDamage": (376, stats.dmg_bonus_flat_all, False, False),
                 "accuracy": (400, stats.acc_bonus_percent_all, True, False), "pierce": (424, stats.ap_bonus_percent_all, True, False),
                 "resist": (448, stats.dmg_reduce_percent_all, True, True), "flatResist": (472, stats.dmg_reduce_flat_all, False, True),
                 "critical": (664, stats.critical_hit_rating_all, False, False), "block": (688, stats.block_rating_all, False, True)}
        for key, (offset, read_all, percent, averaged) in table.items():
            with contextlib.suppress(Exception):
                values, everything = await self._floats(stats, offset), await read_all()
                if values is None or len(values) < len(SCHOOL_ORDER) or (index is None and not averaged):
                    continue
                own = sum(values[:len(SCHOOL_ORDER)]) / len(SCHOOL_ORDER) if averaged else values[index]
                total = (own + everything) * (100.0 if percent else 1.0)
                if sane(total, -1000, 100000):
                    out[key] = round(total, 1)
        with contextlib.suppress(Exception):
            value = await stats.power_pip_bonus_percent_all() * 100.0
            if sane(value, -100, 1000):
                out["powerPip"] = round(value, 1)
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
            # A tab with one page of items hides the label and leaves the old text in it.
            if await label.is_visible():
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
        """The rows on this page that hold an item: [{"row": 0..7, "texts": [name], "worn": bool}].

        The client keeps eight row windows named Item_1 .. Item_8 (the game's own equipment
        tutorial points its arrow at "Item_1"). Seen live on 2026-11-24: a row's text is the
        item's name, an unused row has no text, and the "fist" window inside a row is visible
        when that item is being worn. The worn item is listed first on its slot's tab."""
        page = await self.page()
        self._row_windows, out, windows = {}, [], 0
        if page is None:
            return out
        for number in range(1, ROWS_PER_PAGE + 1):
            window = await _named(page, f"Item_{number}")
            if window is None or not await window.is_visible():
                continue
            windows += 1
            text, worn = "", False
            with contextlib.suppress(Exception):
                text = (await window.maybe_text() or "").strip()
            with contextlib.suppress(Exception):
                for child in await window.children():
                    if await child.name() == "fist" and await child.is_visible():
                        worn = True
            if not plain(text):
                continue
            self._row_windows[number - 1] = window
            out.append({"row": number - 1, "texts": [text[:80]], "worn": worn})
        if not windows:
            out = [{"row": row, "texts": [], "worn": False} for row in range(len(await self.row_points()))]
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
