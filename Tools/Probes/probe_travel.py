"""Head-to-head: walking vs teleporting over the same routes (asked for by the user, 2026-11-25).

Attaches to a logged-in game in a zone without mobs (the Commons or Ravenwood) and moves the
wizard over routes between walkable points of the zone, each route three times, once per way
of moving, in a different order each route:
  walk  along the zone's navigation graph, every step an ordinary walk (no teleport at all)
  hops  teleports of at most HOP units along navigation points, each one closer to the target
        and never past it, the last one onto the target
  jump  one teleport straight onto the target (the engine's way today, up to 10,000 units)
A route goes A -> B, back B -> A, and A -> B again, so all three modes cover the same ground.
Per leg it records the seconds until he stands within ARRIVED units of the target, the
teleports made, jumps the game undid (checked again 5 s later), walk steps blocked by walls,
and whether the client is still alive. One JSON line per leg goes to the results file, and a
RESULT line per mode is printed at the end.

usage: probe_travel.py [routes] [results.jsonl] [seed] [hop] [walk|hops|jump: that mode only] [seconds between hops]
"""
import asyncio, ctypes, heapq, json, os, random, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import mac_adapter
import teleport_governor
import travel
from wizwalker import XYZ, Keycode, utils
from wizwalker.client import Client
from src.utils import click_window_by_path

ROUTES = int(sys.argv[1]) if len(sys.argv) > 1 else 4
RESULTS = sys.argv[2] if len(sys.argv) > 2 else probe_setup.evidence_file("travel-trial.jsonl")
SEED = int(sys.argv[3]) if len(sys.argv) > 3 else int(time.time())
HOP = float(sys.argv[4]) if len(sys.argv) > 4 else 1500.0
ONLY = sys.argv[5] if len(sys.argv) > 5 and sys.argv[5] in ("walk", "hops", "jump") else None  # one mode for every leg
HOP_PAUSE = float(sys.argv[6]) if len(sys.argv) > 6 else None  # seconds between hops (the engine waits 1.0)
JUMP_LIMIT = 10000.0
ARRIVED = 200.0
ROUTE_MIN, ROUTE_MAX = 2500.0, 6000.0
MODES = ("walk", "hops", "jump")
SAFE = ("WizardCity/WC_Ravenwood", "WizardCity/WC_Hub")
DORM = "WizardCity/Interiors/WC_Housing_Dorm_Interior"
DORM_BUTTON = ["WorldView", "windowHUD", "compassAndTeleporterButtons", "GotoDormButton"]
totals = {m: {"legs": 0, "arrived": 0, "seconds": 0.0, "distance": 0.0, "teleports": 0, "undone": 0, "blocked": 0}
          for m in MODES}
state = {"died": None, "left_zone": False, "duel": False}


def alive(c):
    return c.is_running() and bool(ctypes.windll.user32.IsWindow(c.window_handle))


GAME_LOG = r"C:\ProgramData\KingsIsle Entertainment\Wizard101\Bin\WizardClient.log"


def keep_game_log():
    """The game starts a new log at every launch: keep the end of a lost client's log first."""
    try:
        with open(GAME_LOG, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 400_000))
            tail = f.read()
        name = "lost-travel-" + time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + ".log"
        with open(os.path.join(os.path.dirname(RESULTS), name), "wb") as out:
            out.write(tail)
        return name
    except OSError:
        return None


def flat(a, b):
    return ((a.x - b.x) ** 2 + (a.y - b.y) ** 2) ** 0.5


