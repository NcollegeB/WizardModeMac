"""Automatic spell training at the trainers of the wizard's own school (not in Deimos).

When the wizard's level allows a spell on his school's list in `spell_plan.py`, the engine
takes him to the trainer who teaches it, opens the trainer window and buys that spell, then
asks the deck updater to rebuild the deck. It runs as one step of the questing loop
(`engine.guarded_auto_quest_solo`), so questing, a deck rebuild and a trainer visit never
overlap, and only while Questing is on.

Each school has its own trainers, taken in order: a Fire wizard goes into the Fire school in
Ravenwood, a Death wizard to Malorn Ashthorn and, once he has nothing left, on to Dworgyn in
Nightside. The way is always home to the dorm, out into Ravenwood, and then through the
doors the plan lists; afterwards the wizard steps back out of the building.

What keeps a training point from being spent by mistake:
- only spells on the list for the wizard's own school, at the trainer listed for it;
- the row must be enabled, show the listed level and show the cost "Free";
- after the row is clicked the preview pane must name that spell;
- the confirmation box must be the game's "add this spell to your spellbook" question and
  only its Yes button is pressed;
- afterwards the spellbook must hold exactly one more spell and the training points must be
  unchanged, or the visit is reported as failed and not repeated at this level.
Anything unexpected ends the visit without pressing Train.

Dry run (the default) does everything up to and including selecting the row, reports what it
would buy, and closes the window without pressing Train.

The window, its rows and its buttons are named as in the game's own GUI/NPCTraining.gui and
MessageBoxWindow.gui. `Game` is the only part that touches the client; the rest runs against
a stand-in in Tests/EngineTests/test_spell_training.py.
"""
import asyncio
import contextlib
import dataclasses
import json
import os
import time

import spell_plan
from spell_plan import Row, clean

DORM = "WizardCity/Interiors/WC_Housing_Dorm_Interior"
CHECK_EVERY = 600.0     # seconds between looks at level and plan (user, 2026-11-26: about every 10 min)
RETRY_AFTER = 600.0     # after a visit that went wrong
MAX_FAILURES = 3        # per wizard level
VISIT_SECONDS = 150.0   # under the engine's 180 s "nothing changed" limit, so a visit is never taken for a stall
RECORD_FILE = "spell-training.json"

_engine = {"emit": lambda kind, **data: None, "state": {}, "flags": {}, "run_dir": None,
           "dorm_button": None, "leave_dorm": None}
_run = {"checked": 0.0, "note": "", "said": set(), "left_open": False}
_sleep = asyncio.sleep
_now = time.time


def configure(emit, state, flags, run_dir, dorm_button=None, leave_dorm=None):
    """Called once by engine.py. `dorm_button` is the window path of the game's dorm teleport
    and `leave_dorm(client)` walks out of the dorm door; together they lead into Ravenwood."""
    _engine.update(emit=emit, state=state, flags=flags, run_dir=run_dir, dorm_button=dorm_button, leave_dorm=leave_dorm)
    _run.update(checked=0.0, note="", said=set(), left_open=False)


def status() -> dict:
    """Extra fields for the status file."""
    return {"spellTrainingNote": _run["note"]}


def _emit(kind, **data):
    # The engine's emit writes the event file and then prints, and the runtime's console
    # cannot print every character. A label read as garbage once raised there and cut a visit
    # short between pressing Train and answering its box. Logging never stops a visit now.
    try:
        _engine["emit"](kind, **data)
    except Exception:
        pass
    # One short line in the engine's action trail (run/actions.log), so the keys, clicks and
    # teleports of a visit can be told apart from questing's when a client loss is looked into.
    if kind in ("spell_training_visit", "spell_training_done", "spell_trainer_menu", "spell_trainer_selection", "spell_learned"):
        with contextlib.suppress(Exception):
            import mac_adapter
            mac_adapter.trail(kind, **{key: data[key] for key in ("trainer", "spell", "chosen", "why", "dryRun") if data.get(key) is not None})


def _note(text):
    _run["note"] = text


def _say_once(key, kind, note=None, **data):
    if key not in _run["said"]:
        _run["said"].add(key)
        _emit(kind, **data)
        if note:
            _note(note)


# --- what has been learned or looked at, kept between runs --------------------------------

def _record_path():
    return os.path.join(_engine["run_dir"], RECORD_FILE) if _engine["run_dir"] else None


def _load_records() -> dict:
    path = _record_path()
    with contextlib.suppress(OSError, ValueError, TypeError):
        with open(path, encoding="utf-8") as f:
            body = json.load(f)
        if isinstance(body.get("wizards"), dict):
            return body
    return {"version": 1, "wizards": {}}


def _record(records, key) -> dict:
    entry = records["wizards"].setdefault(key, {})
    entry.setdefault("learned", [])
    entry.setdefault("settled", {})
    return entry


def _store_records(records):
    path = _record_path()
    if not path:
        return
    with contextlib.suppress(OSError):
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(records, f, indent=1, sort_keys=True)
        os.replace(path + ".tmp", path)


def _tell_deck(reason):
    """The agreed hook: the deck updater rebuilds on its next turn. Its own spellbook watch
    is the fallback, so a missing module changes nothing."""
    try:
        import deck_update
        deck_update.request_rebuild(reason)
        return True
    except Exception:
        return False


# --- the step the questing loop calls -------------------------------------------------------

