"""The stand-ins in fakes/ against what the engine really uses from wizwalker and Deimos.

Every name an Engine module imports from wizwalker or Deimos's `src`, and every attribute it reads
from one of them (`utils.start_instance`, `Client.teleport`), must exist in the pinned Deimos
sources and be the same kind of thing there as its stand-in: a module, a class, an async
function, a plain function or a value. A test that awaits a stand-in the engine calls plainly,
or the reverse, would prove nothing. The comparison needs the pinned sources (.build/deimos-src
from prepare.sh, or DEIMOS_SRC) with loguru and lark; GitHub's check fetches them.
"""
import ast
import importlib
import importlib.util
import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fakes  # noqa: E402
from fakes import real_kinds  # noqa: E402

CHECKED = real_kinds.CHECKED


def find_deimos_src():
    for candidate in (os.environ.get("DEIMOS_SRC"), os.path.join(fakes.ROOT, ".build", "deimos-src")):
        if candidate and os.path.isdir(os.path.join(candidate, "libs", "wizwalker")):
            return candidate
    return None


def references() -> dict:
    """{(module, (attribute, ...)): "file:line"} for every name the Engine modules take from
    wizwalker or src: what they import, and what they read from what they imported."""
    found = {}
    for name in sorted(os.listdir(fakes.ENGINE_DIR)):
        if not name.endswith(".py"):
            continue
        with open(os.path.join(fakes.ENGINE_DIR, name), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        aliases, first_set, bound = {}, {}, set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module \
                    and node.module.split(".")[0] in CHECKED:
                for alias in node.names:
                    ref = (node.module, (alias.name,))
                    found.setdefault(ref, f"{name}:{node.lineno}")
                    aliases[alias.asname or alias.name] = ref
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in CHECKED:
                        found.setdefault((alias.name, ()), f"{name}:{node.lineno}")
                        if alias.asname:
                            aliases[alias.asname] = (alias.name, ())
            elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store) and isinstance(node.value, ast.Name):
                # Set by the engine itself (mac_adapter's patches): a read after this is of the patch.
                spot = (node.value.id, node.attr)
                first_set[spot] = min(first_set.get(spot, node.lineno), node.lineno)
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                bound.add(node.id)
            elif isinstance(node, ast.arg):
                bound.add(node.arg)
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load) and isinstance(node.value, ast.Name):
                alias = node.value.id
                # A name the file also assigns (a loop variable called `window`) may be something else.
                if alias in aliases and alias not in bound and not node.attr.startswith("__") \
                        and node.lineno < first_set.get((alias, node.attr), node.lineno + 1):
                    module, path = aliases[alias]
                    found.setdefault((module, path + (node.attr,)), f"{name}:{node.lineno}")
    return found


def key(module, path) -> str:
    return module + ":" + ".".join(path)


def standin_kinds(refs) -> dict:
    fakes.load_engine()
    kinds = {}
    with fakes.active():
        for module, path in refs:
            value = importlib.import_module(module)
            for part in path:
                value = getattr(value, part)
            kinds[key(module, path)] = real_kinds.kind(value)
    return kinds


class StandIns(unittest.TestCase):
    def test_the_engine_references_were_found(self):
        refs = references()
        self.assertGreater(len(refs), 100)
        for expected in (("wizwalker.client", ("Client",)), ("wizwalker.client", ("Client", "teleport")),
                         ("src.utils", ("is_visible_by_path",)), ("wizwalker", ("utils", "start_instance"))):
            self.assertTrue(expected in refs, expected)

    def test_every_reference_has_a_stand_in(self):
        kinds = standin_kinds(references())
        self.assertTrue(all(kinds.values()))

    @unittest.skipUnless(find_deimos_src(), "pinned upstream sources not found (.build/deimos-src or DEIMOS_SRC)")
    @unittest.skipUnless(importlib.util.find_spec("loguru") and importlib.util.find_spec("lark"),
                         "needs loguru and lark (pip install loguru lark)")
    def test_every_reference_is_the_same_kind_in_the_pinned_deimos(self):
        refs = references()
        kinds = standin_kinds(refs)
        result = subprocess.run([sys.executable, "-I", real_kinds.__file__],
                                input=json.dumps([[module, list(path)] for module, path in refs]),
                                capture_output=True, text=True, timeout=120,
                                env=dict(os.environ, DEIMOS_SRC=find_deimos_src()))
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        real = json.loads(result.stdout.strip().splitlines()[-1])
        wrong = [f"{where}: {key(module, path)} is {real.get(key(module, path))} in Deimos, "
                 f"{kinds[key(module, path)]} in fakes/standins.py"
                 for (module, path), where in sorted(refs.items())
                 if real.get(key(module, path)) != kinds[key(module, path)]]
        self.assertEqual(wrong, [], "fix the stand-in (MODULES or DEFINED in fakes/standins.py) or the engine")


if __name__ == "__main__":
    unittest.main()
