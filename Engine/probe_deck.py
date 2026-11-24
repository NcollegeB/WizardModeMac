"""Read-only look at the deck page. Changes nothing in the deck.

Opens the spellbook's deck page in the background, prints every known spell as the deck
chooser sees it and the deck it would build, and closes the page again. Also prints what
the automatic watcher reads from memory and how the spellbook window shows up in the
interface, so a different layout on a new client build shows up here first. Refuses to
run while an engine is attached, restores every hook, and leaves the spellbook closed.

usage: Tools/DeimosRuntime/run-engine.sh Engine/probe_deck.py [--apply]

With --apply it then builds the planned deck once, with the same code the engine uses,
and prints what changed. It only does so if what it read passes a few checks: the school
is known, the cards counted on the deck page match the deck in memory, and the planned
deck is mostly attacks.
"""
import asyncio, contextlib, ctypes, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bootstrap  # noqa
import mac_adapter  # noqa
from wizwalker import Keycode, utils
from wizwalker.client import Client
from src.utils import get_window_from_path, override_wiz_install_using_handle
import deck_chooser as chooser
import deck_update

BOOK = deck_update.DECK_WINDOW[-1]
APPLY = "--apply" in sys.argv
GAME_LOG = r"C:\ProgramData\KingsIsle Entertainment\Wizard101\Bin\WizardClient.log"


def client_is_crashing() -> bool:
    """True if the game's own log ends in its crash report. A client that has hit an access
    violation stays listed as a process for half a minute while it writes its dump; on
    2026-11-23 this probe attached to one in that state."""
    with contextlib.suppress(OSError):
        with open(GAME_LOG, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 6000))
            return b"EXCEPT:" in f.read()
    return False


async def visible_children(window):
    names = []
    for child in await window.children():
        with contextlib.suppress(Exception):
            if await child.is_visible():
                names.append(f"{await child.name()} [{await child.maybe_read_type_name()}]")
    return names


async def interface(c):
    """Visible windows directly under the root and under WorldView."""
    world = await get_window_from_path(c.root_window, ["WorldView"])
    return sorted(set(["root/" + n for n in await visible_children(c.root_window)]
                      + (["WorldView/" + n for n in await visible_children(world)] if world else [])))


async def books(c):
    found = []
    for window in await c.root_window.get_windows_with_name(BOOK):
        with contextlib.suppress(Exception):
            parents = [await parent.name() for parent in await window.get_parents()]
            found.append((await window.is_visible(), "/".join(parents)))
    return found


async def tap(c, key, seconds=0.04):
    """Exactly one key-down, a short pause, one key-up. `send_key` with a duration repeats the
    key-down every 50 ms, which a toggle such as P could count more than once."""
    utils._send_keydown(c.window_handle, key)
    await asyncio.sleep(seconds)
    utils._send_keyup(c.window_handle, key)


async def shown_inside(window, depth=3, indent=2):
    """Visible windows inside `window` with their text, to tell a real box on screen from an empty holder."""
    for child in await window.children():
        with contextlib.suppress(Exception):
            if not await child.is_visible():
                continue
            text = ""
            with contextlib.suppress(Exception):
                text = (await child.maybe_text() or "")[:60]
            print(" " * indent + f"{await child.name()} [{await child.maybe_read_type_name()}] {text!r}")
            if depth > 1:
                await shown_inside(child, depth - 1, indent + 2)


async def wait_book(game, shown, seconds):
    started = time.time()
    while time.time() - started < seconds:
        if (await game.book() is not None) == shown:
            return round(time.time() - started, 2)
        await asyncio.sleep(0.2)
    return None


async def dump(window, budget, depth=6, indent=1):
    """Print the windows inside `window`: visible ones in full, hidden ones by name only."""
    for child in await window.children():
        if budget[0] <= 0:
            return
        with contextlib.suppress(Exception):
            name, kind, visible = await child.name(), await child.maybe_read_type_name(), await child.is_visible()
            text = ""
            with contextlib.suppress(Exception):
                text = (await child.maybe_text() or "").replace("\n", " ")[:50]
            budget[0] -= 1
            print("  " * indent + ("" if visible else "(hidden) ") + f"{name} [{kind}]" + (f" {text!r}" if text else ""))
            if visible and depth > 1:
                await dump(child, budget, depth - 1, indent + 1)


async def print_list_controls(c, book):
    """The deck page's lists, found by what they are instead of by name."""
    from wizwalker.memory.memory_objects.window import DynamicDeckListControl, DynamicSpellListControl
    for kind, wrapper in (("SpellListControl", DynamicSpellListControl), ("DeckListControl", DynamicDeckListControl)):
        for window in await book.get_windows_with_type(kind):
            parents = "/".join([await parent.name() for parent in await window.get_parents()])
            print(f"{kind}: name {await window.name()!r} visible {await window.is_visible()} under {parents}")
            with contextlib.suppress(Exception):
                entries = await wrapper(c.hook_handler, await window.read_base_address()).spell_entries()
                print(f"  {len(entries)} entries")
                if kind == "SpellListControl":
                    for entry in entries[:40]:
                        with contextlib.suppress(Exception):
                            card = await deck_update.read_card(entry)
                            if card:
                                print("   ", json.dumps(card.to_json(await deck_update.Game(c).school()), sort_keys=True))
                else:
                    print("  flags:", [await e.valid_graphical_spell() for e in entries[:64]])


