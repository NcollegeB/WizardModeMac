"""Move the wizard to the current quest marker (usually an NPC on the sidewalk) and stop. Finishes any duel first."""
import asyncio, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bootstrap  # noqa
import mac_adapter  # noqa
from wizwalker import utils
from wizwalker.client import Client
from wizwalker.extensions.wizsprinter.sprinty_combat import SprintyCombat
from src.config_combat import StrCombatConfigProvider, default_config
from src.teleport_math import navmap_tp
from src.utils import override_wiz_install_using_handle

async def main():
    override_wiz_install_using_handle()
    c = Client(utils.get_all_wizard_handles()[0])
    try:
        await c.activate_hooks(wait_for_ready=True, timeout=20)
        if await c.in_battle():
            print("finishing duel first", flush=True)
            await SprintyCombat(c, StrCombatConfigProvider(default_config), True).wait_for_combat()
        for attempt in range(5):
            q = await c.quest_position.position()
            print("from", await c.body.position(), "to quest marker", q, flush=True)
            await navmap_tp(c, q)
            await asyncio.sleep(3)
            if await c.in_battle():
                print("pulled into a duel; finishing it", flush=True)
                await SprintyCombat(c, StrCombatConfigProvider(default_config), True).wait_for_combat()
                await asyncio.sleep(2)
                continue
            if (await c.body.position()).distance(q) < 1500:
                break
        print("now", await c.body.position(), "battle", await c.in_battle(), "health", await c.stats.current_hitpoints(), "zone", await c.zone_name(), flush=True)
    finally:
        await c.close()
        print("closed; game running:", c.is_running(), flush=True)

asyncio.run(main())
