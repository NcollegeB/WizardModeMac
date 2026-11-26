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
| `probe_quests.py` | Lists the wizard's quests from memory, their goals and which one the quest helper follows; `track QUEST_ID GOAL_ID` makes one the tracked quest. | Only with `track` | |
| `probe_select_quest.py` | Reads the quest book; `side [TEXT]` tracks a Wizard City side quest by clicking it, going home through the dorm first if needed. | Opens and closes the quest book; with `side`, may move the wizard home | |
| `probe_deck.py` | Looks at the deck page; `--apply` rebuilds the deck once. | Only with `--apply` | `Docs/Deck-Update.md` |
| `probe_gear.py` | Looks at the gear in memory and the backpack window. | Opens and closes the backpack | `Docs/Auto-Equip.md` |
| `console.py` | Keeps the hooks on and runs snippets dropped into a folder (`Tools/DeimosRuntime/eng` sends them). | Whatever the snippet does | |
| `toggle_sound.py` | Presses the game's own sound toggle (Ctrl+V) without attaching. | The game's sound setting | |

## Left from bring-up

These answered a question that is settled now, and nothing refers to them. They are kept
until the maintainer decides to delete them:

| File | Why it is no longer needed |
| --- | --- |
| `probe_hook.py` | The first hook write test. The engine and `probe_state.py` install the same hooks every run. |
| `probe_write.py` | Rewrites bytes in the game's code to read the raw error. Writes now go page by page or from inside the game (`mac_adapter.py`, sections 1 and 2). |
| `probe_click.py` | A click test on a HUD button. The engine clicks the same way all day. |
| `probe_reads.py` | A one-off experiment from 2026-11-23: does a storm of reads alone kill the client? The travel trials since found every loss came several seconds after a long move (`Docs/Deimos-Engine.md`, item 21). |
| `combat_trial.py` | The first combat milestone, before Auto Combat ran in the engine. |
| `resume_client.py` | Resumes a client left suspended. Nothing has suspended the client since 2026-11-22. |
