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
import window_sweep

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
# The book's World Select. The book lists the quests of the world he is in; another world's
# are behind this button. Live, 2026-11-29: with "side quests in one world only" off, the game
# had tracked a Wizard City side quest again, and the main quest, in Krokotopia, was on no page
# the engine read. Picked by hand: wndSelectWorldWindow/SelectWorldButton, the world's option
# (opt0, opt1...), then the main quest's goal line. Found by name anywhere under the book, so a
# parent window that differs does not matter.
WORLD_SELECT_BUTTON = "SelectWorldButton"
# The options it shows (the run thread, 2026-11-29): optCurrentWorld "Wizard City", opt0 "All
# Worlds", opt1 "Grizzleheim", opt2 "Krokotopia"... Picked by their text, never their place.
WORLD_OPTION = re.compile(r"^opt")
WORLD_TITLE = "txtQuestTitle"   # "<center>Wizard City Quests", inside wndSelectWorldWindow
# The option of the world he is in, by its window's name: the book is turned back to it after
# another world's page was shown, because the side quest picker reads the page the book opens on.
CURRENT_WORLD_OPTION = "optCurrentWorld"
LOOK_MOST = 600   # windows looked at under the book per search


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


def plain(text) -> str:
    """Text without any of its layout tags: clean() keeps only what comes before the first tag
    left after <center>, so a title wrapped in a colour tag read as nothing."""
    return re.sub(r"<[^>]*>", "", text or "").strip()


def letters(text) -> str:
    return re.sub(r"[^a-z]", "", plain(text).lower())


def same_world(label, world) -> bool:
    """A World Select option, or the book's title, names `world` (as the game's world list or the
    book writes it): letters only, any case, so "Wizard City" is "wizardcity"."""
    return bool(letters(label)) and letters(label) == letters(world)


def pick_main_quest(entries):
    """The main quest's entry among the book's entries, or None (never the Quest Finder)."""
    return next((e for e in entries if e["main"] and not e.get("finder")), None)


def pick_world_option(options, world):
    """The (window, name, label) of the World Select option naming `world`, or None."""
    return next((option for option in options if same_world(option[2], world)), None)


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


async def _under_book(client, match):
    """Visible windows under the book whose name `match` accepts, as [(window, name)]."""
    root = await get_window_from_path(client.root_window, BOOK)
    found, pending, budget = [], [root] if root else [], LOOK_MOST
    while pending and budget > 0:
        window = pending.pop()
        children = []
        with contextlib.suppress(Exception):
            children = await window.children()
        for child in children:
            budget -= 1
            with contextlib.suppress(Exception):
                if not await child.is_visible():
                    continue
                name = await child.name() or ""
                if match(name):
                    found.append((child, name))
                pending.append(child)
    return found


def title_world(title) -> str:
    """The world a book title names ("krokotopia" from "Krokotopia Quests"), or "" when the title
    names none (empty, or the All tab's)."""
    title = plain(title)
    if not title.lower().endswith(tuple(phrases.QUEST_BOOK_TITLE)) or "all current" in title.lower():
        return ""
    return world_label(title)


async def book_world(client) -> str:
    """The world the open book shows, from its title above World Select, or "" when unread."""
    for window, _name in await _under_book(client, lambda name: name == WORLD_TITLE):
        with contextlib.suppress(Exception):
            found = title_world(await window.maybe_text())
            if found:
                return found
    with contextlib.suppress(Exception):
        return title_world(await _title_text(client))
    return ""


async def show_world(client, world, seen_out=None) -> bool:
    """Turn the open book to `world`'s quests with its World Select. True when its option was
    pressed and the book's title then names that world, or names none it can read (the caller's
    check that the main quest is tracked is the one that counts); False when there is no such
    option or the title names another world. `seen_out` receives the options' labels."""
    if same_world(await book_world(client), world):
        return True
    for _ in range(2):
        buttons = await _under_book(client, lambda name: name == WORLD_SELECT_BUTTON)
        if not buttons:
            return False
        await client.mouse_handler.click_window(buttons[0][0])
        await asyncio.sleep(1.2)
        options = [(window, name, plain(await window_sweep.read_text(window, name)))
                   for window, name in await _under_book(client, lambda name: bool(WORLD_OPTION.match(name)))]
        if seen_out is not None:
            seen_out[:] = [label for _w, _n, label in options]
        pick = pick_world_option(options, world)
        if pick is None:
            continue
        await client.mouse_handler.click_window(pick[0])
        await asyncio.sleep(1.5)
        shown = await book_world(client)
        return not shown or same_world(shown, world)
    return False


