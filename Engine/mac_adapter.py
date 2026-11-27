"""Mac adapter for the pinned wizwalker hooks.

The official Wizard101 Mac app runs the Windows client on a bundled Wine-based
runtime. Some upstream assumptions do not hold there, and some client builds are
newer than the pinned wizwalker, so the parts concerned are replaced at import
time. Everything else in wizwalker/Deimos runs unmodified. The numbered sections
below are, in order of the file:

4. Writes. A cross-process write that spans two memory pages can be refused by the
   runtime although each page is writable, so writes are split at page borders;
   writes into the game's own code are made by a short routine run inside the game.
1. PlayerStatHook read RCX *after* a call to a CRT rounding helper. RCX is
   volatile; real Windows happens to preserve it, this runtime does not. The
   hook now captures RCX at the function's first use of it.
2. and 3. MouselessCursorMoveHook. Upstream used 1200 bytes of
   user32!GetClassInfoExA as a code cave; the runtime's user32 is different code.
   GetCursorPos is patched in place to jump to a small routine of its own, which
   lets the player's real pointer through while the engine's is parked. One of the
   two "mouse left the window" flags moved registers; that pattern is widened.
5. CombatParticipant gained eight bytes on newer client builds; offsets are shifted
   when the layout is detected.
6. Modifier keys stuck down in the runtime are released.
7. Teleports: in hops along the zone's navigation points, spaced in time, never into
   a loading screen, a duel or a playing scene, and a refused target is left alone.
8. A real ground height when the client's ground query fails, and teleports applied
   by a walk-key tap instead of rewriting running code.
9. Keys and clicks to a client that died time out instead of hanging the engine.
10. Flight recorder: the last actions are kept in a ring and the run's actions.log.
11. Short window texts (up to seven characters) are read where the client keeps them.
12. The hand and the duel members on newer client builds.
"""
import ctypes
import os
import struct
from ctypes import wintypes

from wizwalker.errors import PatternFailed, PatternMultipleResults
from wizwalker.memory import hooks

from wizwalker.memory.memory_reader import MemoryReader

GAME = "WizardGraphicalClient.exe"

# --- 4. page-sized writes ----------------------------------------------------------
#
# A cross-process write that spans two memory pages can be refused by the runtime
# although each page is writable, so writes are split at page borders.
#
# Suspending the client around code writes was tried on 2026-11-22 and removed: it
# did not stop the client dying. The cause found later is in section 8.

_PAGE = 0x1000
_write_bytes = MemoryReader.write_bytes

# Writes into the game's own code are made from inside the game.
#
# On 2026-11-23 the client died half a second after a clean detach with an access
# violation whose address was the first instruction of the movement function: nothing
# there can fault, unless the page itself stopped being executable code for a moment. The
# detach had just restored hook bytes on that same page from outside the process. An
# outside write goes through the runtime's debugger-style path (and under Apple's x86
# translation, around the translator's own bookkeeping for changed code); a write made by
# a thread of the game is the ordinary self-modifying-code case. So for any address that
# belongs to a loaded module, the bytes are staged in fresh memory and copied by a short
# routine run in the game: push rsi; push rdi; mov rdi,[rcx]; mov rsi,[rcx+8];
# mov rcx,[rcx+16]; rep movsb; pop rdi; pop rsi; xor eax,eax; ret
_COPY_STUB = bytes.fromhex("5657 488b39 488b7108 488b4910 f3a4 5f5e 31c0 c3")
_MEM_IMAGE = 0x1000000
_PAGE_EXECUTE_READWRITE = 0x40
_INSIDE = {"stub": {}, "enabled": True, "count": 0, "fallbacks": 0}


class _MemoryBasicInformation(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p), ("AllocationProtect", wintypes.DWORD),
                ("PartitionId", wintypes.WORD), ("RegionSize", ctypes.c_size_t), ("State", wintypes.DWORD),
                ("Protect", wintypes.DWORD), ("Type", wintypes.DWORD)]


# A private handle to kernel32: setting argtypes on the shared one breaks pymem's own calls.
_K32 = ctypes.WinDLL("kernel32")


def _is_module_code(handle, address) -> bool:
    info = _MemoryBasicInformation()
    k32 = _K32
    k32.VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
    k32.VirtualQueryEx.restype = ctypes.c_size_t
    if not k32.VirtualQueryEx(handle, ctypes.c_void_p(address), ctypes.byref(info), ctypes.sizeof(info)):
        return False
    return info.Type == _MEM_IMAGE


def _copy_stub(process) -> int:
    """Address of the copy routine in this game process, written there on first use.

    Checked before every use: the address is remembered per process id, and a client that
    died and was started again can come back under the same id, where that address is free
    or holds something else. Running a thread there would crash the new client. The page
    is never freed, on purpose: a write may still be finishing on a thread of the game."""
    stub = _INSIDE["stub"].get(process.process_id)
    if stub is not None:
        try:
            if process.read_bytes(stub, len(_COPY_STUB)) == _COPY_STUB:
                return stub
        except Exception:
            pass  # not readable in this process: it is not ours
    stub = process.allocate(4096)
    process.write_bytes(stub, _COPY_STUB, len(_COPY_STUB))
    _INSIDE["stub"][process.process_id] = stub
    return stub


def _write_from_inside(reader, address: int, value: bytes) -> bool:
    process = reader.process
    handle = process.process_handle
    k32 = _K32
    k32.VirtualProtectEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    k32.CreateRemoteThread.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p,
                                       wintypes.DWORD, ctypes.c_void_p]
    k32.CreateRemoteThread.restype = wintypes.HANDLE
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    stub = _copy_stub(process)
    staged = stub + 64  # [dst, src, len] then the bytes themselves; one page is plenty for any hook
    if len(value) > 4096 - 64 - 24:
        return False
    block = struct.pack("<QQQ", address, staged + 24, len(value)) + value
    process.write_bytes(staged, block, len(block))
    old = wintypes.DWORD()
    if not k32.VirtualProtectEx(handle, ctypes.c_void_p(address), len(value), _PAGE_EXECUTE_READWRITE, ctypes.byref(old)):
        return False
    thread = k32.CreateRemoteThread(handle, None, 0, ctypes.c_void_p(stub), ctypes.c_void_p(staged), 0, None)
    if not thread:
        return False
    waited = k32.WaitForSingleObject(thread, 5000)
    k32.CloseHandle(ctypes.c_void_p(thread))
    # Back to what it was: wizwalker's pattern scans skip pages with any other protection.
    k32.VirtualProtectEx(handle, ctypes.c_void_p(address), len(value), old.value, ctypes.byref(wintypes.DWORD()))
    return waited == 0 and process.read_bytes(address, len(value)) == value


async def _write_bytes_by_page(self, address: int, value: bytes):
    offset = 0
    while offset < len(value):
        step = min(len(value) - offset, _PAGE - ((address + offset) % _PAGE))
        piece = value[offset:offset + step]
        done = False
        if _INSIDE["enabled"]:
            try:
                if _is_module_code(self.process.process_handle, address + offset):
                    done = _write_from_inside(self, address + offset, piece)
                    _INSIDE["count" if done else "fallbacks"] += 1
            except Exception:
                _INSIDE["fallbacks"] += 1
        if not done:
            await _write_bytes(self, address + offset, piece)
        offset += step


def inside_write_counts():
    return {"inside": _INSIDE["count"], "fallbacks": _INSIDE["fallbacks"]}


MemoryReader.write_bytes = _write_bytes_by_page

# --- 1. PlayerStatHook -----------------------------------------------------

hooks.PlayerStatHook.pattern = (
    rb"\x8B\x99\xE4\x00\x00\x00\x03\x59\x54"
    rb"\xF3\x0F\x10\x0D....\x66\x0F\x6E\xC3\x0F\x5B\xC0"
    rb"\xF3\x0F\x59\x81\x3C\x03\x00\x00\xE8...."
    rb"\x2B\xD8\xB8\x00\x00\x00\x00\x0F\x49\xC3\x48\x83\xC4\x20\x5B\xC3"
)
hooks.PlayerStatHook.instruction_length = 6
hooks.PlayerStatHook.noops = 1


async def _player_stat_bytecode(self, packed_exports):
    return (
        b"\x50"  # push rax
        b"\x48\x89\xC8"  # mov rax, rcx
        b"\x48\xA3" + packed_exports[0][1] +  # mov [stat_export], rax
        b"\x58"  # pop rax
        b"\x8B\x99\xE4\x00\x00\x00"  # original: mov ebx, [rcx+0xE4]
    )


