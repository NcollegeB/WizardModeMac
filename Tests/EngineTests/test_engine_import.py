"""Engine/engine.py loads offline and starts only when run as a program.

Imported (by these tests), it reads its default arguments with its run files in a temporary
folder and starts nothing. Run as a program, as the app does through the runtime
(`pyrun.exe Engine/engine.py --events ... --stop ...`) and as Tools/Probes/probe_team_up.py does
with runpy, it reads its command line and runs main() once, as before.
"""
import os
import runpy
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fakes  # noqa: E402


class Imported(fakes.EngineTestCase):
    def test_importing_starts_nothing(self):
        # load_engine() fails if the import calls asyncio.run.
        self.assertIsNone(self.engine.HEARTBEAT._thread, "the status heartbeat runs")
        self.assertFalse(self.lifecycle.gate.enforcing)
        self.assertEqual(self.engine.state["phase"], "starting")

    def test_its_run_files_go_to_a_temporary_folder(self):
        folder = fakes.run_folder(self.engine)
        self.assertTrue(os.path.basename(folder).startswith("wizardmode-engine-"))
        self.assertEqual(os.path.dirname(folder), os.path.abspath(tempfile.gettempdir()))
        self.assertEqual(os.path.dirname(os.path.abspath(self.engine.args.stop)), folder)
        self.assertIsNone(self.engine.args.status)
        self.assertIsNone(self.engine.args.control)

    def test_the_switches_start_from_the_defaults(self):
        engine = self.engine
        self.assertEqual(engine.flags["questing"], False)
        self.assertEqual(engine.flags["sideQuests"], True)
        self.assertEqual(engine.flags["teamUpAlways"], True)
        self.assertEqual(engine.settings["travelMode"], engine.travel.DEFAULT)
        self.assertEqual(engine.args.max_minutes, 30)

    def test_arguments_parse_as_the_app_sends_them(self):
        args = self.engine.parse_arguments(["--events", "e.jsonl", "--stop", "stop", "--questing", "--combat",
                                            "--no-side-quests", "--travel-mode", "walk", "--max-minutes", "0",
                                            "--stay-in-world", "--stay-world", "SomeWorld"])
        self.assertTrue(args.questing and args.combat and args.stay_in_world)
        self.assertTrue(args.no_side_quests)
        self.assertEqual((args.travel_mode, args.max_minutes, args.stay_world), ("walk", 0, "SomeWorld"))
        self.assertEqual(args.events, "e.jsonl")

    def test_the_command_line_still_needs_the_run_files(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            self.engine.parse_arguments(["--questing"])


class RunAsAProgram(fakes.EngineTestCase):
    def test_it_reads_its_command_line_and_runs_main_once(self):
        engine = self.engine
        mode = engine.travel.mode()
        self.addCleanup(engine.apply_travel_mode, mode)
        folder = tempfile.mkdtemp(prefix="engine-run-test-")
        self.addCleanup(shutil.rmtree, folder, True)
        argv = [fakes.ENGINE_FILE, "--events", os.path.join(folder, "events.jsonl"), "--stop", os.path.join(folder, "stop"),
                "--questing", "--combat", "--max-minutes", "5", "--status", os.path.join(folder, "status.json")]
        started = []

        def fake_run(coro):
            started.append(coro.cr_code.co_name)
            coro.close()

        with mock.patch.object(sys, "argv", argv), mock.patch("asyncio.run", fake_run):
            program = runpy.run_path(fakes.ENGINE_FILE, run_name="__main__")
        program["EVENTS"].close()
        self.assertEqual(started, ["main"])
        self.assertTrue(program["args"].questing and program["args"].combat)
        self.assertEqual(program["args"].max_minutes, 5)
        self.assertEqual(program["flags"]["questing"], True)
        self.assertEqual(program["args"].events, os.path.join(folder, "events.jsonl"))

    def test_the_probe_runs_it_the_same_way(self):
        with open(os.path.join(fakes.ROOT, "Tools", "Probes", "probe_team_up.py"), encoding="utf-8") as f:
            self.assertIn('run_name="__main__"', f.read())


if __name__ == "__main__":
    unittest.main()
