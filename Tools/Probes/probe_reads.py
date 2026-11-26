"""Experiment: does a storm of memory reads alone kill the client?

Attaches, sends no key, click or teleport, and for `minutes` reads the entity list and every
entity's template name as fast as it can (what the zone search and wisp search do).
usage: probe_reads.py [minutes] [pause_seconds_between_scans]
"""
import asyncio, ctypes, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import mac_adapter  # noqa
from wizwalker import utils
from wizwalker.client import Client

minutes = float(sys.argv[1]) if len(sys.argv) > 1 else 4
pause = float(sys.argv[2]) if len(sys.argv) > 2 else 0.0


async def main():
    c = Client(utils.get_all_wizard_handles()[0])
    scans = reads = 0
    started = time.time()
    try:
        await c.activate_hooks(wait_for_ready=False)
        await asyncio.sleep(3)
        print("attached", await c.zone_name(), flush=True)
        while time.time() - started < minutes * 60:
            if not (c.is_running() and ctypes.windll.user32.IsWindow(c.window_handle)):
                print(f"CLIENT DIED after {time.time() - started:.0f}s, scans={scans} entity_reads={reads}", flush=True)
                return
            try:
                for e in await c.get_base_entity_list():
                    try:
                        t = await e.object_template()
                        await t.object_name()
                        await e.location()
                        reads += 1
                    except Exception:
                        pass
                scans += 1
            except Exception as exc:
                print("scan error", repr(exc)[:100], flush=True)
                await asyncio.sleep(1)
            if pause:
                await asyncio.sleep(pause)
            if scans % 200 == 0:
                print(f"{time.time() - started:.0f}s scans={scans} entity_reads={reads}", flush=True)
        print(f"ALIVE after {minutes} min, scans={scans} entity_reads={reads}", flush=True)
    finally:
        try:
            await c.close(); print("detached", flush=True)
        except Exception as exc:
            print("close failed", repr(exc)[:100], flush=True)

asyncio.run(main())
