"""Offline tests for Tools/Evidence/soak_report.py, the run scorecard. Each count is checked on
small made-up logs written the way the engine and the app write them.

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import ast
import calendar
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "Tools", "Evidence"))
sys.path.insert(0, HERE)
import soak_report as sr  # noqa: E402

T0 = calendar.timegm((2026, 11, 26, 20, 0, 0))
DAY = 24 * 3600


def event_line(t, kind, **data):
    """A line of events.jsonl as engine.emit writes it."""
    data.update(kind=kind, t=time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t * 1000) % 1000:03d}Z")
    return json.dumps(data, sort_keys=True) + "\n"


def trail_line(t, kind, text=""):
    """A line of actions.log as mac_adapter.trail writes it: time of day (UTC), no date."""
    return (time.strftime("%H:%M:%S", time.gmtime(t)) + f".{int(t * 1000) % 1000:03d} {kind} {text}").rstrip()


class Folder(unittest.TestCase):
    """A run folder written line by line, then read by the scorecard."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.events, self.actions, self.incidents = [], [], []

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def ev(self, t, kind, **data):
        self.events.append(event_line(t, kind, **data))

    def act(self, t, kind, text=""):
        self.actions.append(trail_line(t, kind, text) + "\n")

    def inc(self, t, component, summary, lines=(), **details):
        self.incidents.append(json.dumps({"time": t, "component": component, "summary": summary,
                                          "details": details, "lines": list(lines)}) + "\n")

    def start(self, t, questing=True, objective="Defeat Foes (0 of 3)", zone="WorldA/Zone_One", **flags):
        values = {"questing": questing, "combat": True, "dialogue": True, "sideQuests": True}
        values.update(flags)
        self.ev(t, "engine_start", zone=zone, objective=objective, level=5, health=500, mana=50,
                foreground=False, stayWorld="", **values)

    def stop(self, t, reason="stop file"):
        self.ev(t, "stop_requested", reason=reason)
        self.ev(t + 1, "engine_stop", reason=reason, zone="WorldA/Zone_One", objective="x", health=500)
        self.ev(t + 2, "closed", game_running=True, detached=True)

    def write(self):
        for name, lines in (("events.jsonl", self.events), ("actions.log", self.actions),
                            ("incidents.jsonl", self.incidents)):
            with open(os.path.join(self.dir, name), "w", encoding="utf-8") as f:
                f.writelines(lines)

    def report(self, names=(), since=None, until=None):
        self.write()
        logs = sr.Logs(self.dir)
        logs.limit(since, until)
        return sr.build_report(logs, names).data()


class TrailLines(unittest.TestCase):
    def test_fields_keep_spaces_in_values(self):
        tod, kind, pairs = sr.parse_trail_line("19:37:11.831 teleport_skipped reason=Bartleby dialogue still playing to=(1,2,3)")
        self.assertEqual(kind, "teleport_skipped")
        self.assertAlmostEqual(tod, 19 * 3600 + 37 * 60 + 11.831, places=3)
        self.assertEqual(dict(pairs), {"reason": "Bartleby dialogue still playing", "to": "(1,2,3)"})

    def test_not_a_trail_line(self):
        self.assertIsNone(sr.parse_trail_line("hello world"))
        self.assertIsNone(sr.parse_trail_line("25:00:00.000 key key=W"))

    def test_event_times(self):
        self.assertEqual(sr.iso_seconds("2026-11-26T20:00:00.250Z"), T0 + 0.25)
        self.assertEqual(sr.iso_seconds("2026-11-26T20:00"), T0)
        self.assertIsNone(sr.iso_seconds("yesterday"))


class Dating(unittest.TestCase):
    """actions.log has a time of day only; events.jsonl gives the day."""

    def dated(self, line_times, event_times):
        tods = [t % DAY for t in line_times]
        return list(sr.date_lines(tods, event_times))

    def test_same_day(self):
        lines = [T0 + 10, T0 + 70, T0 + 300]
        self.assertEqual(self.dated(lines, [T0, T0 + 120, T0 + 290]), lines)

    def test_across_midnight(self):
        start = T0 + 3 * 3600 + 50 * 60          # 23:50
        lines = [start, start + 300, start + 900]  # 23:50, 23:55, 00:05 the next day
        self.assertEqual(self.dated(lines, [start, start + 600, start + 1200]), lines)

    def test_days_with_no_run_are_skipped(self):
        first = [T0 + 10, T0 + 60]
        later = [T0 + 2 * DAY + 5, T0 + 2 * DAY + 40]   # the same time of day, two days on
        events = [T0, T0 + 60, T0 + 2 * DAY, T0 + 2 * DAY + 60]
        self.assertEqual(self.dated(first + later, events), first + later)

    def test_a_line_written_a_moment_out_of_order(self):
        lines = [T0 + 10.5, T0 + 10.2, T0 + 11]
        self.assertEqual(self.dated(lines, [T0 + 10]), lines)

    def test_no_events_no_dates(self):
        import math
        self.assertTrue(all(math.isnan(t) for t in self.dated([T0, T0 + 5], [])))


