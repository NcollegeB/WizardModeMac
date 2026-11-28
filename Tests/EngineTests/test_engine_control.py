"""The engine's side of the app's switches, run for real offline: the control file the app
writes (read_control), the status file it reads (write_status and the heartbeat's rewrite),
and the questing pauses (holds) that must never touch the user's Questing switch.

test_app_options.py checks the names on both sides from the sources; this runs the engine's
own functions on real files.
"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fakes  # noqa: E402


class ControlAndStatus(fakes.EngineTestCase):
    def setUp(self):
        super().setUp()
        self.folder = tempfile.mkdtemp(prefix="engine-control-test-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.control = os.path.join(self.folder, "control.json")
        self.status = os.path.join(self.folder, "status.json")
        for name, path in (("control", self.control), ("status", self.status)):
            patcher = mock.patch.object(self.engine.args, name, path)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.engine.apply_travel_mode, self.engine.travel.mode())
        self.stamp = time.time() - 100

    def write_control(self, wanted, text=None):
        with open(self.control, "w", encoding="utf-8") as f:
            f.write(text if text is not None else json.dumps(wanted))
        self.stamp += 1   # a new modification time for every write, as the app's would be
        os.utime(self.control, (self.stamp, self.stamp))

    def read_status(self):
        with open(self.status, encoding="utf-8") as f:
            return json.load(f)

    def test_the_apps_switches_reach_the_engine_and_the_client(self):
        engine = self.engine
        client = self.client()
        other_mode = next(mode for mode in engine.travel.MODES if mode != engine.travel.mode())
        self.write_control({"questing": True, "combat": True, "potions": False, "travelMode": other_mode})
        engine.read_control(client)
        self.assertTrue(engine.flags["questing"] and engine.flags["combat"])
        self.assertFalse(engine.flags["potions"])
        self.assertIs(client.questing_status, True)
        self.assertIs(client.combat_status, True)
        self.assertIs(client.use_potions, False)
        self.assertIs(client.buy_potions, False)
        self.assertEqual(engine.settings["travelMode"], other_mode)
        self.assertEqual(engine.travel.mode(), other_mode, "the rulebook reads the mode at every move")
        self.assertEqual([e["mode"] for e in self.events("travel_mode")], [other_mode])
        self.assertEqual(len(self.events("flags")), 1)

    def test_an_unchanged_control_file_is_read_once(self):
        self.write_control({"combat": True})
        client = self.client()
        self.engine.read_control(client)
        self.engine.read_control(client)
        self.assertEqual(len(self.events("flags")), 1)

    def test_a_half_written_control_file_is_read_again(self):
        client = self.client()
        self.write_control(None, text='{"questing": tr')
        self.engine.read_control(client)
        self.assertFalse(self.engine.flags["questing"])
        with open(self.control, "w", encoding="utf-8") as f:
            f.write('{"questing": true}')
        os.utime(self.control, (self.stamp, self.stamp))   # finished within the same tick
        self.engine.read_control(client)
        self.assertTrue(self.engine.flags["questing"])

    def test_the_status_carries_the_switches_and_the_run(self):
        engine = self.engine
        engine.flags["questing"] = True
        engine.write_status(zone="Somewhere/Street", health=100)
        status = self.read_status()
        for name in ("phase", "stopReason", "stopCode", "updated", "runId", "loopLag", "leftovers", "holds"):
            self.assertIn(name, status)
        self.assertTrue(status["questing"])
        self.assertEqual(status["travelMode"], engine.settings["travelMode"])
        self.assertEqual(status["zone"], "Somewhere/Street")
        self.assertEqual(status["stopCode"], self.lifecycle.stop_code(None))

    def test_the_heartbeat_keeps_the_last_fields_until_the_engine_has_stopped(self):
        engine = self.engine
        engine.write_status(zone="Somewhere/Street")
        engine._heartbeat_write()
        self.assertEqual(self.read_status()["zone"], "Somewhere/Street")
        engine.state["phase"] = "stopped"
        engine.state["stop"] = "stop file"
        engine.write_status()
        last = self.read_status()
        engine._heartbeat_write()   # after the last status the heartbeat must not make it look alive
        self.assertEqual(self.read_status()["updated"], last["updated"])
        self.assertEqual(last["stopCode"], "requested")

    def test_a_pause_never_touches_the_users_switch(self):
        engine = self.engine
        client = self.client()
        engine.state["clients"] = [client]
        engine.flags["questing"] = True
        engine.apply_questing()
        self.assertIs(client.questing_status, True)
        hold = engine.hold_questing("side_quest_hunt", detail="none in the book")
        self.assertIs(client.questing_status, False)
        engine.write_status()
        status = self.read_status()
        self.assertTrue(status["questing"], "the status reports the user's switch, not the pause")
        self.assertEqual([h["name"] for h in status["holds"]], ["side_quest_hunt"])
        engine.release_questing(hold)
        self.assertIs(client.questing_status, True)
        self.assertTrue(engine.flags["questing"])
        self.assertEqual([e["kind"] for e in self.events() if e["kind"].startswith("questing_")],
                         ["questing_held", "questing_released"])


if __name__ == "__main__":
    unittest.main()
