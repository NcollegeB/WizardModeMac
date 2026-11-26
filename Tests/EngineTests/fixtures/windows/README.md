# Window fixtures

One JSON file per window the game has shown (or the engine must expect), with what has to happen
to it. `Tests/EngineTests/test_window_policy.py` turns each file into its own test, runs the tree
through `window_policy.read_tree` and `window_policy.decide` (the code the engine runs on live
windows), and checks the result.

```json
{
 "name": "quest-finder-no-quests",
 "seen": "when and where the game showed it, and what went wrong",
 "source": "where the tree comes from (a capture, a GUI file, the engine's own paths)",
 "context": {"seconds_up": 20, "idle": 40, "owner": {"name": "spell training", "kinds": ["box"]}},
 "tree": {"name": "MessageBoxModalWindow", "children": [{"name": "rightButton", "text": "OK"}]},
 "expect": {"kind": "quest", "action": "press", "rule": "ok_only", "button": "rightButton"}
}
```

- `tree`: the window and the visible windows inside it, each `{"name", "text", "children"}`.
  A window with `"visible": false` is skipped, as the engine skips it.
- `context` (optional): `seconds_up` how long the window has been up, `idle` seconds since the
  wizard last made progress, `popup` true when it came up as a pop-up rather than being found by
  the sweep, `owner` a feature holding the windows (`kinds` defaults to
  `window_policy.OPENED_ON_PURPOSE`).
- `expect`: `kind` and `rule` as `window_policy` names them, `action` one of `press`, `leave`,
  `wait`, and with `press` the name of the `button` pressed.

Most trees here are rebuilt from what the code already reads live (the message box path in
`quest_book.py`, the game's GUI file names in `worlds.py`, Deimos's window paths); `source` says
which. Replace one with a capture when the game shows it.

## Adding one from a run

A window that no rule answers and that stays up for a minute is saved by the engine to
`run/unknown-windows/<time>-<window>.json`, already in this format (`window_unknown` in
`events.jsonl` names the file). To turn it into a fixture:

1. Copy it here under a short name.
2. Replace every player or wizard name in its texts with "a wizard". Nothing personal goes in
   the repository.
3. Fill in `seen`, `source` and `expect` (what should happen to it), and drop the record's
   `kind`, `rule` and `seconds` keys.
4. If the policy does not do that yet, change `Engine/window_policy.py` until the test passes.
