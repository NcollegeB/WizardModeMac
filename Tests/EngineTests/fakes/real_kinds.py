"""What each name is in the pinned Deimos sources. Run by test_engine_standins.py in a process
of its own (the real wizwalker must not meet the stand-ins):

    DEIMOS_SRC=<sources> python -I real_kinds.py < [[module, [attribute, ...]], ...]

prints {"module:attr.attr": kind} with kind one of module, class, async, function, value, or
"missing: <why>". Packages the sources need that are not installed here (the Windows ones,
pymem, ...) are stood in for by mocks; wizwalker and src themselves never are.
"""
import ctypes
import importlib
import importlib.abc
import importlib.machinery
import inspect
import json
import os
import sys
import types
from unittest import mock

CHECKED = ("wizwalker", "src")


class _Missing(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Last on the path: a mock for any other package that cannot be found."""

    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in CHECKED:
            return None
        return importlib.machinery.ModuleSpec(name, self, is_package=True)

    def create_module(self, spec):
        module = mock.MagicMock(name=spec.name)
        module.__path__, module.__spec__ = [], spec
        return module

    def exec_module(self, module):
        pass


def kind(value) -> str:
    if isinstance(value, types.ModuleType):
        return "module"
    if isinstance(value, type):
        return "class"
    if inspect.iscoroutinefunction(value):
        return "async"
    if callable(value):
        return "function"
    return "value"


def main():
    src = os.environ["DEIMOS_SRC"]
    sys.meta_path.append(_Missing())
    for name in ("windll", "WinDLL", "oledll", "OleDLL"):
        setattr(ctypes, name, mock.MagicMock(name=name))
    ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE
    sys.path[:0] = [os.path.join(src, "libs", "wizwalker"), src]
    import wizwalker.extensions
    wizwalker.extensions.__path__.insert(0, os.path.join(src, "libs", "wizsprinter", "wizwalker", "extensions"))
    out = {}
    for module, path in json.load(sys.stdin):
        key = module + ":" + ".".join(path)
        try:
            value = importlib.import_module(module)
            for part in path:
                if isinstance(value, types.ModuleType) and not hasattr(value, part):
                    importlib.import_module(f"{value.__name__}.{part}")   # a submodule not imported yet
                value = getattr(value, part)
            out[key] = kind(value)
        except Exception as exc:  # noqa: BLE001
            out[key] = f"missing: {type(exc).__name__}: {str(exc)[:200]}"
    print(json.dumps(out))


if __name__ == "__main__":
    main()
