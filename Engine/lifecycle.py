"""The engine's lifecycle: which code may still move the wizard, every task the engine
starts, the status heartbeat, and a stop that really ends the process.

Why this exists (2026-11-26). Deimos's code catches everything, a task's cancellation
included, so a cancelled loop can carry on. Three things followed from that:
- after a stall, the loops were started again next to old ones that had not stopped, and
  two questing loops drove the wizard at once;
- after Stop, a zone trip kept teleporting (07:25Z: teleports 2 and 8 s after "closed");
- after the last status ("stopped"), asyncio.run waited for those tasks for good, so the
  process kept the single-instance lock, and the next Start exited with "another engine is
  already attached", which the app took for an unexpected stop.

The gate. Every set of loops gets a generation, and every task carries a scope (a context
variable, so a task a loop starts inherits it). An action (a key, a teleport, a click, a
walk) asks the gate first and is refused when its caller's generation is not the current
one, when its scope was retired, or when no session is open. A refusal waits before it
raises, longer each time, so a loop that swallows it cannot spin.

Nothing here imports the game: the module runs under the Deimos runtime and in the tests.
"""
import asyncio
import contextvars
import itertools
import json
import os
import sys
import threading
import time
import traceback
import uuid

# ------------------------------------------------------------------------------- the gate


class Refused(asyncio.CancelledError):
    """An action asked for by code that may no longer move the wizard.

    A cancellation on purpose: code that lets a cancellation through ends there, and the
    task counts as cancelled rather than failed."""


class Scope:
    """Where a task belongs: a session, a generation of loops (None for session-level
    work such as the watchdog), and the scope of the task that started it."""

    __slots__ = ("session", "generation", "parent", "name", "retired", "refusals")

    def __init__(self, session, generation, parent=None, name=""):
        self.session = session
        self.generation = generation
        self.parent = parent
        self.name = name
        self.retired = False
        self.refusals = 0

    def child(self, name=""):
        return Scope(self.session, self.generation, self, name)

    def active_in(self, gate) -> bool:
        if self.session != gate.session:
            return False
        if self.generation is not None and self.generation != gate.generation:
            return False
        node = self
        while node is not None:
            if node.retired:
                return False
            node = node.parent
        return True

    def path(self) -> str:
        names, node = [], self
        while node is not None:
            if node.name:
                names.append(node.name)
            node = node.parent
        return " < ".join(names)


_scope = contextvars.ContextVar("wizardmode_scope", default=None)


def current_scope():
    return _scope.get()


class Gate:
    # The first refusal waits this long; each further one for the same scope twice as long.
    REFUSAL_PAUSE = 0.5
    REFUSAL_PAUSE_MAX = 10.0

    def __init__(self):
        # Off until the engine turns it on: probes import the same adapter and open no session.
        self.enforcing = False
        self.session = None
        self.generation = None
        self.session_root = None
        self.refusals = 0
        self.recorder = None  # callback(what, who) for the flight recorder
        self._ids = itertools.count(1)

    def enforce(self):
        self.enforcing = True

    def open_session(self) -> Scope:
        """An attach to a game client begins. Sets the caller's scope to the session's root."""
        self.session = next(self._ids)
        self.generation = None
        self.session_root = Scope(self.session, None, name="session")
        _scope.set(self.session_root)
        return self.session_root

    def close_session(self):
        """Nothing that is still running may move the wizard any more."""
        self.session = None
        self.generation = None

    def retire_loops(self):
        """The current loops, and every task they started, may no longer act."""
        self.generation = next(self._ids)

    def new_generation(self) -> int:
        self.generation = next(self._ids)
        return self.generation

    def allows(self, scope=None) -> bool:
        if not self.enforcing:
            return True
        if self.session is None:
            return False
        scope = _scope.get() if scope is None else scope
        # Code outside every scope (started before any session) acts only while one is open.
        return scope is None or scope.active_in(self)

    async def check(self, what: str):
        """Return when the caller may act; otherwise wait a little and raise Refused."""
        if self.allows():
            return
        scope = _scope.get()
        self.refusals += 1
        count = 0
        if scope is not None:
            scope.refusals += 1
            count = scope.refusals
        recorder = self.recorder
        if recorder is not None:
            try:
                recorder(what, scope.path() if scope is not None else "")
            except Exception:  # noqa: BLE001
                pass
        await asyncio.sleep(min(self.REFUSAL_PAUSE * 2 ** max(count - 1, 0), self.REFUSAL_PAUSE_MAX))
        raise Refused(f"{what}: this code may no longer move the wizard")