async def step(client) -> bool:
    """True when this turn went to the trainer (questing skips its own turn). Never raises: it
    runs inside the questing loop, and an error repeating every CHECK_EVERY seconds (a read
    that a new client build broke) would end that loop until the engine gave up and stopped."""
    if not _engine["flags"].get("spellTraining"):
        return False
    if _now() - _run["checked"] < CHECK_EVERY:
        return False
    _run["checked"] = _now()
    try:
        return await _step(Game(client))
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        _say_once(("error", repr(exc)[:80]), "spell_training_error", error=repr(exc)[:300])
        return False


async def _step(game) -> bool:
    flags = _engine["flags"]
    if _run["left_open"]:
        # The last visit ended before the trainer window was really closed (the engine
        # restarting its loops, or the game showing off a new spell). The side-task mark
        # keeps the engine's own menu loop out of the trainer's menu meanwhile: live, it
        # once picked the trainer's quest there before the menu's Exit could be pressed.
        _engine["state"]["side_task"] = "spell training"
        try:
            _run["left_open"] = not await asyncio.wait_for(game.close_trainer(), 20)
        except Exception:
            pass
        finally:
            _engine["state"]["side_task"] = None
    if not await game.idle_in_world():
        return False
    zone = await game.zone()
    if not zone or not zone.startswith("WizardCity/"):
        return False
    if await _route_check(game):
        return True
    school_id, school = await game.school()
    stages = spell_plan.stages_for(school)  # only ever the wizard's own school
    if not stages:
        _say_once(("school", school_id), "spell_training_unknown_school", school_id=school_id,
                  note="Spell training is off: the wizard's school could not be read.")
        return False
    level = await game.level()
    key = f"{school}:{await game.wizard_key()}"
    records = _load_records()
    record = _record(records, key)
    dry_run = bool(flags.get("spellTrainingDryRun", True))
    plan, wanted = spell_plan.next_visit(stages, level, record["learned"], record["settled"], dry_run)
    if plan is None:
        if spell_plan.finished(stages, record["learned"]):
            last = stages[-1]["trainer"]
            _say_once(("finished", key), "spell_training_finished", school=school, trainer=last, learned=record["learned"],
                      note=f"{last} has nothing more to teach. {spell_plan.what_comes_after(school)}")
        return False
    if not spell_plan.reachable(plan):
        _say_once(("no way", plan["trainer"]), "spell_training_no_route", school=school, trainer=plan["trainer"], zone=plan["zone"],
                  note=f"No way to {plan['trainer']} is known.")
        return False
    if zone not in (DORM, plan["zone"]) and "Interior" in zone:
        return False  # never walk out of a tower or a shop in the middle of a quest step
    # A visit that went wrong is not repeated for ten minutes, and at most three times at one
    # level. This is kept in the record file, not in memory: the engine is restarted often (a
    # lost client, a new login), and each restart would otherwise send the wizard off again on
    # a trip that cannot succeed, such as to a Nightside that is still closed to him, and
    # questing and the deck step would wait for it every time.
    failure = record.get("failure") or {}
    if failure.get("level") == level and (failure.get("count", 0) >= MAX_FAILURES or _now() - failure.get("at", 0) < RETRY_AFTER):
        return False

    names = [spell["name"] for spell in wanted]
    _emit("spell_training_visit", school=school, trainer=plan["trainer"], level=level, wanted=names, dryRun=dry_run, zone=zone)
    _note(f"Going to {plan['trainer']} for {names[0]}" + (" (dry run)" if dry_run else ""))
    _engine["state"]["side_task"] = "spell training"
    outcome = {"opened": False, "why": "the visit took too long", "results": []}
    try:
        outcome = await asyncio.wait_for(_visit(game, plan, stages, level, record, dry_run), _time_allowed(plan))
    except asyncio.TimeoutError:
        pass
    except Exception as exc:  # a failed read mid-visit must not take the questing loop down
        outcome["why"] = f"error: {exc!r}"[:200]
    finally:
        # A cancellation can arrive here a second time, in the middle of closing the window.
        # Whatever happens, the side-task mark comes off, or the quest menu loop stays paused.
        _run["left_open"] = True
        try:
            _run["left_open"] = not await asyncio.wait_for(game.close_trainer(), 15)
        except Exception:
            pass
        finally:
            _engine["state"]["side_task"] = None
    _settle(records, key, record, plan, level, dry_run, outcome)
    await _leave(game, plan)
    return True


def _time_allowed(plan) -> float:
    """The window part of a visit stays under the engine's stall limit; getting there is on top:
    home and out of the dorm (that walk alone took 50 s once), then a zone change per door."""
    return VISIT_SECONDS + 100 + 45 * len(plan.get("route", ()))


async def _leave(game, plan):
    """Back out of a trainer's building, so questing starts from a zone it knows."""
    if not plan.get("exit"):
        return
    spot, front = plan["exit"]
    _engine["state"]["side_task"] = "spell training"
    try:
        here = await game.zone()
        if here == plan["zone"] and not _run["left_open"]:
            arrived = await asyncio.wait_for(game.through_door(spot, here, front), 90)
            _emit("spell_training_left", trainer=plan["trainer"], zone=arrived)
    except Exception:
        pass
    finally:
        _engine["state"]["side_task"] = None


