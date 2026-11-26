"""Offline tests for Engine/lifecycle.py: the gate, tracked tasks, the exit and the heartbeat.
Run: python3 -m unittest discover -s Tests/EngineTests

The loops here behave like Deimos's: they catch everything, cancellation included.
"""
import ast
import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
ENGINE = os.path.join(ROOT, "Engine")
sys.path.insert(0, ENGINE)
import lifecycle  # noqa: E402


async def move(what, log):
    """Stands for a teleport, key or click: asks the gate, then 'moves'."""
    await lifecycle.gate.check(what)
    log.append(what)


# Set when a test ends, so the event loop of the test can close (it waits for every task).
released = threading.Event()


async def stubborn(what, log, children=None):
    """A Deimos-style loop: nothing, not even a cancellation, ends it (until the test is over)."""
    while not released.is_set():
        try:
            if children is not None and not children:
                children.append(lifecycle.spawn(stubborn(what + " trip", log), name=what + " trip"))
            await move(what, log)
            await asyncio.sleep(0.01)
        except BaseException:  # noqa: BLE001
            pass


class Released(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        released.clear()

    def tearDown(self):
        released.set()


class GateCase(Released):
    async def asyncSetUp(self):
        lifecycle.gate = lifecycle.Gate()
        lifecycle.gate.REFUSAL_PAUSE = 0.02
        lifecycle.gate.REFUSAL_PAUSE_MAX = 0.1
        lifecycle._tasks.clear()
        lifecycle.install()
        lifecycle.gate.enforce()
        lifecycle.gate.open_session()
        self.log = []

    def moves(self, what):
        return self.log.count(what)


class Restart(GateCase):
    async def test_an_old_loop_that_will_not_stop_cannot_move_after_a_restart(self):
        [old] = lifecycle.spawn_generation([("questing", stubborn("old", self.log))])
        await asyncio.sleep(0.05)
        self.assertGreater(self.moves("old"), 0)
        lifecycle.gate.retire_loops()
        old.cancel()
        await asyncio.sleep(0.05)
        self.assertFalse(old.done(), "the loop swallowed its cancellation")
        before = self.moves("old")
        [new] = lifecycle.spawn_generation([("questing", stubborn("new", self.log))])
        await asyncio.sleep(0.2)
        self.assertEqual(self.moves("old"), before, "the old loop moved next to the new one")
        self.assertGreater(self.moves("new"), 0)

    async def test_a_task_the_old_loop_started_is_refused_too(self):
        children = []
        lifecycle.spawn_generation([("questing", stubborn("loop", self.log, children))])
        await asyncio.sleep(0.05)
        self.assertGreater(self.moves("loop trip"), 0)
        lifecycle.gate.retire_loops()
        lifecycle.spawn_generation([("questing", stubborn("new", self.log))])
        before = self.moves("loop trip")
        await asyncio.sleep(0.2)
        self.assertEqual(self.moves("loop trip"), before)
        self.assertEqual(sorted(task.get_name() for task in lifecycle.leftovers()), ["loop trip", "questing"])

    async def test_session_level_work_survives_a_restart(self):
        hunt = []

        async def loop():
            hunt.append(lifecycle.spawn(stubborn("hunt", self.log), name="hunt", session_level=True))
            await stubborn("questing", self.log)

        lifecycle.spawn_generation([("questing", loop())])
        await asyncio.sleep(0.05)
        lifecycle.gate.retire_loops()
        lifecycle.spawn_generation([("questing", stubborn("new", self.log))])
        before = self.moves("hunt")
        await asyncio.sleep(0.1)
        self.assertGreater(self.moves("hunt"), before)

    async def test_a_refused_loop_does_not_spin(self):
        lifecycle.spawn_generation([("questing", stubborn("old", self.log))])
        await asyncio.sleep(0.03)
        lifecycle.gate.retire_loops()
        refused = lifecycle.gate.refusals
        await asyncio.sleep(0.5)
        # 0.02, 0.04, 0.08, then 0.1 each: about seven in half a second, never hundreds.
        self.assertLessEqual(lifecycle.gate.refusals - refused, 10)


class Stop(GateCase):
    async def test_nothing_moves_after_the_session_closes(self):
        lifecycle.spawn_generation([("questing", stubborn("loop", self.log)), ("combat", stubborn("combat", self.log))])
        lifecycle.spawn(stubborn("watchdog", self.log), name="watchdog")
        await asyncio.sleep(0.05)
        lifecycle.gate.close_session()
        counts = {what: self.moves(what) for what in ("loop", "combat", "watchdog")}
        await asyncio.sleep(0.2)
        self.assertEqual({what: self.moves(what) for what in counts}, counts)
        with self.assertRaises(lifecycle.Refused):
            await lifecycle.gate.check("teleport")

    async def test_a_new_session_does_not_wake_the_old_ones_tasks(self):
        lifecycle.spawn_generation([("questing", stubborn("old", self.log))])
        await asyncio.sleep(0.03)
        lifecycle.gate.close_session()
        lifecycle.gate.open_session()   # the game was relaunched
        before = self.moves("old")
        await asyncio.sleep(0.2)
        self.assertEqual(self.moves("old"), before)
        await lifecycle.gate.check("teleport")   # the new session itself may act

    async def test_retiring_one_task_leaves_its_loop_alone(self):
        children = []
        [loop] = lifecycle.spawn_generation([("questing", stubborn("loop", self.log, children))])
        await asyncio.sleep(0.03)
        lifecycle.retire(children[0])   # the zone trip that would not stop
        before_trip, before_loop = self.moves("loop trip"), self.moves("loop")
        await asyncio.sleep(0.1)
        self.assertEqual(self.moves("loop trip"), before_trip)
        self.assertGreater(self.moves("loop"), before_loop)
        self.assertIn(children[0], lifecycle.leftovers())
        lifecycle.retire(loop)
        before_loop = self.moves("loop")
        await asyncio.sleep(0.1)
        self.assertEqual(self.moves("loop"), before_loop)

    async def test_retire_unfinished_counts_only_running_tasks(self):
        done = lifecycle.spawn(asyncio.sleep(0), name="quick")
        await done
        [loop] = lifecycle.spawn_generation([("questing", stubborn("loop", self.log))])
        self.assertEqual(lifecycle.retire_unfinished([done, loop, None]), [loop])
        self.assertEqual(lifecycle.leftovers(), [loop])

    async def test_code_outside_every_scope_acts_only_while_a_session_is_open(self):
        lifecycle._scope.set(None)
        await lifecycle.gate.check("click")
        lifecycle.gate.close_session()
        with self.assertRaises(lifecycle.Refused):
            await lifecycle.gate.check("click")

    async def test_every_task_is_tracked(self):
        task = asyncio.get_running_loop().create_task(asyncio.sleep(1))   # a bare create_task
        self.assertIn(task, lifecycle.live_tasks())
        self.assertIsNotNone(lifecycle.scope_of(task))
        self.assertTrue(task.get_name().startswith("Task-"), task.get_name())
        named = asyncio.create_task(asyncio.sleep(1), name="zone trip")
        self.assertEqual(named.get_name(), "zone trip")
        task.cancel()
        named.cancel()


class Probes(unittest.IsolatedAsyncioTestCase):
    async def test_the_gate_is_open_until_the_engine_enforces_it(self):
        gate = lifecycle.Gate()
        self.assertTrue(gate.allows())   # probes import the adapter and open no session
        gate.enforce()
        self.assertFalse(gate.allows())


class Exit(Released):
    async def asyncSetUp(self):
        lifecycle.gate = lifecycle.Gate()
        lifecycle._tasks.clear()
        lifecycle.install()

    async def test_finish_reports_and_ends_when_a_task_will_not_stop(self):
        log, reported, ended = [], [], []
        lifecycle.spawn(stubborn("zone trip", log), name="zone trip")
        await asyncio.sleep(0.02)
        await lifecycle.finish(reported.append, patience=0.1, exit_now=ended.append)
        self.assertEqual(ended, [0])
        self.assertTrue(any(line.startswith("zone trip:") for line in reported[0]), reported)
        self.assertTrue(any("stubborn" in line for line in reported[0]), "the stack says where it waits")

    async def test_finish_leaves_a_clean_stop_alone(self):
        ended = []
        lifecycle.spawn(asyncio.sleep(10), name="sleeper")
        await lifecycle.finish(lambda lines: None, patience=0.5, exit_now=ended.append)
        self.assertEqual(ended, [])

    def test_the_backstop_ends_the_process_after_the_deadline(self):
        ended, reported = threading.Event(), []
        lifecycle.arm_exit(reported.append, seconds=0.05, exit_now=lambda code: ended.set())
        self.assertTrue(ended.wait(2))
        self.assertTrue(reported and reported[0])


ENDING_SCRIPT = """
import asyncio, sys, threading, time
sys.path.insert(0, {engine!r})
import lifecycle

async def stubborn():
    while True:
        try:
            await asyncio.sleep(0.05)
        except BaseException:
            pass

async def main():
    lifecycle.install()
    lifecycle.spawn(stubborn(), name="zone trip")
    await asyncio.sleep(0.1)   # under way, as a zone trip is when Stop comes
    {extra}
    print("final status", flush=True)
    lifecycle.arm_exit(lambda lines: print("backstop", lines, flush=True), seconds=1.0)
    {finish}

asyncio.run(main())
"""


class ProcessEnds(unittest.TestCase):
    """A real interpreter: without lifecycle.finish, asyncio.run waits for such a task for good."""

    def run_script(self, extra="", finish="await lifecycle.finish(lambda lines: print('left', lines, flush=True), patience=0.3)"):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "ending.py")
            with open(path, "w") as f:
                f.write(ENDING_SCRIPT.format(engine=ENGINE, extra=extra, finish=finish))
            started = time.monotonic()
            done = subprocess.run([sys.executable, "-I", path], capture_output=True, text=True, timeout=20)
            return time.monotonic() - started, done.stdout

    def test_a_task_that_swallows_its_cancellation_does_not_hold_the_process(self):
        seconds, out = self.run_script()
        self.assertLess(seconds, 5)
        self.assertIn("left ['zone trip:", out)

    def test_a_thread_that_never_ends_does_not_hold_the_process(self):
        seconds, out = self.run_script(
            extra="threading.Thread(target=time.sleep, args=(60,)).start()",
            finish="pass  # main() returns; asyncio.run then waits for the zone trip, Python for the thread")
        self.assertLess(seconds, 8)
        self.assertIn("backstop", out)