class Runs(Folder):
    def test_stop_and_start_are_two_runs(self):
        self.start(T0)
        self.stop(T0 + 600)
        self.start(T0 + 900)
        data = self.report()
        self.assertEqual(data["totals"]["runs"], 2)
        first, second = data["runs"]
        self.assertEqual(first["ended"]["code"], "requested")
        self.assertEqual(first["ended"]["how"], "stopped")
        self.assertEqual(second["ended"]["how"], "still running when the logs end")
        self.assertFalse(second["engine_restart"])   # Stop was pressed: a new Start is no restart
        self.assertEqual(data["totals"]["engine_stops_by_code"], {"requested": 1})   # the second has not stopped

    def test_a_relaunch_stays_in_its_run(self):
        self.start(T0)
        self.ev(T0 + 300, "client_lost", last_actions=[], game_log_kept=None)
        self.ev(T0 + 301, "closed", game_running=False, detached=False)
        self.ev(T0 + 302, "relaunching", attempt=1)
        self.ev(T0 + 310, "starting_client", removed_dead_clients=0)
        self.start(T0 + 400)
        self.stop(T0 + 900)
        data = self.report()
        self.assertEqual(data["totals"]["runs"], 1)
        run = data["runs"][0]
        self.assertEqual(run["sessions"], 2)
        self.assertEqual(run["restarts"]["game_relaunched"], 1)
        self.assertEqual(run["client_drops"][0]["back_after"], 100)

    def test_an_engine_that_vanished(self):
        self.start(T0)
        self.start(T0 + 120)     # a new process attached; the old one left no closing lines
        data = self.report()
        self.assertEqual(data["totals"]["runs"], 2)
        self.assertEqual(data["runs"][0]["ended"]["how"], "no closing record (the process ended or was ended)")
        self.assertTrue(data["runs"][1]["engine_restart"])

    def test_the_game_closed_without_a_relaunch(self):
        self.start(T0)
        self.ev(T0 + 300, "client_lost", last_actions=[], game_log_kept=None)
        self.ev(T0 + 301, "closed", game_running=False, detached=False)
        data = self.report()
        self.assertEqual(data["runs"][0]["ended"]["code"], "game_closed")

    def test_another_engine(self):
        self.start(T0)
        self.ev(T0 + 60, "engine_error", error=sr.lifecycle.ANOTHER_ENGINE)   # Start pressed twice
        self.stop(T0 + 300)
        self.ev(T0 + 320, "engine_error", error=sr.lifecycle.ANOTHER_ENGINE)  # the old one still held it
        data = self.report()
        self.assertEqual(data["totals"]["runs"], 2)
        self.assertEqual(data["runs"][0]["second_engines_refused"], 1)
        self.assertEqual(data["runs"][1]["ended"]["code"], "another_engine")
        bar = {b["check"]: b for b in data["bar"]}
        self.assertEqual(bar["A new engine found another one still attached"]["value"], 2)


