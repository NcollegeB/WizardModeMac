"""Press the game's own sound toggle (Ctrl+V) without attaching: no hooks, no memory access."""
import ctypes, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
from wizwalker import utils

u = ctypes.windll.user32
handles = utils.get_all_wizard_handles()
if not handles:
    print("no game window"); sys.exit(1)
u.keybd_event(0x11, 0, 0, 0); time.sleep(0.2)
u.SendMessageTimeoutW(handles[0], 0x100, 0x56, 0x002F0001, 2, 2000, None); time.sleep(0.1)
u.SendMessageTimeoutW(handles[0], 0x101, 0x56, 0xC02F0001, 2, 2000, None); time.sleep(0.2)
u.keybd_event(0x11, 0, 2, 0)
print("sent Ctrl+V", flush=True)
