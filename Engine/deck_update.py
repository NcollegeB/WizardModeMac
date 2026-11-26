"""Keep the wizard's deck in step with the spells he knows.

When it runs. The trained spell list is read from the game's memory every few seconds
(nothing is opened for that). When it differs from the list the deck was last built for,
a rebuild is queued. Other parts of the engine can queue one with `request_rebuild`, and
the app's "Update deck now" does the same. Where the spell list cannot be read from
memory, a change of level queues the check instead.

Where it runs. `step` is called from the questing loop between two quest steps, so
nothing else is steering the wizard while the deck page is open. It waits until the
wizard is idle in the world (no duel, dialogue, cinematic, popup or loading screen for a
few seconds; see world_state) and no monster is close.

What it does. It opens the deck page with the pinned DeckBuilder, reads every known
spell, asks deck_chooser for the deck, and logs it. With dry run on (the default) it
stops there. Otherwise it changes only the cards whose count is wrong, reads the deck
back, and logs the result. Treasure cards and item cards are never touched.

Auto equip uses the same machinery for one more job: after it puts a different deck on, the
cards of the old deck may have to be copied into the new one (`copy_into_worn_deck`).

Settings come from `deck.json` in the engine's run folder, written by the app:
    {"auto": false, "dryRun": true, "keep": ["Card name"], "school": "", "deckSize": 0, "updateNow": 0}
`deck-status.json` is what the app shows; `deck-state.json` remembers what the deck was
last built for. Everything is also in events.jsonl (deck_plan, deck_applied, ...).
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time

import deck_chooser as chooser

SETTINGS_FILE = "deck.json"
STATUS_FILE = "deck-status.json"
STATE_FILE = "deck-state.json"
DECK_WINDOW = ["WorldView", "DeckConfiguration"]
CLOSE_BUTTON = "Close_Button"
BOOK_BUTTON = "btnSpellbook"
MESSAGE_BOX = "MessageBoxModalWindow"
DECK_TAB = "Deck"
# The list of known spells on the deck page. Build r814545 shows one of two lists, for
# "all schools" or for one school; older builds had a single list called SpellList.
SPELL_LISTS = ("AllPageSpellList", "SchoolPageSpellList", "SpellList")
ALL_SCHOOLS = "Cards_All"
PAGE_LOAD_SECONDS = 5.0
# School ids are the game's string hashes of the school names.
SCHOOL_IDS = {2343174: "Fire", 72777: "Ice", 83375795: "Storm", 2448141: "Myth", 2330892: "Life",
              78318724: "Death", 1027491821: "Balance"}
WATCH_SECONDS = 10.0
SETTLE_SECONDS = 4.0     # after a trigger, let reward boxes and dialogue finish first
POSTPONE_SECONDS = 15.0  # doubles with every postponement in a row, up to POSTPONE_MOST
POSTPONE_MOST = 300.0
RETRY_SECONDS = 120.0
MAX_FAILURES = 3
MOB_DISTANCE = 1500.0
MAX_DECK = 64
IDLE_GRACE_SECONDS = 20.0
CLICK_SETTLE_SECONDS = 0.4

settings = {"auto": False, "dryRun": True, "keep": [], "school": "", "deckSize": 0}
_engine = {"emit": lambda kind, **data: None, "state": {}, "run_dir": None}
_run = {}


def _reset():
    settings.update(auto=False, dryRun=True, keep=[], school="", deckSize=0)
    _run.clear()
    _run.update(pending=None, manual=False, not_before=0.0, busy=False, settings_stamp=None, update_now=None,
                baseline=False, watched=0.0, candidate=None, failures=0, postponed=0, false_alarms=0, saved={}, status={},
                paused=None, memory_watch=True)


_reset()


class DeckError(Exception):
    """The deck page did not behave as expected. The attempt is given up and retried later."""


class Interrupted(DeckError):
    """A duel, a dialogue or a closed page got in the way. Nothing is wrong; try again soon."""


# --- what the engine calls ----------------------------------------------------------------


def configure(emit, state, run_dir):
    """Called once by the engine: its event logger, its shared state dict and its run folder."""
    _reset()
    _engine.update(emit=emit, state=state, run_dir=run_dir)
    _run["saved"] = _load(STATE_FILE) or {}
    _run["status"] = {k: v for k, v in (_load(STATUS_FILE) or {}).items() if k in ("lastRun", "message")}
    _read_settings()
    _run["baseline"] = True  # an "update now" from before this start is not acted on again
    _status("watching" if settings["auto"] else "off")


def request_rebuild(reason: str) -> None:
    """Queue a deck rebuild. Returns at once; the rebuild happens when the wizard is next free."""
    if not _run["pending"]:
        _run["pending"] = str(reason)
        _run["not_before"] = max(_run["not_before"], time.time() + SETTLE_SECONDS)


async def step(client) -> bool:
    """Do a queued deck rebuild if this is a good moment. True means the caller should skip its
    own turn: the deck page was (or still is) in use. Never raises."""
    if _engine["run_dir"] is None:
        return False
    if _run["busy"]:
        return True
    try:
        return await _step(Game(client))
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # the deck must never take questing down with it
        _engine["emit"]("deck_update_failed", error=repr(exc)[:300], errorType=type(exc).__name__)
        _run["not_before"] = time.time() + RETRY_SECONDS
        return False


async def idle_loop(client, questing_on):
    """Runs `step` while questing is switched off; with questing on, the questing loop calls it.
    Waits a while after questing stops so its last step has finished."""
    off_since = None
    while True:
        await asyncio.sleep(2)
        if questing_on():
            off_since = None
            continue
        off_since = off_since or time.time()
        if time.time() - off_since >= IDLE_GRACE_SECONDS:
            await step(client)


async def _step(game) -> bool:
    _read_settings()
    now = time.time()
    if settings["auto"] and not _run["paused"] and now - _run["watched"] >= WATCH_SECONDS:
        _run["watched"] = now
        with contextlib.suppress(Exception):
            await _watch(game)
    if not _run["pending"]:
        return False
    if _run["paused"] or not (settings["auto"] or _run["manual"]):
        _run.update(pending=None, manual=False)
        if not _run["paused"]:
            _status("watching" if settings["auto"] else "off")
        return False
    if time.time() < _run["not_before"]:
        return False
    if not await _safe_now(game):
        _status("waiting")
        return False
    _run["busy"] = True
    try:
        await _rebuild(game, _run["pending"])
    finally:
        _run["busy"] = False
    return True


# --- files ---------------------------------------------------------------------------------


def _path(name):
    return os.path.join(_engine["run_dir"], name)


def _load(name):
    with contextlib.suppress(OSError, ValueError):
        with open(_path(name), encoding="utf-8") as f:
            value = json.load(f)
        return value if isinstance(value, dict) else None
    return None


def _store(name, body):
    tmp = _path(name) + ".tmp"
    with contextlib.suppress(OSError):
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(body, f, sort_keys=True)
        os.replace(tmp, _path(name))


def _settings_key():
    return {"dryRun": settings["dryRun"], "keep": sorted(settings["keep"]), "school": settings["school"],
            "deckSize": settings["deckSize"]}


def _read_settings():
    try:
        stamp = os.path.getmtime(_path(SETTINGS_FILE))
    except OSError:
        return
    if stamp == _run["settings_stamp"]:
        return
    wanted = _load(SETTINGS_FILE)
    if wanted is None:
        return  # half-written; read it again next time
    _run["settings_stamp"] = stamp
    school = str(wanted.get("school") or "").strip().title()
    size = wanted.get("deckSize")
    keep = wanted.get("keep") if isinstance(wanted.get("keep"), list) else []
    new = {"auto": bool(wanted.get("auto", False)), "dryRun": bool(wanted.get("dryRun", True)),
           "keep": [str(name).strip() for name in keep if str(name).strip()],
           "school": school if school in chooser.SCHOOLS else "",
           "deckSize": size if isinstance(size, int) and not isinstance(size, bool) and 0 < size <= MAX_DECK else 0}
    token = wanted.get("updateNow") or None
    asked = _run["baseline"] and token is not None and token != _run["update_now"]
    _run["update_now"] = token
    if new != settings:
        settings.update(new)
        _run.update(failures=0, paused=None)
        _engine["emit"]("deck_settings", **settings)
    if asked:
        _run.update(manual=True, pending="asked for in the app", failures=0, postponed=0, paused=None, not_before=0.0)
    _status("watching" if settings["auto"] else "off")


def _status(state, message=None, **last_run):
    body = dict(_run["status"])
    body.update(state=state, auto=settings["auto"], dryRun=settings["dryRun"], pending=_run["pending"])
    if message is not None:
        body["message"] = message
    if last_run:
        body["lastRun"] = last_run
    if {k: v for k, v in body.items() if k != "updated"} == {k: v for k, v in _run["status"].items() if k != "updated"}:
        return
    body["updated"] = time.time()
    _run["status"] = body
    _store(STATUS_FILE, body)


# --- triggers ------------------------------------------------------------------------------


async def _watch(game):
    """Queue a rebuild when what the deck was built for has changed."""
    if _run["pending"]:
        return
    saved = _run["saved"]
    if saved.get("incomplete"):
        return request_rebuild("the last deck update was interrupted")
    if saved.get("settings") != _settings_key():
        return request_rebuild("deck settings changed" if saved else "first look at this deck")
    ids = await game.spellbook_ids() if _run["memory_watch"] else None
    if ids is None:
        level = await game.level()
        if saved.get("level") != level:
            request_rebuild(f"reached level {level}")
        return
    if ids == saved.get("spellIds"):
        _run["candidate"] = None
        return
    # Two readings in a row must agree, so a list caught half-updated does not count.
    if _run["candidate"] != ids:
        _run["candidate"] = ids
        return
    _run["candidate"] = None
    request_rebuild("the spellbook changed")


async def _safe_now(game) -> bool:
    if _engine["state"].get("side_task"):
        return False  # auto equip or spell training has a window open
    # Idle in the world for a while, not merely "free": on 2026-11-25 the page was opened in a
    # gap between two lines of Bartleby's cinematic, and the client was lost right after.
    if not await game.idle_in_world():
        return False
    if await game.page_open():
        return False  # someone is using the spellbook; not ours to close
    return not await game.mobs_near(MOB_DISTANCE)


# --- one rebuild ---------------------------------------------------------------------------


async def _rebuild(game, reason):
    emit = _engine["emit"]
    emit("deck_update_start", reason=reason, dryRun=settings["dryRun"])
    _status("working", "Reading the spellbook…")
    _engine["state"]["side_task"] = "deck update"
    try:
        try:
            await _rebuild_with_page(game, reason)
        finally:
            if not await game.close_page():
                # Never leave the wizard standing behind an open spellbook again and again.
                _run["paused"] = "the spellbook would not close"
                emit("deck_page_stuck")
                _status("failed", "The spellbook would not close. Deck updates are paused; close it, then press Update deck now.")
    except Interrupted as exc:
        # Not a failure: a duel, a dialogue or a message box got in the way. Try again later,
        # waiting longer each time so a box that stays up for an hour is not poked every few seconds.
        _run["postponed"] += 1
        wait = min(POSTPONE_SECONDS * 2 ** (_run["postponed"] - 1), POSTPONE_MOST)
        emit("deck_update_postponed", why=str(exc), retryIn=wait)
        _run["not_before"] = time.time() + wait
        _status("waiting", f"Postponed: {exc}")
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        _run["failures"] += 1
        emit("deck_update_failed", error=str(exc)[:300], errorType=type(exc).__name__, attempt=_run["failures"])
        _run["not_before"] = time.time() + RETRY_SECONDS * _run["failures"]
        message = f"Deck update failed: {str(exc)[:160]}"
        if _run["failures"] >= MAX_FAILURES:
            _run["paused"] = _run["paused"] or "it failed three times in a row"
            message += ". Deck updates are paused; press Update deck now to try again."
        if not _run["paused"] or _run["paused"] == "it failed three times in a row":
            _status("failed", message)
    finally:
        _engine["state"]["side_task"] = None


async def _rebuild_with_page(game, reason):
    emit = _engine["emit"]
    dry = settings["dryRun"]
    ids = level = None
    with contextlib.suppress(Exception):
        ids, level = await game.spellbook_ids(), await game.level()
    await game.open_page()
    cards = await game.read_cards()
    for _ in range(3):  # the list can be empty for a moment right after the page opens
        if cards:
            break
        await asyncio.sleep(CLICK_SETTLE_SECONDS)
        cards = await game.read_cards()
    if not cards:
        raise DeckError("the deck page listed no spells")
    school = settings["school"] or await game.school() or chooser.guess_school(cards)
    if school not in chooser.SCHOOLS:
        raise DeckError("could not tell which school this wizard is; set it in the deck settings")
    capacity = settings["deckSize"] or sum(card.current_copies for card in cards)
    plan = chooser.plan_deck(cards, school, capacity, settings["keep"])
    summary = chooser.describe(plan)
    names = sorted(card.name for card in cards)
    emit("deck_plan", reason=reason, dryRun=dry, summary=summary, sizeKnown=bool(settings["deckSize"]),
         spells=[card.to_json(school) for card in cards], **plan.to_json())
    false_alarm = reason == "the spellbook changed" and names == _run["saved"].get("names")
    result = {"time": time.time(), "reason": reason, "dryRun": dry, "summary": summary, "deck": plan.target,
              "changes": plan.changes, "applied": False, "matches": not plan.changed}
    if not dry:
        _run["saved"] = dict(_run["saved"], incomplete=True)
        _store(STATE_FILE, _run["saved"])
        _status("working", "Changing the deck…")
        outcome = await _apply(game, plan, cards, school)
        emit("deck_applied", **outcome)
        result.update(applied=True, matches=outcome["matches"], deck=outcome["deck"], summary=outcome["summary"])
    _run["saved"] = {"spellIds": ids, "level": level, "settings": _settings_key(), "names": names, "time": time.time()}
    _store(STATE_FILE, _run["saved"])
    _run.update(pending=None, manual=False, failures=0, postponed=0)
    if false_alarm:
        _run["false_alarms"] += 1
        if _run["false_alarms"] >= 2 and _run["memory_watch"]:
            # The memory list keeps changing while the deck page shows the same spells: the
            # place it is read from is not right on this client. Stop trusting it.
            _run["memory_watch"] = False
            emit("deck_watch_unreliable")
    _status("watching" if settings["auto"] else "off", ("Dry run. " if dry else "") + result["summary"], **result)


async def _apply(game, plan, cards, school, order=None, fill=True):
    """Change only what differs. Returns what was done and whether the deck now matches.
    `order` is the order cards are added in (the chooser's by default); with `fill` off the
    deck is not topped up past the plan when its size is unknown."""
    before = {card.name: card.current_copies for card in cards}
    have = dict(before)
    addable = {card.name: card.addable for card in cards}
    order = list(order) if order is not None else chooser.pick_order(cards, school, settings["keep"])
    wanted = {name: count for name, count in plan.target.items() if name not in plan.kept}

    async def guard():
        if not await game.is_free():
            raise Interrupted("a duel or a dialogue started")
        if not await game.page_open():
            raise Interrupted("the deck page was closed")

    async def recount():
        for card in await game.read_cards():
            have[card.name] = card.current_copies
            addable[card.name] = card.addable

    async def settled(name, expected) -> bool:
        """Did the click arrive? If the list still shows the old count, read it fresh once."""
        await asyncio.sleep(CLICK_SETTLE_SECONDS)
        await recount()
        if have.get(name, 0) != expected:
            await guard()
            await game.refresh()
            await recount()
        return have.get(name, 0) == expected

    async def add(name, copies) -> int:
        """Add `copies` of a card, one click at a time and each one checked; returns how many arrived."""
        start = have.get(name, 0)
        for _ in range(copies):
            before_click = have.get(name, 0)
            await guard()
            try:
                await game.add(name, 1)
            except ValueError:
                break  # the builder says the card is at its limit
            if not await settled(name, before_click + 1):
                break
        return have.get(name, 0) - start

    # The builder can only take out every copy of a card, so a card with too many copies
    # comes out completely here and the wanted number goes back in below.
    for change in plan.changes:
        name = change["card"]
        if have.get(name, 0) > change["want"]:
            await guard()
            await game.remove_all(name, have[name])
            if not await settled(name, 0):
                raise DeckError(f"{name} did not come out of the deck")
    short = []
    for name in dict.fromkeys(order):
        missing = wanted.get(name, 0) - have.get(name, 0)
        if missing > 0 and await add(name, missing) < missing:
            short.append(name)
    filled = []
    if fill and not settings["deckSize"] and not short:
        # How many cards the deck holds is not known until it is full: keep adding the next
        # most wanted card until one does not arrive.
        blocked = set()
        for name in order[sum(wanted.values()):]:
            if len(blocked) >= 2 or sum(have.values()) >= MAX_DECK:
                break
            if name in blocked:
                continue
            if addable.get(name, True) and await add(name, 1) == 1:
                wanted[name] = wanted.get(name, 0) + 1
                filled.append(name)
            else:
                blocked.add(name)
    await guard()
    await game.refresh()
    await recount()
    expected = {name: 0 for name in have if name not in plan.kept}
    expected.update(wanted)
    wrong = [{"card": name, "have": have.get(name, 0), "want": count} for name, count in sorted(expected.items())
             if have.get(name, 0) != count]
    moved = ", ".join(f"{name} {before.get(name, 0)} to {count}" for name, count in sorted(have.items())
                      if before.get(name, 0) != count)
    summary = f"Deck changed: {moved}" if moved else "Deck left as it was"
    if wrong:
        summary += ". Not as planned: " + ", ".join(f"{w['card']} has {w['have']}, wanted {w['want']}" for w in wrong)
    return {"before": {n: c for n, c in before.items() if c > 0}, "deck": {n: c for n, c in have.items() if c > 0},
            "filled": filled, "matches": not wrong, "mismatches": wrong, "summary": summary}


# --- copying a deck for auto equip ------------------------------------------------------------


async def copy_into_worn_deck(client, wanted, reason="deck changed", game=None) -> dict:
    """Make the deck now worn hold `wanted` ({card name: copies}) and nothing else, as far as
    the deck allows: auto equip calls this after it put on a deck the old deck's cards did not
    arrive in. Opens the deck page, changes only what differs (the same `_apply` a rebuild uses,
    without topping the deck up), reads the deck back and closes the page. Treasure cards and
    item cards are left alone. Raises Interrupted (a duel, a dialogue, a closed page) or
    DeckError; never acts while a rebuild runs."""
    game = game or Game(client)
    if _run["busy"]:
        raise Interrupted("a deck update is running")
    emit = _engine["emit"]
    _run["busy"] = True
    try:
        try:
            await game.open_page()
            cards = await game.read_cards()
            for _ in range(3):  # the list can be empty for a moment right after the page opens
                if cards:
                    break
                await asyncio.sleep(CLICK_SETTLE_SECONDS)
                cards = await game.read_cards()
            if not cards:
                raise DeckError("the deck page listed no spells")
            school = settings["school"] or await game.school() or chooser.guess_school(cards)
            by_name = {card.name: card for card in cards}
            target = {}
            for name, count in wanted.items():
                card = by_name.get(name)
                if card is not None and count > 0:
                    target[name] = min(int(count), card.max_copies) if card.max_copies else int(count)
            changes = [{"card": card.name, "have": card.current_copies, "want": target.get(card.name, 0)}
                       for card in sorted(cards, key=lambda c: c.name) if card.current_copies != target.get(card.name, 0)]
            plan = chooser.Plan(school=school, capacity=sum(target.values()), target=target, changes=changes, next_picks=[])
            outcome = await _apply(game, plan, cards, school, order=list(target), fill=False)
            outcome.update(reason=reason, wanted=dict(wanted), target=target,
                           notListed=sorted(name for name in wanted if name not in by_name))
            emit("deck_copied", **outcome)
            return outcome
        finally:
            if not await game.close_page():
                emit("deck_page_stuck")
    finally:
        _run["busy"] = False


# --- the game, behind one small class so tests can stand in for it -------------------------


class Game:
    """Everything this module needs from the running client. Imports of the pinned code are
    inside the methods, so the module itself loads without the game runtime."""

    def __init__(self, client):
        self.client = client
        self.builder = None
        self.ours = False  # True once this object has pressed the key that opens the spellbook

    async def is_free(self) -> bool:
        from src.utils import is_free
        return await is_free(self.client)

    async def idle_in_world(self) -> bool:
        """Free, with no cinematic, conversation or popup for the last few seconds."""
        if not await self.is_free():
            return False
        import world_state
        return await world_state.settled(self.client, world_state.UI_QUIET_SECONDS)

    async def book(self):
        """The open spellbook window, or None. Looked up at its usual place first and then by
        name anywhere in the interface, in case a client build keeps it somewhere else."""
        from src.utils import get_window_from_path
        usual = await get_window_from_path(self.client.root_window, DECK_WINDOW)
        for window in [usual] if usual else await self.client.root_window.get_windows_with_name(DECK_WINDOW[-1]):
            if await window.is_visible():
                return window
        return None

    async def page_open(self) -> bool:
        return await self.book() is not None

    async def level(self) -> int:
        return await self.client.stats.reference_level()

    async def school(self) -> str:
        with contextlib.suppress(Exception):
            return SCHOOL_IDS.get(await self.client.stats.school_id(), "")
        return ""

    async def spellbook_ids(self):
        """Template ids of the trained spells, straight from memory, or None if that cannot be read."""
        try:
            behavior = await self.client.client_object.try_get_spellbook_behavior()
            ids = sorted(await behavior.active_spell_ids()) if behavior else []
        except Exception:
            return None
        return ids if 1 <= len(ids) <= 600 and ids[0] > 0 else None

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

    async def _wait_page(self, shown, seconds=4.0) -> bool:
        deadline = time.time() + seconds
        while time.time() < deadline:
            if await self.page_open() == shown:
                return True
            await asyncio.sleep(0.2)
        return False

    async def _shown(self, name) -> bool:
        with contextlib.suppress(Exception):
            for window in await self.client.root_window.get_windows_with_name(name):
                if await window.is_visible():
                    return True
        return False

    async def _click(self, window):
        async with self.client.mouse_handler:
            await self.client.mouse_handler.click_window(window)

    async def _part(self, name):
        """The visible window called `name` inside the open spellbook, or None."""
        book = await self.book()
        for window in await book.get_windows_with_name(name) if book else []:
            if await window.is_visible():
                return window
        return None

    async def spell_list(self):
        """The visible list of known spells on the deck page, or None."""
        for name in SPELL_LISTS:
            part = await self._part(name)
            if part is not None:
                return part
        return None

    async def _wait_spell_list(self, seconds):
        deadline = time.time() + seconds
        while True:
            part = await self.spell_list()
            if part is not None or time.time() >= deadline or await self.book() is None:
                return part
            await asyncio.sleep(0.25)

    async def open_page(self):
        """Open the spellbook on its deck page, showing the spells of all schools.

        Seen live on 2026-11-23:
        - While a message box is on screen (a friend request was) the game ignores P and the
          interface does not change. That is reported as an interruption and tried again later.
        - P opens the spellbook at once. The pinned DeckBuilder then clicks the Deck tab, and
          two seconds later the page had no spell list. The game's own deck tutorial
          (Scripts/Tutorials/Deck/TutorialDeck.lua) opens straight to the deck page, waits for
          the page to arrive, and blocks clicks on that tab while it is up. So here the tab is
          clicked only if the spell list does not appear by itself, and DeckBuilder is handed
          the page already open.
        """
        from wizwalker import Keycode
        from wizwalker.extensions.scripting.deck_builder import DeckBuilder
        import deck_adapter
        deck_adapter.install()  # this client build's deck page layout, for the pinned DeckBuilder
        deck_adapter.state["layout"] = None  # detected again from the page that opens now
        if await self.page_open():
            raise Interrupted("the spellbook is already open")
        with contextlib.suppress(Exception):
            # A modifier key stuck down in the runtime turns P into a shortcut the game ignores.
            # The engine's watchdog clears one only slowly while the game is the front window.
            import mac_adapter
            mac_adapter.release_stuck_modifiers(False, background_seconds=0.0)
        self.ours = True
        await self.client.send_key(Keycode.P)
        if not await self._wait_page(True, 2.5):
            # The same thing by mouse: the spellbook button in the corner of the screen.
            with contextlib.suppress(Exception):
                for button in await self.client.root_window.get_windows_with_name(BOOK_BUTTON):
                    if await button.is_visible():
                        await self._click(button)
                        break
            if not await self._wait_page(True, 2.5):
                box = " while a message box is on screen" if await self._shown(MESSAGE_BOX) else ""
                raise Interrupted(f"the spellbook did not open{box}")
        if await self._wait_spell_list(PAGE_LOAD_SECONDS) is None:
            tab = await self._part(DECK_TAB)  # another page came up: go to the deck page
            if tab is not None:
                await self._click(tab)
            if await self._wait_spell_list(PAGE_LOAD_SECONDS) is None:
                if await self.book() is None:
                    raise Interrupted("the spellbook closed again")
                raise DeckError("the deck page did not come up in the spellbook")
        all_schools = await self._part(ALL_SCHOOLS)
        if all_schools is not None and not await _try(all_schools.maybe_checked, lambda v: isinstance(v, bool), False):
            await self._click(all_schools)
            await asyncio.sleep(0.5)
        self.builder = DeckBuilder(self.client)
        self.builder._deck_config_window = await self.book()
        self.builder._deck_open = True
        self.builder._on_deck_page = True

    async def close_page(self) -> bool:
        """True when the spellbook is closed, or was never opened by this object."""
        from wizwalker import Keycode
        if not self.ours:
            return True
        for attempt in range(3):
            book = await self.book()
            if book is None:
                break
            with contextlib.suppress(Exception):
                buttons = await book.get_windows_with_name(CLOSE_BUTTON) if attempt == 1 else []
                if buttons:
                    async with self.client.mouse_handler:
                        await self.client.mouse_handler.click_window(buttons[0])
                else:
                    await self.client.send_key(Keycode.P)
            await self._wait_page(False, 2.0)
        closed = not await self.page_open()
        self.ours = not closed
        with contextlib.suppress(Exception):
            # The builder hovers over cards without clicking, which leaves the engine's pointer
            # in the game. Park it again so the player's own mouse works there.
            import mac_adapter
            await self.client.hook_handler.write_mouse_position(mac_adapter.PARKED, mac_adapter.PARKED)
        return closed

    async def refresh(self):
        """Close the page and open it again, so the lists are read fresh from the game."""
        if not await self.close_page():
            raise DeckError("the spellbook would not close")
        await self.open_page()

    async def add(self, name, copies):
        await self.builder.add_by_name(name, copies)

    async def remove_all(self, name, copies):
        await self.builder.remove_by_name(name, copies)

    async def read_cards(self):
        cards = {}
        for entry in await self.builder.get_spell_list():
            with contextlib.suppress(Exception):
                card = await read_card(entry)
                if card and card.name not in cards:
                    cards[card.name] = card
        found = list(cards.values())
        if found and not any(card.addable for card in found):
            for card in found:
                card.addable = card.current_copies < card.max_copies
        return found


async def _try(read, good, fallback=None):
    try:
        value = await read()
    except Exception:
        return fallback
    return value if good(value) else fallback


async def read_effect(effect, depth=0):
    """A game spell effect as a plain deck_chooser.Effect tree, or None if it cannot be read."""
    from wizwalker.memory.memory_objects.spell_effect import (
        CompoundSpellEffect, ConditionalSpellEffect, HangingConversionSpellEffect, RandomSpellEffect, VariableSpellEffect,
        cast_effect_variant,
    )
    try:
        effect = await cast_effect_variant(effect)
        if isinstance(effect, (CompoundSpellEffect, ConditionalSpellEffect, HangingConversionSpellEffect)):
            if depth >= 8:
                return None
            if isinstance(effect, ConditionalSpellEffect):
                inner = [await element.effect() for element in await effect.elements()]
            elif isinstance(effect, HangingConversionSpellEffect):
                inner = await effect.output_effect()
            else:
                inner = await effect.effects_list()
            parts = [await read_effect(part, depth + 1) for part in inner]
            # One of several outcomes happens for a random list (a damage range is stored
            # that way) and for a conditional; every part happens for a plain list.
            one_of = isinstance(effect, (RandomSpellEffect, VariableSpellEffect, ConditionalSpellEffect))
            return chooser.Effect(mode="random" if one_of else "all", parts=tuple(part for part in parts if part))
        return chooser.Effect(
            kind=(await effect.effect_type()).name, target=(await effect.effect_target()).name,
            param=await effect.effect_param(), rounds=await effect.num_rounds(),
            damage_type=await _try(effect.string_damage_type, lambda v: isinstance(v, str) and len(v) < 24, ""))
    except Exception:
        return None


async def read_card(entry):
    """One row of the deck page's spell list as a deck_chooser.Card, or None if it cannot be read."""
    spell = await entry.graphical_spell()
    template = await spell.spell_template() if spell else None
    if not template:
        return None
    name = await template.name()
    if not name:
        return None
    rank = await _try(spell.pip_cost, bool) or await _try(template.spell_rank, bool)
    effects = [await read_effect(effect) for effect in await spell.spell_effects()]
    # Two readings are logged and not used. On build r814545 the template's "for duels against
    # monsters" flag read false for every Death spell a level 10 wizard casts in such duels,
    # so it cannot be where the pinned wizwalker looks; and the shadow pip cost sits next to
    # it in a structure that may have moved the same way. Neither matters in Wizard City.
    notes = (f"pve={await _try(template.pve, lambda v: True, '?')} pvp={await _try(template.pvp, lambda v: True, '?')} "
             f"shadow={await _try(rank.shadow_pips, lambda v: True, '?') if rank else '?'}")
    return chooser.Card(
        name=name,
        school=await _try(template.magic_school_name, lambda v: v in chooser.SCHOOLS, ""),
        pips=await _try(rank.spell_rank, lambda v: 0 <= v <= 14) if rank else None,
        accuracy=await _try(spell.accuracy, lambda v: 0 < v <= 100),
        effects=tuple(effect for effect in effects if effect),
        max_copies=await _try(entry.max_copies, lambda v: 0 <= v <= MAX_DECK, 0),
        current_copies=await _try(entry.current_copies, lambda v: 0 <= v <= MAX_DECK, 0),
        addable=await _try(entry.enabled, lambda v: isinstance(v, bool), True),
        kind=await _try(template.type_name, lambda v: isinstance(v, str) and len(v) < 32, ""),
        notes=notes)