def _settle(records, key, record, plan, level, dry_run, outcome):
    failed = not outcome["opened"]
    for result in outcome["results"]:
        name, what = result["spell"], result["result"]
        if what == "learned":
            if name not in record["learned"]:
                record["learned"].append(name)
            record["settled"].pop(name, None)
        elif what == "failed":
            failed = True
        else:
            record["settled"][name] = {"level": level, "result": what, "dryRun": dry_run}
    for name in outcome.get("known", []):
        if name not in record["learned"]:
            record["learned"].append(name)
            record["settled"].pop(name, None)
    if failed:
        failure = record.get("failure") or {}
        count = failure.get("count", 0) + 1 if failure.get("level") == level else 1
        record["failure"] = {"level": level, "count": count, "at": _now()}
    else:
        record.pop("failure", None)
    _store_records(records)
    learned = [r["spell"] for r in outcome["results"] if r["result"] == "learned"]
    would = [r["spell"] for r in outcome["results"] if r["result"] == "would train"]
    why = outcome.get("why") or next((r.get("why") for r in outcome["results"] if r["result"] == "failed"), None)
    if learned:
        _note(f"Learned {', '.join(learned)} from {plan['trainer']}")
    elif would:
        _note(f"Dry run: would learn {', '.join(would)} from {plan['trainer']} (free)")
    elif failed:
        _note(f"Spell training did not finish: {why}")
    else:
        _note(f"Nothing to learn from {plan['trainer']} at level {level}")
    _emit("spell_training_done", trainer=plan["trainer"], level=level, dryRun=dry_run, opened=outcome["opened"], why=why,
          results=outcome["results"], learned=learned)


# --- one visit --------------------------------------------------------------------------------

async def _visit(game, plan, stages, level, record, dry_run) -> dict:
    outcome = {"opened": False, "why": None, "results": [], "known": []}
    released = await game.prepare()
    if released:
        _emit("spell_training_released_keys", keys=released)
    arrived, why = await _travel(game, plan)
    if not arrived:
        outcome["why"] = why
        return outcome
    known = {name.casefold() for name in record["learned"]}
    candidates = [spell for spell in plan["spells"] if spell["level"] <= level and spell["name"].casefold() not in known]
    opened, why = await _open_trainer(game, plan)
    if opened and await game.visible_rows() == 0:
        # A trainer whose window opens with an empty list has nothing for this wizard: he knows
        # those spells already (a wizard who trained by hand, or a lost record). That is an
        # answer, not a failure, and the next trainer in line gets his turn.
        outcome.update(opened=True, results=[{"spell": spell["name"], "result": "not offered"} for spell in candidates])
        _emit("spell_trainer_nothing_listed", trainer=plan["trainer"], reason=NOTHING_LISTED)
        return outcome
    if not opened:
        outcome["why"] = why
        return outcome
    outcome["opened"] = True
    for spell in candidates:
        if _engine["state"].get("stop"):
            break
        result = await _train_one(game, spell, level, dry_run)
        outcome["results"].append(result)
        if result["result"] in ("learned", "would train"):
            # The game only enables a spell once the one before it is known.
            outcome["known"] += _ancestors(stages, spell)
        if result["result"] in ("failed", "would train"):
            break  # after a surprise nothing more is clicked; a dry run stops where a real one would buy
    return outcome


# The dorm button took the wizard home in ten of ten uses on 2026-11-22, and then did nothing
# on the first live trainer visit, seconds after a fresh login. So it is tried, then the game's
# own Home key (what Deimos's navigate_to_ravenwood presses), then the button once more, and
# what happened is written down each time.
WAYS_HOME = ("dorm button", "home key", "dorm button")
NOTHING_LISTED = "the trainer's list is empty"
NO_TRAINING_ENTRY = "the trainer's menu has no training entry"
PLACES = {"WC_Ravenwood": "Ravenwood", "WC_Hub": "the Commons", "WC_NightSide": "Nightside", "WC_SchoolFire": "the Fire school",
          "WC_SchoolFrost": "the Ice school", "WC_SchoolStorm": "the Storm school", "WC_SchoolMyth": "the Myth school",
          "WC_SchoolLife": "the Life school", "WC_SchoolDeath": "the Death school"}


def _place(zone) -> str:
    return PLACES.get((zone or "").split("/")[-1], zone or "nowhere")


async def _travel(game, plan):
    """To the trainer's zone. (True, None), or (False, what stopped it).

    Every way starts in Ravenwood, reached by going home to the dorm and out of its door. A
    trainer outdoors in Ravenwood is there. For the others the plan lists the doors: a spot to
    step on in each zone, and the zone that must come next. A wizard already somewhere along
    the way goes on from there.
    """
    route = list(plan.get("route", ()))
    along = [leg[0] for leg in route]
    here = await game.zone()
    if here == plan["zone"]:
        return True, None
    if here not in along and here != spell_plan.RAVENWOOD:
        if not await _to_ravenwood(game, here):
            return False, "could not get to Ravenwood"
        here = spell_plan.RAVENWOOD
    if not route:
        return here == plan["zone"], None if here == plan["zone"] else "could not get to Ravenwood"
    for index in range(along.index(here) if here in along else 0, len(route)):
        zone, spot, front = route[index]
        expected = route[index + 1][0] if index + 1 < len(route) else plan["zone"]
        arrived = await game.through_door(spot, zone, front)
        _emit("spell_training_door", trainer=plan["trainer"], zone=zone, spot=list(spot), arrived=arrived, expected=expected)
        if arrived != expected:
            _emit("spell_training_travel_blocked", zone=arrived, windows=await game.visible_windows())
            return False, f"could not get from {_place(zone)} into {_place(expected)}"
    return True, None


