"""Team Up test aid: run the engine with one Team Up test at a sigil, and optionally hold the X
that enters a sigil once its Team Up button shows.

Moved out of the shipped engine, where it was the `--team-up-test PLACE` option, the
run/team_up_test request file and the run/hold_at_team_up file. It checks team fights on a new
client build without waiting for a loss: on r815378 the hand read empty in the Team Up fight at
Lord Nightshade (2026-11-25 09:40Z), so the wizard passed every round.

This starts an engine itself, so run it only while no other engine is attached:

    Tools/DeimosRuntime/run-engine.sh Tools/Probes/probe_team_up.py PLACE -- ENGINE ARGUMENTS...

ENGINE ARGUMENTS are the engine's own, as the app passes them (at least --events and --stop;
leave --questing out: questing stays off during the test). PLACE is a key of ENTRANCES below or a
place the navigator's display names know in the world the wizard is in. The test queues for Team
Up at a sigil there and fights with the team; it ends after TEST_FIGHTS team fights, when he
leaves the instance, or after TEST_MINUTES, and the engine then carries on as usual.

While the file run/hold_at_team_up exists, the X that enters a sigil is held back for up to
HOLD_SECONDS once the Team Up button is on screen (asked for on 2026-11-24, so the Team Up work
can take over at the right moment). Delete the file to let him go in.

The test runs inside the engine's session (engine.py's TEST_AID): this file hands the engine a
coroutine through runpy, and the engine calls it with its client and its own globals. The places
and spots below are a probe's, from earlier runs' quest markers, and never ship in the app.
"""
import asyncio
import contextlib
import os
import runpy
import sys
import time

import probe_setup

TEST_FIGHTS = 3
TEST_MINUTES = 30
HOLD_SECONDS = 180
HOLD_FILE = "hold_at_team_up"
ENTRANCE_WORDS = ("sigil", "door", "portal", "entrance", "dungeon", "tower", "gate")
# Team Up entrances the navigator's map does not reach. Lord Nightshade (2026-11-25): Triton
# Avenue's door to the Haunted Cave, then the sigil.
ENTRANCES = {
    "haunted cave": {"via_zone": "WizardCity/WC_Streets/WC_Triton", "door": (-37005, 3289, 59),
                     "zone": "WizardCity/WC_Streets/WC_HauntedCave", "sigil": (9156, 11552, -134)},
}


class Engine:
    """The running engine's globals, read by name when used."""

    def __init__(self, names):
        self.__dict__["_names"] = names

    def __getattr__(self, name):
        try:
            return self._names[name]
        except KeyError:
            raise AttributeError(name) from None


async def entrances_in_zone(e, client):
    """Objects named like an entrance, nearest first (sigils_near looks for "sigil" only)."""
    here = await client.body.position()
    found = []
    for entity in await client.get_base_entity_list():
        with contextlib.suppress(Exception):
            name = await (await entity.object_template()).object_name()
            if any(word in name.lower() for word in ENTRANCE_WORDS):
                where = await entity.location()
                found.append((where.distance(here), name, where))
    return [(name, where) for _, name, where in sorted(found, key=lambda f: f[0])]


def hold_before_entering(e):
    """Wrap the engine's before-key hook: hold an X at a Team Up sigil while HOLD_FILE exists."""
    original = e.mac_adapter.before_key
    hold_file = os.path.join(os.path.dirname(os.path.abspath(e.args.events)), HOLD_FILE)
    seen = {"spot": None}

    async def watch(client, key_name):
        if original is not None:
            await original(client, key_name)
        if key_name != "X" or not os.path.exists(hold_file) or not await e.is_visible_by_path(client, e.TEAM_UP_BUTTON):
            return
        spot = (await client.zone_name(), await e.read_objective(client))
        if seen["spot"] == spot:
            return
        seen["spot"] = spot
        e.emit("team_up_hold", zone=spot[0], objective=(spot[1] or "")[:80], seconds=HOLD_SECONDS)
        waited = time.time()
        while e.state["stop"] is None and not os.path.exists(e.args.stop) and time.time() - waited < HOLD_SECONDS \
                and os.path.exists(hold_file):
            await asyncio.sleep(0.5)
        if e.state["stop"] is not None or os.path.exists(e.args.stop):
            raise asyncio.CancelledError()  # stopping: do not enter

    e.mac_adapter.before_key = watch


async def walk_to(e, client, place, entrance):
    """To the zone with the sigil, the way questing's transit goes. Returns what happened."""
    from wizwalker import XYZ
    from wizwalker.extensions.wizsprinter.wiz_navigator import toZone
    zone = await client.zone_name()
    if entrance and zone == entrance["zone"]:
        return "already there"
    if zone not in e.known_travel_zones(zone):
        # The navigator's map does not know this zone (a cave, a dungeon street): start from
        # home, as travel_to_quest_zone does.
        await e.go_to_dorm(client, await client.stats.current_hitpoints())
        for _ in range(80):
            if e.at_home(await client.zone_name()) and not await client.is_loading():
                break
            await asyncio.sleep(0.5)
        await asyncio.sleep(3)
        await e.leave_dorm(client)
        for _ in range(80):
            if e.left_home(await client.zone_name()) and not await client.is_loading():
                break
            await asyncio.sleep(0.5)
        zone = await client.zone_name()
    target = entrance["via_zone"] if entrance else e.worlds.zone_for_place(e.display_zones(), e.worlds.world_of(zone), place)
    if not target:
        return f"no zone called {place} in this world"
    result = await asyncio.wait_for(toZone([client], target), 600)
    if entrance and await client.zone_name() != entrance["via_zone"]:
        # The navigator did not get him to the street with the door: its spot means nothing
        # anywhere else (live 2026-11-25: a 32,840-unit "door" in the Shopping District).
        return f"did not reach {entrance['via_zone']}"
    if entrance:
        # The last door by hand: walked or jumped up to the way the travel mode says.
        for _ in range(3):
            if await client.zone_name() == entrance["zone"]:
                break
            while await client.in_battle():
                await asyncio.sleep(1)
            await client.teleport(XYZ(*entrance["door"]))
            for _ in range(60):
                if await client.zone_name() == entrance["zone"] and not await client.is_loading():
                    break
                await asyncio.sleep(0.5)
    return result