hooks.PlayerStatHook.bytecode_generator = _player_stat_bytecode

# --- 2 and 3. MouselessCursorMoveHook ---------------------------------------

# lea rsp,[rsp+0]; sub rsp,28h; mov edx,7; call win32u; add rsp,28h; ret
_GETCURSORPOS_PREFIX = bytes.fromhex("488da42400000000 4883ec28 ba07000000 e8")
_GETCURSORPOS_TAIL = bytes.fromhex("4883c428 c3")
_SETCURSORPOS_PREFIX = bytes.fromhex("488da42400000000 ff25")
_Mouse = hooks.MouselessCursorMoveHook
PARKED = -100


async def _mouse_hook(self):
    self._hooked_instances += 1
    address = await self.get_jump_address()
    original = await self.read_bytes(address, 27)
    if not (original.startswith(_GETCURSORPOS_PREFIX) and original.endswith(_GETCURSORPOS_TAIL)):
        raise RuntimeError("GetCursorPos in this runtime is not the expected code; refusing to patch")
    await self.set_mouse_pos_addr()
    # The engine's pointer position is used only while the engine is clicking. wizwalker
    # parks it at (-100, -100) after every click; while it is parked the real GetCursorPos
    # runs, so the player's own mouse keeps working in the game. (With the position always
    # substituted, the backpack and quest book could not be clicked while the engine was on.)
    await self.write_bytes(self.mouse_pos_addr, struct.pack("<ii", PARKED, PARKED))
    inner = address + 22 + struct.unpack("<i", original[18:22])[0]
    # Never freed, on purpose: after the unhook a thread of the game can still be inside it.
    cave = await self.allocate(64)
    await self.write_bytes(cave, (
        b"\x48\xA1" + struct.pack("<Q", self.mouse_pos_addr) +  # mov rax, [mouse_pos]
        b"\x3D" + struct.pack("<i", PARKED) +  # cmp eax, PARKED
        b"\x74\x09"  # je real
        b"\x48\x89\x01"  # mov [rcx], rax
        b"\xB8\x01\x00\x00\x00"  # mov eax, TRUE
        b"\xC3"  # ret
        b"\x48\x83\xEC\x28"  # real: sub rsp, 28h
        b"\xBA\x07\x00\x00\x00"  # mov edx, 7
        b"\x48\xB8" + struct.pack("<Q", inner) +  # mov rax, win32u entry
        b"\xFF\xD0"  # call rax
        b"\x48\x83\xC4\x28"  # add rsp, 28h
        b"\xC3"  # ret
    ))
    body = b"\x48\xB8" + struct.pack("<Q", cave) + b"\xFF\xE0"  # mov rax, cave; jmp rax
    # The original epilogue after the inner call stays intact for a thread that
    # is inside that call while the bytes change.
    assert len(body) <= 22
    self.jump_address = address
    self.hook_address = address
    self.jump_bytecode = body
    self.hook_bytecode = body
    self.jump_original_bytecode = original[:len(body)]
    await self.write_bytes(address, body)
    await self.posthook()


async def _scan_one(self, patterns):
    for pattern in patterns:
        try:
            return await self.pattern_scan(pattern, module=GAME)
        except (PatternFailed, PatternMultipleResults):
            continue
    raise RuntimeError("mouse flag pattern failed")


async def _mouse_posthook(self):
    one = await _scan_one(self, [rb"\x00\xFF\x50\x18\x66\xC7"])
    # mov byte [reg+disp32], 0 ; xor r32, r32 ; mov ... (WM_MOUSELEAVE handler)
    two = await _scan_one(self, [rb"\xC6\x86...\x00\x00\x33\xFF\x89", rb"\xC6\x86...\x00\x00\x33.\x89"]) + 6
    self.toggle_bool_addrs = (one, two)
    for address in self.toggle_bool_addrs:
        if await self.read_bytes(address, 1) != b"\x00":
            raise RuntimeError("mouse flag immediate is not the expected value")
    for address in self.toggle_bool_addrs:
        await self.write_bytes(address, b"\x01")

    set_cursor_pos = await self.get_address_from_symbol("user32.dll", "SetCursorPos")
    original = await self.read_bytes(set_cursor_pos, 6)
    if not (await self.read_bytes(set_cursor_pos, 10)).startswith(_SETCURSORPOS_PREFIX):
        raise RuntimeError("SetCursorPos in this runtime is not the expected code; refusing to patch")
    self.set_cursor_pos = (set_cursor_pos, original)
    await self.write_bytes(set_cursor_pos, b"\xC3" + b"\x90" * 5)


async def _mouse_unhook(self):
    self._hooked_instances -= 1
    if self.jump_address and self.jump_original_bytecode:
        await self.write_bytes(self.jump_address, self.jump_original_bytecode)
    for address in self.toggle_bool_addrs:
        await self.write_bytes(address, b"\x00")
    if self.set_cursor_pos:
        address, original = self.set_cursor_pos
        await self.write_bytes(address, original)


_Mouse.hook = _mouse_hook
_Mouse.posthook = _mouse_posthook
_Mouse.unhook = _mouse_unhook

# --- 5. current client build: CombatParticipant layout ----------------------
#
# Not a Mac difference: the live client (V_r814353, 1.620) is newer than the
# pinned wizwalker. CombatParticipant gained eight bytes before player_health,
# so every later field sits eight bytes further on. The layout is detected
# from max_hand_size (a value of 1..8 at the old or the shifted offset) rather
# than assumed, and applies to every accessor that takes an offset.

import contextvars
import functools

from wizwalker.constants import Primitive
from wizwalker.memory.memory_objects.combat_participant import CombatParticipant

_PARTICIPANT_SHIFT_FROM = 244
_PARTICIPANT_SHIFT = 8
_OLD_MAX_HAND_SIZE = 256
_participant_shifted = None
_remapping = contextvars.ContextVar("participant_remapping", default=False)


async def _participant_is_shifted(participant) -> bool:
    global _participant_shifted
    if _participant_shifted is None:
        base = await participant.read_base_address()
        old = await participant.read_typed(base + _OLD_MAX_HAND_SIZE, Primitive.int32)
        new = await participant.read_typed(base + _OLD_MAX_HAND_SIZE + _PARTICIPANT_SHIFT, Primitive.int32)
        if 1 <= new <= 8 and not 1 <= old <= 8:
            _participant_shifted = True
        elif 1 <= old <= 8 and not 1 <= new <= 8:
            _participant_shifted = False
        else:
            return False  # undecided for this participant; keep upstream offsets and re-check later
    return _participant_shifted


def _remap_offset(method):
    @functools.wraps(method)
    async def wrapper(self, offset, *args, **kwargs):
        if _remapping.get() or offset < _PARTICIPANT_SHIFT_FROM or not await _participant_is_shifted(self):
            return await method(self, offset, *args, **kwargs)
        token = _remapping.set(True)
        try:
            return await method(self, offset + _PARTICIPANT_SHIFT, *args, **kwargs)
        finally:
            _remapping.reset(token)
    return wrapper


for _name in (
    "read_value_from_offset", "write_value_to_offset", "read_wide_string_from_offset", "write_wide_string_to_offset",
    "read_string_from_offset", "write_string_to_offset", "read_vector", "write_vector", "read_color", "write_color",
    "read_xyz", "write_xyz", "read_orient", "write_orient", "read_enum", "write_enum", "read_shared_vector",
    "read_dynamic_vector", "read_inlined_vector", "read_shared_linked_list", "read_linked_list", "read_std_map",
    "read_hashset_basic",
):
    setattr(CombatParticipant, _name, _remap_offset(getattr(CombatParticipant, _name)))

# --- 6. modifier keys stuck down in the runtime --------------------------------
#
# When the Mac user switches away from the game while holding Option, Command,
# Control or Shift, the runtime never sees the key come back up. The game then
# reads every key the engine sends as a modifier combination and ignores it:
# no movement, no X, no Space, no Esc, while mouse clicks still work. Windows
# does not have this problem. The engine calls this regularly; it releases a
# modifier only after it has looked held for a while with the game in the
# background, so a person really playing is not interrupted.

import ctypes
import time

_MODIFIERS = (0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5)
_KEYEVENTF_KEYUP = 0x0002
_modifier_down_since = {}


