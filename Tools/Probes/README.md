# Probes

Small scripts for checking the engine against a live game: what the client's memory and
windows hold, whether a hook or a kind of teleport is safe on a new client build, and the
travel trials. None of them is part of the app; the engine never imports them.

Run one inside the game's runtime, with the game open:

```sh
Tools/DeimosRuntime/run-engine.sh Tools/Probes/probe_state.py
```

Every probe imports `probe_setup.py` first, which puts `Engine/` on the import path so the
probe runs with the same `bootstrap` and `mac_adapter` patches as the engine. Probes that
write results (the travel and teleport trials) write them to `WM_EVIDENCE_DIR`, by default
`~/Documents/wm-live-shots`, the folder the `Tools/Evidence` scripts use.

Most probes attach to the game and some install hooks or move the wizard. Run them only
while no engine is attached (the app's engine and a probe would patch the same client),
and never in a duel.

| File | What it does | Changes anything? | Used by |
| --- | --- | --- | --- |
| `probe_state.py` | Attaches, prints the live state (zone, position, health, quest), detaches. | Hooks, restored | |
| `probe_entities.py` | Lists nearby entities with names and distances. | Hooks, restored | |
| `probe_ui.py` | Window metrics, DPI and the visible UI tree. | Hooks, restored | |
| `probe_ui_types.py` | Window type names on the current client build. | No | |
| `probe_patterns.py` | Counts matches for every code pattern the engine patches. Run it first after a game update. | No | |
| `probe_read.py` | Finds the client and reads a few values. | No | |
| `probe_mem.py` | Page protections around an address. | No | |
| `probe_dump.py` | Copies a range of the game's code to a file. | No | |
| `probe_mouse.py` | Smoke test for the background mouse hook. | Hooks, restored | `Docs/Deimos-Engine.md` |
| `probe_tp.py` | One teleport to x y z, with the position before and after. | Moves the wizard | |
| `probe_teleports.py` | How often each teleport method loses the client. | Moves the wizard | `Tools/Evidence/teleport_trial.sh` |
| `probe_travel.py` | Walking against hops against single jumps over the same routes. | Moves the wizard | `Tools/Evidence/travel_trial.sh` |
| `probe_go_to_world.py` | Takes the wizard through the Spiral door to the world his quest is in (the engine never does this itself). | Moves the wizard to another world | |
| `probe_team_up.py` | Runs the engine with one Team Up test at a sigil (`PLACE -- ENGINE ARGS`), and holds the X that enters a sigil while `run/hold_at_team_up` exists. Moved out of the engine's `--team-up-test`. | Moves the wizard, queues for Team Up and fights | |
| `probe_quests.py` | Lists the wizard's quests from memory, their goals and which one the quest helper follows; `track QUEST_ID GOAL_ID` makes one the tracked quest. | Only with `track` | |
| `probe_select_quest.py` | Reads the quest book; `side [TEXT]` tracks a Wizard City side quest by clicking it, going home through the dorm first if needed. | Opens and closes the quest book; with `side`, may move the wizard home | |
| `probe_deck.py` | Looks at the deck page; `--apply` rebuilds the deck once. | Only with `--apply` | `Docs/Deck-Update.md` |
| `probe_gear.py` | Looks at the gear in memory and the backpack window. | Opens and closes the backpack | `Docs/Auto-Equip.md` |
| `probe_gui_layers.py` | Where the game's layout files (GUI/*.gui in the wads) define a window, and the style of each top window. Reads files only, plain `python3`. | No (never attaches) | `Engine/window_policy.py` |
| `probe_phrase_ids.py` | Looks up each phrase of `Engine/phrases.py` in the game's own strings (`Locale/en-US/*.lang`) and prints the string ids it may come from. Reads files only; runs with the Mac's `python3`, game open or not. | No | `Engine/phrases.py` |
| `console.py` | Keeps the hooks on and runs snippets dropped into a folder (`Tools/DeimosRuntime/eng` sends them). | Whatever the snippet does | |
| `toggle_sound.py` | Presses the game's own sound toggle (Ctrl+V) without attaching. | The game's sound setting | |
