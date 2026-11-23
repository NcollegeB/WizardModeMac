"""Read-only: dump client bytes or scan a pattern. Usage: probe_dump.py out.bin (addr size | scan HEXREGEX)"""
import asyncio, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bootstrap  # noqa
from wizwalker import utils
from wizwalker.client import Client

async def main():
    c = Client(utils.get_all_wizard_handles()[0])
    out = sys.argv[1]
    if sys.argv[2] == "scan":
        pat = eval("rb'" + sys.argv[3] + "'")
        try:
            found = await c.hook_handler.pattern_scan(pat, module="WizardGraphicalClient.exe", return_multiple=True)
        except Exception as e:
            found = []
        open(out, "w").write("\n".join(hex(a) for a in found))
    elif sys.argv[2] == "module":
        import pymem.process
        m = pymem.process.module_from_name(c.hook_handler.process.process_handle, "WizardGraphicalClient.exe")
        open(out, "wb").write(c.hook_handler.process.read_bytes(m.lpBaseOfDll, m.SizeOfImage))
    else:
        open(out, "wb").write(c.hook_handler.process.read_bytes(int(sys.argv[2], 16), int(sys.argv[3])))

asyncio.run(main())
