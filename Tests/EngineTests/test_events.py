"""Every event the engine logs goes through engine.emit(kind, **data), where `kind` is the event's
name.

2026-11-26, live check of the one window policy: the window events passed kind=... as a field too,
so each call raised TypeError ("got multiple values for argument 'kind'") right after the press.
Nothing was logged, and the code after it never ran (refusing the other world after the Spiral
map was closed). The screen watchdog's events had the same fault. The tests had missed it because
their stand-in emit was `lambda k, **d`, which takes a kind= field.

engine.py cannot be imported offline (it needs wizwalker and Deimos), so the real emit is taken
from its source, and every emit call in the engine's modules is made with it.
"""
import ast
import glob
import io
import json
import os
import time
import unittest

ENGINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine")


def real_emit(out):
    """engine.emit, compiled from engine.py, writing its event lines to `out`."""
    with open(os.path.join(ENGINE, "engine.py"), encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "emit")
    namespace = {"time": time, "json": json, "EVENTS": out, "print": lambda *a, **k: None}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "engine.py", "exec"), namespace)
    return namespace["emit"]


def emit_calls():
    """(where, event name, number of positional arguments, field names) for each emit(...) call."""
    for path in sorted(glob.glob(os.path.join(ENGINE, "*.py"))):
        with open(path, encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "emit":
                first = node.args[0] if node.args else None
                name = first.value if isinstance(first, ast.Constant) and isinstance(first.value, str) else "event"
                fields = [k.arg for k in node.keywords if k.arg]  # a **splat adds fields chosen at run time
                yield f"{os.path.basename(path)}:{node.lineno}", name, len(node.args), fields


class EveryEmitCall(unittest.TestCase):
    def test_there_are_calls_to_check(self):
        names = {name for _, name, _, _ in emit_calls()}
        for name in ("window_closed", "window_left_alone", "window_unknown", "screen_popup_closed"):
            self.assertIn(name, names)

    def test_each_call_writes_its_event(self):
        out = io.StringIO()
        emit = real_emit(out)
        for where, name, positional, fields in emit_calls():
            with self.subTest(where=where, event=name):
                emit(name, *(["x"] * (positional - 1)), **{field: field for field in fields})
                record = json.loads(out.getvalue().splitlines()[-1])
                self.assertEqual(record["kind"], name)
                for field in fields:
                    if field != "t":
                        self.assertEqual(record[field], field)

    def test_every_close_names_its_rule(self):
        # The one window policy: every close is logged with the rule that fired.
        for where, name, _, fields in emit_calls():
            if name == "window_closed":
                with self.subTest(where=where):
                    self.assertIn("rule", fields)
                    self.assertIn("by", fields)


if __name__ == "__main__":
    unittest.main()
