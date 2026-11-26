"""Developer console: keeps the hooks active and runs small async snippets dropped into a folder.

usage: console.py <command dir>
Each *.py file in the directory is executed as the body of `async def cmd(c, ctx)` and its
printed output is written next to it as *.out. A file named `stop` ends the session and
restores every hook.
"""
import asyncio, contextlib, glob, io, os, sys, textwrap, time, traceback
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import mac_adapter  # noqa
import wizwalker
from wizwalker import utils, XYZ, Keycode
from wizwalker.client import Client
from wizwalker.memory import WindowFlags
from wizwalker.extensions.wizsprinter.sprinty_combat import SprintyCombat
from src.config_combat import StrCombatConfigProvider, default_config
from src.utils import override_wiz_install_using_handle
from src.sprinty_client import SprintyClient

DIR = sys.argv[1]


async def main():
    override_wiz_install_using_handle()
    c = Client(utils.get_all_wizard_handles()[0])
    ctx = {}
    try:
        await c.activate_hooks(wait_for_ready=True, timeout=15)
        await c.mouse_handler.activate_mouseless()
        print("console ready", flush=True)
        while not os.path.exists(os.path.join(DIR, "stop")):
            for path in sorted(glob.glob(os.path.join(DIR, "*.py"))):
                code = open(path, encoding="utf-8").read()
                os.remove(path)
                buf = io.StringIO()
                env = dict(globals())
                try:
                    exec("async def cmd(c, ctx):\n" + textwrap.indent(code, "    ") + "\n    pass\n", env)
                    with contextlib.redirect_stdout(buf):
                        await asyncio.wait_for(env["cmd"](c, ctx), 120)
                except Exception:
                    buf.write(traceback.format_exc())
                with open(path[:-3] + ".out.tmp", "w", encoding="utf-8") as f:
                    f.write(buf.getvalue())
                os.replace(path[:-3] + ".out.tmp", path[:-3] + ".out")
            await asyncio.sleep(0.05)
    finally:
        with contextlib.suppress(Exception):
            await c.mouse_handler.deactivate_mouseless()
        await c.close()
        print("closed; game running:", c.is_running(), flush=True)

asyncio.run(main())