async def _to_ravenwood(game, here) -> bool:
    """Home to the dorm, then out of its door."""
    zone = spell_plan.RAVENWOOD
    for attempt, how in enumerate(WAYS_HOME):
        if here == DORM:
            break
        detail = await (game.press_dorm_button() if how == "dorm button" else game.press_home_key())
        here = await game.wait_for_zone_change(here, 10)
        _emit("spell_training_travel", attempt=attempt, how=how, detail=detail, zone=here)
        if here == zone:
            return True
    if here != DORM:
        _emit("spell_training_travel_blocked", zone=here, windows=await game.visible_windows())
        return False
    await game.leave_dorm()
    for _ in range(40):
        if await game.zone() == zone and not await game.loading():
            await _sleep(2)
            return True
        await _sleep(0.5)
    _emit("spell_training_travel_blocked", zone=await game.zone(), windows=await game.visible_windows())
    return False


def _ancestors(stages, spell) -> list:
    by_name = {entry["name"]: entry for stage in stages for entry in stage["spells"]}
    out, current = [], by_name.get(spell.get("requires"))
    while current is not None and current["name"] not in out:
        out.append(current["name"])
        current = by_name.get(current.get("requires"))
    return out


ROUTE_CHECK_FILE = "trainer-route-check.txt"


async def _route_check(game) -> bool:
    """A test of the ways, asked for by a file in the run folder that names schools.

    For each named school the wizard walks to each of its trainers and the interact prompt is
    read. X is not pressed and nothing is bought, so it can be run with a wizard of any school.
    The file is removed first, so it runs once.
    """
    path = os.path.join(_engine["run_dir"], ROUTE_CHECK_FILE) if _engine["run_dir"] else None
    if not path or not os.path.exists(path):
        return False
    with contextlib.suppress(OSError):
        with open(path, encoding="utf-8") as f:
            asked = f.read().replace(",", " ").split()
        os.remove(path)
    schools = [school for school in spell_plan.PLANS if school.casefold() in {name.casefold() for name in asked}]
    if not schools:
        return False
    _engine["state"]["side_task"] = "spell training"
    try:
        for school in schools:
            for stage in spell_plan.stages_for(school):
                try:
                    arrived, why = await asyncio.wait_for(_travel(game, stage), _time_allowed(stage))
                    near = {}
                    for attempt in range(3 if arrived else 0):  # the same three places a real visit tries
                        near = await game.approach(stage, attempt)
                        if _is_trainers_prompt(near, stage):
                            break
                    _emit("spell_trainer_route_check", school=school, trainer=stage["trainer"], arrived=arrived, why=why,
                          zone=await game.zone(), prompt=near.get("prompt"), title=near.get("title"), position=near.get("position"),
                          ok=bool(arrived and _is_trainers_prompt(near, stage)))
                    if arrived and stage.get("exit"):
                        left = await asyncio.wait_for(game.through_door(stage["exit"][0], stage["zone"], stage["exit"][1]), 90)
                        _emit("spell_training_left", trainer=stage["trainer"], zone=left)
                except (asyncio.TimeoutError, Exception) as exc:  # one trainer's trouble does not end the check
                    _emit("spell_trainer_route_check", school=school, trainer=stage["trainer"], ok=False, error=repr(exc)[:200])
        _note("Checked the way to the trainers of " + ", ".join(schools))
    except Exception as exc:
        _emit("spell_trainer_route_check", error=repr(exc)[:200])
        _note("Checked the way to the trainers, but it stopped early: " + repr(exc)[:120])
    finally:
        _engine["state"]["side_task"] = None
    return True


def _is_trainers_prompt(near, plan) -> bool:
    return bool(near.get("prompt")) and plan["trainer"].casefold() in clean(near.get("title")).casefold()


async def _open_trainer(game, plan):
    """Stand at the trainer, press X, and get through a greeting or a menu to the trainer window.

    While the NPC's menu or the trainer window is open the game holds the wizard still, and a
    teleport is refused. Refused teleports in a row are what the client died of on 2026-11-23,
    so nothing here teleports while either is open, or when the trainer's prompt is already up.
    """
    why = "no interact prompt at the trainer"
    for attempt in range(3):
        if await game.trainer_window_open():
            return True, None
        if await game.npc_menu_options() is None:
            near = await game.prompt()
            if not _is_trainers_prompt(near, plan):
                near = await game.approach(plan, attempt)
            _emit("spell_trainer_approach", attempt=attempt, trainer=plan["trainer"], **near)
            if await game.trainer_window_open():
                return True, None
            if await game.npc_menu_options() is None:
                if not near.get("prompt"):
                    continue
                if not _is_trainers_prompt(near, plan) and clean(near.get("title")):
                    why = f"the prompt there is for {clean(near.get('title'))}"
                    continue
                await game.interact()
        quiet = 0
        for _ in range(60):
            await _sleep(0.3)
            if await game.trainer_window_open():
                return True, None
            options = await game.npc_menu_options()
            if options is not None:
                index = spell_plan.training_option(options)
                _emit("spell_trainer_menu", options=options, chosen=index)
                if index is None:
                    await game.close_npc_menu()
                    return False, NO_TRAINING_ENTRY
                await game.choose_npc_menu(index)
                await _sleep(1.0)
                quiet = 0
            elif await game.dialogue_open():
                await game.advance_dialogue()
                quiet = 0
            else:
                quiet += 1
                if quiet >= 12:
                    break  # nothing came up, or the greeting is over: press X again
        why = "the trainer window did not open"
    return False, why


async def _locate(game, spell) -> list:
    """Rows of every page up to the one that lists the spell; the window is left on that page."""
    await game.first_page()
    seen = []
    for _ in range(8):
        rows = await game.read_rows()
        seen += rows
        if any(spell_plan.same(row.name, spell["name"]) for row in rows) or not await game.next_page():
            break
    return seen


