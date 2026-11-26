"""Activate hooks, list nearby entities with names and distances, restore."""
import asyncio, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import mac_adapter  # noqa
from wizwalker import utils
from wizwalker.client import Client
from src.utils import override_wiz_install_using_handle

async def main():
    override_wiz_install_using_handle()
    c = Client(utils.get_all_wizard_handles()[0])
    try:
        await c.activate_hooks(wait_for_ready=True, timeout=15)
        me = await c.body.position()
        print("me", me)
        rows = []
        for e in await c.get_base_entity_list():
            try:
                t = await e.object_template()
                name = await t.object_name() if t else "?"
                try:
                    disp = await t.display_name() if t else ""
                except Exception:
                    disp = ""
                loc = await e.location()
                behs = []
                try:
                    behs = [await b.read_type_name() for b in await e.inactive_behaviors()]
                except Exception:
                    pass
                rows.append((me.distance(loc), name, disp, loc, behs))
            except Exception as exc:
                rows.append((1e9, "ERR " + repr(exc), "", None, []))
        want = sys.argv[1:] or None
        for r in sorted(rows, key=lambda r: r[0]):
            if want and not any(w.lower() in (r[1] + " " + ",".join(r[4])).lower() for w in want):
                continue
            print(round(r[0]), r[1], "|", r[2], "|", r[3], "|", ",".join(r[4])[:120])
    finally:
        await c.close()
        print("closed; game running:", c.is_running(), flush=True)

asyncio.run(main())
