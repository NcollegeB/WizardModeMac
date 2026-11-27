"""Engine/engine.py and Engine/mac_adapter.py, loaded offline for tests.

    import fakes

    class MyTest(fakes.EngineTestCase):
        def test_something(self):
            engine = self.engine          # the real engine module
            client = self.client()        # a stand-in wizwalker Client (no game behind it)

The engine is imported once per test process, with stand-ins (standins.py) for wizwalker, Deimos's
`src`, loguru and thefuzz, and with its own copies of the Engine modules it imports (lifecycle,
travel, ...). Outside an EngineTestCase test none of that is in sys.modules, so the other test
files, the combat tests with the real pinned Deimos sources among them, see what they saw before.

Importing the engine starts nothing: it reads its default arguments, with its run files in a new
temporary folder (engine.parse_arguments), and engine.run() is never called.
"""
import asyncio
import atexit
import contextlib
import ctypes
import io
import json
import os
import shutil
import sys
import unittest
from unittest import mock

from . import standins
from .standins import CALLS, XYZ, calls  # noqa: F401  (for the tests)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
ENGINE_DIR = os.path.join(ROOT, "Engine")
ENGINE_FILE = os.path.join(ENGINE_DIR, "engine.py")
ENGINE_MODULES = {name[:-3] for name in os.listdir(ENGINE_DIR) if name.endswith(".py")}

_ABSENT = object()
_overlay = {}      # module name -> module: the stand-ins and the engine's own copies
_loaded = {}


def _ours(name) -> bool:
    return standins.is_standin_name(name) or name.split(".")[0] in ENGINE_MODULES


@contextlib.contextmanager
def active():
    """The stand-ins and the engine's modules in sys.modules, and Windows' ctypes names, for
    the duration. Whatever was there before (the real wizwalker, another copy of an Engine
    module) is put back afterwards."""
    saved_modules = {name: module for name, module in sys.modules.items() if _ours(name)}
    for name in saved_modules:
        del sys.modules[name]
    sys.modules.update(_overlay)
    sys.meta_path.insert(0, standins.FINDER)
    added_path = ENGINE_DIR not in sys.path
    if added_path:
        sys.path.insert(0, ENGINE_DIR)
    saved_path = list(sys.path)
    saved_ctypes = {name: getattr(ctypes, name, _ABSENT) for name in ("windll", "WinDLL", "WINFUNCTYPE")}
    for name, value in standins.windows_ctypes().items():
        if saved_ctypes[name] is _ABSENT:
            setattr(ctypes, name, value)
    try:
        yield
    finally:
        for name, module in list(sys.modules.items()):
            if _ours(name):
                _overlay[name] = module   # a module imported meanwhile stays the engine's
                del sys.modules[name]
        sys.modules.update(saved_modules)
        with contextlib.suppress(ValueError):
            sys.meta_path.remove(standins.FINDER)
        sys.path[:] = saved_path   # the engine's bootstrap adds the Deimos folders
        if added_path:
            with contextlib.suppress(ValueError):
                sys.path.remove(ENGINE_DIR)
        for name, value in saved_ctypes.items():
            if value is _ABSENT:
                with contextlib.suppress(AttributeError):
                    delattr(ctypes, name)


def load_engine():
    """The engine module, imported once. Fails if the import starts the engine."""
    if "engine" not in _loaded:
        with active(), mock.patch("asyncio.run", side_effect=AssertionError("importing the engine started it")), \
                contextlib.redirect_stdout(io.StringIO()):
            import engine  # noqa: F401   (a fresh copy of every Engine module comes with it)
            _loaded["engine"] = sys.modules["engine"]
        _loaded["initial"] = {name: dict(getattr(_loaded["engine"], name)) for name in ("state", "flags", "settings")}
    return _loaded["engine"]


def run_folder(engine):
    """The temporary folder the imported engine writes its run files into."""
    return os.path.dirname(os.path.abspath(engine.args.events))


def _remove_run_folder():
    engine = _loaded.get("engine")
    if engine is not None:
        with contextlib.suppress(Exception):
            engine.EVENTS.close()
        folder = run_folder(engine)
        if os.path.basename(folder).startswith("wizardmode-engine-"):
            shutil.rmtree(folder, ignore_errors=True)


atexit.register(_remove_run_folder)


class EngineTestCase(unittest.TestCase):
    """Each test runs with the stand-ins in place, a gate of its own, the engine's switches,
    settings, state and holds as they were at import, and its printed events captured."""

    @classmethod
    def setUpClass(cls):
        cls.engine = load_engine()
        cls.mac_adapter = cls.engine.mac_adapter
        cls.lifecycle = cls.engine.lifecycle

    def setUp(self):
        context = active()
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        engine = self.engine
        for name, values in _loaded["initial"].items():
            current = getattr(engine, name)
            current.clear()
            current.update(values)
        holds = engine.holds.Holds(on_change=lambda: engine.apply_questing())
        gate = self.lifecycle.Gate()
        gate.recorder = self.lifecycle.gate.recorder
        for target, name, value in ((engine, "quest_holds", holds), (self.lifecycle, "gate", gate),
                                    (engine, "status_fields", {})):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.printed = io.StringIO()
        redirect = contextlib.redirect_stdout(self.printed)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        CALLS.clear()
        self._events_from = os.path.getsize(engine.args.events)

    def client(self, **attributes):
        """A stand-in game client: wizwalker's Client with the engine's wrappers on it. Its
        reads return None and its actions are recorded in fakes.CALLS. Set what a test needs."""
        client = sys.modules["wizwalker.client"].Client()
        for name, value in attributes.items():
            setattr(client, name, value)
        return client

    def events(self, kind=None):
        """The events the engine wrote during this test (events.jsonl), oldest first."""
        with open(self.engine.args.events, encoding="utf-8") as f:
            f.seek(self._events_from)
            lines = [json.loads(line) for line in f if line.strip()]
        return [e for e in lines if kind is None or e.get("kind") == kind]

    def run_async(self, coro, timeout=20):
        """Run a coroutine on a new event loop with the engine's task tracking installed."""
        async def wrapped():
            self.lifecycle.install()
            return await asyncio.wait_for(coro, timeout)
        return asyncio.run(wrapped())
