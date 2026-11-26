"""Diagnostic: rewrite identical bytes at given addresses and report raw NTSTATUS. Usage: addr size ..."""
import os, sys, ctypes
from ctypes import wintypes
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
from wizwalker import utils
from wizwalker.client import Client

c = Client(utils.get_all_wizard_handles()[0])
proc = c.hook_handler.process
nt = ctypes.windll.ntdll
nt.NtWriteVirtualMemory.argtypes = [wintypes.HANDLE, ctypes.c_uint64, ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
nt.NtWriteVirtualMemory.restype = ctypes.c_uint32
args = sys.argv[1:]
for a, n in zip(args[0::2], args[1::2]):
    a = int(a, 16); n = int(n)
    data = proc.read_bytes(a, n)
    done = ctypes.c_size_t(0)
    st = nt.NtWriteVirtualMemory(proc.process_handle, a, data, n, ctypes.byref(done))
    print(hex(a), n, "NtWriteVirtualMemory", hex(st), "written", done.value)
    try:
        proc.write_bytes(a, data, n)
        print("   WriteProcessMemory ok")
    except Exception as exc:
        print("   WriteProcessMemory failed", str(exc)[:80].split("length")[0], ctypes.GetLastError())