def release_stuck_modifiers(game_is_foreground: bool, background_seconds: float = 2.0, foreground_seconds: float = 30.0) -> list:
    """Release modifier keys that have been down too long. Returns the virtual keys released."""
    user32 = ctypes.windll.user32
    now = time.monotonic()
    released = []
    for key in _MODIFIERS:
        if user32.GetAsyncKeyState(key) & 0x8000:
            since = _modifier_down_since.setdefault(key, now)
            if now - since >= (foreground_seconds if game_is_foreground else background_seconds):
                # Affects only programs inside the game's runtime, never the Mac keyboard.
                user32.keybd_event(key, user32.MapVirtualKeyW(key, 0), _KEYEVENTF_KEYUP, 0)
                released.append(key)
                _modifier_down_since.pop(key, None)
        else:
            _modifier_down_since.pop(key, None)
    return released

# --- 7. long teleports go in hops ------------------------------------------------
#
# Measured on the live client: one teleport of up to about 12,000 units is accepted,
# 16,000 and more is silently undone. Upstream reaches far targets with its collision
# teleport, which needs numpy and shapely and is not available in this runtime; its
# navmap fallback then tries the same too-far point forever. Here a far teleport is
# split into hops over the zone's own navigation vertices (walkable points from
# zone.nav), each within range and each strictly closer to the target.

import asyncio
import contextlib

from wizwalker.client import Client

import lifecycle
import travel

MAX_TELEPORT_HOP = travel.FARTHEST_JUMP   # the longest single jump; the engine sets it from the travel mode
FARTHEST_JUMP = travel.FARTHEST_JUMP      # the server undoes jumps much longer than this
# 3 s between hops, not 1. The 2026-11-25 trial in the Commons: hops 1 s apart lost the client
# three times in 31 hops; hops 3 s apart, 131 hops without a loss (Tools/Probes/probe_travel.py).
_HOP_SETTLE_SECONDS = 3.0
# A chain of hops (a trip longer than one jump) uses hops of at most this length, in every
# travel mode. Two ~9,900-unit hops 3 s apart lost the client twice (2026-11-26 01:30Z in
# Triton Avenue, and 07:42:57Z leaving Firecat Alley in Teleport mode). A single jump up to
# the mode's limit is unchanged.
CHAIN_HOP_UNITS = 5000.0
_nav_vertices = {}
_direct_teleport = Client.teleport


async def _zone_vertices(client):
    zone = await client.zone_name()
    if zone not in _nav_vertices:
        try:
            from src.teleport_math import load_wad, parse_nav_data
            wad = await load_wad(zone)
            vertices, _edges = parse_nav_data(await wad.get_file("zone.nav"))
            _nav_vertices[zone] = list(vertices)
        except Exception:
            _nav_vertices[zone] = []
    return zone, _nav_vertices[zone]


# 20 s, not 3: a teleport often lands on a zone door (the navigator's do by design), and a
# zone change within seconds of the previous one is refused by the server; the client then
# hangs or dies (2026-11-24 05:32Z: door of Ravenwood 8 s after arriving).
ZONE_SETTLE_SECONDS = 20.0
REFUSED_HOLD_SECONDS = 8.0
TELEPORT_GAP_SECONDS = 3.0  # rapid teleports in a row are what costs clients (see _HOP_SETTLE_SECONDS)
_settle = {"zone": None, "since": 0.0, "last": 0.0}


async def _wait_until_settled(client):
    """No teleport while a zone loads, in its first seconds, or right on the heels of another.

    Unproven as a cause, but several client deaths on 2026-11-22 came within seconds of
    entering a zone with teleports already going.
    """
    for _ in range(120):
        if not await client.is_loading():
            break
        await asyncio.sleep(0.25)
    else:
        # Still loading after 30 s. Moving him now, by any method, is how a zone change got
        # stuck on its loading screen for good (2026-11-25, Ravenwood's door).
        return False
    zone = await client.zone_name()
    if zone != _settle["zone"]:
        _settle.update(zone=zone, since=time.time())
    with contextlib.suppress(Exception):
        import world_state
        # A zone change no teleport saw: a door walked through. On 2026-11-26 (11:00Z) he
        # walked out of a Unicorn Way house, still "in" Unicorn Way as far as the teleports
        # knew. A 6,951-unit jump 1.5 s after the loading screen ended was undone, and the
        # client was lost.
        _settle["since"] = max(_settle["since"], world_state.loading_ended_at())
    while time.time() - _settle.get("refused", 0.0) < REFUSED_HOLD_SECONDS:
        if await client.in_battle():
            break
        await asyncio.sleep(0.25)
    wait = max(_settle["since"] + ZONE_SETTLE_SECONDS, _settle["last"] + TELEPORT_GAP_SECONDS) - time.time()
    if wait > 0:
        await asyncio.sleep(wait)
    _settle["last"] = time.time()
    return not await client.is_loading()


async def _walkable_near(client, xyz):
    """The zone's navigation point nearest to LAST_STRETCH away from xyz (250 to 900 away)."""
    with contextlib.suppress(Exception):
        _zone, vertices = await _zone_vertices(client)
        candidates = []
        for v in vertices:
            flat = ((v.x - xyz.x) ** 2 + (v.y - xyz.y) ** 2) ** 0.5
            if 250 <= flat <= 900 and abs(v.z - xyz.z) < 300:
                candidates.append((abs(flat - LAST_STRETCH), v))
        if candidates:
            return min(candidates, key=lambda c: c[0])[1]
    return None


async def _door_prompt(client):
    """The text of the interact prompt when it asks for X to go through a door, else None.

    Only "... to enter" prompts, and never in a Spiral Chamber: on 2026-11-25 the X pressed
    after walking up to the Spiral door opened the Spiral Map with Krokotopia picked, and
    the engine never uses the Spiral door itself (the player takes him to a new world)."""
    try:
        from src.utils import is_visible_by_path, get_window_from_path
        import phrases
        if not await is_visible_by_path(client, ["WorldView", "NPCRangeWin"]):
            return None
        if (await client.zone_name() or "").endswith("Teleporter"):
            return None
        window = await get_window_from_path(client.root_window, ["WorldView", "NPCRangeWin", "imgBackground", "NPCRangeTxtMessage"])
        text = (await window.maybe_text()) if window else ""
        if phrases.DOOR_PROMPT in text.lower() and phrases.DOOR_PROMPT_NOT not in text.lower():
            return text
    except Exception:
        pass
    return None


# A jump the server pulled back, or one that could not be made, must not simply be asked
# for again: the same target is refused for a while after two failures.
SNAP_BACK_BLOCK_SECONDS = 120.0
_last_jump = {"start": None, "target": None, "at": 0.0}
_refused_targets = {}
_scene_skips = {"at": 0.0}  # when a teleport last stood down for a scene


def _target_key(xyz):
    return (round(xyz.x / 200), round(xyz.y / 200))


def _note_refusal(xyz):
    count, _ = _refused_targets.get(_target_key(xyz), (0, 0.0))
    _refused_targets[_target_key(xyz)] = (count + 1, time.time())


