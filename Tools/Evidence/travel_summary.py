#!/usr/bin/env python3
"""Sum up the walk vs hops vs jump trial (Tools/Probes/probe_travel.py results file).

usage: travel_summary.py [travel-trial.jsonl]
"""
import json
import os
import sys

folder = os.environ.get("WM_EVIDENCE_DIR") or os.path.expanduser("~/Documents/wm-live-shots")
path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(folder, "travel-trial.jsonl")
modes = {}
deaths = []
for line in open(path, encoding="utf-8"):
    line = line.strip()
    if not line:
        continue
    row = json.loads(line)
    m = modes.setdefault(row["mode"], {"legs": 0, "arrived": 0, "seconds": [], "distance": 0, "teleports": 0,
                                       "undone": 0, "blocked": 0, "deaths": 0})
    if not row.get("alive", True):
        m["deaths"] += 1
        deaths.append(row)
        continue
    m["legs"] += 1
    m["arrived"] += int(bool(row.get("arrived")))
    m["seconds"].append(row["seconds"])
    m["distance"] += row["distance"]
    m["teleports"] += row.get("teleports", 0)
    m["undone"] += int(bool(row.get("undone")) or (row["mode"] != "walk" and not row.get("arrived")))
    m["blocked"] += row.get("blocked", 0)

print(f"{'mode':6} {'legs':>4} {'arrived':>7} {'median s':>8} {'units/s':>7} {'teleports':>9} {'undone':>6} {'blocked':>7} {'client lost':>11}")
for name in ("walk", "hops", "jump"):
    m = modes.get(name)
    if not m:
        continue
    seconds = sorted(m["seconds"])
    median = seconds[len(seconds) // 2] if seconds else 0
    speed = round(m["distance"] / sum(seconds)) if seconds and sum(seconds) else 0
    print(f"{name:6} {m['legs']:>4} {m['arrived']:>7} {median:>8.1f} {speed:>7} {m['teleports']:>9} {m['undone']:>6} {m['blocked']:>7} {m['deaths']:>11}")
for row in deaths:
    print("client lost during", row["mode"], "route", row.get("route"), "at", row.get("t"))
    for action in row.get("last_actions", [])[-6:]:
        print("   ", action)