class Drops(Folder):
    def lost_with_trail(self, t):
        lines = [trail_line(t - 60 + i, "key", "key=W seconds=0.1") for i in range(10)]
        lines += [trail_line(t - 8, "teleport", "zone=WorldA/Zone_One start=(0,0,0) to=(4000,0,0) distance=4000"),
                  trail_line(t - 7, "hop", "to=(2000,0,0) length=2000 left=2000"),
                  trail_line(t - 3, "door_press_x", "to=(1,1,1) prompt=Press X to talk to the wizard")]
        self.ev(t, "client_lost", last_actions=lines, game_log_kept="lost-x.log")

    def test_a_drop_with_its_last_actions(self):
        self.start(T0)
        self.ev(T0 + 5, "state", zone="WorldA/Zone_Two", objective="Defeat Foes (1 of 3)", foreground=False)
        self.lost_with_trail(T0 + 600)
        self.ev(T0 + 601, "closed", game_running=False, detached=False)
        self.ev(T0 + 602, "relaunching", attempt=1)
        self.start(T0 + 700)
        data = self.report()
        drop = data["runs"][0]["client_drops"][0]
        self.assertEqual(drop["zone"], "WorldA/Zone_Two")
        self.assertEqual(drop["seconds_after_jump"], 7.0)
        self.assertEqual(drop["back_after"], 100)
        self.assertEqual(len(drop["last_actions"]), sr.LAST_ACTIONS)
        self.assertTrue(drop["last_actions"][-1].endswith("prompt=" + sr.GAME_TEXT))
        self.assertEqual(data["totals"]["client_drops"], 1)

    def test_a_drop_with_no_actions_of_its_own_takes_the_recorder(self):
        self.start(T0)
        self.act(T0 + 590, "teleport", "zone=A start=(0,0,0) to=(4000,0,0) distance=4000")
        self.act(T0 + 591, "teleport_done", "at=(4000,0,0)")
        self.ev(T0 + 595, "client_lost", error="OSError()", last_actions=[])
        self.ev(T0 + 596, "closed", game_running=False, detached=False)
        drop = self.report()["runs"][0]["client_drops"][0]
        self.assertEqual(drop["seconds_after_jump"], 5.0)
        self.assertEqual(len(drop["last_actions"]), 1)    # only the kinds the scorecard keeps

    def test_a_game_the_engine_closed_is_no_drop(self):
        self.start(T0)
        self.ev(T0 + 590, "stuck_game_restarted", reason="nothing changed", ok=True, game_restarts=1)
        self.lost_with_trail(T0 + 600)
        self.ev(T0 + 601, "closed", game_running=False, detached=False)
        data = self.report()
        run = data["runs"][0]
        self.assertEqual(run["client_drops"], [])
        self.assertEqual(run["restarts"]["game_by_reason"], {"stuck on one step": 1})

    def test_drop_bar(self):
        self.start(T0)
        for k in range(2):
            self.ev(T0 + 600 + k * 900, "client_lost", last_actions=[])
            self.ev(T0 + 601 + k * 900, "closed", game_running=False, detached=False)
            self.ev(T0 + 602 + k * 900, "relaunching", attempt=k + 1)
            self.start(T0 + 640 + k * 900)
        self.stop(T0 + 3600)
        bar = {b["check"]: b for b in self.report()["bar"]}
        self.assertFalse(bar["Client drops"]["pass"])         # two in under an hour
        self.assertTrue(bar["Drops not back in the world within 3 minutes"]["pass"])


class Stalls(Folder):
    def test_by_reason_and_length(self):
        self.start(T0)
        self.ev(T0 + 200, "stalled", reason="nothing changed", attempt=1, seconds=181, failed=False, zone="z", objective="o")
        self.ev(T0 + 1200, "stalled", reason="same objective and no fight", attempt=2, seconds=901, failed=False)
        self.ev(T0 + 1500, "stalled", reason="nothing changed", attempt=3, seconds=185, failed=True)
        self.ev(T0 + 1501, "stuck_diagnosed", cause="search_loop", action="switch_side_quest", words="w", stalls=3)
        data = self.report()
        stalls = data["runs"][0]["stalls"]
        self.assertEqual(stalls["by_reason"], {"nothing changed": 2, "same objective and no fight": 1})
        self.assertEqual(stalls["median_seconds"], 185)
        self.assertEqual(stalls["longest_seconds"], 901)
        self.assertEqual(stalls["diagnosed"], {"search_loop": 1})
        self.assertEqual(data["totals"]["stalls"], 3)