gate = Gate()

# ------------------------------------------------------------------------------- tasks

_tasks = set()


class _Task(asyncio.Task):
    """A plain task, except that the event loop's set_name(None) after a factory keeps the
    task's own "Task-N" name rather than calling it "None" in the reports."""

    def set_name(self, value):
        if value is not None:
            super().set_name(value)


def _task_factory(loop, coro, **kwargs):
    """Every task the engine's event loop creates passes here: it is kept until it ends
    (a task nobody holds can be collected mid-run) and gets a scope of its own under the
    scope of the code that created it."""
    context = kwargs.pop("context", None)
    if context is None:
        context = contextvars.copy_context()
    parent = context.get(_scope)
    if parent is not None:
        context.run(_scope.set, parent.child())
    task = _Task(coro, loop=loop, context=context, **kwargs)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


def install(loop=None):
    (loop or asyncio.get_running_loop()).set_task_factory(_task_factory)


def scope_of(task):
    try:
        return task.get_context().get(_scope)
    except Exception:  # noqa: BLE001
        return None


def _named(task, name):
    if name:
        task.set_name(name)
        scope = scope_of(task)
        if scope is not None and not scope.name:
            scope.name = name
    return task


def spawn(coro, name=None, *, session_level=False):
    """Start a task. `session_level` puts it under the session rather than under the
    caller's loop, so a restart of the loops does not retire it (the Team Up wait, the
    side-quest hunt); the end of the session still does."""
    loop = asyncio.get_running_loop()
    if session_level and gate.session_root is not None:
        context = contextvars.copy_context()
        context.run(_scope.set, gate.session_root)
        return _named(loop.create_task(coro, context=context), name)
    return _named(loop.create_task(coro), name)


def spawn_generation(named_coros):
    """Start a new set of loops. Every older set, and all it started, may no longer act."""
    generation = gate.new_generation()
    tasks = []
    for name, coro in named_coros:
        root = Scope(gate.session, generation, gate.session_root, name=f"{name} #{generation}")
        context = contextvars.copy_context()
        context.run(_scope.set, root)
        tasks.append(_named(asyncio.get_running_loop().create_task(coro, context=context), name))
    return tasks


def retire(task):
    """This task, and every task it started, may no longer act."""
    scope = scope_of(task)
    if scope is not None:
        scope.retired = True


def retire_unfinished(tasks):
    """Retire those of `tasks` that are still running; returns them."""
    left = [task for task in tasks if task is not None and not task.done()]
    for task in left:
        retire(task)
    return left


def leftovers() -> list:
    """Tasks still running that may no longer act: retired ones, those of an older set of
    loops (a zone trip a replaced loop started included) and those of a closed session."""
    found = []
    for task in live_tasks():
        scope = scope_of(task)
        if scope is not None and not scope.active_in(gate):
            found.append(task)
    return found


def live_tasks(exclude=None) -> list:
    for _ in range(3):
        try:
            return [task for task in list(_tasks) if not task.done() and task is not exclude]
        except RuntimeError:  # the set changed under a reader on another thread
            continue
    return []


def describe(tasks, frames=6) -> list:
    """One line per task: its name and where it is waiting."""
    lines = []
    for task in tasks:
        where = ""
        try:
            stack = task.get_stack(limit=frames)
            where = " <- ".join(f"{os.path.basename(f.f_code.co_filename)}:{f.f_lineno} {f.f_code.co_name}"
                                for f in reversed(stack))
        except Exception:  # noqa: BLE001
            pass
        lines.append(f"{task.get_name()}: {where}"[:300])
    return lines


# ------------------------------------------------------------------------------- the end


EXIT_PATIENCE_SECONDS = 5.0   # for tasks still running after the last status
EXIT_DEADLINE_SECONDS = 12.0  # from the last status to the end of the process, whatever happens


async def finish(report, patience=EXIT_PATIENCE_SECONDS, exit_now=os._exit):
    """Called last in main(), after the last status. Every task still running is cancelled;
    if any is left after `patience`, `report(lines)` and the process ends here."""
    left = live_tasks(exclude=asyncio.current_task())
    for task in left:
        task.cancel()
    if not left:
        return
    _, pending = await asyncio.wait(left, timeout=patience)
    if not pending:
        return
    try:
        report(describe(pending))
    finally:
        _flush()
        exit_now(0)


