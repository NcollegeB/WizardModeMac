"""Click test on a harmless HUD button. usage: probe_click.py <window name> [post|send] [hold seconds]"""
import asyncio, ctypes, os, sys
from ctypes import wintypes
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import mac_adapter  # noqa
from wizwalker import utils, Keycode
from wizwalker.client import Client
from wizwalker.memory import WindowFlags
from src.utils import override_wiz_install_using_handle

NAME = sys.argv[1]
MODE = sys.argv[2] if len(sys.argv) > 2 else "send"
HOLD = float(sys.argv[3]) if len(sys.argv) > 3 else 0.0

async def top(c):
    out = set()
    async def walk(w, path):
        try:
            if WindowFlags.visible not in await w.flags():
                return
            name = path + "/" + await w.name()
            out.add(name)
            if name.count("/") < 3:
                for ch in await w.children():
                    await walk(ch, name)
        except Exception:
            pass
    await walk(c.root_window, "")
    return out

async def main():
    override_wiz_install_using_handle()
    c = Client(utils.get_all_wizard_handles()[0])
    try:
        await c.activate_hooks(wait_for_ready=True, timeout=15)
        await c.mouse_handler.activate_mouseless()
        hook = c.hook_handler._active_hooks[type(c.hook_handler._active_hooks[list(c.hook_handler._active_hooks)[-1]])]
        print("mouse hook at", hex(hook.jump_address), "pos addr", hex(hook.mouse_pos_addr), "bools", [hex(a) for a in hook.toggle_bool_addrs])
        print("GetCursorPos now", (await c.hook_handler.read_bytes(hook.jump_address, 27)).hex(" "))
        before = await top(c)
        print("visible windows before", len(before), "foreground", c.is_foreground)
        (w,) = await c.root_window.get_windows_with_name(NAME)
        r = await w.scale_to_client()
        print("target", NAME, r, "center", r.center())
        await c.mouse_handler.set_mouse_position_to_window(w)
        await asyncio.sleep(0.5)
        await c.mouse_handler.click_window(w, use_post=(MODE == "post"), sleep_duration=HOLD)
        for i in range(4):
            await asyncio.sleep(0.5)
            now = await top(c)
            print("after", i, "added", sorted(now - before)[:12], "removed", sorted(before - now)[:12])
        if (await top(c)) != before:
            await c.send_key(Keycode.ESC, 0.1)
            await asyncio.sleep(1)
            now = await top(c)
            print("after ESC added", sorted(now - before)[:12], "removed", sorted(before - now)[:12])
    finally:
        await c.close()
        print("closed; game running:", c.is_running(), flush=True)

asyncio.run(main())