class Progress(Folder):
    def test_duels_loading_and_team_up_are_left_out(self):
        self.start(T0, objective="Step one")
        self.ev(T0 + 100, "state", objective="Step two", foreground=False)
        self.ev(T0 + 200, "state", battle=True, foreground=False)
        self.ev(T0 + 500, "state", battle=False, foreground=False)
        self.act(T0 + 600, "world_busy", "reason=loading was=None lasted=3.0")
        self.act(T0 + 650, "world_idle", "reason=None was=loading lasted=50.0")
        self.ev(T0 + 660, "team_up_queue", zone="z", objective="o")
        self.ev(T0 + 700, "team_up_cancelled", waited=40)
        self.ev(T0 + 900, "state", objective="Step three", foreground=False)
        self.stop(T0 + 950)
        longest = self.report()["runs"][0]["no_progress"]["longest"]
        self.assertEqual(longest["wall_seconds"], 800)
        self.assertEqual(longest["seconds"], 800 - 300 - 50 - 40)
        self.assertEqual(longest["ended_by"], "quest progress")

    def test_a_relaunch_does_not_reset_the_clock(self):
        self.start(T0, objective="Step one")
        self.ev(T0 + 100, "client_lost", last_actions=[])
        self.ev(T0 + 101, "closed", game_running=False, detached=False)
        self.ev(T0 + 102, "relaunching", attempt=1)
        self.start(T0 + 400, objective="Step one")     # back, still on the same step
        self.ev(T0 + 500, "state", objective="Step two", foreground=False)
        self.start(T0 + 1000, objective="Step two")    # (a new process: a run of its own)
        longest = self.report()["runs"][0]["no_progress"]["longest"]
        self.assertEqual((longest["seconds"], longest["wall_seconds"]), (200, 500))   # 100 + 100, not the 300 away

    def test_a_new_step_seen_after_a_relaunch_is_progress(self):
        self.start(T0, objective="Step one")
        self.ev(T0 + 100, "client_lost", last_actions=[])
        self.ev(T0 + 101, "closed", game_running=False, detached=False)
        self.ev(T0 + 102, "relaunching", attempt=1)
        self.start(T0 + 400, objective="Step two")
        self.stop(T0 + 450)
        progress = self.report()["runs"][0]["no_progress"]
        self.assertEqual(progress["quest_steps"], 1)
        self.assertEqual(progress["longest"]["seconds"], 100)

    def test_questing_off_from_the_window_is_left_out(self):
        self.start(T0, objective="Step one")
        self.ev(T0 + 60, "flags", questing=False, combat=True, dialogue=True, sideQuests=True)
        self.ev(T0 + 3660, "flags", questing=True, combat=True, dialogue=True, sideQuests=True)
        self.ev(T0 + 3700, "state", objective="Step two", foreground=False)
        self.stop(T0 + 3710)
        data = self.report()
        self.assertEqual(data["runs"][0]["no_progress"]["longest"]["seconds"], 100)
        self.assertEqual(data["runs"][0]["switches"]["changed_without_the_window"], [])
        self.assertEqual(len(data["runs"][0]["switches"]["changed_from_the_window"]), 2)

    def test_an_empty_objective_while_loading_is_no_progress(self):
        self.start(T0, objective="Step one")
        self.ev(T0 + 100, "state", objective=None, zone="WorldA/Zone_Two", foreground=False)
        self.ev(T0 + 110, "state", objective="Step one", foreground=False)
        self.stop(T0 + 400)
        data = self.report()
        self.assertEqual(data["runs"][0]["no_progress"]["quest_steps"], 0)
        self.assertEqual(data["runs"][0]["no_progress"]["longest"]["seconds"], 402)   # until the detach
        self.assertEqual(data["runs"][0]["no_progress"]["stretches_over_180_s"], 1)
        self.assertEqual(data["runs"][0]["world"]["zone_changes"], 1)


