"""Read-only check of window type names on the current client build.

Attaches, walks the UI tree, prints how many windows of each type it finds, the cards'
windows (SpellCheckBox) with the fields combat reads from them, and the bytes of one
class-name function, then detaches. No clicks, no keys, no teleports.
"""
import asyncio, collections, os, struct, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import mac_adapter  # noqa
from wizwalker import utils
from wizwalker.client import Client
from wizwalker.constants import Primitive


async def walk(window, out, depth=0):
    if len(out) > 4000 or depth > 40:
        return
    out.append(window)
    try:
        for child in await window.children():
            await walk(child, out, depth + 1)
    except Exception:
        pass


async def main():
    c = Client(utils.get_all_wizard_handles()[0])
    try:
        await c.activate_hooks(wait_for_ready=False)
        await asyncio.sleep(4)
        root = c.root_window
        windows = []
        await walk(root, windows)
        types = collections.Counter()
        named = {}
        for w in windows:
            t = await w.maybe_read_type_name()
            types[t] += 1
            named.setdefault(t, await w.name())
        print("windows", len(windows), "distinct types", len(types), flush=True)
        for t, n in types.most_common(25):
            print(f"  {n:4} {t!r:40} e.g. {named[t]!r}", flush=True)
        boxes = [w for w in windows if (await w.maybe_read_type_name()) == "SpellCheckBox"]
        print("SpellCheckBox windows:", len(boxes), flush=True)
        for w in boxes[:3]:
            base = await w.read_base_address()
            print("  ", await w.name(), "flags", await w.flags(), "@1104", hex(await w.read_value_from_offset(1104, Primitive.int64)),
                  "@1208", await w.read_value_from_offset(1208, Primitive.bool), flush=True)
        # How the class name is found: the first virtual function, and where its lea sits.
        vtable = await root.read_value_from_offset(0, Primitive.int64)
        fn = await root.read_typed(vtable, Primitive.int64)
        head = await root.read_bytes(fn, 5)
        if head[0] == 0xE9:
            fn = fn + struct.unpack("<i", head[1:])[0] + 5
        body = await root.read_bytes(fn, 96)
        print("root type", repr(await root.maybe_read_type_name()), "class-name fn", hex(fn), flush=True)
        print("  bytes", body.hex(), flush=True)
        print("  lea rcx at", [i for i in range(len(body) - 3) if body[i:i + 3] == b"\x48\x8d\x0d"], flush=True)
    finally:
        await c.close()
        print("detached", flush=True)

asyncio.run(main())
