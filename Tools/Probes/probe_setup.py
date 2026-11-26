"""Imported first by every probe: puts the repository's Engine/ folder on the import path,
so `bootstrap`, `mac_adapter` and the engine's own modules load as they do in the engine,
and says where a probe writes what it finds.

Run a probe inside the game's runtime: Tools/DeimosRuntime/run-engine.sh Tools/Probes/<probe>.py
"""
import os
import sys

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
ENGINE = os.path.join(ROOT, "Engine")
if ENGINE not in sys.path:
    sys.path.insert(0, ENGINE)


def evidence_file(name):
    """A file in WM_EVIDENCE_DIR, else in ~/Documents/wm-live-shots (the folder the
    Tools/Evidence scripts use), else in .build/evidence. The folder is created if needed."""
    home = os.environ.get("HOME")
    folder = (os.environ.get("WM_EVIDENCE_DIR")
              or (os.path.join(home, "Documents", "wm-live-shots") if home else os.path.join(ROOT, ".build", "evidence")))
    if folder.startswith("/"):
        folder = "Z:" + folder.replace("/", "\\")  # a Mac path, as the Windows runtime sees it
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, name)
