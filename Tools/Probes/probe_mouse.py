"""Smoke test for the background-mouse hook: start a client if none is open (login screen is
enough), install the hooks, check the GetCursorPos routine, click nothing, detach."""
import asyncio, ctypes, os, struct, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import mac_adapter
from wizwalker import utils
from wizwalker.client import Client
from wizwalker.memory.hooks import MouselessCursorMoveHook


async def main():
    started = time.time()
    if not utils.get_all_wizard_handles():
        utils.start_instance(); print("started a client", flush=True)
    while not utils.get_all_wizard_handles():
        if time.time() - started > 90: print("no client window"); return
        await asyncio.sleep(1)
    await asyncio.sleep(8)
    c = Client(utils.get_all_wizard_handles()[0])
    try:
        await c.activate_hooks(wait_for_ready=False)
        await c.mouse_handler.activate_mouseless()
        await c.hook_handler.write_mouse_position(mac_adapter.PARKED, mac_adapter.PARKED)
        hook = c.hook_handler._active_hooks[MouselessCursorMoveHook]
        entry = await hook.read_bytes(hook.jump_address, 27)
        cave = struct.unpack("<Q", entry[2:10])[0]
        print("entry", entry.hex(), "cave", (await hook.read_bytes(cave, 49)).hex(), flush=True)
        for second in range(20):
            await asyncio.sleep(1)
            alive = c.is_running() and bool(ctypes.windll.user32.IsWindow(c.window_handle))
            if not alive: print("CLIENT DIED at", second); return
        await c.hook_handler.write_mouse_position(300, 300); await asyncio.sleep(2)
        await c.hook_handler.write_mouse_position(mac_adapter.PARKED, mac_adapter.PARKED); await asyncio.sleep(3)
        print("alive after 25 s with both modes used", mac_adapter.inside_write_counts(), flush=True)
        await c.mouse_handler.deactivate_mouseless()
    finally:
        await c.close(); print("detached", flush=True)

asyncio.run(main())
