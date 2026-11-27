"""Experiment: how often does a teleport cost the client, by teleport method?

Attaches, goes somewhere without mobs (Ravenwood, by the dorm), then for `minutes` jumps
between walkable points of the zone that are at least `min_distance` apart, one jump every
`gap` seconds, pressing nothing but the teleport's own walk taps. Every fifth jump checks
five seconds later whether the server pulled him back.

modes: "hook"  - the engine's teleport (the movement hook), as questing uses it
       "hop"   - the same, in jumps of at most 1,500 units
       "place" - the engine's teleport with direct placement (write the position, then a
                 normal walk step; no hook involved)
usage: probe_teleports.py [minutes] [gap_seconds] [min_distance] [mode]
Prints one RESULT line at the end.
"""
import asyncio, ctypes, os, random, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import mac_adapter
import travel
from wizwalker import XYZ, Keycode, utils
from wizwalker.client import Client
from src.utils import click_window_by_path

minutes = float(sys.argv[1]) if len(sys.argv) > 1 else 4
gap = float(sys.argv[2]) if len(sys.argv) > 2 else 2.5
far = float(sys.argv[3]) if len(sys.argv) > 3 else 3000
mode = sys.argv[4] if len(sys.argv) > 4 else "hook"
SAFE = ("WizardCity/WC_Ravenwood", "WizardCity/WC_Hub")
DORM = "WizardCity/Interiors/WC_Housing_Dorm_Interior"
DORM_BUTTON = ["WorldView", "windowHUD", "compassAndTeleporterButtons", "GotoDormButton"]


def alive(c):
    return c.is_running() and bool(ctypes.windll.user32.IsWindow(c.window_handle))


async def zone_change(c, before, seconds=40):
    for _ in range(int(seconds * 4)):
        await asyncio.sleep(0.25)
        zone = await c.zone_name()
        if zone not in (before, None) and not await c.is_loading():
            await asyncio.sleep(20)  # the server refuses another zone change for a while
            return zone
    return await c.zone_name()


async def to_safe_zone(c):
    zone = await c.zone_name()
    if zone in SAFE:
        return zone
    if zone != DORM:
        await click_window_by_path(c, DORM_BUTTON, True)
        zone = await zone_change(c, zone)
    if zone == DORM:  # walk out of the dorm the way the engine does
        await c.teleport(XYZ(29.56, 4.14, 0.0))
        await asyncio.sleep(1)
        await c.goto(70.15, 9.42)
        await c.body.write_yaw(utils.calculate_perfect_yaw(XYZ(29.56, 4.14, 0.0), XYZ(70.15, 9.42, 0.0)))
        started = time.time()
        while not await c.is_loading() and await c.zone_name() == DORM and time.time() - started < 20:
            await c.send_key(Keycode.S, 0.1)
        zone = await zone_change(c, DORM)
    return zone


async def main():
    handles = utils.get_all_wizard_handles()
    if not handles:
        print(f"RESULT mode={mode} outcome=no_client", flush=True)
        return
    c = Client(handles[0])
    started = None
    outcome = "error"
    mac_adapter.set_trail_file(probe_setup.evidence_file("probe-actions.log"))
    try:
        await c.activate_hooks(wait_for_ready=False)
        await c.mouse_handler.__aenter__()  # held for the whole run, as the engine does
        for _ in range(60):  # the window tree is readable once the hooks have seen a frame
            await asyncio.sleep(0.5)
            try:
                if await c.root_window.children() and await c.zone_name():
                    break
            except Exception:
                pass
        await asyncio.sleep(2)
        await mac_adapter.seed_ground_height(c)
        zone = await to_safe_zone(c)
        if zone not in SAFE:
            print(f"RESULT mode={mode} outcome=not_in_safe_zone zone={zone}", flush=True)
            return
        mac_adapter.PLACE_DIRECTLY = mode == "place"
        if mode == "hop":
            travel.set_mode("hops")  # the user's idea: many short jumps instead of one long one (teleport_governor's hop_reach)
        zone, vertices = await mac_adapter._zone_vertices(c)
        print("attached", zone, "vertices", len(vertices), "mode", mode, flush=True)
        started = time.time()
        outcome = "alive"
        try:
            await jump_loop(c, vertices, started)
        except Exception as exc:
            import traceback
            outcome = f"error:{type(exc).__name__}"
            print(traceback.format_exc()[-1500:], flush=True)
        if counters["died"]:
            outcome = "client_died"
        elif counters["duel"]:
            outcome = "pulled_into_duel"
        elif counters.get("left_zone"):
            outcome = "left_zone"
    finally:
        jumps, refused, snapped = counters["jumps"], counters["refused"], counters["snapped"]
        seconds = round(time.time() - started) if started else 0
        print(f"RESULT mode={mode} outcome={outcome} seconds={seconds} jumps={jumps} refused={refused} pulled_back={snapped}", flush=True)
        if alive(c):
            try:
                await c.mouse_handler.__aexit__(None, None, None)
            except Exception:
                pass
            try:
                await c.close()
                print("detached", flush=True)
            except Exception as exc:
                print("close failed", repr(exc)[:100], flush=True)


counters = {"jumps": 0, "refused": 0, "snapped": 0, "died": False, "duel": False}


async def jump_loop(c, vertices, started):
    while time.time() - started < minutes * 60:
        if not alive(c):
            counters["died"] = True
            print("\n".join(mac_adapter.last_actions(8)), flush=True)
            return
        if await c.in_battle():
            counters["duel"] = True
            return
        if await c.zone_name() != counters.setdefault("zone", await c.zone_name()):
            counters["left_zone"] = True  # a jump landed on a door; the rest would aim at the wrong map
            return
        here = await c.body.position()
        choices = [v for v in vertices if far <= here.distance(v) <= 9000] or vertices
        target = random.choice(choices)
        await c.teleport(target)
        counters["jumps"] += 1
        await asyncio.sleep(1.0)
        if not alive(c):
            continue
        landed = await c.body.position()
        if landed.distance(target) > 400:
            counters["refused"] += 1
        elif counters["jumps"] % 5 == 0:
            await asyncio.sleep(5)
            later = await c.body.position()
            if later.distance(target) > 400:
                counters["snapped"] += 1
                print(f"jump {counters['jumps']}: pulled back to ({later.x:.0f},{later.y:.0f},{later.z:.0f})", flush=True)
        await asyncio.sleep(gap)

asyncio.run(main())
