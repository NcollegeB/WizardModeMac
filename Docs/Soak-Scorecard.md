# Run scorecard

`Tools/Evidence/soak_report.py` turns the run folder's logs into numbers for how stable a run was: client drops, engine stops, stalls, time without quest progress, teleports, pop-ups, restarts, world changes, switch changes and input after a stop. It reports them per run (one engine process) and per hour. Every change can then be judged against the same measure, and a long unattended run gets a pass or fail against the bar in the stability plan.

It only reads the folder and needs nothing but the Mac's own `python3`. It does not need the game, Wine or the engine's runtime.

```sh
python3 Tools/Evidence/soak_report.py                    # the app's run folder, every line the logs still hold
python3 Tools/Evidence/soak_report.py --since 8h         # the last eight hours before the newest event
python3 Tools/Evidence/soak_report.py RUN_DIR --since 2026-11-27T00:00 --until 2026-11-27T08:00
python3 Tools/Evidence/soak_report.py --out ~/Desktop/scorecard    # soak-report.md and soak-report.json
python3 Tools/Evidence/soak_report.py --json             # the same numbers as JSON
python3 Tools/Evidence/soak_report.py bundle ~/Desktop/diagnostics.zip   # for a bug report (last 24 h)
```

The run folder is `~/Library/Application Support/WizardModeMac/run` unless you name one or set `WM_RUN_DIR`. Times are UTC unless you add `--local`.

## What it reads

- `events.jsonl`: what the engine logs (`engine.emit`). This includes its older parts (`events.1.jsonl` and on) and any big log from before parts existed (`learned/backup/logs/`).
- `actions.log`: the flight recorder (`mac_adapter.trail`), with its parts read the same way.
- `incidents.jsonl`: incidents recorded by the engine and the app, such as a lost client, a crash report, a false "stopped" notice or a held event loop.

`actions.log` gives a time of day and no date. Lines less than 30 minutes apart are taken as one stretch. Each stretch gets the day on which `events.jsonl` shows the engine running at the same minutes. A stretch that no day fits is counted as undated and left out of the per-run and per-hour numbers. The report says how many lines were undated.

## What each number means

| Number | How it is counted |
| --- | --- |
| Run | One engine process, from its first event to its last. A lost client that the engine relaunches stays in the same run as a new session. A run ends at its `closed` event unless `relaunching` follows it. A session that starts while the run is still attached, or after it was asked to stop, belongs to a new process. |
| Engine stop | How each run ended: the stop reason and the stop code the app uses (`lifecycle.stop_code`). When no reason was logged, it says how the run ended instead: the game closed, there was no closing record (the process ended or was ended), or the run was still going when the logs end. |
| Engine restart | A run that starts within 10 minutes of one that ended without being asked to stop. |
| Client drop | A `client_lost` that the engine did not cause. Each drop lists the last ten actions before it and how many seconds after a jump it came. It also says how long the engine took to be back in the world, measured to the next `engine_start`. |
| Game closed by the engine | A lost client that came within 60 s of the engine ending the game itself (stuck on one step, a frozen screen, stuck on a loading screen, out of the world, a failed login). It counts as a game restart, not a drop. |
| Stall | A `stalled` event, grouped by reason, with how long the wizard had been stuck when it was noticed. The stuck doctor's diagnoses are listed with them. |
| Without quest progress | Quest progress means the quest objective changed. The clock runs from the run's first attach to its last detach and skips loading screens, duels, Team Up waits, time out of the world, the time between a lost client and the next attach, and time with Questing switched off from the window. Engine pauses (a side-quest hunt, a world trip) count as time without progress. |
| Teleports | Each `teleport` line is a request. It ends as jumped, walked instead, or held back (skipped, blocked after refusals there, or too far), and held-back requests list why. The rulebook's jump that lands short of a door counts as part of the move that asked for the door. Jumps refused by the game are counted from `teleport_refused`. Jumps pulled back are counted from `teleport_snapped_back` and the rulebook's `teleport_outcome`, each only once. |
| Pop-ups | `window_closed` is counted by closer and rule. The screen watchdog's closes, the Wine crash box, the quest menu and menus left open are counted too, along with the closers older builds logged as events of their own. Windows left alone are listed, as are windows still on screen after 60 s that no rule covered (`window_unknown`). |
| Restarts | Loop restarts by reason, games the engine closed, relaunches, and engine restarts. |
| Worlds | `world_changed` events, zone changes, and world trips. |
| Switches changed without the window | At each attach the engine logs every switch. A switch that differs from what the logs last showed, with no `flags` event in between, is listed. Within a run, that change came from the engine. Between runs, it came from the app or from the window while the engine was stopped, and the logs cannot tell which. Older builds that switched Questing off for the membership wall, the side-quest hunt or the Spiral door are listed too. A hold (`questing_held`) is a pause, not a switch change. |
| Input after a stop | Keys, clicks, teleports and walks in the flight recorder after a run's last `closed`. The moves the engine itself refused after Stop are counted on their own. |

## The bar

The report checks the bar from the stability plan (section 7):

- No input after a stop, and no new engine that finds another one still attached.
- No "stopped" notice that was not a real stop.
- At most one client drop in four hours attached, each back in the world within three minutes.
- No stretch over three minutes without quest progress outside loading screens, duels and Team Up waits.
- No switch that changed without a change from the window.
- No window left on screen for 60 s with no rule for it.

## Names and the bundle

The report never includes text read from the game's windows, which can hold the wizard's name or another player's. It also removes home folder names, mail addresses and IP addresses. Pass `--name` (repeatable) or set `WM_REDACT_NAMES` (comma-separated) to remove a name anywhere else it shows up, such as in a quest objective.

`bundle` writes a zip with the report and copies of `events.jsonl`, `actions.log` and `incidents.jsonl` from the chosen period. In those copies, game text is replaced by `[game text removed]` and the same names and addresses are removed. Copies of the game's own log (`lost-*.log`) are never included. Look through the zip before you share it.

## When the logs change

`Tests/EngineTests/test_soak_report.py` checks each count against small made-up logs. It also checks that the engine still logs every event and flight-recorder line the scorecard reads. A renamed event fails that test instead of showing up as zero in the next report.
