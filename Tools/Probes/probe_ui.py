"""Print window metrics, DPI and the visible UI tree (names, types, client rects). Restores hooks."""
import asyncio, ctypes, os, sys
from ctypes import wintypes
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import mac_adapter  # noqa
from wizwalker import utils
from wizwalker.client import Client
from wizwalker.memory import WindowFlags
from src.utils import override_wiz_install_using_handle

u = ctypes.windll.user32
DEPTH = int(sys.argv[1]) if len(sys.argv) > 1 else 2

async def tree(w, depth, indent=0):
    try:
        flags = await w.flags()
        if WindowFlags.visible not in flags:
            return
        r = await w.scale_to_client()
        print("  " * indent + f"{await w.name()} [{await w.maybe_read_type_name()}] {r}")
        if depth > 0:
            for ch in await w.children():
                await tree(ch, depth - 1, indent + 1)
    except Exception as exc:
        print("  " * indent + "ERR", repr(exc)[:80])

async def main():
    override_wiz_install_using_handle()
    c = Client(utils.get_all_wizard_handles()[0])
    h = c.window_handle
    try:
        await c.activate_hooks(wait_for_ready=True, timeout=15)
        print("health", await c.stats.current_hitpoints(), "mana", await c.stats.current_mana(), "battle", await c.in_battle(), "zone", await c.zone_name(), "pos", await c.body.position())
        wr, cr, pt = wintypes.RECT(), wintypes.RECT(), wintypes.POINT(0, 0)
        u.GetWindowRect(h, ctypes.byref(wr)); u.GetClientRect(h, ctypes.byref(cr)); u.ClientToScreen(h, ctypes.byref(pt))
        print("window rect", wr.left, wr.top, wr.right, wr.bottom, "client", cr.right, cr.bottom, "client origin", pt.x, pt.y)
        cp = wintypes.POINT(); u.GetCursorPos(ctypes.byref(cp))
        print("our GetCursorPos", cp.x, cp.y, "dpi window", u.GetDpiForWindow(h), "system", u.GetDpiForSystem(),
              "screen", u.GetSystemMetrics(0), u.GetSystemMetrics(1))
        print("ui_scale", await c.render_context.ui_scale())
        await tree(c.root_window, DEPTH)
    finally:
        await c.close()
        print("closed; game running:", c.is_running(), flush=True)

asyncio.run(main())
