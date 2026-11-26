"""Read-only compatibility check: counts matches for every pattern the engine would patch.

mac_adapter is imported so the patterns are the engine's own (it replaces some of upstream's,
such as PlayerStatHook's), not only the upstream ones."""
import asyncio, os, sys, struct
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import mac_adapter  # noqa
import pymem.process
from wizwalker import utils
from wizwalker.client import Client
from wizwalker.memory import hooks
from wizwalker.memory.handler import HookHandler

EXE = "WizardGraphicalClient.exe"

async def count(reader, pattern, module=EXE):
    try:
        found = await reader.pattern_scan(pattern, module=module, return_multiple=True)
        return [hex(a) for a in found[:4]] + (["..."] if len(found) > 4 else [])
    except Exception as exc:  # PatternFailed
        return f"FAILED {type(exc).__name__}"

def exports(proc, base):
    rd = proc.read_bytes
    pe = base + struct.unpack("<I", rd(base + 0x3C, 4))[0]
    exp_rva = struct.unpack("<I", rd(pe + 0x88, 4))[0]
    d = rd(base + exp_rva, 40)
    nfunc, nnames, afunc, anames, aords = struct.unpack("<IIIII", d[20:40])
    names = struct.unpack(f"<{nnames}I", rd(base + anames, 4 * nnames))
    ords = struct.unpack(f"<{nnames}H", rd(base + aords, 2 * nnames))
    funcs = struct.unpack(f"<{nfunc}I", rd(base + afunc, 4 * nfunc))
    out = {}
    for n, o in zip(names, ords):
        out[rd(base + n, 64).split(b"\0")[0].decode()] = base + funcs[o]
    return out

async def main():
    c = Client(utils.get_all_wizard_handles()[0])
    h = c.hook_handler
    proc = h.process
    for m in proc.list_modules():
        if m.name.lower() in (EXE.lower(), "user32.dll", "win32u.dll"):
            print("module", m.name, hex(m.lpBaseOfDll), m.SizeOfImage, m.filename)
    print("autobot", await count(h, HookHandler.AUTOBOT_PATTERN))
    for name in ("PlayerHook", "PlayerStatHook", "QuestHook", "ClientHook", "RootWindowHook", "RenderContextHook", "MovementTeleportHook", "DropsToggleHook"):
        print(name, await count(h, getattr(hooks, name).pattern))
    print("tp inside_event_je", await count(h, rb"\x74.\xF3\x0F\x10\x55\xA8"))
    print("tp event_dispatch_je", await count(h, rb"\x74.\xF3\x0F\x10\x44\x24\x54\xF3\x0F"))
    print("movement_state", await count(h, rb"\x8B\x5F\x70\xF3"))
    print("mouse bool one", await count(h, rb"\x00\xFF\x50\x18\x66\xC7"))
    print("mouse bool two", await count(h, rb"\xC6\x86...\x00\x00\x33\xFF\x89"))
    print("game client base", await count(h, rb"\x48\x8b.....\x48\x8b.\x80\xb8....\x00\x74.\x4c\x8b"))
    print("root_client_object", await count(h, rb"\x48\x8D\x93\xA0\x12\x02\x00\xFF\x90\xB8\x01\x00\x00\x90\x48\x8B\x7C\x24\x30\x48\x85\xFF\x74\x2E\xBE\xFF\xFF\xFF\xFF\x8B\xC6\xF0\x0F\xC1\x47\x08 "))
    user32 = pymem.process.module_from_name(proc.process_handle, "user32.dll")
    ex = exports(proc, user32.lpBaseOfDll)
    for sym in ("GetCursorPos", "SetCursorPos", "GetClassInfoExA", "GetForegroundWindow", "GetActiveWindow", "GetFocus"):
        a = ex[sym]
        print(sym, hex(a), proc.read_bytes(a, 48).hex(" "))
    try:
        print("pefile symbol GetCursorPos", hex(await h.get_address_from_symbol("user32.dll", "GetCursorPos")))
    except Exception as exc:
        print("pefile symbol failed", repr(exc))

asyncio.run(main())
