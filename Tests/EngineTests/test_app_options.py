"""The app's options and the engine's, read from both sources: every option the window offers
reaches the engine by name and comes back in its status.

The app writes EngineFlags (Sources/WizardModeCore/DeimosEngine.swift) to the control file by
property name and turns them into launch arguments; Engine/engine.py parses those arguments,
reads the control file's keys and writes its flags and settings back into the status. A name
that drifts on one side silently breaks a switch, so this reads both files and checks the names.
Tests/WizardModeCoreTests/OptionRoundTripTests.swift checks the app's half of the round trip.
"""

import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SWIFT = (ROOT / "Sources" / "WizardModeCore" / "DeimosEngine.swift").read_text(encoding="utf-8")
PANEL = (ROOT / "Sources" / "WizardModeMac" / "EnginePanel.swift").read_text(encoding="utf-8")
TERMINAL = (ROOT / "Sources" / "WizardModeMac" / "WizardModeMacApp.swift").read_text(encoding="utf-8")
ENGINE = ast.parse((ROOT / "Engine" / "engine.py").read_text(encoding="utf-8"))

# Options the window no longer shows (user, 2026-11-26): the dry runs and the combat styles.
HIDDEN = {"spellTrainingDryRun", "autoEquipDryRun", "combatMode"}


def struct_body(source, name):
    start = source.index(f"public struct {name}")
    depth, i = 0, source.index("{", start)
    for j in range(i, len(source)):
        depth += {"{": 1, "}": -1}.get(source[j], 0)
        if depth == 0:
            return source[i:j]
    raise AssertionError(f"no end to {name}")


def app_options():
    body = struct_body(SWIFT, "EngineFlags")
    return re.findall(r"^\s*public var (\w+): (?:Bool|String)\s*$", body, re.M)


def app_arguments():
    body = struct_body(SWIFT, "EngineFlags")
    return set(re.findall(r'"(--[a-z][a-z-]*)"', body))


def engine_arguments():
    found = set()
    for node in ast.walk(ENGINE):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "add_argument":
            found.update(a.value for a in node.args if isinstance(a, ast.Constant) and str(a.value).startswith("--"))
    return found


def engine_dict_keys(name):
    """Keys of a module-level dict `name = {...}` plus `name.update(key=...)` and `name.update({...})`."""
    keys = set()
    for node in ENGINE.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets) \
                and isinstance(node.value, ast.Dict):
            keys.update(k.value for k in node.value.keys if isinstance(k, ast.Constant))
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            func = node.value.func
            if isinstance(func, ast.Attribute) and func.attr == "update" and isinstance(func.value, ast.Name) \
                    and func.value.id == name:
                keys.update(k.arg for k in node.value.keywords if k.arg)
                for arg in node.value.args:
                    if isinstance(arg, ast.Dict):
                        keys.update(k.value for k in arg.keys if isinstance(k, ast.Constant))
    return keys


def function(name):
    for node in ast.walk(ENGINE):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"engine.py has no {name}()")


def control_keys_read():
    """String keys read_control takes from the control file by name (`wanted.get("travelMode")`)."""
    keys = set()
    for node in ast.walk(function("read_control")):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "get" and node.args \
                and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            keys.add(node.args[0].value)
    return keys


def status_updates():
    """Names whose contents _write_status_file copies into the status (`body.update(flags)`)."""
    names = set()
    for node in ast.walk(function("_write_status_file")):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "update":
            names.update(a.id for a in node.args if isinstance(a, ast.Name))
    return names


class AppOptionTests(unittest.TestCase):
    def test_the_sources_were_read(self):
        self.assertGreaterEqual(len(app_options()), 15)
        self.assertIn("--questing", engine_arguments())
        self.assertIn("questing", engine_dict_keys("flags"))

    def test_every_launch_argument_the_app_sends_is_one_the_engine_takes(self):
        self.assertEqual(app_arguments() - engine_arguments(), set())

    def test_every_option_is_an_engine_flag_or_setting(self):
        engine = engine_dict_keys("flags") | engine_dict_keys("settings")
        self.assertEqual(set(app_options()) - engine, set(), "an option the engine would never hear of")
        self.assertEqual(engine - set(app_options()), set(), "an engine option the app cannot set")

    def test_the_control_file_reaches_every_option(self):
        # Toggles are taken generically (`for k in flags`); settings are read by name.
        self.assertEqual(engine_dict_keys("settings") - control_keys_read(), set())

    def test_the_status_reports_every_option_back(self):
        self.assertTrue({"flags", "settings"} <= status_updates(), "the status must carry flags and settings")

    def test_the_window_has_a_control_for_every_shown_option(self):
        missing = [o for o in app_options() if o not in HIDDEN and f"$session.flags.{o}" not in PANEL]
        self.assertEqual(missing, [])

    def test_the_terminal_commands_know_every_shown_option(self):
        missing = [o for o in app_options() if o not in HIDDEN and f'"{o}"' not in TERMINAL]
        self.assertEqual(missing, [])
        for hidden in ("spellTrainingDryRun", "autoEquipDryRun"):
            self.assertNotIn(f'case "{hidden}"', TERMINAL, "the dry runs left the app")


if __name__ == "__main__":
    unittest.main()