async def show_current_world(client) -> bool:
    """Turn the open book back to the world he is in (World Select, its current-world option)."""
    buttons = await _under_book(client, lambda name: name == WORLD_SELECT_BUTTON)
    if not buttons:
        return False
    await client.mouse_handler.click_window(buttons[0][0])
    await asyncio.sleep(1.2)
    found = await _under_book(client, lambda name: name == CURRENT_WORLD_OPTION)
    if not found:
        return False
    await client.mouse_handler.click_window(found[0][0])
    await asyncio.sleep(1.0)
    return True


async def _main_on_pages(client, seen_out=None):
    """The main quest's entry on the book's pages from the first, or None."""
    await _first_page(client)
    seen = []
    for _page in range(6):
        page = [e for e in [await _entry(client, i) for i in range(4)] if e]
        if seen_out is not None:
            seen_out.extend(page)
        fresh = [e for e in page if (e["name"], e["goal"]) not in seen]
        seen += [(e["name"], e["goal"]) for e in page]
        chosen = pick_main_quest(fresh)
        if chosen or not fresh or not await is_visible_by_path(client, NEXT_PAGE):
            return chosen
        await click_window_by_path(client, NEXT_PAGE)
        await asyncio.sleep(0.8)
    return None


async def track_main_quest(client, world=None, seen_out=None, options_out=None, refused_out=None):
    """Track the main quest from the book: on the page of the world he is in, else on `world`'s
    page (World Select; `world` as the game names it, "Krokotopia"), else on the All Worlds page.
    Returns its entry, or None.
    The book is closed again either way; the caller checks that the game now tracks a main quest.
    `seen_out` receives the entries read, `options_out` the World Select's labels, `refused_out`
    the name of a quest the Quest Helper refused."""
    with window_policy.OWNERS.holding("quest book", seconds=BOOK_HOLD_SECONDS):
        return await _track_main_quest(client, world, seen_out, options_out, refused_out)


async def _track_main_quest(client, world, seen_out, options_out, refused_out):
    await _box_answer(client, ("not allowed", NO_QUESTS_HERE), tries=1)
    if not await _toggle_book(client, True):
        return None
    turned = False
    try:
        # The world's pages are on the Mainline and Side tab (the All tab's title names no world).
        if await is_visible_by_path(client, SORT_MAIN_AND_SIDE):
            await click_window_by_path(client, SORT_MAIN_AND_SIDE)
            await asyncio.sleep(0.8)
        # His world's page first, then the main quest's world, then every world's.
        for where in [None] + ([world] if world else []) + [phrases.ALL_WORLDS]:
            if where is not None:
                turned = True
                if not await show_world(client, where, options_out):
                    continue
            chosen = await _main_on_pages(client, seen_out)
            if chosen is None:
                continue
            for _ in range(5):
                if await is_visible_by_path(client, chosen["activate"]):
                    await click_window_by_path(client, chosen["activate"])
                await asyncio.sleep(0.2)
                if await _refused_helper(client):
                    if refused_out is not None:
                        refused_out.append(chosen["name"])
                    return None
            await asyncio.sleep(1.5)
            return chosen
        return None
    finally:
        if turned:
            with contextlib.suppress(Exception):
                await show_current_world(client)
        with contextlib.suppress(Exception):
            await _toggle_book(client, False)


def quest_npc_candidates(rows):
    """From (key, behaviors) rows, the ones that are NPCs a player can talk to: an NPCBehavior
    and no path to walk (wandering mobs and wisps have one). Nothing is named in code: who
    gives quests is learned by talking to them (user, 2026-11-26: "not hardcoded")."""
    return [r for r in rows if "NPCBehavior" in r[1] and "PathBehaviorClient" not in r[1]]
