"""The quest book (Q): read its entries and make one the tracked quest (not in Deimos).

The user's choice (2026-11-26): do side quests in Wizard City for now. When the tracked quest
leads through the Spiral door, the engine tracks a Wizard City side quest from the book
instead of stopping. A quest is tracked as a player does it: by clicking its goal line in the
book (Deimos's select_quest_from_questbook clicks it the same way).
"""
import asyncio
import contextlib
import re

import phrases
import window_policy

try:  # the choice below is tested on any Python; the clicks need the engine's runtime
    from wizwalker import Keycode
    from src.utils import click_window_by_path, get_window_from_path, is_visible_by_path
except ImportError:  # pragma: no cover
    Keycode = None

BOOK = ["WorldView", "DeckConfiguration", "wndQuestList"]
SORT_MAIN_AND_SIDE = BOOK + ["QuestLogMainlineAndSideButton"]
# The "All" tab: side quests the game files under activities or ready-to-turn-in are only
# here, and so is the game's own Quest Finder entry ("Find an available quest nearby").
ALL_TAB = BOOK + ["QuestLogAllButton"]
TITLE = BOOK + ["wndTitleScroll"]
NEXT_PAGE = BOOK + ["btnNextPage"]
TRACKED = ["WorldView", "windowHUD", "QuestHelperHud", "ElementWindow", "", "txtGoalName"]


def clean(text):
    for tag in ("<center>", "</center>"):
        text = (text or "").replace(tag, "")
    return text.split("<")[0].strip()


def world_label(title):
    """"wizard city" from the book's title "Wizard City Quests": the world the book shows,
    which is the world he is in. Read from the game, so no world is named in code."""
    title = clean(title).strip()
    for word in phrases.QUEST_BOOK_TITLE:
        if title.lower().endswith(" " + word):
            title = title[: -len(word) - 1]
    return title.strip().lower()


def world_from_zone(zone) -> str:
    """"wizard city" from "WizardCity/WC_Hub": the zone path's first part, split at its capitals."""
    first = (zone or "").split("/")[0]
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", first).lower().strip()


def pick_side_quest(entries, world, skip=(), skip_tracked=False):
    """The first entry that is a side quest in `world` (as the book writes it, "krokotopia")
    and not in `skip` (names), or None. With skip_tracked, the quest tracked now is passed over
    too (it led to a paywall). No world is assumed: the caller reads it from the book's title
    or from the zone he is in (track_side_quest)."""
    world = (world or "").lower().strip()
    if not world:
        return None
    for e in entries:
        if e["main"] or e.get("finder") or e["name"] in skip or (skip_tracked and e.get("active")):
            continue
        if world in (e["world"] + " " + e["zone"]).lower():
            return e
    return None


async def text_at(client, path):
    window = await get_window_from_path(client.root_window, path)
    if not window:
        return ""
    try:
        return clean(await window.maybe_text())
    except Exception:
        return ""


async def _entry(client, i):
    base = BOOK + [f"wndQuestInfo{i}", "questInfoWindow", "wndQuestInfo"]
    if not await is_visible_by_path(client, base):
        return None
    return {"name": await text_at(client, base + ["txtName"]), "world": await text_at(client, base + ["txtWorld"]),
            "zone": await text_at(client, base + ["txtZone"]), "goal": await text_at(client, base + ["txtGoal"]),
            "main": await is_visible_by_path(client, base + ["LeftMainline"]),
            "active": await is_visible_by_path(client, base + ["imgActiveQuest"]), "activate": base + ["txtGoal"],
            "finder": await is_visible_by_path(client, base + ["txtQuestFinder"]), "base": base}


async def _title_text(client):
    window = await get_window_from_path(client.root_window, TITLE)
    if not window:
        return ""
    texts = []
    pending = [window]
    while pending:
        w = pending.pop()
        with contextlib.suppress(Exception):
            text = await w.maybe_text()
            if text:
                texts.append(text)
            pending.extend(await w.children())
    return next((t for t in texts if any(word in t.lower() for word in phrases.QUEST_BOOK_TITLE)), texts[0] if texts else "")


async def _toggle_book(client, want_open):
    for _ in range(8):
        if await is_visible_by_path(client, BOOK) == want_open:
            return True
        await client.send_key(Keycode.Q, 0.1)
        await asyncio.sleep(0.8)
    return await is_visible_by_path(client, BOOK) == want_open


NO_HELPER_BOX = ["MessageBoxModalWindow", "messageBoxBG", "messageBoxLayout"]
NO_HELPER_TEXT = NO_HELPER_BOX + ["TextArea", "CaptionText"]
NO_HELPER_OK = NO_HELPER_BOX + ["AdjustmentWindow", "Layout", "rightButton"]


# While the book is read and clicked it holds the game's windows (window_policy.Owners): its
# answers come in message boxes that track_side_quest reads itself, so the closers leave them
# alone meanwhile. The hold lets go by itself after this long, should a read hang.
BOOK_HOLD_SECONDS = 180

# The Quest Finder's answer where it has nothing to give: "There are no available quests in
# this world." (2026-11-26, in Grizzleheim, where a dialogue had taken him; the box was left up
# and the Quest Finder was asked again every minute for 5 minutes).
NO_QUESTS_HERE = "no available quests"


def box_says(text, words):
    """The first of `words` found in a message box's text, or ""."""
    text = (text or "").lower()
    return next((w for w in words if w in text), "")


