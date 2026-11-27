"""Stand-ins for the modules the engine imports from the game side: wizwalker, Deimos's `src`,
and the packages only the engine's runtime ships (loguru, thefuzz, pymem).

They make Engine/engine.py and Engine/mac_adapter.py load and run offline. They do not pretend
to be a game: nothing here has zones, positions or duels. A name the engine imports is made on
first use, by these rules:

- a module listed in MODULES is a module;
- a name in DEFINED is the object given there (XYZ, the enums, sync helpers, ...);
- in `src.paths`, a window path (a list of window names);
- in `wizwalker.errors`, an exception class;
- a capitalised name is a class whose missing attributes are made the same way;
- anything else is an async function that records its call in CALLS and returns None.

test_engine_standins.py checks every name the engine imports against the pinned Deimos sources
when they are present (CI fetches them), kind by kind, so the stand-ins cannot drift.
"""
import ctypes
import difflib
import importlib
import importlib.abc
import importlib.machinery
import itertools
import math
import types
from unittest import mock

ROOTS = ("wizwalker", "src", "thefuzz", "loguru", "pymem")

# Modules (not functions or classes) the engine reaches through `from package import name`.
MODULES = {
    "wizwalker", "wizwalker.client", "wizwalker.combat", "wizwalker.combat.card", "wizwalker.combat.handler",
    "wizwalker.constants", "wizwalker.errors", "wizwalker.extensions", "wizwalker.extensions.scripting",
    "wizwalker.extensions.scripting.deck_builder", "wizwalker.extensions.wizsprinter",
    "wizwalker.extensions.wizsprinter.combat_backends",
    "wizwalker.extensions.wizsprinter.combat_backends.combat_config_parser",
    "wizwalker.extensions.wizsprinter.sprinty_combat", "wizwalker.extensions.wizsprinter.wiz_navigator",
    "wizwalker.memory", "wizwalker.memory.hooks", "wizwalker.memory.memory_object", "wizwalker.memory.memory_objects",
    "wizwalker.memory.memory_objects.combat_participant", "wizwalker.memory.memory_objects.core_object",
    "wizwalker.memory.memory_objects.enums", "wizwalker.memory.memory_objects.spell",
    "wizwalker.memory.memory_objects.spell_effect", "wizwalker.memory.memory_objects.window",
    "wizwalker.memory.memory_reader", "wizwalker.mouse_handler", "wizwalker.utils",
    "src", "src.config_combat", "src.paths", "src.questing", "src.sprinty_client", "src.teleport_math", "src.utils",
    "thefuzz", "thefuzz.fuzz", "loguru", "pymem", "pymem.process",
}


class Call:
    """One call of a stand-in: `name` is "Owner.method" or "module.function"."""

    __slots__ = ("name", "args", "kwargs")

    def __init__(self, name, args, kwargs):
        self.name, self.args, self.kwargs = name, args, kwargs

    def __repr__(self):
        return f"Call({self.name}, {self.args!r}, {self.kwargs!r})"


CALLS = []   # every call of a made-up stand-in, oldest first; tests clear it


def calls(name):
    """The recorded calls of one stand-in."""
    return [call for call in CALLS if call.name == name]


def _async(name):
    async def standin(*args, **kwargs):
        CALLS.append(Call(name, args, kwargs))
        return None
    standin.__name__ = standin.__qualname__ = name.rsplit(".", 1)[-1]
    standin.standin = name
    return standin


def _sync(name, result=None):
    def standin(*args, **kwargs):
        CALLS.append(Call(name, args, kwargs))
        return result
    standin.__name__ = standin.__qualname__ = name.rsplit(".", 1)[-1]
    standin.standin = name
    return standin


# ------------------------------------------------------------------------------ classes


class _LenientType(type):
    """A stand-in class: an attribute it lacks is made on first use (see _make)."""

    def __getattr__(cls, name):
        if name.startswith("__"):
            raise AttributeError(name)
        value = _make_member(f"{cls.__module__}.{cls.__qualname__}", name)
        setattr(cls, name, value)
        return value


class StandIn(metaclass=_LenientType):
    """Instances take any arguments. A method they lack is the class's made-up one, bound."""

    def __init__(self, *args, **kwargs):
        self.init_args, self.init_kwargs = args, kwargs

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        value = getattr(type(self), name)
        return value.__get__(self, type(self)) if hasattr(value, "__get__") else value


def _make_member(owner, name):
    if name[:1].isupper():
        return _class(f"{owner}.{name}", name)
    return _async(f"{owner.rsplit('.', 1)[-1]}.{name}")


def _class(qualified, name, bases=(StandIn,)):
    module, _, _ = qualified.rpartition(".")
    return _LenientType(name, bases, {"__module__": module, "__qualname__": name})


class _Member(int):
    """An enum member: an int (flags combine) with a name."""

    def __new__(cls, owner, name, value):
        member = int.__new__(cls, value)
        member.owner, member.name, member.value = owner, name, value
        return member

    def __repr__(self):
        return f"{self.owner}.{self.name}"

    __str__ = __repr__
    __hash__ = int.__hash__


class _LenientEnum(type):
    """An enum whose members are made on first use, each with its own bit."""

    def __getattr__(cls, name):
        if name.startswith("__"):
            raise AttributeError(name)
        member = _Member(cls.__name__, name, 1 << len(cls._members))
        cls._members.append(member)
        setattr(cls, name, member)
        return member

    def __getitem__(cls, name):
        return getattr(cls, name)

    def __iter__(cls):
        return iter(list(cls._members))


def _enum(name):
    return _LenientEnum(name, (), {"_members": []})


