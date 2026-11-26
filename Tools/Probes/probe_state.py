"""Activate the gameplay hooks, print the live state, restore everything."""
import asyncio, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import mac_adapter  # noqa
from wizwalker import utils
from wizwalker.client import Client
from src.sprinty_client import SprintyClient
from src.utils import override_wiz_install_using_handle

async def main():
    override_wiz_install_using_handle()
    c = Client(utils.get_all_wizard_handles()[0])
    try:
        t = time.time()
        await c.activate_hooks(wait_for_ready=True, timeout=15)
        print("hooks ready", round(time.time() - t, 2), flush=True)
        print("zone", await c.zone_name())
        print("position", await c.body.position())
        print("health", await c.stats.current_hitpoints(), "/", await c.stats.max_hitpoints(), "mana", await c.stats.current_mana())
        print("in_battle", await c.in_battle(), "loading", await c.is_loading(), "dialog", await c.is_in_dialog())
        try:
            print("quest xyz", await c.quest_position.position())
        except Exception as exc:
            print("quest xyz unavailable", repr(exc))
        sc = SprintyClient(c)
        for mob in await sc.get_mobs():
            tmpl = await mob.object_template()
            print("mob", await tmpl.object_name(), await mob.display_name() if hasattr(mob, "display_name") else "", await mob.location())
    finally:
        await c.close()
        print("closed; game running:", c.is_running(), flush=True)

asyncio.run(main())