def record(row):
    row["t"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with open(RESULTS, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
    print(json.dumps(row), flush=True)


class Graph:
    def __init__(self, vertices, edges):
        self.v = vertices
        self.links = {i: set() for i in range(len(vertices))}
        for a, b in edges:
            if a in self.links and b in self.links:
                self.links[a].add(b)
                self.links[b].add(a)
        # The largest connected part: every route stays inside it, so walking can always get there.
        seen, best = set(), []
        for start in self.links:
            if start in seen:
                continue
            part, todo = [], [start]
            seen.add(start)
            while todo:
                here = todo.pop()
                part.append(here)
                for other in self.links[here]:
                    if other not in seen:
                        seen.add(other)
                        todo.append(other)
            if len(part) > len(best):
                best = part
        self.main = best

    def nearest(self, xyz, among=None):
        return min(among or range(len(self.v)), key=lambda i: flat(self.v[i], xyz))

    def route(self, start, goal):
        best, back, queue = {start: 0.0}, {}, [(0.0, start)]
        while queue:
            cost, here = heapq.heappop(queue)
            if here == goal:
                break
            if cost > best.get(here, float("inf")):
                continue
            for other in self.links[here]:
                step = cost + self.v[here].distance(self.v[other])
                if step < best.get(other, float("inf")):
                    best[other], back[other] = step, here
                    heapq.heappush(queue, (step, other))
        if goal != start and goal not in back:
            return None
        path = [goal]
        while path[-1] != start:
            path.append(back[path[-1]])
        return path[::-1]


async def walk(c, graph, target):
    """Walk the graph to target. Returns (teleports, blocked)."""
    here = await c.body.position()
    path = graph.route(graph.nearest(here, graph.main), graph.nearest(target, graph.main)) or []
    blocked = in_a_row = 0
    for index in path + [None]:
        point = target if index is None else graph.v[index]
        here = await c.body.position()
        before = flat(here, point)
        if before < 60:
            continue
        mac_adapter.trail("walk", start=f"({here.x:.0f},{here.y:.0f})", to=f"({point.x:.0f},{point.y:.0f})")
        await c.goto(point.x, point.y)
        if not alive(c) or await c.in_battle() or await c.is_loading():
            return 0, blocked
        after = flat(await c.body.position(), point)
        if after > 150 and after > before * 0.6:
            blocked += 1
            in_a_row += 1
            mac_adapter.trail("walk_blocked", left=round(after))
            if in_a_row >= 3:
                break  # walled in: the leg counts as not arrived, and the next leg starts from here
        else:
            in_a_row = 0
    return 0, blocked


async def teleport(c, target, limit):
    # Through the engine's own rulebook (teleport_governor), with this leg's longest single teleport.
    longest = "jump_reach" if limit >= JUMP_LIMIT else "hop_reach"
    travel.set_mode("jump" if longest == "jump_reach" else "hops")
    teleport_governor.set_limit(longest, limit)
    before = counted["teleports"]
    await c.teleport(target)
    return counted["teleports"] - before, 0


counted = {"teleports": 0}
_direct = mac_adapter._direct_teleport


async def _counting_direct(self, xyz, *args, **kwargs):
    counted["teleports"] += 1
    return await _direct(self, xyz, *args, **kwargs)


mac_adapter._direct_teleport = _counting_direct


async def leg(c, graph, mode, target, route_number):
    start = await c.body.position()
    distance = flat(start, target)
    began = time.time()
    try:
        if mode == "walk":
            teleports, blocked = await walk(c, graph, target)
        else:
            teleports, blocked = await teleport(c, target, HOP if mode == "hops" else JUMP_LIMIT)
    except Exception as exc:  # the client went away in the middle of the move
        if alive(c):
            raise
        teleports, blocked = -1, 0
        mac_adapter.trail("lost_mid_leg", mode=mode, error=type(exc).__name__)
    await asyncio.sleep(0.5)
    seconds = time.time() - began
    row = {"route": route_number, "mode": mode, "distance": round(distance), "seconds": round(seconds, 1),
           "teleports": teleports, "blocked": blocked, "alive": alive(c)}
    if not row["alive"]:
        state["died"] = mode
        row["last_actions"] = mac_adapter.last_actions(12)
        row["game_log"] = keep_game_log()
        record(row)
        return False
    if await c.in_battle():
        state["duel"] = True
    if await c.zone_name() != state["zone"]:
        state["left_zone"] = True
    landed = await c.body.position()
    row["arrived"] = flat(landed, target) <= ARRIVED
    row["off_by"] = round(flat(landed, target))
    undone = False
    if mode != "walk" and row["arrived"]:
        await asyncio.sleep(5)  # the game can pull a jump back a few seconds later
        if alive(c) and flat(await c.body.position(), target) > ARRIVED:
            undone = True
            row["arrived"] = False
    row["undone"] = undone
    record(row)
    t = totals[mode]
    t["legs"] += 1
    t["arrived"] += int(row["arrived"])
    t["seconds"] += seconds
    t["distance"] += distance
    t["teleports"] += teleports
    t["undone"] += int(undone or (mode != "walk" and not row["arrived"]))
    t["blocked"] += blocked
    return not (state["duel"] or state["left_zone"])


async def to_safe_zone(c):
    zone = await c.zone_name()
    if zone in SAFE:
        return zone
    return None


async def main():
    handles = utils.get_all_wizard_handles()
    if not handles:
        print("RESULT outcome=no_client", flush=True)
        return
    c = Client(handles[0])
    mac_adapter.set_trail_file(probe_setup.evidence_file("probe-actions.log"))
    random.seed(SEED)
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
        zone = await to_safe_zone(c)
        if zone is None:
            print(f"RESULT outcome=not_in_safe_zone zone={await c.zone_name()}", flush=True)
            return
        state["zone"] = zone
        if HOP_PAUSE is not None:
            teleport_governor.set_limit("gap", HOP_PAUSE)
        # He has stood in this zone for a while; the 20 s hold after a zone change is not for here.
        ledger = teleport_governor.LEDGER
        ledger.zone, ledger.zone_since = zone, time.time() - teleport_governor.limit("zone_settle")
        from src.teleport_math import load_wad, parse_nav_data
        wad = await load_wad(zone)
        vertices, edges = parse_nav_data(await wad.get_file("zone.nav"))
        graph = Graph(vertices, edges)
        print(f"attached zone={zone} vertices={len(vertices)} main_part={len(graph.main)} seed={SEED} hop={HOP} only={ONLY} hop_pause={teleport_governor.limit('gap')}", flush=True)
        # Start on the graph: the nearest walkable point, walked to.
        here = await c.body.position()
        await walk(c, graph, graph.v[graph.nearest(here, graph.main)])
        outcome = "alive"
        for number in range(ROUTES):
            a = await c.body.position()
            choices = [i for i in graph.main if ROUTE_MIN <= flat(graph.v[i], a) <= ROUTE_MAX]
            if not choices:
                print("no route of the wanted length from here", flush=True)
                break
            b = graph.v[random.choice(choices)]
            a = graph.v[graph.nearest(a, graph.main)]
            order = (ONLY,) * 3 if ONLY else MODES[number % 3:] + MODES[:number % 3]
            for mode, target in zip(order, (b, a, b)):
                if not await leg(c, graph, mode, target, number):
                    break
                await asyncio.sleep(2)
            if state["died"] or state["duel"] or state["left_zone"]:
                break
        if state["died"]:
            outcome = f"client_died_in_{state['died']}"
        elif state["duel"]:
            outcome = "pulled_into_duel"
        elif state["left_zone"]:
            outcome = "left_zone"
    except Exception as exc:
        import traceback
        outcome = f"error:{type(exc).__name__}"
        print(traceback.format_exc()[-1500:], flush=True)
    finally:
        for mode, t in totals.items():
            speed = round(t["distance"] / t["seconds"]) if t["seconds"] else 0
            print(f"RESULT mode={mode} legs={t['legs']} arrived={t['arrived']} seconds={t['seconds']:.0f} "
                  f"units_per_second={speed} teleports={t['teleports']} undone={t['undone']} blocked={t['blocked']}", flush=True)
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