class XYZ:
    """wizwalker's point: `a - b` and `a.distance(b)` are the distance on the ground (x and y)."""

    def __init__(self, x: float, y: float, z: float):
        self.x, self.y, self.z = x, y, z

    def __sub__(self, other):
        return self.distance(other)

    def __iter__(self):
        return iter((self.x, self.y, self.z))

    def __repr__(self):
        return f"<XYZ ({self.x}, {self.y}, {self.z})>"

    __str__ = __repr__

    def distance(self, other):
        if not isinstance(other, type(self)):
            raise ValueError(f"Can only calculate distance between instances of {type(self)} not {type(other)}")
        return math.dist((self.x, self.y), (other.x, other.y))


class _Logger:
    """loguru's logger: every message is kept in `records` and nothing is printed."""

    def __init__(self):
        self.records = []
        self._ids = itertools.count(1)

    def _log(self, level, message, *args, **kwargs):
        self.records.append((level, str(message)))

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda message="", *args, **kwargs: self._log(name.upper(), message)

    def add(self, *args, **kwargs):
        return next(self._ids)

    def remove(self, *args, **kwargs):
        return None

    def opt(self, *args, **kwargs):
        return self

    def bind(self, *args, **kwargs):
        return self


def _ratio(a, b):
    return round(100 * difflib.SequenceMatcher(None, a, b).ratio())


def _token_sort_ratio(a, b):
    return _ratio(" ".join(sorted(str(a).split())), " ".join(sorted(str(b).split())))


class _WizWalkerError(Exception):
    """wizwalker's base error."""


# Names whose stand-in must be what the real one is: a class with behaviour, an enum, a value,
# or a plain (not async) function.
_COMBAT = "wizwalker.extensions.wizsprinter"
DEFINED = {
    "wizwalker": {"XYZ": XYZ, "Keycode": _enum("Keycode"), "WizWalkerError": _WizWalkerError},
    "wizwalker.utils": {"XYZ": XYZ, **{name: _sync(f"utils.{name}") for name in (
        "start_instance", "get_wiz_install", "get_all_wizard_handles", "_send_keydown", "_send_keyup")}},
    "wizwalker.constants": {"Primitive": _enum("Primitive")},
    "wizwalker.memory.memory_objects.enums": {"WindowFlags": _enum("WindowFlags"),
                                              "SpellEffects": _enum("SpellEffects"),
                                              "EffectTarget": _enum("EffectTarget")},
    "wizwalker.errors": {"WizWalkerError": _WizWalkerError},
    f"{_COMBAT}.combat_backends.combat_config_parser": {"SpellType": _enum("SpellType"),
                                                         "TargetType": _enum("TargetType")},
    # Groups of the enums above that the combat code tests membership in.
    f"{_COMBAT}.sprinty_combat": {name: () for name in (
        "ally_targets", "aoe_targets", "enemy_targets", "charm_effects", "damage_effects", "heal_effects",
        "ward_effects")},
    "src.config_combat": {"default_config": ""},
    "src.teleport_math": {"parse_nav_data": _sync("teleport_math.parse_nav_data")},
    "src.utils": {"override_wiz_install_using_handle": _sync("utils.override_wiz_install_using_handle")},
    "thefuzz.fuzz": {"ratio": _ratio, "partial_ratio": _ratio, "token_sort_ratio": _token_sort_ratio,
                     "token_set_ratio": _token_sort_ratio, "WRatio": _ratio},
    "loguru": {"logger": _Logger()},
}
# One Primitive for every module that exports it, as in wizwalker.
DEFINED["wizwalker"]["Primitive"] = DEFINED["wizwalker.constants"]["Primitive"]
DEFINED["wizwalker.memory.memory_object"] = {"Primitive": DEFINED["wizwalker.constants"]["Primitive"]}


def _make(module, name):
    full = f"{module}.{name}"
    if full in MODULES:
        return importlib.import_module(full)
    defined = DEFINED.get(module, {})
    if name in defined:
        return defined[name]
    if module == "src.paths":
        return ["WorldView", name]
    if module == "wizwalker.errors" or name.endswith("Error"):
        return _class(full, name, (_WizWalkerError,))
    if name[:1].isupper():
        return _class(full, name)
    return _async(full)


class StandInModule(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        value = _make(self.__name__, name)
        setattr(self, name, value)
        return value


def is_standin_name(name) -> bool:
    return any(name == root or name.startswith(root + ".") for root in ROOTS)


class Finder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Answers every import under ROOTS with a stand-in module, before the real ones are looked for."""

    def find_spec(self, name, path, target=None):
        if is_standin_name(name):
            return importlib.machinery.ModuleSpec(name, self, is_package=True)
        return None

    def create_module(self, spec):
        return StandInModule(spec.name)

    def exec_module(self, module):
        module.__doc__ = f"Stand-in for {module.__name__} (Tests/EngineTests/fakes)."
        for name, value in DEFINED.get(module.__name__, {}).items():
            setattr(module, name, value)


FINDER = Finder()


def windows_ctypes():
    """What the engine takes from ctypes on Windows. Calls return 0: no key is down, no window."""
    windll = mock.MagicMock(name="windll")
    windll.user32.GetAsyncKeyState.return_value = 0
    windll.user32.IsWindow.return_value = 0
    return {"windll": windll, "WinDLL": mock.MagicMock(name="WinDLL"), "WINFUNCTYPE": ctypes.CFUNCTYPE}


__all__ = ["CALLS", "Call", "DEFINED", "FINDER", "MODULES", "ROOTS", "StandIn", "XYZ", "calls", "is_standin_name",
           "windows_ctypes"]