class Teleports(Folder):
    def test_how_each_request_ended(self):
        self.start(T0)
        t = T0 + 10
        self.act(t, "teleport", "zone=A start=(0,0,0) to=(9000,0,0) distance=9000")
        self.act(t + 1, "hop", "to=(4000,0,0) length=4000 left=5000")
        self.act(t + 3, "teleport_done", "at=(9000,0,0)")
        self.act(t + 10, "teleport", "zone=A start=(0,0,0) to=(100,0,0) distance=100")
        self.act(t + 10.1, "short_step_walked", "distance=100")
        self.act(t + 20, "teleport", "zone=A start=(0,0,0) to=(5000,0,0) distance=5000")
        self.act(t + 20.1, "teleport_skipped", "reason=in a duel")
        self.act(t + 20.2, "teleport_done", "at=(0,0,0)")
        self.act(t + 30, "teleport", "zone=A start=(0,0,0) to=(3000,0,0) distance=3000")
        self.act(t + 30.5, "teleport_refused", "hold_seconds=8.0")
        self.act(t + 40, "teleport", "zone=A start=(0,0,0) to=(3000,0,0) distance=3000")
        self.act(t + 40.1, "teleport_snapped_back", "to=(3000,0,0)")   # the jump before was undone
        self.act(t + 40.2, "teleport_too_far", "distance=40000 to=(40000,0,0)")
        self.stop(T0 + 100)
        tp = self.report()["runs"][0]["teleports"]
        self.assertEqual(tp["asked"], 5)
        self.assertEqual(tp["jumped"], 2)
        self.assertEqual(tp["walked_instead"], 1)
        self.assertEqual(tp["held_back"], 2)
        self.assertEqual(tp["held_back_by_reason"], {"skipped: in a duel": 1, "too far for one jump": 1})
        self.assertEqual(tp["refused_by_the_game"], 1)
        self.assertEqual(tp["pulled_back"], 1)

    def test_a_landing_short_of_a_door_is_part_of_its_move(self):
        self.start(T0)
        t = T0 + 10
        self.act(t, "teleport", "zone=A start=(0,0,0) to=(6000,0,0) distance=6000 purpose=move")
        self.act(t, "teleport_outcome", "outcome=landed to=(5,5,5)")          # the jump before this one
        self.act(t, "teleport_to_door", "to=(6000,0,0)")
        self.act(t, "teleport", "zone=A start=(0,0,0) to=(5500,0,0) distance=5500 purpose=landing")
        self.act(t + 1, "walk_in", "to=(6000,0,0)")
        self.act(t + 2, "teleport_done", "at=(5990,0,0)")
        self.act(t + 9, "teleport", "zone=A start=(0,0,0) to=(9000,0,0) distance=9000 purpose=move")
        self.act(t + 9, "teleport_outcome", "outcome=landed to=(6000,0,0)")
        self.act(t + 9, "teleport_skipped", "reason=a loading screen to=(9000,0,0)")
        self.stop(T0 + 100)
        tp = self.report()["runs"][0]["teleports"]
        self.assertEqual((tp["asked"], tp["jumped"], tp["held_back"]), (2, 1, 1))

    def test_rulebook_lines_count_a_pull_back_once(self):
        self.start(T0)
        t = T0 + 10
        self.act(t, "teleport", "zone=A start=(0,0,0) to=(3000,0,0) distance=3000 purpose=move")
        self.act(t + 5, "teleport", "zone=A start=(0,0,0) to=(9,0,0) distance=9 purpose=move")
        self.act(t + 5.1, "teleport_outcome", "outcome=pulled back to=(3000,0,0)")
        self.act(t + 5.1, "teleport_snapped_back", "to=(3000,0,0)")
        self.act(t + 5.2, "short_step_walked", "distance=9 why=short")
        self.act(t + 9, "teleport", "zone=A start=(0,0,0) to=(9000,0,0) distance=9000 purpose=move")
        self.act(t + 9.1, "hop", "to=(1500,0,0) length=1500 left=7500")
        self.act(t + 15, "teleport_outcome", "outcome=pulled back to=(1500,0,0)")
        self.act(t + 15, "hop_refused", "to=(1500,0,0) goal=(9000,0,0) outcome=pulled back")
        self.act(t + 16, "teleport_outcome", "outcome=landed to=(1500,0,0)")
        self.stop(T0 + 100)
        tp = self.report()["runs"][0]["teleports"]
        self.assertEqual(tp["pulled_back"], 2)
        self.assertEqual(tp["outcomes_judged"], {"pulled back": 2, "landed": 1})
        self.assertEqual((tp["jumped"], tp["walked_instead"]), (2, 1))


class Popups(Folder):
    def test_by_rule(self):
        self.start(T0)
        self.ev(T0 + 10, "window_closed", by="sweep", window_kind="box", rule="ok_only", window="w", button="b",
                label="OK", text="Some words")
        self.ev(T0 + 20, "window_closed", by="sweep", window_kind="box", rule="ok_only", window="w", button="b", label="OK")
        self.ev(T0 + 30, "upsell_closed", panel="p", button="b", texts=["x"])           # before the window policy
        self.ev(T0 + 40, "out_of_world_action", place="menu", action="close_menus", seconds=40, attempt=1,
                menu="WorldView/DeckConfiguration (45 s)")
        self.ev(T0 + 50, "screen_popup_closed", popup_kind="reported", panel="p", button="b", label="OK")
        self.ev(T0 + 60, "window_left_alone", by="sweep", window_kind="box", rule="three_presses", window="w")
        self.ev(T0 + 70, "window_unknown", window="WorldView/Odd", window_kind="unknown", seconds=61, texts=["a"])
        self.stop(T0 + 100)
        data = self.report()
        popups = data["runs"][0]["popups"]
        self.assertEqual(popups["closed_by_rule"], {
            "sweep: ok_only": 2, "membership offer (before the window policy)": 1,
            "menu left open: WorldView/DeckConfiguration": 1, "screen watchdog: reported": 1})
        self.assertEqual(popups["left_by_rule"], {"sweep: three_presses": 1})
        self.assertEqual(len(popups["unknown_windows"]), 1)
        bar = {b["check"]: b for b in data["bar"]}
        self.assertFalse(bar["Windows on screen 60 s with no rule"]["pass"])


