"""Read-only attach check: finds the client and reads a few values. Installs no hooks."""
import asyncio, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
from wizwalker import utils
from wizwalker.client import Client

async def main():
    handles = utils.get_all_wizard_handles()
    print("handles", handles, flush=True)
    for h in handles:
        c = Client(h)
        print("pid", c.process_id, "title", c.title, "foreground", c.is_foreground, "rect", c.window_rectangle, flush=True)
        t = time.time()
        print("fps", await c.game_client.frames_per_second(), "scan_s", round(time.time() - t, 2), flush=True)
        root = await c.game_client.root_client_object()
        print("root_client_object", hex(await root.read_base_address()), flush=True)

asyncio.run(main())