async def _train_one(game, spell, level, dry_run) -> dict:
    name = spell["name"]
    rows = await _locate(game, spell)
    points = await game.training_points()
    _emit("spell_trainer_rows", spell=name, trainingPoints=points, rows=[dataclasses.asdict(row) for row in rows])
    if not rows:
        return {"spell": name, "result": "failed", "why": "no rows could be read in the trainer window"}
    row, why = spell_plan.choose_row(rows, spell, level, 0)
    if row is None:
        return {"spell": name, "result": why}
    await game.select(row.slot)
    preview, checked = await game.selection()
    confirmed = spell_plan.selection_confirmed(name, preview, checked, row.slot)
    _emit("spell_trainer_selection", spell=name, slot=row.slot, preview=clean(preview), checked=list(checked), confirmed=confirmed)
    if not confirmed:  # how every row and the Train button read, for whoever looks into it
        _emit("spell_trainer_controls", spell=name, controls=getattr(game, "control_notes", None))
    if dry_run:
        _emit("spell_training_would_train", spell=name, level=row.level, cost=row.cost, trainingPoints=points, selectionConfirmed=confirmed)
        return {"spell": name, "result": "would train", "cost": row.cost, "selectionConfirmed": confirmed}
    if not confirmed:
        return {"spell": name, "result": "failed", "why": f"the selected row could not be confirmed (preview shows {clean(preview)!r})"}
    button = await game.train_button()
    if button != "ready":
        _emit("spell_trainer_train_button", spell=name, state=button, controls=getattr(game, "control_notes", None))
        return {"spell": name, "result": "failed", "why": f"the Train button is {button}"}
    spells_before = await game.spell_count()
    await game.press_train()
    box = None
    for _ in range(20):
        box = await game.confirmation()
        if box:
            break
        await _sleep(0.25)
    if box:
        caption, buttons = box
        title = clean(await game.box_title()) if hasattr(game, "box_title") else ""
        # The box is headed with the spell's name. A readable heading naming anything else is not ours.
        ours = spell_plan.is_training_confirmation(caption) and (not title or spell_plan.same(title, name))
        yes = spell_plan.yes_button(buttons) if ours else None
        _emit("spell_trainer_confirmation", spell=name, title=title, caption=clean(caption),
              buttons=[[b[0], clean(b[1]), bool(b[2])] for b in buttons], pressing=yes)
        if yes is None:
            await game.decline_box()
            return {"spell": name, "result": "failed", "why": f"unexpected box: {clean(caption)!r}"}
        await game.press_box_button(yes)
    spells_after = points_after = None
    for _ in range(30):
        await _sleep(0.5)
        spells_after, points_after = await game.spell_count(), await game.training_points()
        offered = spell_plan.choose_row(await game.read_rows(), spell, level, 0)[0] is not None
        if spell_plan.learned_confirmed(spells_before, spells_after, points, points_after, row.cost, offered):
            deck = _tell_deck(f"spell learned: {name}")
            _emit("spell_learned", spell=name, cost=row.cost, trainingPoints=[points, points_after],
                  spells=[spells_before, spells_after], deckRebuildRequested=deck)
            await game.dismiss_notice()
            return {"spell": name, "result": "learned", "cost": row.cost}
    return {"spell": name, "result": "failed",
            "why": f"could not confirm the spell was learned (spells {spells_before} to {spells_after}, training points {points} to {points_after})"}


# --- the game ---------------------------------------------------------------------------------

TRAINER_PATH = ["WorldView", "NPCTrainingGUI"]
NPC_MENU = ["WorldView", "NPCServicesWin"]
MESSAGE_BOX_PATHS = (["MessageBoxModalWindow"], ["WorldView", "MessageBoxModalWindow"])
APPROACH_OFFSETS = ((0, 0), (110, 0), (-110, 0), (0, 110))


async def _child(window, *names):
    for name in names:
        found = None
        for child in await window.children():
            if await child.name() == name:
                found = child
                break
        if found is None:
            return None
        window = found
    return window


async def _named(window, *names):
    """First window below `window` carrying one of the names."""
    for name in names:
        found = await window.get_windows_with_name(name)
        if found:
            return found[0]
    return None


def _plain(text) -> str:
    """The text if it reads like text, else nothing. A wrong read comes back as stray symbols."""
    text = (text or "").replace("\x00", "")
    return text if all(ch == "\n" or " " <= ch <= "~" or ch in "\u2018\u2019\u201c\u201d\u2026" for ch in text) else ""


async def _wide_string(window, offset) -> str:
    """A window's text, read the way the client stores it: up to seven characters sit inside
    the string object itself, longer ones behind a pointer. wizwalker's maybe_text always
    follows the pointer, so "Yes", "No" and "Train" came back empty or as stray symbols."""
    from wizwalker.constants import Primitive
    base = await window.read_base_address() + offset
    length = await window.read_typed(base + 16, Primitive.int32)
    capacity = await window.read_typed(base + 24, Primitive.int32)
    if not 0 < length <= 4096:
        return ""
    address = base if capacity < 8 else await window.read_typed(base, Primitive.int64)
    return (await window.read_bytes(address, length * 2)).decode("utf-16-le", errors="replace")


async def _text(window) -> str:
    if window is None:
        return ""
    with contextlib.suppress(Exception):
        kind = await window.maybe_read_type_name()
        text = _plain(await _wide_string(window, 712 if kind in ("ControlText", "ControlList") else 736))
        if text:
            return text
    with contextlib.suppress(Exception):
        return _plain(await window.maybe_text())
    return ""


