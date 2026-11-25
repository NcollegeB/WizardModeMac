"""Experiment: do repeated long teleports alone kill the client?

Attaches, reads almost nothing, presses nothing but the teleport's own walk taps, and jumps
between walkable points of the current zone that are far apart.
usage: probe_teleports.py [minutes] [gap_seconds] [min_distance]
"""
import asyncio, ctypes, os, random, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bootstrap  # noqa
import mac_adapter
from wizwalker import utils
from wizwalker.client import Client

minutes = float(sys.argv[1]) if len(sys.argv) > 1 else 4
gap = float(sys.argv[2]) if len(sys.argv) > 2 else 2.5
far = float(sys.argv[3]) if len(sys.argv) > 3 else 3000
mode = sys.argv[4] if len(sys.argv) > 4 else "hook"  # "hook" = the engine's teleport, "body" = write the position, then a walk tap


async def main():
    c = Client(utils.get_all_wizard_handles()[0])
    started = time.time()
    jumps = refused = snapped = 0
    try:
        await c.activate_hooks(wait_for_ready=False)
        await asyncio.sleep(3)
        await mac_adapter.seed_ground_height(c)
        zone, vertices = await mac_adapter._zone_vertices(c)
        print("attached", zone, "vertices", len(vertices), flush=True)
        while time.time() - started < minutes * 60:
            if not (c.is_running() and ctypes.windll.user32.IsWindow(c.window_handle)):
                print(f"CLIENT DIED after {time.time() - started:.0f}s, mode={mode} jumps={jumps} refused={refused} pulled_back={snapped}", flush=True)
                print("\n".join(mac_adapter.last_actions(8)), flush=True)
                return
            here = await c.body.position()
            choices = [v for v in vertices if far <= here.distance(v) <= 9000] or vertices
            target = random.choice(choices)
            if mode == "body":
                from wizwalker import Keycode
                from wizwalker import utils as wu
                await c.body.write_position(target)
                await wu.timed_send_key(c.window_handle, Keycode.W, 0.05)
                await asyncio.sleep(0.1)
                await wu.timed_send_key(c.window_handle, Keycode.W, 0.05)
            else:
                await c.teleport(target)
            jumps += 1
            await asyncio.sleep(1.0)
            landed = await c.body.position()
            if jumps <= 5 or jumps % 20 == 0:
                print(f"jump {jumps}: target ({target.x:.0f},{target.y:.0f},{target.z:.0f}) now ({landed.x:.0f},{landed.y:.0f},{landed.z:.0f})", flush=True)
            if landed.distance(target) > 400:
                refused += 1
            elif jumps % 5 == 0:
                # Did the server keep him there? A jump it rejects is undone a few seconds later.
                await asyncio.sleep(5)
                later = await c.body.position()
                if later.distance(target) > 400:
                    snapped += 1
                    print(f"jump {jumps}: pulled back to ({later.x:.0f},{later.y:.0f},{later.z:.0f})", flush=True)
            await asyncio.sleep(gap)
        print(f"ALIVE after {minutes} min, mode={mode} jumps={jumps} refused={refused} pulled_back={snapped}", flush=True)
    finally:
        try:
            await c.close(); print("detached", flush=True)
        except Exception as exc:
            print("close failed", repr(exc)[:100], flush=True)

asyncio.run(main())
