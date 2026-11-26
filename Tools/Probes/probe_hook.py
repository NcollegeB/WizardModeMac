"""First write test: activate the client hook only, read the zone, then restore the original bytes."""
import asyncio, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
from wizwalker import utils
from wizwalker.client import Client

async def main():
    c = Client(utils.get_all_wizard_handles()[0])
    h = c.hook_handler
    try:
        t = time.time()
        await h.activate_client_hook(wait_for_ready=False)
        print("client hook written", round(time.time() - t, 2), flush=True)
        try:
            await h._wait_for_value(h._base_addrs["current_client"], 10)
            print("client base", hex(await h.read_current_client_base()), flush=True)
            print("zone", await c.zone_name(), flush=True)
        except Exception as exc:
            print("no value:", repr(exc), flush=True)
    finally:
        await c.close()
        print("closed; game running:", c.is_running(), flush=True)

asyncio.run(main())