def arm_exit(report, seconds=EXIT_DEADLINE_SECONDS, exit_now=os._exit):
    """A backstop on its own thread: if the process still exists `seconds` from now (a task
    that blocks the event loop, a thread that never ends, an executor that hangs), report
    what is left and end it. A daemon thread, so a process that ends earlier is not held."""
    def run():
        time.sleep(seconds)
        try:
            report(describe(live_tasks()) or ["no task left; something outside the event loop held the process"])
        except Exception:  # noqa: BLE001
            pass
        finally:
            _flush()
            exit_now(0)

    thread = threading.Thread(target=run, name="exit deadline", daemon=True)
    thread.start()
    return thread


def _flush():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------------------- heartbeat


# Held while the status file is written: the heartbeat thread and the event loop both write it.
STATUS_LOCK = threading.Lock()


class Heartbeat:
    """Rewrites the status on its own thread, so an engine whose event loop is held by a
    long call still reads as there. `lag()` says how long the event loop has not run,
    which tells "busy" from "gone" (an engine that is gone writes nothing at all)."""

    def __init__(self, write, period=2.0, tick=0.5, alarm=30.0, on_alarm=None, clock=time.monotonic):
        self.write = write
        self.period = period
        self.tick = tick
        self.alarm = alarm
        self.on_alarm = on_alarm
        self.clock = clock
        self.last_tick = clock()
        self._stop = threading.Event()
        self._thread = None
        self._ticker = None
        self._alarmed = False
        self._loop_thread = threading.get_ident()

    async def _ticks(self):
        while True:
            self.last_tick = self.clock()
            await asyncio.sleep(self.tick)

    def lag(self) -> float:
        if self._ticker is None or self._ticker.done():
            return 0.0  # not started (or stopped): there is no loop time to measure
        return round(max(0.0, self.clock() - self.last_tick - self.tick), 1)

    def start(self):
        self.last_tick = self.clock()
        self._loop_thread = threading.get_ident()
        self._stop.clear()
        self._ticker = spawn(self._ticks(), name="heartbeat tick")
        self._thread = threading.Thread(target=self._run, name="status heartbeat", daemon=True)
        self._thread.start()

    def _run(self):
        while not self._stop.wait(self.period):
            lag = self.lag()
            if lag >= self.alarm and not self._alarmed:
                self._alarmed = True
                if self.on_alarm is not None:
                    try:
                        self.on_alarm(lag, self.loop_stack())
                    except Exception:  # noqa: BLE001
                        pass
            elif lag < self.alarm:
                self._alarmed = False
            try:
                self.write()
            except Exception:  # noqa: BLE001
                pass  # a failed write must not end the heartbeat

    def loop_stack(self, limit=12) -> list:
        """Where the event loop's thread is right now (what is holding it)."""
        frame = sys._current_frames().get(self._loop_thread)
        if frame is None:
            return []
        return [line.rstrip() for line in traceback.format_stack(frame, limit=limit)]

    def stop(self):
        self._stop.set()
        if self._ticker is not None:
            self._ticker.cancel()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=self.period + 1)


# ------------------------------------------------------------------------------- who and what


def run_identity(environ, engine_dir) -> dict:
    """Fields that name this run in the status: a run id (the app's, or a new one), the Mac
    process the app started (WIZARDMODE_HOST_PID from wine-run.sh; the engine's own pid is a
    Wine one), and the build's commit."""
    found = {"runId": (environ.get("WIZARDMODE_RUN_ID") or "").strip() or uuid.uuid4().hex}
    try:
        found["hostPid"] = int(environ.get("WIZARDMODE_HOST_PID", ""))
    except ValueError:
        pass
    commit = build_commit(os.path.dirname(os.path.abspath(engine_dir)))
    if commit:
        found["build"] = commit
    return found


def build_commit(root):
    """The commit this engine was built from: build.json next to Engine/ (written by
    scripts/build-app.sh), else the checkout's own .git. None when neither says."""
    try:
        with open(os.path.join(root, "build.json"), encoding="utf-8") as f:
            commit = str(json.load(f).get("commit") or "").strip()
        if commit:
            return commit
    except (OSError, ValueError, AttributeError):
        pass
    return _git_commit(root)


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return None