class Restarts(Folder):
    def test_loops_game_and_engine(self):
        self.start(T0)
        self.ev(T0 + 200, "loops_restarted", every_loop_stopped=True, closed_windows=None, reason="nothing changed",
                attempt=1, seconds=181)
        self.ev(T0 + 300, "loops_restarted", every_loop_stopped=True, reason="questing_loop failed: KeyError")
        self.ev(T0 + 400, "frozen_client_closed", ok=True)
        self.ev(T0 + 410, "client_lost", last_actions=[])
        self.ev(T0 + 411, "closed", game_running=False, detached=False)
        self.start(T0 + 530)   # a new run two minutes after one that ended with the game closed
        data = self.report()
        first, second = data["runs"]
        self.assertEqual(first["restarts"]["loops_by_reason"],
                         {"nothing changed": 1, "questing_loop failed: KeyError": 1})
        self.assertEqual(first["restarts"]["game_by_reason"], {"frozen screen": 1})
        self.assertTrue(second["engine_restart"])
        self.assertEqual(data["totals"]["engine_restarts"], 1)


class Worlds(Folder):
    def test_world_changes(self):
        self.start(T0)
        self.ev(T0 + 100, "state", zone="WorldB/Zone_X", foreground=False)
        self.ev(T0 + 101, "world_changed", before="WorldA", after="WorldB", zone="WorldB/Zone_X")
        self.stop(T0 + 200)
        world = self.report()["runs"][0]["world"]
        self.assertEqual([(w["from"], w["to"]) for w in world["world_changes"]], [("WorldA", "WorldB")])
        self.assertEqual(world["zone_changes"], 1)


class Switches(Folder):
    def test_changed_while_stopped(self):
        self.start(T0, questing=True)
        self.stop(T0 + 300)
        self.start(T0 + 600, questing=False)   # the app saved the engine's pause as the user's switch
        data = self.report()
        changes = data["runs"][1]["switches"]["changed_without_the_window"]
        self.assertEqual([(c["switch"], c["from"], c["to"]) for c in changes], [("questing", True, False)])
        bar = {b["check"]: b for b in data["bar"]}
        self.assertFalse(bar["Switches changed without a change from the window"]["pass"])

    def test_old_build_switched_questing_off_itself(self):
        self.start(T0)
        self.ev(T0 + 100, "membership_wall", source="screen", zone="z", objective="o", place="p", text="t")
        self.stop(T0 + 200)
        changes = self.report()["runs"][0]["switches"]["changed_without_the_window"]
        self.assertEqual(len(changes), 1)
        self.assertIn("membership wall", changes[0]["how"])

    def test_a_hold_is_no_switch_change(self):
        self.start(T0)
        self.ev(T0 + 99, "questing_held", hold="membership_wall", reason="r", detail="p", held=["membership_wall"])
        self.ev(T0 + 100, "membership_wall", source="screen", zone="z", objective="o", place="p", text="t")
        self.ev(T0 + 101, "questing_held", hold="side_quest_hunt", reason="r", detail="", held=["side_quest_hunt"])
        self.ev(T0 + 102, "hunt_side_quests", zones=3, talked=0, level=5)
        self.stop(T0 + 200)
        self.assertEqual(self.report()["runs"][0]["switches"]["changed_without_the_window"], [])


class AfterStop(Folder):
    def test_input_after_the_detach(self):
        self.start(T0)
        self.act(T0 + 100, "key", "key=W seconds=0.1")
        self.ev(T0 + 200, "stop_requested", reason="stop file")
        self.act(T0 + 201, "refused", "what=teleport task=questing_loop")
        self.ev(T0 + 202, "engine_stop", reason="stop file")
        self.ev(T0 + 203, "closed", game_running=True, detached=True)
        self.act(T0 + 203.5, "code_write", "address=0x1 size=5 ok=True")          # the detach itself
        self.act(T0 + 205, "teleport", "zone=A start=(0,0,0) to=(1,2,3) distance=3")
        self.act(T0 + 208, "key", "key=W seconds=0.1")
        data = self.report()
        after = data["runs"][0]["after_stop"]
        self.assertEqual(after["input"], 2)
        self.assertEqual(after["input_kinds"], {"teleport": 1, "key": 1})
        self.assertEqual(after["moves_refused_by_the_engine"], 1)
        bar = {b["check"]: b for b in data["bar"]}
        self.assertFalse(bar["Input after a stop"]["pass"])

    def test_a_clean_stop(self):
        self.start(T0)
        self.act(T0 + 100, "key", "key=W seconds=0.1")
        self.stop(T0 + 200)
        data = self.report()
        self.assertEqual(data["runs"][0]["after_stop"]["input"], 0)


class Incidents(Folder):
    def test_false_stop_notice(self):
        self.start(T0)
        self.stop(T0 + 100)
        self.inc(T0 + 110, "engine", "The engine stopped without a reason", phase="running")
        self.inc(T0 + 120, "game", "WizardGraphicalClient quit unexpectedly: EXC_BAD_ACCESS SIGSEGV")
        data = self.report()
        bar = {b["check"]: b for b in data["bar"]}
        self.assertEqual(bar["\"Stopped\" notices that were not a real stop"]["value"], 1)
        components = {i["component"] for i in data["runs"][0]["incidents"]}
        self.assertEqual(components, {"engine", "game"})