async def _teleport_in_hops(self, xyz, yaw=None, **kwargs):
    with contextlib.suppress(Exception):
        # Was the previous jump undone? He is back where it started and not where it went.
        if _last_jump["target"] is not None and time.time() - _last_jump["at"] < 30:
            here = await self.body.position()
            if here.distance(_last_jump["start"]) < 300 and here.distance(_last_jump["target"]) > 600:
                trail("teleport_snapped_back", to=_short(_last_jump["target"]))
                _note_refusal(_last_jump["target"])
                remember_refusal(await self.zone_name(), _last_jump["target"])
            _last_jump["target"] = None
        count, when = _refused_targets.get(_target_key(xyz), (0, 0.0))
        if count >= 2 and time.time() - when < SNAP_BACK_BLOCK_SECONDS:
            trail("teleport_blocked", to=_short(xyz), failures=count)
            await asyncio.sleep(2)  # callers loop on this; do not let them spin
            return
        if count and time.time() - when >= SNAP_BACK_BLOCK_SECONDS:
            _refused_targets.pop(_target_key(xyz), None)
    settled = True
    with contextlib.suppress(Exception):
        settled = await _wait_until_settled(self)
    if not settled:
        trail("teleport_skipped", reason="still loading")
        return
    with contextlib.suppress(Exception):
        if await self.in_battle():
            trail("teleport_skipped", reason="in a duel")
            return
    # Not while the game plays a conversation or a cinematic: the client was lost to the
    # first teleport after Bartleby's scene (2026-11-25 11:50:02Z), made while it still ran.
    scene = None
    with contextlib.suppress(Exception):
        import world_state
        scene = await world_state.wait_out_scene(self)
    if scene:
        _scene_skips["at"] = time.time()
        trail("teleport_skipped", reason=f"{scene} still playing")
        return
    with contextlib.suppress(Exception):
        zone_now = await self.zone_name()
        here_now = await self.body.position()
        if here_now.distance(xyz) > 600 and near_refusal(zone_now, xyz):
            import travel
            trail("teleport_avoided", reason="the game refused a jump near here before", to=_short(xyz))
            doors = []
            with contextlib.suppress(Exception):
                import zone_volumes
                for name, (cx, cy, _cz) in zone_volumes.volumes(zone_now).items():
                    if zone_volumes.is_door_name(name) and ((cx - xyz.x) ** 2 + (cy - xyz.y) ** 2) ** 0.5 > 500:
                        doors.append((cx, cy, 260.0))
            outcome = await asyncio.wait_for(travel.walk(self, xyz, trail, doors), 180)
            trail("walked", outcome=outcome, at=_short(await self.body.position()), to=_short(xyz))
            if outcome != "door in the way":
                return None
            # Walking would change zones on the way: teleport after all.
    try:
        current = await self.body.position()
        if current.distance(xyz) > MAX_TELEPORT_HOP:
            zone, vertices = await _zone_vertices(self)
            for _ in range(16):
                remaining = current.distance(xyz)
                if remaining <= MAX_TELEPORT_HOP or not vertices:
                    break
                limit = min(MAX_TELEPORT_HOP, CHAIN_HOP_UNITS)
                closer = [v for v in vertices if current.distance(v) <= limit and v.distance(xyz) < remaining - 500]
                if closer:
                    hop = min(closer, key=lambda v: v.distance(xyz))
                else:
                    # A winding street: follow the walking route instead of the straight line.
                    hop = travel.route_hop(await travel.graph_for(self), current, xyz, limit)
                    if hop is None or current.distance(hop) < 300:
                        break
                    hop = XYZ(hop.x, hop.y, hop.z)
                trail("hop", to=_short(hop), length=round(current.distance(hop)), left=round(hop.distance(xyz)))
                await _direct_teleport(self, hop, **kwargs)
                _settle["last"] = time.time()
                await asyncio.sleep(_HOP_SETTLE_SECONDS + (1.0 if current.distance(hop) > 3000 else 0.0))
                if await self.in_battle() or await self.is_loading() or await self.zone_name() != zone:
                    return  # a duel or a door took over; the caller looks again afterwards
                landed = await self.body.position()
                if landed.distance(hop) > 300:
                    # This hop was refused; do not keep trying from a stale position. It is
                    # remembered like a snap-back, at the hop and at the goal: on 2026-11-26
                    # (10:56Z, Unicorn Way) the same 4,800-unit hop toward a goal 16,000 units
                    # off was refused six times in 25 s, each retry aimed a few hundred units
                    # apart so none counted as the same target, and the client was lost.
                    trail("hop_refused", to=_short(hop), goal=_short(xyz))
                    with contextlib.suppress(Exception):
                        remember_refusal(zone, hop)
                        remember_refusal(zone, xyz)
                    break
                current = landed
    except Exception:
        pass  # any trouble planning hops falls back to the plain teleport
    with contextlib.suppress(Exception):
        import travel
        here = await self.body.position()
        if here.distance(xyz) > travel.final_jump_limit(MAX_TELEPORT_HOP):
            # No chain of hops reached within range. The server undoes a jump this long, and
            # the caller retrying it is how the client froze (2026-11-24, 36,000 units in
            # Triton Avenue, three times in a row). Better not to move at all. (Hops that
            # could not be chained end in one jump, as long as that is within the server's reach.)
            trail("teleport_too_far", distance=round(here.distance(xyz)), to=_short(xyz))
            _note_refusal(xyz)
            with contextlib.suppress(Exception):
                remember_refusal(await self.zone_name(), xyz)   # the next try near here walks
            return
    with contextlib.suppress(Exception):
        await remember_ground_near(self, xyz)
    _last_jump.update(start=await self.body.position(), target=xyz, at=time.time())
    try:
        return await _direct_teleport(self, xyz, yaw, **kwargs)
    finally:
        # The gap to the next teleport counts from this jump, not from when this call began:
        # a call that hopped for 10 s was followed by another jump 0.4 s later, then a third,
        # and the client was lost (2026-11-25 23:19Z, taking wisps in the Commons).
        _settle["last"] = time.time()


Client.teleport = _teleport_in_hops



# --- 8. a real ground height when the ground query fails ---------------------------
#
# The teleport hook disables two checks in the client's movement step so that a
# teleport is always applied: "nothing in the way" and "ground found". Upstream
# replaces both conditional jumps with nops. With the ground check gone, the step
# copies the ground height from a stack slot the failed query never wrote. On
# Windows that slot evidently still holds the height from the last successful
# query, so a wizard teleported to a quest marker far below the street pops up at
# the height he last stood on; Deimos depends on this (quest markers and its zone
# search sit hundreds of units under the ground). Under this runtime the slot holds
# junk: on 2026-11-22 the client died four times, every time with the wizard where
# there was no ground and moving.
#
# The 14 bytes at the second jump are
#     74 24                 je   skip_step
#     F3 0F 10 44 24 54     movss xmm0, [rsp+54h]      ; queried ground height
#     F3 0F 11 44 24 68     movss [rsp+68h], xmm0
# They are replaced by a jump to a short routine in the hook code cave that does
# on purpose what Windows does by accident: remember the height of every successful
# query, and use the remembered one when a query fails.

from wizwalker import XYZ
from wizwalker.memory.hooks import MovementTeleportHook
from wizwalker.utils import maybe_wait_for_value_with_timeout

_GROUND_STEP_ORIGINAL = bytes.fromhex("7424 f30f10442454 f30f11442468")
_upstream_teleport_prehook = MovementTeleportHook.prehook
_upstream_teleport_unhook = MovementTeleportHook.unhook


def ground_step_patch(site: int, cave: int, remembered: int):
    """Returns (bytes for the cave, bytes for the site). `remembered` is a 4-byte float slot."""
    slot = struct.pack("<Q", remembered)
    body = (
        b"\x84\xC0"                  # test al, al           ; did the ground query succeed?
        b"\x74\x15"                  # je   no_ground
        b"\xF3\x0F\x10\x44\x24\x54"  # movss xmm0, [rsp+54h] ; queried ground height
        b"\x66\x0F\x7E\xC0"          # movd eax, xmm0
        b"\xA3" + slot +             # mov  [remembered], eax
        b"\xEB\x0D"                  # jmp  store
        b"\xA1" + slot +             # no_ground: mov eax, [remembered]
        b"\x66\x0F\x6E\xC0"          # movd xmm0, eax
        b"\xF3\x0F\x11\x44\x24\x68"  # store: movss [rsp+68h], xmm0
    )
    resume = site + len(_GROUND_STEP_ORIGINAL)
    body += b"\xE9" + struct.pack("<i", resume - (cave + len(body) + 5))
    jump = b"\xE9" + struct.pack("<i", cave - (site + 5))
    return body, jump + b"\x90" * (len(_GROUND_STEP_ORIGINAL) - len(jump))


async def _teleport_prehook_with_ground_memory(self):
    await _upstream_teleport_prehook(self)
    self._ground_step = None
    self.remembered_ground = None
    site = self._collision_je_addrs[1]
    original = self._old_collision_jes_bytes[1] + await self.read_bytes(site + 2, len(_GROUND_STEP_ORIGINAL) - 2)
    if original != _GROUND_STEP_ORIGINAL:
        return  # not the code this was written for; leave upstream's behaviour
    remembered = self.hook_handler.process.allocate(8)
    await self.write_bytes(remembered, struct.pack("<f", 0.0))
    cave = await self.hook_handler._allocate_autobot_bytes(64)
    body, jump = ground_step_patch(site, cave, remembered)
    await self.write_bytes(cave, body)
    await self.write_bytes(site, jump)
    self._ground_step = (site, original)
    self.remembered_ground = remembered


