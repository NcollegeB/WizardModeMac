"""Make the pinned upstream Deimos sources importable inside the game's runtime.

Order matters: the pinned source trees come before the bytecode that shipped in
the upstream release bundle, so the code that runs is the audited v3.14.1 text.
The upstream files are never edited; every Mac change is a patch applied at run
time by mac_adapter.py. DEIMOS_SRC points at the source tree (prepared by
Tools/DeimosRuntime/prepare.sh into .build/deimos-src by default).
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ.get("DEIMOS_SRC") or os.path.join(os.path.dirname(HERE), ".build", "deimos-src")
if SRC.startswith("/"):
    # The front end passes a Mac path; inside the runtime the Mac filesystem is drive Z.
    SRC = "Z:" + SRC.replace("/", "\\")

for path in (HERE, SRC, os.path.join(SRC, "libs", "wizwalker")):
    if path not in sys.path:
        sys.path.insert(0, path)

import wizwalker.extensions  # noqa: E402

_sprinter = os.path.join(SRC, "libs", "wizsprinter", "wizwalker", "extensions")
if _sprinter not in wizwalker.extensions.__path__:
    wizwalker.extensions.__path__.insert(0, _sprinter)