class Heartbeat(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        lifecycle.gate = lifecycle.Gate()
        lifecycle.install()

    async def test_the_status_is_written_while_the_event_loop_is_held(self):
        logger = logging.getLogger("asyncio")   # its debug mode reports the held loop as slow: expected here
        self.addCleanup(logger.setLevel, logger.level)
        logger.setLevel(logging.ERROR)
        writes, alarms = [], []
        beat = lifecycle.Heartbeat(lambda: writes.append(time.monotonic()), period=0.1, tick=0.05,
                                   alarm=0.3, on_alarm=lambda lag, stack: alarms.append((lag, stack)))
        self.assertEqual(beat.lag(), 0.0)
        beat.start()
        try:
            await asyncio.sleep(0.15)
            self.assertLess(beat.lag(), 0.2)
            before = len(writes)
            held_by_a_long_call()
            self.assertGreaterEqual(len(writes) - before, 4, "writes went on while the loop was held")
            self.assertEqual(len(alarms), 1)
            self.assertGreaterEqual(alarms[0][0], 0.3)
            self.assertTrue(any("held_by_a_long_call" in line for line in alarms[0][1]), alarms[0][1])
            await asyncio.sleep(0.15)
            self.assertLess(beat.lag(), 0.2)
        finally:
            beat.stop()
        count = len(writes)
        await asyncio.sleep(0.25)
        self.assertEqual(len(writes), count, "no writes after stop")
        self.assertEqual(beat.lag(), 0.0)

    async def test_a_failed_write_does_not_end_the_heartbeat(self):
        calls = []

        def write():
            calls.append(1)
            raise OSError("disk full")

        beat = lifecycle.Heartbeat(write, period=0.05)
        beat.start()
        await asyncio.sleep(0.3)
        beat.stop()
        self.assertGreater(len(calls), 2)


def held_by_a_long_call():
    time.sleep(0.6)


class StopCodes(unittest.TestCase):
    def test_every_stop_reason_in_the_engine_has_a_code(self):
        with open(os.path.join(ENGINE, "engine.py"), encoding="utf-8") as f:
            source = f.read()
        reasons = re.findall(r'request_stop\(f?"([^"]+)"\)', source)
        reasons += re.findall(r'state\["stop"\] = f?"([^"]+)"', source)
        self.assertGreater(len(reasons), 10)
        unknown = [reason for reason in reasons if lifecycle.stop_code(reason) == "other"]
        self.assertEqual(unknown, [])

    def test_codes(self):
        cases = {
            "stop file": "requested",
            "the game closed": "game_closed",
            "the game closed during login; not starting it again": "game_closed_during_login",
            "the game closed too often; not starting it again": "closed_too_often",
            "the game client did not start": "client_not_started",
            "automatic login could not fill the login screen; log in by hand": "login_failed",
            "engine error: KeyError": "engine_error",
            "the engine's loops keep failing": "loops_failing",
            "membership wall: Colossus Boulevard": "membership_wall",
            "next objective needs the Spiral door, which the engine does not use itself": "spiral_door",
            lifecycle.ANOTHER_ENGINE: "another_engine",
            "something new": "other",
        }
        for reason, code in cases.items():
            self.assertEqual(lifecycle.stop_code(reason), code, reason)
            self.assertIn(code, lifecycle.STOP_CODE_VALUES)
        self.assertIsNone(lifecycle.stop_code(None))


class SingleInstance(unittest.IsolatedAsyncioTestCase):
    async def test_waits_for_the_last_engine_to_let_go(self):
        tries, waits = iter([None, None, "lock"]), []
        clock = iter(range(100))
        handle = await lifecycle.acquire_single_instance(lambda: next(tries), 25, waits.append,
                                                         sleep=lambda s: asyncio.sleep(0), clock=lambda: next(clock))
        self.assertEqual(handle, "lock")
        self.assertEqual(len(waits), 2)

    async def test_gives_up_after_the_wait(self):
        tries = []
        now = [0.0]

        async def sleep(seconds):
            now[0] += seconds

        handle = await lifecycle.acquire_single_instance(lambda: tries.append(1), 5, None, sleep=sleep, clock=lambda: now[0])
        self.assertIsNone(handle)
        self.assertEqual(len(tries), 6)


class OtherEngine(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.path = os.path.join(self.folder, "status.json")
        self.addCleanup(shutil.rmtree, self.folder)

    def write(self, body):
        with open(self.path, "w") as f:
            f.write(body if isinstance(body, str) else json.dumps(body))

    def test_cases(self):
        now = 1000.0
        self.assertFalse(lifecycle.other_engine_reporting(self.path, "mine", now))   # no file
        self.write({"phase": "running", "updated": now - 1, "runId": "theirs"})
        self.assertTrue(lifecycle.other_engine_reporting(self.path, "mine", now))
        self.assertFalse(lifecycle.other_engine_reporting(self.path, "theirs", now))   # our own
        self.write({"phase": "running", "updated": now - 1})   # an engine from before run ids
        self.assertTrue(lifecycle.other_engine_reporting(self.path, "mine", now))
        self.write({"phase": "running", "updated": now - 30, "runId": "theirs"})
        self.assertFalse(lifecycle.other_engine_reporting(self.path, "mine", now))   # gone quiet
        self.write({"phase": "stopped", "updated": now - 1, "runId": "theirs"})
        self.assertFalse(lifecycle.other_engine_reporting(self.path, "mine", now))
        self.write("{half writ")
        self.assertFalse(lifecycle.other_engine_reporting(self.path, "mine", now))
        self.assertFalse(lifecycle.other_engine_reporting(None, "mine", now))


SHA = "0123456789abcdef0123456789abcdef01234567"
OTHER = "fedcba9876543210fedcba9876543210fedcba98"


class Identity(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)

    def put(self, relative, text):
        path = os.path.join(self.root, *relative.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def test_build_json_first(self):
        self.put("build.json", json.dumps({"commit": SHA, "date": "2026-11-26T10:00:00Z", "dirty": False}))
        self.put(".git/HEAD", OTHER + "\n")
        self.assertEqual(lifecycle.build_commit(self.root), SHA)

    def test_checkout_branch(self):
        self.put(".git/HEAD", "ref: refs/heads/fix/engine-lifecycle\n")
        self.put(".git/refs/heads/fix/engine-lifecycle", SHA + "\n")
        self.assertEqual(lifecycle.build_commit(self.root), SHA)

    def test_packed_refs_and_detached_head(self):
        self.put(".git/HEAD", "ref: refs/heads/main\n")
        self.put(".git/packed-refs", f"# pack-refs with: peeled\n{OTHER} refs/heads/other\n{SHA} refs/heads/main\n")
        self.assertEqual(lifecycle.build_commit(self.root), SHA)
        self.put(".git/HEAD", OTHER)
        self.assertEqual(lifecycle.build_commit(self.root), OTHER)

    def test_worktree(self):
        common = os.path.join(self.root, "main-checkout", ".git")
        os.makedirs(os.path.join(common, "worktrees", "wt"))
        with open(os.path.join(common, "worktrees", "wt", "HEAD"), "w") as f:
            f.write("ref: refs/heads/feature\n")
        with open(os.path.join(common, "worktrees", "wt", "commondir"), "w") as f:
            f.write("../..\n")
        with open(os.path.join(common, "packed-refs"), "w") as f:
            f.write(f"{SHA} refs/heads/feature\n")
        self.put("wt/.git", "gitdir: " + os.path.join(common, "worktrees", "wt") + "\n")
        self.assertEqual(lifecycle.build_commit(os.path.join(self.root, "wt")), SHA)

    def test_nothing_known(self):
        self.assertIsNone(lifecycle.build_commit(self.root))
        self.put("build.json", "not json")
        self.assertIsNone(lifecycle.build_commit(self.root))

    def test_run_identity(self):
        self.put("build.json", json.dumps({"commit": SHA}))
        engine_dir = os.path.join(self.root, "Engine")
        found = lifecycle.run_identity({"WIZARDMODE_RUN_ID": "abc", "WIZARDMODE_HOST_PID": "4242"}, engine_dir)
        self.assertEqual(found, {"runId": "abc", "hostPid": 4242, "build": SHA})
        found = lifecycle.run_identity({"WIZARDMODE_HOST_PID": "not a pid"}, engine_dir)
        self.assertEqual(len(found["runId"]), 32)
        self.assertNotIn("hostPid", found)
        self.assertNotEqual(found["runId"], lifecycle.run_identity({}, engine_dir)["runId"])


class Detached(unittest.TestCase):
    class FakeSubprocess:
        DEVNULL = -3

        def __init__(self):
            self.calls = []
            self.Popen = self.record

        def record(self, *args, **kwargs):
            self.calls.append((args, kwargs))
            return "process"

    def test_the_game_is_started_detached(self):
        fake = self.FakeSubprocess()
        plain = fake.Popen

        def start_instance():   # wizwalker's: Popen(command, cwd=...)
            fake.Popen(r"C:\Game\Bin\WizardGraphicalClient.exe -L server 12000", cwd=r"C:\Game\Bin")

        lifecycle.call_detached(start_instance, fake)
        (args, kwargs), = fake.calls
        self.assertEqual(kwargs["cwd"], r"C:\Game\Bin")
        flags = lifecycle.DETACHED_PROCESS | lifecycle.CREATE_NEW_PROCESS_GROUP
        self.assertEqual(kwargs["creationflags"] & flags, flags)
        self.assertNotIn("stdout", kwargs)   # a handle list Wine may not support
        self.assertIs(fake.Popen, plain)

    def test_popen_is_put_back_after_a_failure(self):
        fake = self.FakeSubprocess()
        plain = fake.Popen

        def start_instance():
            raise OSError("not found")

        with self.assertRaises(OSError):
            lifecycle.call_detached(start_instance, fake)
        self.assertIs(fake.Popen, plain)


class Wiring(unittest.TestCase):
    """The engine and the adapter import the game, so they are read as source here."""

    def source(self, name):
        with open(os.path.join(ENGINE, name), encoding="utf-8") as f:
            return f.read()

    def test_every_action_wrapper_asks_the_gate(self):
        tree = ast.parse(self.source("mac_adapter.py"))
        wrappers = {"_send_key_recorded", "_teleport_recorded", "_click_recorded", "_goto_gated",
                    "_timed_send_key_gated", "_send_hotkey_gated"}
        found = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef) and node.name in wrappers:
                found[node.name] = "lifecycle.gate.check" in ast.unparse(node)
        self.assertEqual(found, {name: True for name in wrappers})

    def test_the_wrappers_are_installed(self):
        source = self.source("mac_adapter.py")
        for line in ("Client.send_key = _send_key_recorded", "Client.teleport = _teleport_recorded",
                     "_MouseHandler.click = _click_recorded", "Client.goto = _goto_gated",
                     "_wizwalker_utils.timed_send_key = _timed_send_key_gated",
                     "_wizwalker_utils.send_hotkey = _send_hotkey_gated"):
            self.assertIn(line, source)

    def test_tasks_that_travel_outlive_a_loop_restart_but_not_a_stop(self):
        source = self.source("engine.py")
        names = ast.literal_eval(re.search(r"^TRAVELLING_TASKS = (\(.*?\))$", source, re.M).group(1))
        for name in names:
            for created in re.findall(r'state\["%s"\] = (\w+\.\w+)\(' % name, source):
                self.assertEqual(created, "lifecycle.spawn", name)
            for call in re.findall(r'state\["%s"\] = lifecycle\.spawn\((.*?)\)\n' % name, source, re.S):
                self.assertIn("session_level=True", call, name)

    def test_the_old_halted_flag_is_gone(self):
        for name in os.listdir(ENGINE):
            if name.endswith(".py"):
                self.assertNotIn("halted[", self.source(name), name)

    def test_the_engine_opens_and_closes_the_gate(self):
        source = self.source("engine.py")
        for needed in ("lifecycle.install()", "lifecycle.gate.enforce()", "lifecycle.gate.open_session()",
                       "lifecycle.gate.close_session()", "lifecycle.gate.retire_loops()",
                       "lifecycle.spawn_generation(", "lifecycle.finish(", "lifecycle.arm_exit(",
                       "lifecycle.call_detached(utils.start_instance)", "HEARTBEAT.start()", "HEARTBEAT.stop()"):
            self.assertIn(needed, source)
        self.assertNotIn("utils.start_instance()", source)


FAKE_WINE = """#!/bin/sh
# Stands for Wine: reports what it was given, then starts a "game" that keeps stdout and
# stderr open for a while after the "interpreter" has exited.
echo "pid=$WIZARDMODE_HOST_PID args=$*"
read -r line && echo "stdin=$line"
(sleep 3; echo "game wrote late" >&2) &
echo "interpreter done"
"""


@unittest.skipUnless(shutil.which("mkfifo") and os.path.exists("/bin/sh"), "needs a POSIX shell")
class WineRun(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)
        wine = os.path.join(self.folder, "Game.app", "Contents", "SharedSupport", "wizard101", "Wizard101", "wine")
        os.makedirs(os.path.dirname(wine))
        with open(wine, "w") as f:
            f.write(FAKE_WINE)
        os.chmod(wine, 0o755)
        self.env = dict(os.environ, WIZARD101_APP=os.path.join(self.folder, "Game.app"),
                        DEIMOS_RUNTIME=os.path.join(self.folder, "runtime"), TMPDIR=self.folder)

    def run_engine(self, stdin=None, **env):
        log = os.path.join(self.folder, "engine.log")
        with open(log, "w") as out:
            started = time.monotonic()
            shell = subprocess.Popen(["/bin/sh", os.path.join(ROOT, "Tools", "DeimosRuntime", "wine-run.sh"), "Z:\\engine.py"],
                                     stdin=subprocess.PIPE, stdout=out, stderr=out, env=dict(self.env, **env))
            shell.communicate(stdin, timeout=10)
            seconds = time.monotonic() - started
        time.sleep(0.2)   # the cat that copies the output can finish just after the shell
        with open(log) as f:
            return shell.pid, seconds, f.read()

    def test_the_launcher_ends_with_the_interpreter_not_with_the_game(self):
        pid, seconds, out = self.run_engine(b"ignored\n")
        self.assertLess(seconds, 2, "the shell waited for the game")
        self.assertIn(f"pid={pid} args=--bottle wizard101", out)
        self.assertIn("interpreter done", out)
        self.assertNotIn("stdin=", out)   # without DEIMOS_STDIN=pass, stdin is /dev/null
        self.assertEqual([name for name in os.listdir(self.folder) if name.startswith("wizardmode-output")], [])

    def test_the_login_line_still_reaches_the_interpreter(self):
        _, seconds, out = self.run_engine(b"login-line\n", DEIMOS_STDIN="pass")
        self.assertLess(seconds, 2)
        self.assertIn("stdin=login-line", out)


if __name__ == "__main__":
    unittest.main()