def _git_commit(root):
    git = os.path.join(root, ".git")
    common = git
    if os.path.isfile(git):  # a worktree: "gitdir: <path>"
        pointer = _read(git) or ""
        if not pointer.startswith("gitdir:"):
            return None
        git = pointer[len("gitdir:"):].strip()
        if not os.path.isabs(git):
            git = os.path.normpath(os.path.join(root, git))
        common = _read(os.path.join(git, "commondir"))
        common = os.path.normpath(os.path.join(git, common)) if common else git
    head = _read(os.path.join(git, "HEAD"))
    if not head:
        return None
    if not head.startswith("ref:"):
        return head if _is_sha(head) else None
    ref = head[len("ref:"):].strip()
    for base in (git, common):
        value = _read(os.path.join(base, *ref.split("/")))
        if value and _is_sha(value):
            return value
    packed = _read(os.path.join(common, "packed-refs")) or ""
    for line in packed.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == ref and _is_sha(parts[0]):
            return parts[0]
    return None


def _is_sha(text):
    return len(text) in (40, 64) and all(c in "0123456789abcdef" for c in text.lower())


# Stop reasons as codes both sides share. The engine's reasons are English for people; the
# app decides with the code (EngineRestartPolicy matched English fragments).
STOP_CODES = (
    ("stop file", "requested"),
    ("time limit", "time_limit"),
    ("objective changed", "objective_changed"),
    ("membership wall", "membership_wall"),
    ("spiral door", "spiral_door"),
    ("automatic login", "login_failed"),
    ("did not start", "client_not_started"),
    ("closed during login", "game_closed_during_login"),
    ("closed too often", "closed_too_often"),
    ("the game closed", "game_closed"),
    ("loops keep failing", "loops_failing"),
    ("engine error", "engine_error"),
    ("another engine", "another_engine"),
)
STOP_CODE_VALUES = tuple(code for _, code in STOP_CODES) + ("other",)


def stop_code(reason):
    if not reason:
        return None
    text = str(reason).lower()
    for fragment, code in STOP_CODES:
        if fragment in text:
            return code
    return "other"


ANOTHER_ENGINE = "another engine is already attached to the game"


def other_engine_reporting(status_path, run_id, now=None, tolerance=6.0) -> bool:
    """True when the status file belongs to another engine that is still writing it, so
    this one must leave it alone (the app reads that engine's state from it)."""
    if not status_path:
        return False
    try:
        with open(status_path, encoding="utf-8") as f:
            body = json.load(f)
    except (OSError, ValueError):
        return False
    if not isinstance(body, dict) or body.get("runId") == run_id:
        return False
    try:
        fresh = (time.time() if now is None else now) - float(body.get("updated", 0)) < tolerance
    except (TypeError, ValueError):
        return False
    return fresh and body.get("phase") != "stopped"


async def acquire_single_instance(try_once, wait_seconds, on_wait=None, sleep=asyncio.sleep, clock=time.monotonic):
    """The previous engine can still be ending (its last status written, its process not
    yet gone) when Start is pressed again. Rather than exit at once with "another engine",
    wait for its lock for up to `wait_seconds`. Returns the lock's handle, or None."""
    started = clock()
    while True:
        handle = try_once()
        if handle is not None:
            return handle
        waited = clock() - started
        if waited >= wait_seconds:
            return None
        if on_wait is not None:
            on_wait(waited)
        await sleep(1)


# Windows process creation flags.
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200


def call_detached(start, subprocess_module=None):
    """Run `start` (wizwalker's start_instance) with every process it starts detached from
    the engine: no console and a process group of its own, which Wine turns into a session
    of its own with stdin and stdout on /dev/null. Started plainly, the game shared the
    engine's output pipe, so the launcher shell stayed for as long as the game ran and the
    app saw a running engine after Stop. (Wine passes its own stderr to every process it
    starts whatever the flags say; wine-run.sh no longer waits on that pipe.) No standard
    handles are passed: Python would then need a handle list, which Wine may not support."""
    if subprocess_module is None:
        import subprocess as subprocess_module
    plain = subprocess_module.Popen

    def detached(*args, **kwargs):
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        return plain(*args, **kwargs)

    subprocess_module.Popen = detached
    try:
        return start()
    finally:
        subprocess_module.Popen = plain
