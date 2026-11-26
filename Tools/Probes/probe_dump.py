"""Read-only: copy a range of the game's code to a file. No hooks, no writes.
usage: probe_dump.py <hex start> <hex end> <output path>"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import pymem
start, end, out = int(sys.argv[1], 16), int(sys.argv[2], 16), sys.argv[3]
pm = pymem.Pymem("WizardGraphicalClient.exe")
data = pm.read_bytes(start, end - start)
open(out, "wb").write(data)
print("wrote", len(data), flush=True)