async def _teleport_unhook_restoring_ground_step(self):
    patched = getattr(self, "_ground_step", None)
    if patched:
        await self.write_bytes(*patched)
        self._ground_step = None
    await _upstream_teleport_unhook(self)
    remembered = getattr(self, "remembered_ground", None)
    if remembered:
        with contextlib.suppress(Exception):
            await self.free(remembered)


MovementTeleportHook.prehook = _teleport_prehook_with_ground_memory
MovementTeleportHook.unhook = _teleport_unhook_restoring_ground_step


async def seed_ground_height(client) -> bool:
    """Before the first movement, remember the height the wizard is standing at now."""
    hook = client.hook_handler._active_hooks.get(MovementTeleportHook)
    remembered = getattr(hook, "remembered_ground", None)
    if not remembered:
        return False
    position = await client.body.position()
    await client.hook_handler.write_bytes(remembered, struct.pack("<f", position.z))
    return True


# Upstream forces the movement step for a teleport by patching two conditional jumps in
# the client's movement function before every teleport, and its hook writes the original
# bytes back from inside the game each time. Rewriting code that is running is what this
# runtime tolerates least: besides the junk-height deaths above, the client died during
# runs of back-to-back teleports on ordinary ground (19:48 and 20:47 on 2026-11-22).
# Here nothing in the client's code changes after the hooks are in. The hook only places
# the position, and the movement step is run the way a player runs it: a tap of the
# walk key. A second tap at the new place takes the wizard to ground height and makes
# the client report where he is.

from wizwalker import Keycode
from wizwalker import utils as _wizwalker_utils

TELEPORT_TAP_SECONDS = 0.05
TELEPORT_TAP_ATTEMPTS = 8


async def _teleport_bytecode_without_restore(self, packed_exports):
    packed_should_update = bytearray(packed_exports[0][1])
    packed_should_update[0] += 12
    packed_z = bytearray(packed_exports[0][1])
    packed_z[0] += 8
    packed_target_addr = bytearray(packed_exports[0][1])
    packed_target_addr[0] += 13

    # Kept so upstream's unhook writes back exactly what was there.
    jumps = await self.hook_handler.client._get_je_instruction_forward_backwards()
    self._old_jes_bytes = (await self.hook_handler.read_bytes(jumps[0], 8), await self.hook_handler.read_bytes(jumps[1], 8))

    return (
        b"\x50"  # push rax
        b"\x48\xa1" + packed_target_addr +  # mov rax,[target_object_addr]
        b"\x48\x39\xC1"  # cmp rcx,rax
        b"\x58"  # pop rax
        b"\x0F\x84\x05\x00\x00\x00"  # je +5 (this is the wizard)
        b"\xE9\x46\x00\x00\x00"  # jmp to the original bytes
        b"\x50"  # push rax
        b"\xA0" + packed_should_update +  # mov al,[should_update]
        b"\x84\xC0"  # test al,al
        b"\x58"  # pop rax
        b"\x0F\x85\x05\x00\x00\x00"  # jne +5 (a teleport is waiting)
        b"\xE9\x2E\x00\x00\x00"  # jmp to the original bytes
        b"\x50"  # push rax
        b"\x48\xA1" + packed_exports[0][1] +  # mov rax,[new_pos]
        b"\x48\x89\x02"  # mov [rdx],rax
        b"\xA1" + packed_z +  # mov eax,[new_pos.z]
        b"\x89\x42\x08"  # mov [rdx+8],eax
        b"\x48\xB8\x00\x00\x00\x00\x00\x00\x00\x00"  # mov rax,0
        b"\xA2" + packed_should_update +  # mov [should_update],al
        b"\x58"  # pop rax
        b"\x57"  # push rdi (original)
        b"\x48\x83\xEC\x20"  # sub rsp,20h (original)
    )


async def _teleport_object_by_stepping(self, object_address, xyz, wait_on_inuse=True, wait_on_inuse_timeout=1.0,
                                       purge_on_after_unuser_fixer=True, purge_on_after_unuser_fixer_timeout=0.6):
    if not self.hook_handler._check_if_hook_active(MovementTeleportHook):
        raise RuntimeError("Movement teleport not active")
    if await self._teleport_helper.should_update():
        if not wait_on_inuse:
            raise ValueError("Tried to teleport while should update bool is set")
        await maybe_wait_for_value_with_timeout(self._teleport_helper.should_update, value=False, timeout=wait_on_inuse_timeout)
    await self._teleport_helper.write_target_object_address(object_address)
    await self._teleport_helper.write_position(xyz)
    await self._teleport_helper.write_should_update(True)
    applied = False
    for _ in range(TELEPORT_TAP_ATTEMPTS):
        await _wizwalker_utils.timed_send_key(self.window_handle, Keycode.W, TELEPORT_TAP_SECONDS)
        await asyncio.sleep(0.03)
        if not await self._teleport_helper.should_update():
            applied = True
            break
    if not applied:
        # The movement step is not running: the game has hold of the wizard (a mob is
        # pulling him into a duel, or a scripted move). On 2026-11-23 two refused teleports
        # in a row during such a pull were followed by a third, and the client died 0.4 s
        # after it. So a refusal now blocks teleports for a while.
        await self._teleport_helper.write_should_update(False)
        _settle["refused"] = time.time()
        trail("teleport_refused", hold_seconds=REFUSED_HOLD_SECONDS)
        with contextlib.suppress(Exception):
            if not await self.in_battle():   # a duel pulling him in refuses a jump anywhere
                remember_refusal(await self.zone_name(), xyz)
        return
    await asyncio.sleep(0.05)
    await _wizwalker_utils.timed_send_key(self.window_handle, Keycode.W, TELEPORT_TAP_SECONDS)


# 2026-11-24: the walk-tap teleport above still kills the client. A test that did nothing
# but teleport (Tools/Probes/probe_teleports.py) lost the client within a minute in the Commons,
# and every loss with known last actions came a few teleports into a run of them. The
# hook forces the movement step past its collision and ground checks, and whatever those
# checks would have set up is then used uninitialised (the ground height was one such
# value; there are evidently more). So the wizard is no longer moved through the hook at
# all: his position is written directly and one ordinary walk step follows, with every
# check in the client running as it does for a player. The step reports the new place.
# ...and that was withdrawn the same night: after direct placements the zone server closed
# the connection on the next zone change, twice in a row, leaving the game on its loading
# screen for good. The server evidently only takes a far move from the hooked step. So the
# hook teleport is the default again and direct placement is opt-in for experiments.
PLACE_DIRECTLY = os.environ.get("ENGINE_TELEPORT", "hook") == "place"


async def _teleport_object_by_placing(self, object_address, xyz, *args, **kwargs):
    player = await self.client_object.read_base_address()
    if not PLACE_DIRECTLY or object_address != player:
        return await _teleport_object_by_stepping(self, object_address, xyz, *args, **kwargs)
    await self.body.write_position(xyz)
    await _wizwalker_utils.timed_send_key(self.window_handle, Keycode.W, TELEPORT_TAP_SECONDS)
    await asyncio.sleep(0.1)
    await _wizwalker_utils.timed_send_key(self.window_handle, Keycode.W, TELEPORT_TAP_SECONDS)


MovementTeleportHook.bytecode_generator = _teleport_bytecode_without_restore
Client._teleport_object = _teleport_object_by_placing


# The height to fall back on is better taken from the zone's own navigation points than
# from wherever the wizard last stood: they are walkable ground, and they are known for
# the place he is being sent to.

def _nearby_vertices(vertices, xyz, radius):
    return [v for v in vertices if (v.x - xyz.x) ** 2 + (v.y - xyz.y) ** 2 <= radius * radius]


OFF_MAP_DISTANCE = 900.0


async def off_the_map(client):
    """True when the wizard stands far from every walkable point of his zone.

    2026-11-25: walking the last steps toward the Nightside gate carried him off the edge of
    the Commons into the clouds. He logged back in there, every teleport from that spot was
    refused, and the client hung. Buildings are left out: their navigation points are not
    the floor (see rescue_if_underground).
    """
    zone, vertices = await _zone_vertices(client)
    if not vertices or "/Interiors/" in (zone or ""):
        return False
    here = await client.body.position()
    nearest = min((v.x - here.x) ** 2 + (v.y - here.y) ** 2 for v in vertices) ** 0.5
    return nearest > OFF_MAP_DISTANCE