class PerHour(Folder):
    def test_hours(self):
        self.start(T0)
        self.ev(T0 + 100, "stalled", reason="nothing changed", attempt=1, seconds=181)
        self.ev(T0 + 3700, "stalled", reason="nothing changed", attempt=1, seconds=181)
        self.ev(T0 + 3800, "stalled", reason="nothing changed", attempt=2, seconds=181)
        self.stop(T0 + 3900)
        hours = {h["hour"]: h for h in self.report()["hours"]}
        self.assertEqual(hours["2026-11-26 20:00Z"]["stalls"], 1)
        self.assertEqual(hours["2026-11-26 21:00Z"]["stalls"], 2)
        self.assertEqual(hours["2026-11-26 21:00Z"]["engine_stops"], 1)


class Parts(Folder):
    def test_older_parts_are_read_first(self):
        old = [event_line(T0, "engine_start", zone="z", objective="o", questing=True)]
        with open(os.path.join(self.dir, "events.2.jsonl"), "w") as f:
            f.writelines(old)
        with open(os.path.join(self.dir, "events.1.jsonl"), "w") as f:
            f.write(event_line(T0 + 100, "stalled", reason="nothing changed", attempt=1, seconds=181))
        os.makedirs(os.path.join(self.dir, "learned", "backup", "logs"))
        with open(os.path.join(self.dir, "learned", "backup", "logs", "actions-before-20261126-200000.log"), "w") as f:
            f.write(trail_line(T0 + 10, "teleport", "zone=z start=(0,0,0) to=(9,9,9) distance=12") + "\n")
        self.stop(T0 + 200)
        self.assertEqual([os.path.basename(p) for p in sr.log_parts(self.dir, "events.jsonl")],
                         ["events.2.jsonl", "events.1.jsonl"])
        data = self.report()
        self.assertEqual(data["source"]["event_parts"], 3)
        self.assertEqual(data["runs"][0]["stalls"]["count"], 1)
        self.assertEqual(data["runs"][0]["teleports"]["asked"], 1)


class Redaction(Folder):
    NAME = "Testwizard Stormblade"

    def fill(self):
        self.start(T0, objective=f"Talk to {self.NAME}")
        self.ev(T0 + 10, "window_closed", by="sweep", window_kind="box", rule="ok_only", window="w",
                button="b", label="OK", text=f"Welcome back, {self.NAME}! Friend request from Someoneelse")
        self.ev(T0 + 20, "engine_error", error="OSError", trace='File "/Users/someone/Library/x.py", line 3')
        lines = [trail_line(T0 + 29, "door_press_x", f"to=(1,1,1) prompt=Talk to {self.NAME}")]
        self.ev(T0 + 30, "client_lost", last_actions=lines)
        self.ev(T0 + 31, "closed", game_running=False, detached=False)
        self.act(T0 + 29, "door_press_x", f"to=(1,1,1) prompt=Talk to {self.NAME}")
        self.inc(T0 + 32, "game", "The game client was lost", lines=lines, zone="z",
                 objective=f"Talk to {self.NAME}", path="C:\\users\\someone\\AppData")

    def test_report_names_no_one(self):
        self.fill()
        data = self.report(names=[self.NAME])
        text = json.dumps(data) + sr.markdown(data)
        self.assertNotIn("Stormblade", text)
        self.assertNotIn("Someoneelse", text)
        self.assertIn("Talk to <name>", text)

    def test_game_text_never_reaches_the_report_even_without_names(self):
        self.fill()
        data = self.report()
        text = json.dumps(data) + sr.markdown(data)
        self.assertNotIn("Someoneelse", text)       # only in a window's text
        self.assertNotIn("prompt=Talk", text)

    def test_bundle(self):
        self.fill()
        self.write()
        out = os.path.join(self.dir, "bundle.zip")
        sr.bundle(self.dir, out, names=[self.NAME])
        with zipfile.ZipFile(out) as z:
            names = set(z.namelist())
            self.assertEqual(names, {"README.txt", "report.md", "report.json", "events.jsonl", "actions.log",
                                     "incidents.jsonl"})
            everything = "".join(z.read(n).decode() for n in names)
            events = [json.loads(x) for x in z.read("events.jsonl").decode().splitlines()]
            actions = z.read("actions.log").decode()
        self.assertNotIn("Stormblade", everything)
        self.assertNotIn("Someoneelse", everything)
        self.assertNotIn("someone", everything.replace("Someoneelse", ""))
        closed = next(e for e in events if e["kind"] == "window_closed")
        self.assertEqual(closed["text"], sr.GAME_TEXT)
        self.assertEqual(closed["rule"], "ok_only")
        self.assertIn("prompt=" + sr.GAME_TEXT, actions)
        self.assertIn("/Users/<user>/", everything)