def team_up_test(place):
    async def run(client, names):
        """Queue for Team Up at a sigil in `place` and fight with the team (questing stays off;
        the queue, the walk to the team's fight and the duels are the code that runs after a
        loss). If no team forms he does not go in alone."""
        from wizwalker import XYZ
        e = Engine(names)
        hold_before_entering(e)
        team_up = e.team_up
        team_up["test"] = True
        e.flags["teamUpAlways"] = True   # Team Up for dungeons and bosses
        started = time.time()
        await asyncio.sleep(8)  # time for a travel mode written to control.json just after the start
        # Not into mob streets with nothing to cast (2026-11-25: 6 mana, lost in Triton Avenue).
        if e.flags["healthGuard"]:
            waited = time.time()
            while time.time() - waited < 900 and e.state["stop"] is None and await e.health_guard(client):
                await asyncio.sleep(2)
        e.emit("team_up_test", place=place, zone=await client.zone_name(), travel=e.travel.mode())
        entrance = ENTRANCES.get(place.lower())
        previous_teleport = client.__dict__.get("teleport")
        client.teleport = e.walking_teleport(client)
        # The walk leaves for the health guard below 70% (it hands over to questing, which is off
        # here), so the guard stands aside for the trip; duels on the way still use potions.
        guard_before, e.flags["healthGuard"] = e.flags["healthGuard"], False
        try:
            result = await walk_to(e, client, place, entrance)
        except Exception as exc:  # noqa: BLE001
            result = type(exc).__name__
        finally:
            e.flags["healthGuard"] = guard_before
            if previous_teleport is None:
                client.__dict__.pop("teleport", None)
            else:
                client.teleport = previous_teleport
        if isinstance(result, str) and result.startswith(("did not reach", "no zone called")):
            e.emit("team_up_test_done", result=result, zone=await client.zone_name())
            return
        zone = await client.zone_name()
        sigils = await e.sigils_near(client, await client.body.position(), radius=1e6)
        if entrance and zone == entrance["zone"]:
            sigils = [(place, XYZ(*entrance["sigil"]))] + sigils
        if not sigils:
            # Some entrances are doors rather than "sigil" objects (Bastilla's in Firecat Alley,
            # 2026-11-23): try what is named like an entrance, nearest first.
            sigils = await entrances_in_zone(e, client)
        e.emit("team_up_test_arrived", zone=zone, result=str(result)[:80],
               sigils=[[name, round(where.x), round(where.y), round(where.z)] for name, where in sigils[:12]])
        queued = False
        for name, where in sigils[:8]:
            for _ in range(3):  # a mob can pull him into a duel on the way up
                while await client.in_battle() or await client.is_loading():
                    await asyncio.sleep(1)
                team_up["armed"] = {"objective": await e.read_objective(client) or "test", "at": time.time(), "zone": zone}
                team_up["sigil"] = where
                outcome = await e.approach_sigil_for_team_up(client, lambda xyz: type(client).teleport(client, xyz),
                                                            client._team_up_original_send_key, name, where)
                if outcome is True:
                    queued = True
                    break
                if not await client.in_battle():
                    break  # no button at this one: try the next sigil
            if queued:
                break
        if not queued:
            e.emit("team_up_test_done", result="no Team Up button at any sigil here")
            return
        fights, was_in_battle = 0, False
        while time.time() - started < TEST_MINUTES * 60 and e.state["stop"] is None:
            await asyncio.sleep(1)
            battle = await client.in_battle()
            if battle and not was_in_battle:
                fights += 1
                e.emit("team_up_test_fight", number=fights)
            was_in_battle = battle
            if battle or team_up["waiting"]:
                continue  # in the queue or walking to the first fight: team_up_wait has it
            if not team_up.get("instance"):
                e.emit("team_up_test_done", result="no team formed", fights=fights)
                return
            if await client.zone_name() != team_up["instance"]:
                e.emit("team_up_test_done", result="left the instance", fights=fights)
                return
            if fights >= TEST_FIGHTS:
                e.emit("team_up_test_done", result=f"fought {fights} team fights", fights=fights)
                return
            if not await e.is_free(client):
                continue
            await asyncio.sleep(3)  # the team gathers after a fight
            team_up["joining"] = True
            try:
                joined = await e.join_team_fight(client, True)
            finally:
                team_up["joining"] = False
            if not joined and not await client.in_battle():
                e.emit("team_up_test_done", result="no next fight found", fights=fights)
                return
        e.emit("team_up_test_done", result="time limit", fights=fights)

    return run


def main(argv):
    if "--" not in argv or argv.index("--") != 1:
        print(__doc__)
        return 2
    place, engine_args = argv[0], argv[2:]
    engine = os.path.join(probe_setup.ENGINE, "engine.py")
    sys.argv = [engine] + engine_args
    runpy.run_path(engine, init_globals={"TEST_AID": team_up_test(place)}, run_name="__main__")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