async def remember_ground_near(client, xyz, radius: float = 2500.0) -> bool:
    """Set the fallback ground height to that of the navigation point nearest to xyz."""
    hook = client.hook_handler._active_hooks.get(MovementTeleportHook)
    remembered = getattr(hook, "remembered_ground", None)
    if not remembered:
        return False
    _zone, vertices = await _zone_vertices(client)
    near = _nearby_vertices(vertices, xyz, radius)
    if not near:
        return False
    best = min(near, key=lambda v: (v.x - xyz.x) ** 2 + (v.y - xyz.y) ** 2)
    await client.hook_handler.write_bytes(remembered, struct.pack("<f", best.z))
    return True


async def rescue_if_underground(client, depth: float = 300.0):
    """If the wizard sits far below every navigation point around him, lift him onto the nearest one.

    Returns the point used, or None. Quest markers can lie hundreds of units under the street;
    a wizard who was left there (by an earlier run, or by logging in at such a spot) is under
    the map with nothing to walk on.
    """
    position = await client.body.position()
    _zone, vertices = await _zone_vertices(client)
    if "/Interiors/" in (_zone or ""):
        # Inside buildings the navigation points are not the floor: the Fire and Storm
        # schools have them about 450 units above it, so a wizard standing at the door was
        # "lifted" to 551 again and again (2026-11-24). Rooms have no under-the-map to fall
        # into, so the rescue stays out of them.
        return None
    near = _nearby_vertices(vertices, position, 800.0)
    if not near:
        return None
    level = min(near, key=lambda v: abs(v.z - position.z))
    if position.z >= level.z - depth:
        return None
    await client.teleport(XYZ(position.x, position.y, level.z))
    return level


# --- 9. messages to a client that has died ------------------------------------------
#
# wizwalker sends keys and clicks with SendMessageW, which waits for the game's window
# to answer. A client whose window is gone but whose process lingers never answers, and
# the whole engine stopped with it (seen twice). With a timeout the engine notices the
# loss and can start the game again.

from ctypes import wintypes as _wintypes

