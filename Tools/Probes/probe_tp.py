"""Teleport test: probe_tp.py x y z. Reports position before/after and nearby mobs."""
import asyncio, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import mac_adapter  # noqa
from wizwalker import utils, XYZ
from wizwalker.client import Client
from src.utils import override_wiz_install_using_handle

async def main():
    override_wiz_install_using_handle()
    c = Client(utils.get_all_wizard_handles()[0])
    try:
        await c.activate_hooks(wait_for_ready=True, timeout=15)
        print("before", await c.body.position(), "foreground", c.is_foreground, flush=True)
        target = XYZ(*[float(v) for v in sys.argv[1:4]])
        await c.teleport(target)
        for i in range(6):
            await asyncio.sleep(1)
            print("after", i + 1, await c.body.position(), "battle", await c.in_battle(), flush=True)
        me = await c.body.position()
        for e in await c.get_base_entity_list():
            try:
                t = await e.object_template()
                name = await t.object_name()
                behs = [await b.read_type_name() for b in await e.inactive_behaviors()]
                if "NPCBehavior" in behs or "Sigil" in name:
                    loc = await e.location()
                    print(" ", round(me.distance(loc)), name, loc)
            except Exception:
                pass
    finally:
        await c.close()
        print("closed; game running:", c.is_running(), flush=True)

asyncio.run(main())