class CommandLine(Folder):
    def test_out_folder_and_since(self):
        self.start(T0)
        self.ev(T0 + 100, "stalled", reason="nothing changed", attempt=1, seconds=181)
        self.stop(T0 + 7200)
        self.start(T0 + 8000)
        self.ev(T0 + 9000, "stalled", reason="nothing changed", attempt=1, seconds=181)
        self.write()
        out = os.path.join(self.dir, "out")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(sr.main([self.dir, "--out", out, "--since", "30m"]), 0)
        with open(os.path.join(out, "soak-report.json")) as f:
            data = json.load(f)
        self.assertEqual(data["totals"]["stalls"], 1)    # only the last half hour
        with open(os.path.join(out, "soak-report.md")) as f:
            text = f.read()
        for heading in ("## The bar for \"stable\"", "## Runs", "## Client drops", "## Teleports", "## Per hour"):
            self.assertIn(heading, text)

    def test_markdown_to_stdout_and_bundle(self):
        self.start(T0)
        self.stop(T0 + 100)
        self.write()
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            sr.main([self.dir])
            sr.main(["bundle", self.dir, os.path.join(self.dir, "b.zip"), "--all"])
        self.assertTrue(buffer.getvalue().startswith("# Run scorecard"))
        self.assertTrue(os.path.isfile(os.path.join(self.dir, "b.zip")))

    def test_empty_folder(self):
        self.write()
        data = self.report()
        self.assertEqual(data["totals"]["runs"], 0)
        sr.markdown(data)


def trail_kinds(source):
    """Every word the first argument of a trail(...) call can be, including both sides of
    trail("door_blocked" if door else "teleport_blocked", ...)."""
    kinds = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and node.args:
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name in ("trail", "_trail"):
                kinds.update(part.value for part in ast.walk(node.args[0])
                             if isinstance(part, ast.Constant) and isinstance(part.value, str))
    return kinds


class Contract(unittest.TestCase):
    """The scorecard reads what the engine logs today. A renamed event or flight recorder line
    fails here instead of reading as zero in the next report."""

    def test_every_event_read_is_still_logged(self):
        import test_events
        logged = {name for _, name, _, _ in test_events.emit_calls()}
        missing = sorted(sr.EVENTS_READ - sr.LEGACY_EVENTS - logged)
        self.assertEqual(missing, [], "the engine no longer logs these; update soak_report.py")

    def test_fields_read_are_still_logged(self):
        import test_events
        fields = {}
        for _, name, _, keys in test_events.emit_calls():
            fields.setdefault(name, set()).update(keys)
        for name, wanted in (("stalled", {"failed", "zone"}),   # reason, attempt, seconds: **state["restart_loops"]
                              ("client_lost", {"last_actions"}),
                             ("window_closed", {"by", "rule"}), ("window_left_alone", {"by", "rule"}),
                             ("screen_popup_closed", {"popup_kind"}), ("out_of_world_action", {"action", "menu"}),
                             ("stop_requested", {"reason"}), ("engine_stop", {"reason"}),
                             ("closed", {"game_running"}), ("world_changed", {"before", "after"})):
            self.assertLessEqual(wanted, fields.get(name, set()), name)

    def test_every_trail_line_read_is_still_written(self):
        written = set()
        for path in sorted(os.listdir(os.path.join(ROOT, "Engine"))):
            if path.endswith(".py"):
                with open(os.path.join(ROOT, "Engine", path), encoding="utf-8") as f:
                    written |= trail_kinds(f.read())
        written |= {"world_busy", "world_idle"}   # world_state: "world_" + ("idle" or "busy")
        missing = sorted(sr.KEPT_KINDS - sr.RULEBOOK_TRAIL - sr.LEGACY_TRAIL - written)
        self.assertEqual(missing, [], "mac_adapter no longer writes these; update soak_report.py")

    def test_no_shutil(self):
        with open(sr.__file__, encoding="utf-8") as f:
            source = f.read()
        # shutil's copies reach KERNEL32 CopyFile2, which Wine lacks (2026-11-27).
        self.assertIsNone(re.search(r"^\s*(import|from) shutil|shutil\.", source, re.M))


if __name__ == "__main__":
    unittest.main()
