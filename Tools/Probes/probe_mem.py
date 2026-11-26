"""Read-only: show page protections around an address."""
import asyncio, os, sys, ctypes
from ctypes import wintypes
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
from wizwalker import utils
from wizwalker.client import Client

class MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_uint64), ("AllocationBase", ctypes.c_uint64), ("AllocationProtect", wintypes.DWORD),
                ("PartitionId", wintypes.WORD), ("RegionSize", ctypes.c_uint64), ("State", wintypes.DWORD),
                ("Protect", wintypes.DWORD), ("Type", wintypes.DWORD)]

c = Client(utils.get_all_wizard_handles()[0])
proc = c.hook_handler.process
k = ctypes.windll.kernel32
k.VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_uint64, ctypes.POINTER(MBI), ctypes.c_size_t]
for a in [int(x, 16) for x in sys.argv[1:]]:
    m = MBI()
    r = k.VirtualQueryEx(proc.process_handle, a, ctypes.byref(m), ctypes.sizeof(m))
    print(hex(a), "ret", r, "base", hex(m.BaseAddress), "size", hex(m.RegionSize), "protect", hex(m.Protect), "state", hex(m.State), "type", hex(m.Type))
    print("  bytes", proc.read_bytes(a, 24).hex(" "))
