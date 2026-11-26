"""The quest book (Q): read its entries and make one the tracked quest (not in Deimos).

The user's choice (2026-11-26): do side quests in Wizard City for now. When the tracked quest
leads through the Spiral door, the engine tracks a Wizard City side quest from the book
instead of stopping. A quest is tracked as a player does it: by clicking its goal line in the
book (Deimos's select_quest_from_questbook clicks it the same way).
"""
import asyncio
import contextlib

try:  # the choice below is tested on any Python; the clicks need the engine's runtime
    from wizwalker import Keycode
    from src.utils import click_window_by_path, get_window_from_path, is_visible_by_path
except ImportError:  # pragma: no cover
    Keycode = None

BOOK = ["WorldView", "DeckConfiguration", "wndQuestList"]
SORT_MAIN_AND_SIDE = BOOK + ["QuestLogMainlineAndSideButton"]
NEXT_PAGE = BOOK + ["btnNextPage"]
TRACKED = ["WorldView", "windowHUD", "QuestHelperHud", "ElementWindow", "", "txtGoalName"]


def clean(text):
    for tag in ("<center>", "</center>"):
        text = (text or "").replace(tag, "")
    return text.split("<")[0].strip()


def pick_side_quest(entries, world="wizard city", skip=(), skip_tracked=False):
    """The first entry that is a side quest in `world` and not in `skip` (names), or None.
    With skip_tracked, the quest tracked now is passed over too (it led to a paywall)."""
    for e in entries:
        if e["main"] or e["name"] in skip or (skip_tracked and e.get("active")):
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
            "active": await is_visible_by_path(client, base + ["imgActiveQuest"]), "activate": base + ["txtGoal"]}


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


async def _refused_helper(client):
    """True if the game answered the click with "Quest Helper is not allowed for this quest."
    (then the box is closed with its OK). Live, 2026-11-26: "The Buried Truth" said so, the
    main quest stayed tracked, and he went back and forth to the Spiral door."""
    for _ in range(6):
        if "not allowed" in (await text_at(client, NO_HELPER_TEXT)).lower():
            if await is_visible_by_path(client, NO_HELPER_OK):
                await click_window_by_path(client, NO_HELPER_OK)
                await asyncio.sleep(0.6)
            return True
        await asyncio.sleep(0.25)
    return False


async def _first_page(client):
    for _ in range(6):
        prev = BOOK + ["btnPrevPage"]
        if not await is_visible_by_path(client, prev):
            return
        await click_window_by_path(client, prev)
        await asyncio.sleep(0.6)


async def track_side_quest(client, world="wizard city", skip=(), skip_tracked=False, seen_out=None, refused_out=None):
    """Track a side quest in `world` from the book. Returns its entry, or None if the book
    has none it can track (or would not open). The book is closed again either way.
    `seen_out`, a list, receives every entry read (the caller learns which quest was tracked
    before); `refused_out` receives the names of quests the Quest Helper refused."""
    await _refused_helper(client)  # a box left from before would keep the book shut
    if not await _toggle_book(client, True):
        return None
    chosen = None
    skip = set(skip)
    try:
        if await is_visible_by_path(client, SORT_MAIN_AND_SIDE):
            await click_window_by_path(client, SORT_MAIN_AND_SIDE)
            await asyncio.sleep(0.8)
        for _attempt in range(4):
            await _first_page(client)
            seen, chosen = [], None
            for _page in range(6):
                page = [e for e in [await _entry(client, i) for i in range(4)] if e]
                if seen_out is not None and _attempt == 0:
                    seen_out.extend(page)
                fresh = [e for e in page if (e["name"], e["goal"]) not in seen]
                seen += [(e["name"], e["goal"]) for e in page]
                chosen = pick_side_quest(fresh, world, skip, skip_tracked)
                if chosen or not fresh or not await is_visible_by_path(client, NEXT_PAGE):
                    break
                await click_window_by_path(client, NEXT_PAGE)
                await asyncio.sleep(0.8)
            if not chosen:
                return None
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
        return None
    finally:
        with contextlib.suppress(Exception):
            await _toggle_book(client, False)


def quest_npc_candidates(rows):
    """From (key, behaviors) rows, the ones that are NPCs a player can talk to: an NPCBehavior
    and no path to walk (wandering mobs and wisps have one). Nothing is named in code: who
    gives quests is learned by talking to them (user, 2026-11-26: "not hardcoded")."""
    return [r for r in rows if "NPCBehavior" in r[1] and "PathBehaviorClient" not in r[1]]