async def _box_answer(client, words, tries=6):
    """Which of `words` the game's message box says, after closing the box with its OK; ""
    when no box says any of them within about 1.5 s."""
    for _ in range(tries):
        found = box_says(await text_at(client, NO_HELPER_TEXT), words)
        if found:
            if await is_visible_by_path(client, NO_HELPER_OK):
                await click_window_by_path(client, NO_HELPER_OK)
                await asyncio.sleep(0.6)
            return found
        await asyncio.sleep(0.25)
    return ""


async def _refused_helper(client):
    """True if the game answered the click with "Quest Helper is not allowed for this quest."
    (then the box is closed with its OK). Live, 2026-11-26: "The Buried Truth" said so, the
    main quest stayed tracked, and he went back and forth to the Spiral door."""
    return bool(await _box_answer(client, ("not allowed",)))


async def _first_page(client):
    for _ in range(6):
        prev = BOOK + ["btnPrevPage"]
        if not await is_visible_by_path(client, prev):
            return
        await click_window_by_path(client, prev)
        await asyncio.sleep(0.6)


async def track_side_quest(client, world=None, skip=(), skip_tracked=False, seen_out=None, refused_out=None,
                           finder_out=None):
    """Track a side quest in `world` from the book. Returns its entry, or None if the book
    has none it can track (or would not open). The book is closed again either way.
    `seen_out`, a list, receives every entry read (the caller learns which quest was tracked
    before); `refused_out` receives the names of quests the Quest Helper refused; `finder_out`
    receives the Quest Finder's answer when it had no quest for this world (NO_QUESTS_HERE)."""
    with window_policy.OWNERS.holding("quest book", seconds=BOOK_HOLD_SECONDS):
        return await _track_side_quest(client, world, skip, skip_tracked, seen_out, refused_out, finder_out)


async def _track_side_quest(client, world, skip, skip_tracked, seen_out, refused_out, finder_out):
    # A box left from before would keep the book shut.
    await _box_answer(client, ("not allowed", NO_QUESTS_HERE), tries=1)
    if not await _toggle_book(client, True):
        return None
    chosen = None
    skip = set(skip)
    if world is None:
        # The book's title names the world only on the Mainline and Side tab ("Wizard City
        # Quests"); the All tab says "All Current Quests" (2026-11-26: read there, no side
        # quest matched and only the Quest Finder was tried). Read it there, else from the
        # zone path ("WizardCity" -> "wizard city").
        if await is_visible_by_path(client, SORT_MAIN_AND_SIDE):
            await click_window_by_path(client, SORT_MAIN_AND_SIDE)
            await asyncio.sleep(0.8)
        title = clean(await _title_text(client))
        world = world_label(title) if title.lower().strip().endswith(("quests", "quest")) and "all current" not in title.lower() else ""
        if not world:
            world = world_from_zone(await client.zone_name())
    try:
        tab = ALL_TAB if await is_visible_by_path(client, ALL_TAB) else SORT_MAIN_AND_SIDE
        if await is_visible_by_path(client, tab):
            await click_window_by_path(client, tab)
            await asyncio.sleep(0.8)
        finder = None
        for _attempt in range(4):
            await _first_page(client)
            seen, chosen = [], None
            for _page in range(6):
                page = [e for e in [await _entry(client, i) for i in range(4)] if e]
                if seen_out is not None and _attempt == 0:
                    seen_out.extend(page)
                fresh = [e for e in page if (e["name"], e["goal"]) not in seen]
                finder = finder or next((e for e in fresh if e.get("finder")), None)
                seen += [(e["name"], e["goal"]) for e in page]
                chosen = pick_side_quest(fresh, world, skip, skip_tracked)
                if chosen or not fresh or not await is_visible_by_path(client, NEXT_PAGE):
                    break
                await click_window_by_path(client, NEXT_PAGE)
                await asyncio.sleep(0.8)
            if not chosen:
                break
            refused = False
            for _ in range(5):
                if await is_visible_by_path(client, chosen["activate"]):
                    await click_window_by_path(client, chosen["activate"])
                await asyncio.sleep(0.2)
                if await _refused_helper(client):
                    refused = True
                    break
            if not refused:
                await asyncio.sleep(1.5)
                return chosen
            skip.add(chosen["name"])
            if refused_out is not None:
                refused_out.append(chosen["name"])
            chosen = None
        if finder is not None:
            # No side quest of the book can be done: let the game's Quest Finder pick a
            # quest giver nearby (live, 2026-11-26 in Ravenwood: "Talk To Prospector Zeke in
            # The Commons"). The entry is found by its own text field, not by name.
            await _first_page(client)
            for _page in range(6):
                for i in range(4):
                    e = await _entry(client, i)
                    if e and e.get("finder"):
                        for target in (e["base"] + ["txtQuestFinder"], e["base"] + ["txtName"], e["base"]):
                            await click_window_by_path(client, target)
                            await asyncio.sleep(0.4)
                        answer = await _box_answer(client, ("not allowed", NO_QUESTS_HERE))
                        if answer:
                            if answer == NO_QUESTS_HERE and finder_out is not None:
                                finder_out.append(answer)
                            return None
                        await asyncio.sleep(1.5)
                        return e
                if not await is_visible_by_path(client, NEXT_PAGE):
                    break
                await click_window_by_path(client, NEXT_PAGE)
                await asyncio.sleep(0.8)
        return None
    finally:
        with contextlib.suppress(Exception):
            await _toggle_book(client, False)


def quest_npc_candidates(rows):
    """From (key, behaviors) rows, the ones that are NPCs a player can talk to: an NPCBehavior
    and no path to walk (wandering mobs and wisps have one). Nothing is named in code: who
    gives quests is learned by talking to them (user, 2026-11-26: "not hardcoded")."""
    return [r for r in rows if "NPCBehavior" in r[1] and "PathBehaviorClient" not in r[1]]