_user32 = ctypes.windll.user32
_SMTO_ABORTIFHUNG = 0x0002
_user32.SendMessageTimeoutW.argtypes = [_wintypes.HWND, _wintypes.UINT, _wintypes.WPARAM, _wintypes.LPARAM,
                                        _wintypes.UINT, _wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
_user32.SendMessageTimeoutW.restype = ctypes.c_size_t


_WM_KEYDOWN = 0x0100


def _send_message_with_timeout(window, message, wparam, lparam):
    if message == _WM_KEYDOWN and _user32.GetForegroundWindow() != window:
        # A modifier stuck down in the runtime turns this key into a combination the game
        # ignores. Deimos often presses a key once and then waits for its effect (teleport
        # home, then wait for the loading screen), so one swallowed key strands the wizard.
        # Clear it now rather than at the watchdog's next look.
        release_stuck_modifiers(False, background_seconds=0.0)
    result = ctypes.c_size_t(0)
    _user32.SendMessageTimeoutW(window, message, wparam, lparam, _SMTO_ABORTIFHUNG, 2000, ctypes.byref(result))
    return result.value


_user32.SendMessageW = _send_message_with_timeout


# --- 10. flight recorder ---------------------------------------------------------------
#
# The client freezes or dies some seconds after something the engine did, and the engine's
# ordinary log does not say what that was. Every action that touches the client (keys,
# clicks, teleports, code writes, lifts) is kept in a short ring and appended to a file,
# so the last actions before a loss can be compared across losses.
import collections as _collections

import state_store

_TRAIL = _collections.deque(maxlen=60)
_trail_file = {"handle": None}


def set_trail_file(path):
    old, _trail_file["handle"] = _trail_file["handle"], None
    if old is not None:
        with contextlib.suppress(Exception):
            old.close()
    with contextlib.suppress(OSError):
        # Kept under a set size (state_store.LOGS): a new part is started once it is full.
        _trail_file["handle"] = state_store.open_log(path)
    # The places the game refused a jump are learned data, shared by every wizard (state_store.py).
    _refusals["store"] = state_store.open_store(os.path.dirname(os.path.abspath(path))).handle("teleport-refusals")


# Where the game refused or undid a teleport, kept between runs (zone, x, y). A refused jump
# has been followed by a lost client again and again, and in the same places: Triton
# Avenue's far west lost the client twice on 2026-11-24/25 and again on 2026-11-26 08:03Z,
# the jump refused 4 s before. Near a spot like that the wizard walks instead.
REFUSED_NEAR = 1500.0
REFUSALS_BEFORE_WALKING = 2
_refusals = {"path": None, "spots": None}


def _refusal_store():
    """The learned-data store of refusals (state_store.py), set by set_trail_file; in memory until then."""
    if _refusals.get("store") is None:
        _refusals["store"] = state_store.Store(None).handle("teleport-refusals")
    return _refusals["store"]


def _refusal_spots() -> list:
    """[(zone, x, y)] of the refusals still in force (state_store: each one expires, at most 300)."""
    with contextlib.suppress(Exception):
        return _refusal_store().spots()
    return []


def remember_refusal(zone, xyz):
    if not zone or xyz is None:
        return
    with contextlib.suppress(Exception):
        _refusal_store().add_spot(zone, round(xyz.x), round(xyz.y))


def near_refusal(zone, xyz) -> bool:
    """Two or more refusals near here (one undone jump in a busy hub is not a pattern: a
    single snap-back in The Commons made every trip there walk, straight back through the
    Nightside portal, 2026-11-26 09:10Z)."""
    near = [1 for z, x, y in _refusal_spots()
            if z == zone and ((x - xyz.x) ** 2 + (y - xyz.y) ** 2) ** 0.5 < REFUSED_NEAR]
    return len(near) >= REFUSALS_BEFORE_WALKING


def trail(kind, **data):
    stamp = time.time()
    line = time.strftime("%H:%M:%S", time.gmtime(stamp)) + f".{int(stamp * 1000) % 1000:03d} {kind} " + \
        " ".join(f"{k}={v}" for k, v in data.items())
    _TRAIL.append(line)
    handle = _trail_file["handle"]
    if handle:
        with contextlib.suppress(Exception):
            handle.write(line + "\n")
            handle.flush()


def last_actions(count=25):
    return list(_TRAIL)[-count:]


def _short(xyz):
    return f"({xyz.x:.0f},{xyz.y:.0f},{xyz.z:.0f})"


after_teleport_pause = 0.0  # set by the engine while a zone search runs
walk_last_stretch = False  # set by the engine while the navigator travels between zones
LAST_STRETCH = 450.0

ZONE_CHANGE_GAP_SECONDS = 20.0
_ZONE_CHANGE_KEYS = ("HOME", "END", "PAGE_UP")
_zone_clock = {"zone": None, "since": 0.0}


def seconds_in_zone():
    return time.time() - _zone_clock["since"]


before_key = None  # the engine may set an async callback(client, key_name) that runs before every key

_plain_send_key = Client.send_key


async def _send_key_recorded(self, key, seconds: float = 0):
    await lifecycle.gate.check("key")
    # No keys into a loading screen. wizsprinter's navigator pressed its go-home key every
    # 0.65 s straight through one, and that zone change never completed (2026-11-24).
    with contextlib.suppress(Exception):
        waited = time.time()
        while await self.is_loading() and time.time() - waited < 60:
            await asyncio.sleep(0.25)
    # ...and no second zone change on the heels of the first. Going home 8 s after walking
    # out of the dorm got "Unable to find your zone on server (connect too long?)" and a
    # loading screen that never ended (2026-11-24); the earlier loading hangs fit the same.
    name = getattr(key, "name", str(key))
    with contextlib.suppress(Exception):
        zone = await self.zone_name()
        if zone != _zone_clock["zone"]:
            _zone_clock.update(zone=zone, since=time.time())
        if name in _ZONE_CHANGE_KEYS:
            wait = _zone_clock["since"] + ZONE_CHANGE_GAP_SECONDS - time.time()
            if wait > 0:
                trail("zone_change_held", key=name, seconds=round(wait, 1))
                await asyncio.sleep(wait)
    if before_key is not None:
        with contextlib.suppress(Exception):
            await before_key(self, name)
    await lifecycle.gate.check(f"key {name}")   # the waits above can outlast a stop or a restart
    trail("key", key=name, seconds=seconds)
    _last_keys[name] = time.time()
    return await _plain_send_key(self, key, seconds)


_last_keys = {}


def last_key_at(name) -> float:
    """When the engine last pressed this key (0 if never)."""
    return _last_keys.get(name, 0.0)


Client.send_key = _send_key_recorded

_hop_teleport = Client.teleport


_walking = {"on": False}


async def _walk_instead(self, xyz):
    """Travel mode "walk" (travel.py): walk there along the zone's paths. True when nothing
    is left for a teleport to do (he arrived, or a duel, a loading screen or a door took over)."""
    if travel.mode() != "walk" or walk_last_stretch or _walking["on"]:
        return False
    try:
        if "/Interiors/" in (await self.zone_name() or ""):
            # Rooms are small and full of furniture: walking the dorm bumped into the bank
            # chest and opened it (2026-11-26). Indoors a move stays a teleport.
            return False
        here = await self.body.position()
        if travel.flat(here, xyz) <= travel.WALK_FROM:
            return False  # a lift out of the ground or a step onto an NPC: a teleport
        import world_state
        if await world_state.wait_out_scene(self):
            trail("walk_skipped", reason="a scene is playing")
            return True
        _walking["on"] = True
        try:
            outcome = await travel.walk(self, xyz, trail)
        finally:
            _walking["on"] = False
        trail("walked", outcome=outcome, at=_short(await self.body.position()), to=_short(xyz))
        return outcome in ("arrived", "interrupted")
    except Exception as exc:  # noqa: BLE001
        trail("walk_failed", error=type(exc).__name__)
        return False


# Every move, key and click asks lifecycle.gate first. A trip the navigator was on kept
# teleporting after the engine had stopped and closed (2026-11-26 07:25Z: teleports 2 and 8 s
# after "closed", then a re-attach), and after a stall the old loops kept going next to the
# new ones: Deimos's navigator catches everything, the cancellation included. Code from a
# stopped session, an older set of loops or a retired task is refused (lifecycle.py).
lifecycle.gate.recorder = lambda what, who: trail("refused", what=what, task=who)

_plain_goto = Client.goto


async def _goto_gated(self, x, y, *args, **kwargs):
    await lifecycle.gate.check("walk")
    return await _plain_goto(self, x, y, *args, **kwargs)


Client.goto = _goto_gated

# Keys sent straight through wizwalker's helpers (its goto, the teleport's taps of W) too.
_plain_timed_send_key = _wizwalker_utils.timed_send_key
_plain_send_hotkey = getattr(_wizwalker_utils, "send_hotkey", None)


async def _timed_send_key_gated(window_handle, key, seconds):
    await lifecycle.gate.check("key")
    return await _plain_timed_send_key(window_handle, key, seconds)


async def _send_hotkey_gated(window_handle, modifiers, key):
    await lifecycle.gate.check("hotkey")
    return await _plain_send_hotkey(window_handle, modifiers, key)


_wizwalker_utils.timed_send_key = _timed_send_key_gated
if _plain_send_hotkey is not None:
    _wizwalker_utils.send_hotkey = _send_hotkey_gated


# A move this short on level ground is walked, in every travel mode. Chasing a mob in a
# street made a teleport every 3-5 s of 12 to 281 units (seven in 30 s); the next one was
# refused and the client was lost 4 s later (2026-11-26 07:57Z, Unicorn Way). A lift out of
# the ground (a height change) and a door's last stretch stay teleports.
SHORT_STEP_UNITS = 300.0
SHORT_STEP_HEIGHT = 60.0


async def _walk_short_step(self, here, xyz) -> bool:
    """True when a short level move was made on foot."""
    if walk_last_stretch or here is None:
        return False
    flat_distance = ((here.x - xyz.x) ** 2 + (here.y - xyz.y) ** 2) ** 0.5
    if flat_distance >= SHORT_STEP_UNITS or abs(here.z - xyz.z) >= SHORT_STEP_HEIGHT:
        return False
    with contextlib.suppress(Exception):
        if await self.in_battle() or await self.is_loading():
            return False
    trail("short_step_walked", distance=round(flat_distance))
    with contextlib.suppress(Exception):
        await self.goto(xyz.x, xyz.y)
    with contextlib.suppress(Exception):
        after = await self.body.position()
        return ((after.x - xyz.x) ** 2 + (after.y - xyz.y) ** 2) ** 0.5 < 80
    return False


async def _teleport_recorded(self, xyz, *args, **kwargs):
    await lifecycle.gate.check("teleport")
    here = None
    with contextlib.suppress(Exception):
        here = await self.body.position()
        trail("teleport", zone=await self.zone_name(), start=_short(here), to=_short(xyz), distance=round(here.distance(xyz)))
    if await _walk_short_step(self, here, xyz):
        return None
    if await _walk_instead(self, xyz):
        return None  # walked; what walking could not reach is left to the hops below
    if walk_last_stretch:
        # The navigator teleports straight onto zone doors. Landing on the door's trigger
        # mid-teleport lost the client three times at the same door (Ravenwood's exit,
        # 2026-11-24). Land short of it and walk in, as a player does.
        result = None
        count, when = _refused_targets.get(_target_key(xyz), (0, 0.0))
        if count >= 2 and time.time() - when < SNAP_BACK_BLOCK_SECONDS:
            # This door did not let him in twice running. Jumping at it again every few
            # seconds is how the client was lost at the Nightside gate (2026-11-25).
            trail("door_blocked", to=_short(xyz), failures=count)
            await asyncio.sleep(3)
            return None
        with contextlib.suppress(Exception):
            zone = await self.zone_name()
            here = await self.body.position()
            span = here.distance(xyz)
            if span > LAST_STRETCH + 200:
                # Land on a walkable point of the zone about LAST_STRETCH short of the door. A
                # point on the straight line toward it can hang over nothing: near the
                # Nightside gate that put him in the clouds off the edge of the Commons.
                short = await _walkable_near(self, xyz)
                if short is None:
                    part = (span - LAST_STRETCH) / span
                    short = XYZ(here.x + (xyz.x - here.x) * part, here.y + (xyz.y - here.y) * part, xyz.z)
                asked = time.time()
                result = await _hop_teleport(self, short, *args, **kwargs)
                if _scene_skips["at"] >= asked:
                    return result  # a scene is playing; not the door's fault, and no walking into it
                await asyncio.sleep(1.0)
                landed = await self.body.position()
                if landed.distance(short) > 400:
                    trail("walk_in_skipped", reason="the jump did not land", to=_short(xyz))
                    _note_refusal(xyz)
                    return result
            import world_state
            scene = await world_state.wait_out_scene(self)
            if scene:
                trail("walk_in_skipped", reason=f"{scene} still playing", to=_short(xyz))
                return result
            trail("walk_in", to=_short(xyz))
            await self.goto(xyz.x, xyz.y)
            await asyncio.sleep(0.5)
            if await self.zone_name() == zone and not await self.is_loading():
                # Not through yet: some doors want X pressed (a "Press X to enter" prompt).
                prompt = await _door_prompt(self)
                if prompt:
                    trail("door_press_x", to=_short(xyz), prompt=prompt[:60])
                    await self.send_key(Keycode.X, 0.1)
                    await asyncio.sleep(2)
                if await self.zone_name() == zone and not await self.is_loading():
                    now = await self.body.position()
                    if now.distance(xyz) > 250:
                        _note_refusal(xyz)  # the door kept him out; two of these block it for a while
                        trail("walk_in_failed", to=_short(xyz), left=round(now.distance(xyz)))
    else:
        result = await _hop_teleport(self, xyz, *args, **kwargs)
    with contextlib.suppress(Exception):
        trail("teleport_done", at=_short(await self.body.position()))
    if after_teleport_pause:
        await asyncio.sleep(after_teleport_pause)
    return result


Client.teleport = _teleport_recorded

from wizwalker.mouse_handler import MouseHandler as _MouseHandler

_plain_click = _MouseHandler.click


async def _click_recorded(self, x, y, *args, **kwargs):
    await lifecycle.gate.check("click")
    trail("click", x=x, y=y)
    return await _plain_click(self, x, y, *args, **kwargs)


_MouseHandler.click = _click_recorded

_plain_inside = _write_from_inside


def _write_from_inside_recorded(reader, address, value):
    ok = _plain_inside(reader, address, value)
    trail("code_write", address=hex(address), size=len(value), ok=ok)
    return ok


_write_from_inside = _write_from_inside_recorded

_plain_rescue = rescue_if_underground


async def rescue_if_underground(client, depth: float = 300.0):
    lifted = await _plain_rescue(client, depth)
    if lifted is not None:
        trail("lifted", to=_short(lifted))
    return lifted


# --- 11. short window texts ---------------------------------------------------------------
#
# The client keeps strings of up to seven characters inside the string object itself and
# longer ones behind a pointer. wizwalker's Window.maybe_text always follows the pointer,
# so "Yes", "No", "OK" and "Train" came back empty or as stray symbols: quest menus with
# short labels were skipped and declining buttons were never recognised (found by the
# spell training work, 2026-11-24). Capacity sits at +24; below 8 the text is inline.
from wizwalker.memory.memory_objects.window import Window as _Window

_pointer_maybe_text = _Window.maybe_text


async def _maybe_text_with_inline(self, *, check_type: bool = False) -> str:
    try:
        offset = 712 if await self.maybe_read_type_name() in ("ControlText", "ControlList") else 736
        base = await self.read_base_address() + offset
        length = await self.read_typed(base + 16, Primitive.int32)
        capacity = await self.read_typed(base + 24, Primitive.int32)
        if length == 0:
            return ""
        if 0 < length <= 7 and 0 <= capacity < 8:  # inline holds at most 7; anything else is not this layout
            return (await self.read_bytes(base, length * 2)).decode("utf-16-le", errors="replace")
    except Exception:
        pass
    return await _pointer_maybe_text(self, check_type=check_type)


_Window.maybe_text = _maybe_text_with_inline


# --- 12. the hand on newer client builds ------------------------------------------------
#
# r815378 (2026-11-25): every duel was passed from the first round. This build has an
# eighth card window whose visible flag is set while it holds no spell. wizwalker counts
# every visible card window as a card, and the combat code waits for each card's spell
# with a time limit, so one empty slot made the whole hand read time out and come back
# empty. Here a card window counts only when it holds a spell. The spell pointer itself is
# still at 1104 on r815378; in case a later build moves it, a pointer that does not lead
# to a readable spell name makes the engine look for the field nearby.
from wizwalker.combat.handler import CombatHandler as _CombatHandler
from wizwalker.combat.card import CombatCard as _CombatCard
from wizwalker.memory.memory_objects.enums import WindowFlags as _WindowFlags
from wizwalker.memory.memory_objects.window import Window as _DuelWindow
from wizwalker.memory.memory_objects.spell import DynamicGraphicalSpell as _GraphicalSpell
from wizwalker.memory.memory_objects.combat_participant import DynamicCombatParticipant as _Participant

# Where a card window keeps the pointer to its spell. 1104 up to r814545; on r815378 the
# spell sits 8 bytes further on (a duel timeline on 2026-11-25: 1104 held 0 while 1112 held
# "Heartbeat" whenever the card was on screen), and the greyed-out flag with it.
_CARD_SPELL_OFFSETS = (1104, 1112)
_CARD_GRAYED_OFFSET = 1208
_card_field = {"spell": None}
scan_reports = []  # read by the engine for its combat report


async def _spell_name_at(window, pointer):
    """The spell's name if `pointer` leads to a spell, else None."""
    if not 0x10000 < pointer < 0x7FFFFFFFFFFF:
        return None
    try:
        template = await _GraphicalSpell(window.hook_handler, pointer).spell_template()
        name = await template.name() if template else None
    except Exception:
        return None
    if name and len(name) < 80 and name.isprintable():
        return name
    return None


async def _card_graphical_spell(self, *, check_type: bool = False):
    if check_type and await self.maybe_read_type_name() != "SpellCheckBox":
        raise ValueError("This object is not a SpellCheckBox.")
    learned = _card_field["spell"]
    order = [learned] + [o for o in _CARD_SPELL_OFFSETS if o != learned] if learned else list(_CARD_SPELL_OFFSETS)
    for offset in order:
        pointer = await self.read_value_from_offset(offset, Primitive.int64)
        if not pointer:
            continue
        if offset == learned:
            return _GraphicalSpell(self.hook_handler, pointer)
        name = await _spell_name_at(self, pointer)
        if name:
            _card_field["spell"] = offset
            trail("card_spell_field", offset=offset, spell=name)
            scan_reports.append({"card_spell_offset": offset, "spell": name})
            return _GraphicalSpell(self.hook_handler, pointer)
    return None


async def _card_spell_grayed(self, *, check_type: bool = False):
    if check_type and await self.maybe_read_type_name() != "SpellCheckBox":
        raise ValueError("This object is not a SpellCheckBox.")
    moved = (_card_field["spell"] or _CARD_SPELL_OFFSETS[0]) - _CARD_SPELL_OFFSETS[0]
    return await self.read_value_from_offset(_CARD_GRAYED_OFFSET + moved, Primitive.bool)


# The duel members' windows (CombatantDataControl) moved their pointer to the
# CombatParticipant the same way: 1888 before, 8 bytes on in the same duels where the card
# spell sat at 1112 (2026-11-25: every member's health and pips read as garbage). A pointer
# is taken as a participant when its hand size (1 to 8, at either of its two known places)
# reads sensibly.
_PARTICIPANT_POINTER_OFFSETS = (1888, 1896)
_participant_field = {"offset": None}


async def _plausible_participant(window, pointer):
    if not 0x10000 < pointer < 0x7FFFFFFFFFFF:
        return False
    try:
        old = await window.read_typed(pointer + _OLD_MAX_HAND_SIZE, Primitive.int32)
        new = await window.read_typed(pointer + _OLD_MAX_HAND_SIZE + _PARTICIPANT_SHIFT, Primitive.int32)
    except Exception:
        return False
    return 1 <= old <= 8 or 1 <= new <= 8


async def _combat_participant(self, *, check_type: bool = False):
    if check_type and await self.maybe_read_type_name() != "CombatantDataControl":
        raise ValueError("This object is not a CombatantDataControl.")
    learned = _participant_field["offset"]
    order = [learned] + [o for o in _PARTICIPANT_POINTER_OFFSETS if o != learned] if learned else list(_PARTICIPANT_POINTER_OFFSETS)
    for offset in order:
        pointer = await self.read_value_from_offset(offset, Primitive.int64)
        if not pointer:
            continue
        if offset == learned or await _plausible_participant(self, pointer):
            if offset != learned:
                _participant_field["offset"] = offset
                trail("participant_field", offset=offset)
                scan_reports.append({"participant_offset": offset})
            return _Participant(self.hook_handler, pointer)
    return None


async def _cards_holding_spells(self):
    """CombatHandler.get_cards, counting only card windows that hold a spell.

    wizwalker keeps the card windows it found for the rest of the duel. If they were
    replaced (a team duel in a dungeon showed no cards at all for a whole fight on
    2026-11-25), the kept ones never hold a spell again, so with nothing found they are
    looked up afresh, at most every two seconds.
    """
    cards = []
    for attempt in range(2):
        for box in (await self._get_card_windows())[::-1]:  # windows run right to left
            with contextlib.suppress(Exception):
                if _WindowFlags.visible in await box.flags() and await box.maybe_graphical_spell() is not None:
                    cards.append(_CombatCard(self, box))
        if cards or attempt or time.time() - getattr(self, "_cards_refreshed", 0.0) < 2.0:
            break
        self._cards_refreshed = time.time()
        self._spell_check_boxes = None
    return cards


async def _windows_below(window, predicate, found, depth=0):
    if depth > 64:
        return
    try:
        children = await window.children()
    except Exception:
        return
    for child in children:
        try:
            if await predicate(child):
                found.append(child)
        except Exception:
            pass  # one unreadable window must not hide its siblings
        await _windows_below(child, predicate, found, depth + 1)


async def _windows_with_predicate(self, predicate):
    """Window.get_windows_with_predicate without giving up on a whole branch.

    wizwalker stops reading a window's remaining children at the first one that fails to
    read, and the top level has no guard at all. A busy screen (a team duel: four players,
    their windows coming and going) can hold such a window, and everything after it, the
    hand included, was never looked at.
    """
    found = []
    await _windows_below(self, predicate, found)
    return found


_DuelWindow.maybe_graphical_spell = _card_graphical_spell
_DuelWindow.maybe_combat_participant = _combat_participant
_DuelWindow.maybe_spell_grayed = _card_spell_grayed
_CombatHandler.get_cards = _cards_holding_spells
_DuelWindow.get_windows_with_predicate = _windows_with_predicate
