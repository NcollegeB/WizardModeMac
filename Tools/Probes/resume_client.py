"""Emergency tool: resume a game client that was left suspended. Installs no hooks.

usage: resume_client.py [count]   (count = how many resume calls, default 1)
"""
import ctypes, os, sys
from ctypes import wintypes
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import pymem.process

k = ctypes.windll.kernel32; nt = ctypes.windll.ntdll; u = ctypes.windll.user32
k.OpenProcess.restype = wintypes.HANDLE
nt.NtResumeProcess.restype = ctypes.c_uint32
count = int(sys.argv[1]) if len(sys.argv) > 1 else 1
found = False
for entry in pymem.process.list_processes():
    name = entry.szExeFile.decode(errors="replace")
    if name.lower() != "wizardgraphicalclient.exe":
        continue
    found = True
    handle = k.OpenProcess(0x1FFFFF, False, entry.th32ProcessID)
    results = [hex(nt.NtResumeProcess(ctypes.c_void_p(handle))) for _ in range(count)]
    print("pid", entry.th32ProcessID, "threads", entry.cntThreads, "NtResumeProcess", results, flush=True)
windows = []
@ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
def each(hwnd, _):
    cls = ctypes.create_unicode_buffer(64); u.GetClassNameW(hwnd, cls, 64)
    if "Wizard" in cls.value:
        windows.append((hwnd, cls.value, bool(u.IsWindowVisible(hwnd)), bool(u.IsHungAppWindow(hwnd))))
    return True
u.EnumWindows(each, 0)
print("client found:", found, "windows (hwnd, class, visible, hung):", windows, flush=True)