async def read_deck_page(c, game, memory_deck_size=None):
    """Print what is on the deck page. The page is already open; nothing is clicked here."""
    book = await game.book()
    if book is None:
        print("the spellbook is not open")
        return
    print("the open spellbook:")
    await dump(book, [400])
    await print_list_controls(c, book)
    if game.builder is None:
        return
    try:
        cards = await game.read_cards()
    except Exception as exc:
        print("DeckBuilder could not read the spell list:", repr(exc)[:200])
        return
    school = await game.school() or chooser.guess_school(cards)
    print(f"{len(cards)} spells on the deck page, read as a {school or 'unknown school'} wizard:")
    for card in cards:
        print(" ", json.dumps(card.to_json(school), sort_keys=True))
    if school not in chooser.SCHOOLS:
        return
    in_deck = sum(card.current_copies for card in cards)
    plan = chooser.plan_deck(cards, school, in_deck)
    print(chooser.describe(plan))
    print("next if the deck has room:", plan.next_picks)
    if not APPLY:
        return
    role = {card.name: chooser.role_of(card, school) for card in cards}
    order = chooser.pick_order(cards, school)
    attacks = sum(1 for name in order if role[name] == "attack")
    problems = []
    if memory_deck_size is not None and memory_deck_size != in_deck:
        problems.append(f"the deck page counts {in_deck} cards in the deck, memory says {memory_deck_size}")
    if attacks == 0:
        problems.append("no attack spell was recognised")
    if any(card.current_copies > card.max_copies for card in cards):
        problems.append("a card shows more copies in the deck than it allows")
    if problems:
        print("NOT changing the deck:", "; ".join(problems))
        return
    deck_update.settings.update(dryRun=False, keep=[], deckSize=0)
    try:
        outcome = await deck_update._apply(game, plan, cards, school)
        print("APPLIED:", json.dumps(outcome, sort_keys=True))
    except Exception as exc:
        print("the deck change stopped:", repr(exc)[:300])
        with contextlib.suppress(Exception):
            print("deck now:", {card.name: card.current_copies for card in await game.read_cards() if card.current_copies})


async def main():
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "WizardModeMacEngine")
    if not mutex or ctypes.windll.kernel32.GetLastError() == 183:
        print("an engine is attached to the game; stop it first")
        return
    await asyncio.sleep(3)  # an engine that has just detached may have left the client dying
    if client_is_crashing():
        print("the game's log ends in a crash report; not attaching")
        return
    override_wiz_install_using_handle()
    c = Client(utils.get_all_wizard_handles()[0])
    game = deck_update.Game(c)
    held = False
    before = None
    try:
        await c.activate_hooks(wait_for_ready=True, timeout=15)
        # As in the engine: the background mouse goes on once and stays on.
        await c.mouse_handler.__aenter__()
        held = True
        await c.hook_handler.write_mouse_position(mac_adapter.PARKED, mac_adapter.PARKED)
        print("foreground:", c.is_foreground, "zone:", await c.zone_name(), "duel:", await c.in_battle(), "free:", await game.is_free())
        print("level:", await game.level(), "school:", repr(await game.school()), "school id:", await c.stats.school_id())
        print("trained spell ids from memory:", await game.spellbook_ids())
        memory_deck_size = None
        with contextlib.suppress(Exception):
            behavior = await c.client_object.try_get_deck_behavior()
            contents = await behavior.deck_contents() if behavior else None
            print("deck from memory:", contents)
            memory_deck_size = sum(entry["quantity"] for entry in contents) if contents else None
        print("monster close by:", await game.mobs_near(deck_update.MOB_DISTANCE))
        print(f"windows named {BOOK} (visible, parents):", await books(c))
        before = await interface(c)
        print("visible windows:", before)
        if await game.book() is not None:
            print("the spellbook is already open; leaving it alone")
            return
        if not await game.is_free():
            print("the wizard is in a duel, a dialogue or a loading screen; nothing pressed")
            return
        user32 = ctypes.windll.user32
        print("modifier keys down in the runtime:", [hex(k) for k in mac_adapter._MODIFIERS if user32.GetAsyncKeyState(k) & 0x8000])
        world = await get_window_from_path(c.root_window, ["WorldView"])
        for window in await world.get_windows_with_name(deck_update.MESSAGE_BOX):
            if await window.is_visible():
                print("a message box is on screen:")
                await shown_inside(window)
        await asyncio.sleep(1.0)  # the engine also waits a moment after attaching before its first key
        started = time.time()
        try:
            await game.open_page()  # exactly what a deck rebuild does: P, wait for the deck page, all schools
            print("deck page up after", round(time.time() - started, 2), "s")
        except Exception as exc:
            print("the deck page did not come up:", repr(exc)[:200], "after", round(time.time() - started, 2), "s")
        await read_deck_page(c, game, memory_deck_size)
    finally:
        with contextlib.suppress(Exception):
            print("deck page closed:", await game.close_page())
            if await game.book() is not None:
                await tap(c, Keycode.P)
                print("closed by a held P after:", await wait_book(game, False, 3.0))
        with contextlib.suppress(Exception):
            print(f"windows named {BOOK} at the end:", await books(c))
            if before is not None:
                print("interface differs from the start by:", sorted(set(await interface(c)) ^ set(before)))
            print("foreground at the end:", c.is_foreground, "duel:", await c.in_battle())
        if held:
            with contextlib.suppress(Exception):
                await c.mouse_handler.__aexit__(None, None, None)
        await c.close()
        print("closed; game running:", c.is_running(), flush=True)


asyncio.run(main())