async def _control_note(window) -> dict:
    """How a control looks from several angles. The greyed-out flag is read at the offset the
    pinned wizwalker knows; this client build is newer, so the neighbours that would tell a
    wrong offset apart are written to the event log next to it."""
    note = {}
    for key, read in (("greyed", window.is_control_grayed), ("alpha", window.alpha), ("targetAlpha", window.target_alpha),
                      ("disabledAlpha", window.disabled_alpha), ("checked", window.maybe_checked)):
        with contextlib.suppress(Exception):
            value = await read()
            note[key] = round(value, 2) if isinstance(value, float) else value
    with contextlib.suppress(Exception):
        note["flags"] = str(await window.flags())
    with contextlib.suppress(Exception):
        from wizwalker.constants import Primitive
        note["bool688"] = await window.read_value_from_offset(688, Primitive.bool)  # where Deimos's own helper looks
    return note


class Game:
    """Everything spell training reads from or does to the client."""

    def __init__(self, client):
        self.client = client
        self.control_notes = {}
        self._menu_buttons = []
        self._polls = 0
        self._found_by_search = False

    async def free(self) -> bool:
        from src.utils import is_free
        return await is_free(self.client)

    async def idle_in_world(self) -> bool:
        """Free, with no cinematic, conversation or popup for the last few seconds."""
        if not await self.free():
            return False
        import world_state
        return await world_state.settled(self.client, world_state.UI_QUIET_SECONDS)

    async def zone(self):
        return await self.client.zone_name()

    async def level(self) -> int:
        return await self.client.stats.reference_level()

    async def school(self):
        school_id = await self.client.stats.school_id()
        return school_id, spell_plan.SCHOOL_IDS.get(school_id)

    async def wizard_key(self) -> str:
        with contextlib.suppress(Exception):
            return str(await self.client.client_object.global_id_full())
        return "wizard"

    async def spell_count(self):
        with contextlib.suppress(Exception):
            behavior = await self.client.client_object.try_get_spellbook_behavior()
            if behavior:
                return len(await behavior.spell_id_list())
        return None

    async def loading(self) -> bool:
        return await self.client.is_loading()

    async def prepare(self) -> list:
        """A modifier key stuck down inside the runtime makes the game ignore every key sent to
        it. The engine's watchdog only clears one while the game is in the background, so the
        visit clears it once itself before it presses anything."""
        with contextlib.suppress(Exception):
            import mac_adapter
            return [hex(key) for key in mac_adapter.release_stuck_modifiers(False, background_seconds=0.0)]
        return []

    async def press_dorm_button(self) -> str:
        from src.utils import get_window_from_path
        button = await get_window_from_path(self.client.root_window, _engine["dorm_button"]) if _engine["dorm_button"] else None
        if not button:
            return "button not found"
        shown = await button.is_visible()
        await self.client.mouse_handler.click_window(button)
        return "clicked" if shown else "clicked, though the game marks it hidden"

    async def press_home_key(self) -> str:
        from wizwalker import Keycode
        await self.client.send_key(Keycode.HOME, 0.1)
        await self.client.send_key(Keycode.HOME, 0.1)
        return "pressed twice"

    async def wait_for_zone_change(self, old, seconds) -> str:
        """The zone after waiting for it to differ from `old` and finish loading."""
        for _ in range(int(seconds * 2)):
            await _sleep(0.5)
            here = await self.zone()
            if here not in (old, None) and not await self.client.is_loading():
                return here
        return await self.zone() or old

    async def leave_dorm(self):
        await _engine["leave_dorm"](self.client)

    async def through_door(self, spot, zone_before, front=None) -> str:
        """Walk through a door and return the zone the wizard is in afterwards.

        He lands on the point in front of the door and walks on past the door's spot, as a
        player does. Standing on the spot after a teleport does not reliably trigger a door,
        and landing on a trigger mid-teleport has cost the client (mac_adapter's
        walk_last_stretch is there for the same reason). The second try walks further.
        """
        from wizwalker import XYZ
        here = zone_before
        for beyond in (250.0, 450.0):
            if front is None:
                await self.client.teleport(XYZ(float(spot[0]), float(spot[1]), float(spot[2])))
            else:
                await self.client.teleport(XYZ(float(front[0]), float(front[1]), float(front[2])))
                await _sleep(1.0)
                if await self.zone() == zone_before:
                    dx, dy = spot[0] - front[0], spot[1] - front[1]
                    length = (dx * dx + dy * dy) ** 0.5 or 1.0
                    target = (spot[0] + dx / length * beyond, spot[1] + dy / length * beyond)
                    with contextlib.suppress(Exception):
                        import mac_adapter
                        mac_adapter.trail("walk_through_door", zone=zone_before, to=f"({target[0]:.0f},{target[1]:.0f})")
                    await self.client.goto(target[0], target[1])
            here = await self.wait_for_zone_change(zone_before, 12)
            if here != zone_before:
                await _sleep(2)  # let the new zone settle before anything else moves the wizard
                break
        return here

    async def visible_windows(self) -> list:
        """Names of the visible top-level windows, to see what is in the way when a click does nothing."""
        out = []
        with contextlib.suppress(Exception):
            for child in await self.client.root_window.children():
                name = await child.name()
                if await child.is_visible():
                    out.append(name)
                if name == "WorldView":
                    for inner in await child.children():
                        if await inner.is_visible():
                            out.append("WorldView/" + await inner.name())
        return out[:80]

    async def approach(self, plan, attempt) -> dict:
        from wizwalker import XYZ
        from src.paths import npc_range_path, popup_title_path
        from src.utils import get_window_from_path, is_visible_by_path
        position, placed = plan["position"], False
        with contextlib.suppress(Exception):
            entities = await self.client.get_base_entities_with_name(plan["object"])
            if entities:
                at = await entities[0].location()
                position, placed = (at.x, at.y, at.z), True
        dx, dy = APPROACH_OFFSETS[attempt % len(APPROACH_OFFSETS)]
        await self.client.teleport(XYZ(position[0] + dx, position[1] + dy, position[2]))
        prompt = False
        for _ in range(6):  # the prompt can take a moment to come up after landing
            await _sleep(0.5)
            prompt = await is_visible_by_path(self.client, npc_range_path)
            if prompt:
                break
        title = ""
        if prompt:
            title = await _text(await get_window_from_path(self.client.root_window, popup_title_path) or None)
        return {"prompt": bool(prompt), "title": clean(title), "foundInZone": placed,
                "position": [round(position[0] + dx, 1), round(position[1] + dy, 1), round(position[2], 1)]}

    async def prompt(self) -> dict:
        """The interact prompt as it is, without moving."""
        from src.paths import npc_range_path, popup_title_path
        from src.utils import get_window_from_path, is_visible_by_path
        shown = await is_visible_by_path(self.client, npc_range_path)
        title = await _text(await get_window_from_path(self.client.root_window, popup_title_path) or None) if shown else ""
        return {"prompt": bool(shown), "title": clean(title), "foundInZone": None, "position": None}

    async def interact(self):
        from wizwalker import Keycode
        await self.client.send_key(Keycode.X, 0.1)

    async def _trainer(self, deep=False):
        from src.utils import get_window_from_path
        root = self.client.root_window
        window = await get_window_from_path(root, TRAINER_PATH) or await _child(root, "NPCTrainingGUI")
        if not window and (deep or self._found_by_search):
            # Walking the whole window tree is slow, so it is only done now and then until
            # the window has turned up somewhere the two usual places do not cover.
            window = await _named(root, "NPCTrainingGUI")
            self._found_by_search = self._found_by_search or window is not None
        if window and await window.is_visible():
            return window
        return None

    async def trainer_window_open(self) -> bool:
        self._polls += 1
        return await self._trainer(deep=self._polls % 6 == 0) is not None

    async def npc_menu_options(self):
        from src.utils import get_window_from_path, is_visible_by_path
        if not await is_visible_by_path(self.client, NPC_MENU):
            return None
        menu = await get_window_from_path(self.client.root_window, NPC_MENU)
        self._menu_buttons = []
        for button in await menu.get_windows_with_name("OptionButton"):
            if await button.is_visible():
                self._menu_buttons.append((button, await _text(button)))  # raw: a label can be nothing but a tag
        return [text for _button, text in self._menu_buttons]

    async def choose_npc_menu(self, index):
        await self.client.mouse_handler.click_window(self._menu_buttons[index][0])

    async def close_npc_menu(self) -> bool:
        """Press the NPC menu's Exit if the menu is up. True when it was pressed."""
        from src.paths import cancel_multiple_quest_menu_path
        from src.utils import click_window_by_path, is_visible_by_path
        if await is_visible_by_path(self.client, NPC_MENU) and await is_visible_by_path(self.client, cancel_multiple_quest_menu_path):
            await click_window_by_path(self.client, cancel_multiple_quest_menu_path, True)
            return True
        return False

    async def dialogue_open(self) -> bool:
        from src.paths import advance_dialog_path
        from src.utils import is_visible_by_path
        return await is_visible_by_path(self.client, advance_dialog_path)

    async def advance_dialogue(self):
        """The engine's dialogue loop does this when Dialogue is on; same rule when it is off."""
        if _engine["flags"].get("dialogue"):
            return
        from wizwalker import Keycode
        from src.paths import decline_quest_path
        from src.utils import is_visible_by_path
        if await is_visible_by_path(self.client, decline_quest_path) and not _engine["flags"].get("sideQuests"):
            await self.client.send_key(Keycode.ESC)
            await _sleep(0.1)
            await self.client.send_key(Keycode.ESC)
        else:
            await self.client.send_key(Keycode.SPACEBAR)

    async def _options(self, gui):
        spell_list = await _child(gui, "TrainingSelection", "SpellList") or await _named(gui, "SpellList")
        out = []
        for option in await spell_list.children() if spell_list else []:
            name = await option.name()
            if name.startswith("Option_") and name[7:].isdigit() and await option.is_visible():
                out.append((int(name[7:]), option))
        return sorted(out, key=lambda pair: pair[0])

    async def _page(self, gui):
        shown = clean(await _text(await _named(gui, "PageNumber")))
        parts = shown.split("/")
        if len(parts) == 2 and parts[0].strip().isdigit() and parts[1].strip().isdigit():
            return int(parts[0]), int(parts[1])
        return 1, 1

    async def visible_rows(self) -> int:
        """How many rows the open trainer window shows, readable or not."""
        gui = await self._trainer()
        return len(await self._options(gui)) if gui else 0

    async def read_rows(self) -> list:
        gui = await self._trainer()
        if gui is None:
            return []
        page = (await self._page(gui))[0]
        rows = []
        for slot, option in await self._options(gui):
            shown = clean(await _text(await _named(option, "Name")))
            if not shown:
                continue
            greyed = True  # a row whose state cannot be read is treated as not for sale
            with contextlib.suppress(Exception):
                greyed = bool(await option.is_control_grayed())
            self.control_notes[f"Option_{slot}"] = await _control_note(option)
            level_text = clean(await _text(await _named(option, "Level")))
            cost_text = clean(await _text(await _named(option, "Cost")))
            rows.append(Row(slot=slot, name=shown, level=spell_plan.parse_number(level_text), cost=spell_plan.parse_cost(cost_text),
                            greyed=greyed, page=page, level_text=level_text, cost_text=cost_text))
        return rows

    async def _turn_page(self, button_name) -> bool:
        gui = await self._trainer()
        button = await _named(gui, button_name) if gui else None
        if button is None or not await button.is_visible():
            return False
        await self.client.mouse_handler.click_window(button)
        await _sleep(0.6)
        return True

    async def next_page(self) -> bool:
        gui = await self._trainer()
        if gui is None:
            return False
        current, total = await self._page(gui)
        return current < total and await self._turn_page("PageDown")

    async def first_page(self):
        for _ in range(8):
            gui = await self._trainer()
            if gui is None or (await self._page(gui))[0] <= 1 or not await self._turn_page("PageUp"):
                return

    async def training_points(self):
        gui = await self._trainer()
        return spell_plan.parse_number(await _text(await _named(gui, "TrainingPoints"))) if gui else None

    async def select(self, slot):
        gui = await self._trainer()
        for number, option in await self._options(gui) if gui else []:
            if number == slot:
                await self.client.mouse_handler.click_window(option)
                await _sleep(0.8)
                return

    async def selection(self):
        gui = await self._trainer()
        if gui is None:
            return "", []
        preview = await _child(gui, "TrainingSelection", "SpellPreview", "LabelContainer", "Label")
        checked = []
        for number, option in await self._options(gui):
            with contextlib.suppress(Exception):
                if await option.maybe_checked():
                    checked.append(number)
            self.control_notes[f"Option_{number} after select"] = await _control_note(option)
        with contextlib.suppress(Exception):
            self.control_notes["TrainButton after select"] = await _control_note(await self._train_button())
        return await _text(preview), checked

    async def _train_button(self):
        gui = await self._trainer()
        return await _named(gui, "TrainButton", "Train") if gui else None

    async def train_button(self) -> str:
        button = await self._train_button()
        if button is None or not await button.is_visible():
            return "missing"
        self.control_notes["TrainButton"] = await _control_note(button)
        with contextlib.suppress(Exception):
            return "greyed out" if await button.is_control_grayed() else "ready"
        return "not readable"

    async def press_train(self):
        await self.client.mouse_handler.click_window(await self._train_button())

    async def _box(self):
        from src.utils import get_window_from_path
        for path in MESSAGE_BOX_PATHS:
            box = await get_window_from_path(self.client.root_window, path)
            if box and await box.is_visible():
                return box
        return None

    async def confirmation(self):
        box = await self._box()
        if box is None:
            return None
        buttons = []
        for name in ("leftButton", "centerButton", "rightButton"):
            for button in await box.get_windows_with_name(name):
                buttons.append((name, await _text(button), await button.is_visible()))
        return await _text(await _named(box, "CaptionText")), buttons

    async def box_title(self) -> str:
        box = await self._box()
        return await _text(await _named(box, "TitleText")) if box else ""

    async def press_box_button(self, name):
        box = await self._box()
        button = await _named(box, name) if box else None
        if button is not None:
            await self.client.mouse_handler.click_window(button)
            await _sleep(0.5)

    async def _press_labelled(self, labels) -> bool:
        found = await self.confirmation()
        for name, text, visible in found[1] if found else []:
            if visible and clean(text).casefold() in labels:
                await self.press_box_button(name)
                return True
        return False

    async def decline_box(self):
        """Answer a box with No or Cancel; if no button can be read, Esc, which cancels a box."""
        if not await self._press_labelled(("no", "cancel")) and await self._box() is not None:
            from wizwalker import Keycode
            await self.client.send_key(Keycode.ESC)
            await _sleep(0.5)

    async def dismiss_notice(self):
        """An OK-only box after training, if the game shows one."""
        await _sleep(1.0)
        found = await self.confirmation()
        if found and [clean(text).casefold() for _name, text, visible in found[1] if visible] == ["ok"]:
            await self._press_labelled(("ok",))

    async def close_trainer(self) -> bool:
        gone = 0
        for attempt in range(12):
            # Right after a spell is learned the game shows it off: for about five seconds Exit
            # is ignored and the window can read as hidden for a moment. Closed means gone twice.
            gui = await self._trainer(deep=attempt == 0)
            if gui is None:
                gone += 1
                if gone >= 2:
                    break
            else:
                gone = 0
                exit_button = await _child(gui, "TrainingSelection", "ExitButton") or await _named(gui, "ExitButton", "Exit")
                if exit_button is not None:
                    await self.client.mouse_handler.click_window(exit_button)
            await _sleep(0.8)
        if await self._trainer() is not None:
            from wizwalker import Keycode
            await self.client.send_key(Keycode.ESC)
            await _sleep(0.8)
        # A trainer reached through his menu hands the wizard back to that menu a moment after
        # the trainer window closes, and the menu holds him still until its Exit is pressed
        # (seen live: a minute of refused teleports). So the menu is waited for, and closed.
        quiet = 0
        for _ in range(16):
            await _sleep(0.4)
            pressed = False
            with contextlib.suppress(Exception):
                pressed = await self.close_npc_menu()
            quiet = 0 if pressed else quiet + 1
            if quiet >= 6:
                break
        return await self._trainer() is None
