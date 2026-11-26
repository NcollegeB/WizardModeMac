"""Take the wizard through the Spiral door to the world his quest is in, the way the user did
by hand on 2026-11-25 (Spiral door, Go To World). The engine itself never uses the Spiral door.

From anywhere: the game's dorm button, out of the dorm into Ravenwood, on foot to Bartleby's
door, on foot to the World Gate in the Spiral Chamber, X, then Go To World (Deimos's
spiral_door_with_quest: the map has the quest's world picked). Prints one RESULT line.
usage: Tools/DeimosRuntime/run-engine.sh Tools/Probes/probe_go_to_world.py
"""
import asyncio, ctypes, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import mac_adapter
import travel
from wizwalker import XYZ, Keycode, utils
from wizwalker.client import Client
from src.utils import click_window_by_path, is_visible_by_path, spiral_door_with_quest
from src.paths import spiral_door_teleport_path

DORM = "WizardCity/Interiors/WC_Housing_Dorm_Interior"
RAVENWOOD = "WizardCity/WC_Ravenwood"
CHAMBER = "WizardCity/WC_Ravenwood_Teleporter"
DORM_BUTTON = ["WorldView", "windowHUD", "compassAndTeleporterButtons", "GotoDormButton"]
BARTLEBY_DOOR = XYZ(45, 2086, 74)
WORLD_GATE = XYZ(0, 0, 89)


def alive(c):
    return c.is_running() and bool(ctypes.windll.user32.IsWindow(c.window_handle))


async def wait_zone(c, wanted=None, leaving=None, seconds=60):
    for _ in range(int(seconds * 4)):
        await asyncio.sleep(0.25)
        zone = await c.zone_name()
        if await c.is_loading() or zone is None:
            continue
        if (wanted and zone == wanted) or (leaving and zone != leaving):
            await asyncio.sleep(3)
            return zone
    return await c.zone_name()


async def main():
    handles = utils.get_all_wizard_handles()
    if not handles:
        print("RESULT outcome=no_client", flush=True)
        return
    c = Client(handles[0])
    mac_adapter.set_trail_file(probe_setup.evidence_file("probe-actions.log"))
    outcome = "error"
    try:
        await c.activate_hooks(wait_for_ready=False)
        await c.mouse_handler.__aenter__()
        for _ in range(60):
            await asyncio.sleep(0.5)
            try:
                if await c.root_window.children() and await c.zone_name():
                    break
            except Exception:
                pass
        await asyncio.sleep(2)
        await mac_adapter.seed_ground_height(c)
        travel.set_mode("walk")
        mac_adapter.MAX_TELEPORT_HOP = travel.hop_limit()
        zone = await c.zone_name()
        print("start", zone, flush=True)
        if zone not in (RAVENWOOD, CHAMBER, DORM):
            await click_window_by_path(c, DORM_BUTTON, True)
            zone = await wait_zone(c, leaving=zone)
            print("dorm button ->", zone, flush=True)
        if zone == DORM:
            await c.teleport(XYZ(29.56, 4.14, 0.0))
            await asyncio.sleep(1)
            await c.goto(70.15, 9.42)
            # Walking backwards leads out of the door only facing the way he would after
            # walking here from the arrival point (as the engine's leave_dorm does).
            await c.body.write_yaw(utils.calculate_perfect_yaw(XYZ(29.56, 4.14, 0.0), XYZ(70.15, 9.42, 0.0)))
            started = time.time()
            while not await c.is_loading() and await c.zone_name() == DORM and time.time() - started < 20:
                await c.send_key(Keycode.S, 0.1)
            zone = await wait_zone(c, leaving=DORM)
            print("out of the dorm ->", zone, flush=True)
        # Doors the way the engine's transit takes them: land short of the door in hops, walk in.
        # (Walking the whole way from the dorm's door led straight back into the dorm.)
        travel.set_mode("hops")
        mac_adapter.MAX_TELEPORT_HOP = travel.hop_limit()
        if zone == RAVENWOOD:
            mac_adapter.walk_last_stretch = True
            try:
                await c.teleport(BARTLEBY_DOOR)
            finally:
                mac_adapter.walk_last_stretch = False
            zone = await wait_zone(c, wanted=CHAMBER, seconds=30)
            print("Bartleby ->", zone, flush=True)
        if zone != CHAMBER:
            outcome = f"not_in_spiral_chamber zone={zone}"
            return
        mac_adapter.walk_last_stretch = True
        try:
            await c.teleport(WORLD_GATE)
        finally:
            mac_adapter.walk_last_stretch = False
        print("at the World Gate:", await c.body.position(), flush=True)
        for _ in range(3):
            if await is_visible_by_path(c, spiral_door_teleport_path):
                break
            await c.send_key(Keycode.X, 0.1)
            await asyncio.sleep(2)
        if not await is_visible_by_path(c, spiral_door_teleport_path):
            outcome = "spiral_map_did_not_open"
            return
        await spiral_door_with_quest(c)
        zone = await wait_zone(c, leaving=CHAMBER, seconds=90)
        outcome = f"arrived zone={zone}"
    except Exception as exc:
        import traceback
        outcome = f"error:{type(exc).__name__}"
        print(traceback.format_exc()[-1500:], flush=True)
    finally:
        print(f"RESULT outcome={outcome}", flush=True)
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


asyncio.run(main())
