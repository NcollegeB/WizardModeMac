"""Read-only look at the deck page. Changes nothing in the deck.

Opens the spellbook's deck page in the background, prints every known spell as the deck
chooser sees it and the deck it would build, and closes the page again. Also prints what
the automatic watcher reads from memory, so a wrong layout on a new client build shows
up here first. Refuses to run while an engine is attached, and restores every hook.

usage: Tools/DeimosRuntime/run-engine.sh Engine/probe_deck.py
"""
import asyncio, contextlib, ctypes, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bootstrap  # noqa
import mac_adapter  # noqa
from wizwalker import utils
from wizwalker.client import Client
from src.utils import override_wiz_install_using_handle
import deck_chooser as chooser
import deck_update


async def main():
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "WizardModeMacEngine")
    if not mutex or ctypes.windll.kernel32.GetLastError() == 183:
        print("an engine is attached to the game; stop it first")
        return
    override_wiz_install_using_handle()
    c = Client(utils.get_all_wizard_handles()[0])
    game = deck_update.Game(c)
    held = False
    try:
        await c.activate_hooks(wait_for_ready=True, timeout=15)
        # As in the engine: the background mouse goes on once and stays on.
        await c.mouse_handler.__aenter__()
        held = True
        print("foreground before:", c.is_foreground, "zone:", await c.zone_name())
        print("level:", await game.level(), "school:", repr(await game.school()), "school id:", await c.stats.school_id())
        print("trained spell ids from memory:", await game.spellbook_ids())
        with contextlib.suppress(Exception):
            behavior = await c.client_object.try_get_deck_behavior()
            print("deck from memory:", await behavior.deck_contents() if behavior else None)
        if not await game.is_free() or await game.page_open():
            print("the wizard is busy or the spellbook is already open; nothing done")
            return
        print("monster close by:", await game.mobs_near(deck_update.MOB_DISTANCE))
        await game.open_page()
        cards = await game.read_cards()
        school = await game.school() or chooser.guess_school(cards)
        print(f"{len(cards)} spells on the deck page, read as a {school or 'unknown school'} wizard:")
        for card in cards:
            print(" ", json.dumps(card.to_json(school), sort_keys=True))
        with contextlib.suppress(Exception):
            from wizwalker.extensions.scripting.utils import _maybe_get_named_window
            from wizwalker.memory.memory_objects.window import DynamicDeckListControl
            window = await _maybe_get_named_window(c.root_window, "CardsInDeck")
            entries = await DynamicDeckListControl(c.hook_handler, await window.read_base_address()).spell_entries()
            print("deck grid entries:", len(entries), "flags:", [await e.valid_graphical_spell() for e in entries[:64]])
        if school in chooser.SCHOOLS:
            plan = chooser.plan_deck(cards, school, sum(card.current_copies for card in cards))
            print(chooser.describe(plan))
            print("next if the deck has room:", plan.next_picks)
        print("foreground after:", c.is_foreground)
    finally:
        with contextlib.suppress(Exception):
            print("deck page closed:", await game.close_page())
        if held:
            with contextlib.suppress(Exception):
                await c.mouse_handler.__aexit__(None, None, None)
        await c.close()
        print("closed; game running:", c.is_running(), flush=True)


asyncio.run(main())
