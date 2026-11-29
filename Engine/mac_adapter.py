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
7. Every move of the wizard goes through one rulebook (teleport_governor.py): walked,
   hopped along the zone's navigation points, jumped, held or refused, spaced in time,
   never into a loading screen, a duel or a playing scene, and a refused target is left alone.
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

# --- 7. every move goes through one rulebook ------------------------------------------
#
# Measured on the live client: one teleport of up to about 12,000 units is accepted,
# 16,000 and more is silently undone. Upstream reaches far targets with its collision
# teleport, which needs numpy and shapely and is not available in this runtime; its
# navmap fallback then tries the same too-far point forever. Here a far move goes in hops
# over the zone's own navigation vertices (walkable points from zone.nav), each within
# range and each closer to the target; short moves are walked; and nothing goes into a
# loading screen, a duel, a playing scene, a place the game refused, or on the heels of
# another teleport. What may go, when and how far is decided in one place,
# teleport_governor.py, whose LIMITS table holds every limit with the incident behind it.
# This section and the wrapper in section 10 bind it to the game.

import asyncio
import contextlib

from wizwalker.client import Client

import last_resort
import lifecycle
import patrols
import teleport_governor
import travel

_nav_vertices = {}
_nav_paths = {}   # zone -> its navigation graph's edges as (point, point) pairs (_zone_vertices)
_direct_teleport = Client.teleport


async def _zone_vertices(client):
    zone = await client.zone_name()
    if zone not in _nav_vertices:
        try:
            from src.teleport_math import load_wad, parse_nav_data
            wad = await load_wad(zone)
            vertices, edges = parse_nav_data(await wad.get_file("zone.nav"))
            _nav_vertices[zone] = list(vertices)
            _nav_paths[zone] = _segments(_nav_vertices[zone], edges)
        except Exception:
            _nav_vertices[zone] = []
    return zone, _nav_vertices[zone]


async def _zone_paths(client):
    """(zone, its navigation points, its paths as (point, point) pairs)."""
    zone, vertices = await _zone_vertices(client)
    return zone, vertices, _nav_paths.get(zone, [])


def _segments(vertices, edges):
    """The navigation graph's edges, (start index, stop index), as pairs of points."""
    out = []
    for edge in edges or []:
        with contextlib.suppress(Exception):
            a, b = int(edge[0]), int(edge[1])
            if a != b and 0 <= a < len(vertices) and 0 <= b < len(vertices):
                out.append((vertices[a], vertices[b]))
    return out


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
        # after it. So a refusal starts the rulebook's cool-down (teleport_governor).
        await self._teleport_helper.write_should_update(False)
        in_duel = False
        with contextlib.suppress(Exception):
            in_duel = await self.in_battle()   # a duel pulling him in refuses a jump anywhere
        teleport_governor.LEDGER.refused(None if in_duel else xyz, time.time())
        trail("teleport_refused", cool_down=teleport_governor.limit("cool_down"), in_duel=in_duel)
        if not in_duel:
            with contextlib.suppress(Exception):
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
    """True when the wizard stands far from every walkable point and path of his zone.

    2026-11-25: walking the last steps toward the Nightside gate carried him off the edge of
    the Commons into the clouds. He logged back in there, every teleport from that spot was
    refused, and the client hung. Buildings are left out: their navigation points are not
    the floor (see rescue_if_underground).

    Measured to the paths between the points too (off_paths): on 2026-11-29 the top of the
    Chamber of Fire's ramp has points 4,100 units apart, and walking that path, or standing
    by the boss on it, was taken for the void six times in an hour, each time a trip to the
    hub at full health and the climb again.
    """
    zone, vertices, paths = await _zone_paths(client)
    if not vertices or "/Interiors/" in (zone or ""):
        return False
    return off_paths(vertices, paths, await client.body.position()) > OFF_MAP_DISTANCE


def _off_graph(vertices, xyz):
    """xyz's flat distance from the nearest of `vertices` (None when there are none)."""
    if not vertices:
        return None
    return min((v.x - xyz.x) ** 2 + (v.y - xyz.y) ** 2 for v in vertices) ** 0.5


def _to_segment(a, b, xyz) -> float:
    """xyz's flat distance from the path a-b."""
    dx, dy = b.x - a.x, b.y - a.y
    length = dx * dx + dy * dy
    t = 0.0 if length <= 0 else max(0.0, min(1.0, ((xyz.x - a.x) * dx + (xyz.y - a.y) * dy) / length))
    return ((a.x + t * dx - xyz.x) ** 2 + (a.y + t * dy - xyz.y) ** 2) ** 0.5


def off_paths(vertices, paths, xyz):
    """xyz's flat distance from the zone's map: its nearest navigation point or the nearest
    path between two of them (None when there are no points)."""
    nearest = _off_graph(vertices, xyz)
    for a, b in paths or []:
        if nearest is not None and nearest <= 0:
            break
        nearest = _to_segment(a, b, xyz) if nearest is None else min(nearest, _to_segment(a, b, xyz))
    return nearest


async def off_map_distance(client):
    """(zone, how far he stands from the nearest walkable point or path of it), rooms
    included; the distance is None when the zone's navigation points are not known. The
    last ways out (last_resort.py) watch it: on 2026-11-28 he stood 27,000 units out beside
    the dorm, and off_the_map() leaves rooms out."""
    zone, vertices, paths = await _zone_paths(client)
    return zone, off_paths(vertices, paths, await client.body.position())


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
    _landings["store"] = state_store.open_store(os.path.dirname(os.path.abspath(path))).handle("teleport-landings")


# Where the game refused or undid a teleport, kept between runs (zone, x, y). A refused jump
# has been followed by a lost client again and again, and in the same places: Triton
# Avenue's far west lost the client twice on 2026-11-24/25 and again on 2026-11-26 08:03Z,
# the jump refused 4 s before. Near a spot like that the wizard walks instead (how near, and
# after how many, are the rulebook's refused_near and refusals_before_walking).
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


# Where jumps landed, kept between runs (zone, x, y): the zone's walkable points the game has
# taken him to. Landings before doors and hops prefer them (teleport_governor.ZoneMap.landed).
_landings = {"store": None, "cache": None}


def _landing_store():
    if _landings.get("store") is None:
        _landings["store"] = state_store.Store(None).handle("teleport-landings")
    return _landings["store"]


def landings_in(zone) -> list:
    """[(x, y)] of the remembered landings of this zone."""
    with contextlib.suppress(Exception):
        return [(x, y) for z, x, y in _landing_store().spots() if z == zone]
    return []


def remember_landing(zone, xyz):
    if not zone or xyz is None:
        return
    with contextlib.suppress(Exception):
        cell = teleport_governor.limit("landing_cell")
        x, y = round(xyz.x / cell) * cell, round(xyz.y / cell) * cell
        if (round(x), round(y)) not in {(round(a), round(b)) for a, b in landings_in(zone)}:
            _landing_store().add_spot(zone, round(x), round(y))


def remember_refusal(zone, xyz):
    if not zone or xyz is None:
        return
    with contextlib.suppress(Exception):
        _refusal_store().add_spot(zone, round(xyz.x), round(xyz.y))


def refusals_near(zone, xyz) -> int:
    """How many remembered refusals lie near xyz in this zone (teleport_governor.count_near)."""
    return teleport_governor.count_near(_refusal_spots(), zone, xyz)


def near_refusal(zone, xyz) -> bool:
    """Enough refusals near here to walk instead (one undone jump in a busy hub is not a
    pattern: a single snap-back in The Commons made every trip there walk, straight back
    through the Nightside portal, 2026-11-26 09:10Z)."""
    return refusals_near(zone, xyz) >= teleport_governor.limit("refusals_before_walking")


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
walk_last_stretch = False  # set by the engine while the navigator travels between zones: land short of doors

_ZONE_CHANGE_KEYS = ("HOME", "END", "PAGE_UP")


def seconds_in_zone():
    return time.time() - teleport_governor.LEDGER.zone_since


before_key = None  # the engine may set an async callback(client, key_name) that runs before every key
# The engine may set an async callback(client, key_name) -> reason or None for the keys that take
# him out of where he is: with a reason the key is not pressed (mid-dungeon, the user 2026-11-29).
key_veto = None
_LEAVE_KEYS = ("HOME", "END")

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
    # The zone clock is the rulebook's, shared with teleports (zone_settle).
    name = getattr(key, "name", str(key))
    with contextlib.suppress(Exception):
        ledger = teleport_governor.LEDGER
        import world_state
        ledger.see_zone(await self.zone_name(), time.time(), world_state.loading_ended_at())
        if name in _ZONE_CHANGE_KEYS:
            wait = ledger.zone_settle_left(time.time())
            if wait > 0:
                trail("zone_change_held", key=name, seconds=round(wait, 1))
                await asyncio.sleep(wait)
    if key_veto is not None and name in _LEAVE_KEYS:
        reason = None
        with contextlib.suppress(Exception):
            reason = await key_veto(self, name)
        if reason:
            trail("key_held_back", key=name, reason=reason)
            await asyncio.sleep(0.5)   # a caller pressing it in a loop does not spin
            return None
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

_walking = {"on": False}

# The mobs' patrol paths, from every read of them during a move (patrols.py). The user,
# 2026-11-29: "I thought we were mapping enenmy paths" "and going around them".
PATROLS = patrols.Patrols()
_mob_reads = {"zone": None, "at": 0.0}
_mob_names = {}                        # mob key -> [object name, display name], read once per mob
fight_wanted = lambda: None            # noqa: E731 -- the engine sets its own: what the step wants fought
mid_dungeon = lambda zone: False       # noqa: E731 -- the engine sets its own (engine.mid_dungeon)


def avoiding_mobs(zone) -> bool:
    """Whether moves keep clear of the mobs and their patrol paths: everywhere but in a dungeon,
    whose guards are fought, as before."""
    try:
        return not mid_dungeon(zone)
    except Exception:
        return True


def wanted_mobs():
    """On a "Defeat <X>" step, the test that tells X's mobs (by their names) from the rest: those are
    not avoided, every other mob is (the user, 2026-11-29: "he should know when he needs the fight
    vs an unnecessary one"). None on any other step."""
    with contextlib.suppress(Exception):
        wanted = fight_wanted()
        if wanted:
            return lambda names: patrols.named(wanted, names)
    return None


async def _mob_names_of(client, mob):
    """[object name, display name] of a mob, as far as they can be read."""
    names = []
    with contextlib.suppress(Exception):
        template = await mob.object_template()
        names.append(str(await template.object_name()))
        with contextlib.suppress(Exception):
            names.append(await client.cache_handler.get_langcode_name(await template.display_name()))
    return names


def duel_note(zone, duel_at) -> dict:
    """For combat_start: where he stood at the last read of the mobs before the duel, the nearest
    mob then, how long before, and how far from that spot the duel began (how far mobs pull him
    in, which mob_clear has to beat)."""
    with contextlib.suppress(Exception):
        seen = PATROLS.before_duel(zone, time.time())
        if seen is not None:
            me, nearest, ago = seen
            return {"stood_at": f"({me[0]:.0f},{me[1]:.0f})", "nearest_mob": None if nearest == float("inf") else round(nearest),
                    "mobs_read_s_before": round(ago, 1), "pulled_from": round(travel.flat(duel_at, _Point(*me)))}
    return {}


class _Point:
    def __init__(self, x, y, z=0.0):
        self.x, self.y, self.z = x, y, z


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


class _Hands:
    """What the rulebook's go() may do with one client (teleport_governor.go): read where he
    is, walk, walk into a door, and teleport. Nothing here decides anything."""

    def __init__(self, client):
        self.client = client

    @staticmethod
    def now():
        return time.time()

    @staticmethod
    async def sleep(seconds):
        await asyncio.sleep(seconds)
        await lifecycle.gate.check("teleport")   # the engine stopped while this move waited

    @staticmethod
    def trail(kind, **data):
        trail(kind, **data)

    @staticmethod
    def refused_spot(zone, xyz):
        remember_refusal(zone, xyz)

    @staticmethod
    def landed_spot(zone, xyz):
        remember_landing(zone, xyz)

    async def mobs(self):
        """Where the mobs of his zone stand, as (x, y, z); [] when they cannot be read. Every read
        also goes into PATROLS, the zone's patrol paths."""
        started, spots, seen = time.monotonic(), [], []
        zone = me = None
        with contextlib.suppress(Exception):
            zone = await self.client.zone_name()
            at = await self.client.body.position()
            me = (at.x, at.y, at.z)
        if zone != _mob_reads["zone"]:
            _mob_names.clear()   # a key is a memory address: in another zone it may be another mob
        named = {}
        with contextlib.suppress(Exception):
            from src.sprinty_client import SprintyClient
            for mob in await SprintyClient(self.client).get_mobs():
                with contextlib.suppress(Exception):
                    at = await mob.location()
                    spots.append((at.x, at.y, at.z))
                    key = getattr(mob, "base_address", None) or ("at", round(at.x), round(at.y))
                    seen.append((key, at.x, at.y, at.z))
                    if key not in _mob_names:
                        _mob_names[key] = named[key] = await _mob_names_of(self.client, mob)
        with contextlib.suppress(Exception):
            PATROLS.see(zone, time.time(), seen, me, names=named)
        took = time.monotonic() - started
        _mob_reads["at"] = time.monotonic()
        if zone != _mob_reads["zone"] or took > 2.0 or named:
            kinds = sorted({(names[-1] if names else "?") for names in named.values()})
            trail("mobs_read", zone=zone, count=len(spots), ms=round(took * 1000), new=len(named),
                  **({"kinds": ",".join(kinds)[:160]} if kinds else {}))
        _mob_reads["zone"] = zone
        return spots

    @staticmethod
    def avoiding(zone):
        return avoiding_mobs(zone)

    @staticmethod
    def danger(zone, target, paths=True, moving=False):
        """What a move keeps clear of (patrols.Danger): the zone's mobs where they stand and head,
        with `paths` their patrol paths, with `moving` only the walking ones; the ones within
        target_mob_room of the target and the ones a "Defeat" step wants (wanted_mobs) left out.
        None when moves avoid no mobs (avoiding_mobs)."""
        if not avoiding_mobs(zone):
            return None
        spare = (target.x, target.y) if target is not None else None
        return PATROLS.danger(zone, time.time(), spare=spare, spare_radius=teleport_governor.limit("target_mob_room"),
                              paths=paths, moving=moving, wanted=wanted_mobs())

    def _patrol_look(self, zone, goal):
        """travel.walk's look: wait while a walking mob is within mob_clear of the way ahead
        (patrol_wait_ahead of it, from 300 units out), for it to pass; at most patrol_wait_most
        in one walk. The mobs are read again at most every patrol_sample seconds."""
        limit = teleport_governor.limit
        waited = {"s": 0.0, "said": False}

        async def look(here, point):
            if waited["s"] >= limit("patrol_wait_most"):
                return 0.0
            if time.monotonic() - _mob_reads["at"] >= limit("patrol_sample"):
                await self.mobs()
            walkers = self.danger(zone, goal, paths=False, moving=True)
            span = travel.flat(here, point)
            room = float("inf")
            if walkers and span > 1:
                ux, uy = (point.x - here.x) / span, (point.y - here.y) / span
                out, reach = min(300.0, span), min(span, limit("patrol_wait_ahead"))
                room = walkers.way_clearance((here.x + ux * out, here.y + uy * out),
                                             (here.x + ux * reach, here.y + uy * reach), limit("mob_clear"))
            if room > limit("mob_clear"):
                if waited["said"]:
                    trail("patrol_passed", waited=round(waited["s"], 1))
                    waited["said"] = False
                return 0.0
            if not waited["said"]:
                trail("patrol_wait", at=_short(here), toward=_short(point), mob=round(room))
                waited["said"] = True
            waited["s"] += 1.5
            return 1.5

        return look

    async def read(self, target):
        client = self.client
        try:
            here = await client.body.position()
            zone = await client.zone_name()
        except Exception:
            return None
        facts = teleport_governor.Facts(here=here, zone=zone, indoors="/Interiors/" in (zone or ""), walking=_walking["on"])
        with contextlib.suppress(Exception):
            facts.loading = bool(await client.is_loading())
        with contextlib.suppress(Exception):
            facts.duel = bool(await client.in_battle())
        with contextlib.suppress(Exception):
            import world_state
            reason = await world_state.sample(client)
            facts.scene = reason if reason in world_state.SCENES else None
            facts.scene_quiet = world_state.scene_quiet_for()
            facts.duel_quiet = world_state.duel_quiet_for()
            facts.loading_ended = world_state.loading_ended_at()
        with contextlib.suppress(Exception):
            facts.refusals_near = refusals_near(zone, target)
        with contextlib.suppress(Exception):
            # Teleport mode jumps beside them (teleport_governor.beside_refusals).
            reach = teleport_governor.limit("refused_near") + teleport_governor.limit("refused_last_steps")
            facts.refused_spots = tuple((x, y) for z, x, y in _refusal_spots()
                                        if z == zone and ((x - target.x) ** 2 + (y - target.y) ** 2) ** 0.5 < reach)
        with contextlib.suppress(Exception):
            # A point planned for another zone (teleport_governor's off_graph), measured to the
            # zone's paths too, as off_the_map does: on 2026-11-29 every trip into the Chamber of
            # Fire ended "stood still for 45 s", the boss's spot on its ramp top lying more than
            # off_graph from every point but on the path between two of them.
            _zone, vertices, paths = await _zone_paths(client)
            facts.target_off_graph = off_paths(vertices, paths, target) or 0.0
        with contextlib.suppress(Exception):
            import zone_volumes
            near = teleport_governor.limit("door_clearance")
            facts.door_at_target = any(zone_volumes.is_door_name(name) and travel.flat(XYZ(cx, cy, cz), target) <= near
                                       for name, (cx, cy, cz) in zone_volumes.volumes(zone).items())
        return facts

    async def zone_map(self):
        found = teleport_governor.ZoneMap()
        with contextlib.suppress(Exception):
            _zone, found.vertices = await _zone_vertices(self.client)
            found.landed = landings_in(_zone)
        with contextlib.suppress(Exception):
            found.graph = await travel.graph_for(self.client)
        return found

    async def step(self, xyz):
        """A straight walk: a short level move, or one inside a room. True when he got there."""
        with contextlib.suppress(Exception):
            await self.client.goto(xyz.x, xyz.y)
        with contextlib.suppress(Exception):
            return travel.flat(await self.client.body.position(), xyz) < teleport_governor.limit("step_arrived")
        return False

    async def walk(self, xyz, avoid_doors, avoid=None):
        """On foot along the zone's graph (travel.walk), once any scene is over. With `avoid` (a
        patrols.Danger) the route is steered around it and the walk waits for a patrol to pass.
        Returns the walk's outcome, "scene" when one kept playing, or "failed"."""
        client = self.client
        try:
            import world_state
            if await world_state.wait_out_scene(client):
                trail("walk_skipped", reason="a scene is playing")
                return "scene"
            doors = []
            if avoid_doors:
                with contextlib.suppress(Exception):
                    import zone_volumes
                    clearance, mine = teleport_governor.limit("door_clearance"), teleport_governor.limit("door_is_target")
                    for name, (cx, cy, _cz) in zone_volumes.volumes(await client.zone_name()).items():
                        if zone_volumes.is_door_name(name) and ((cx - xyz.x) ** 2 + (cy - xyz.y) ** 2) ** 0.5 > mine:
                            doors.append((cx, cy, clearance))
            extra = look = check = None
            if avoid is not None:
                extra = teleport_governor.route_extra(avoid)
                look = self._patrol_look(await client.zone_name(), xyz)

                def check(here, points):
                    room = teleport_governor.crosses_patrols(here, points, avoid)
                    return None if room is None else f"the way goes {round(room)} units from a mob's patrol path"
            _walking["on"] = True
            try:
                outcome = await asyncio.wait_for(travel.walk(client, xyz, trail, doors, extra=extra, look=look, check=check),
                                                 teleport_governor.limit("walk_most"))
            except asyncio.TimeoutError:
                outcome = "too slow"
            finally:
                _walking["on"] = False
            trail("walked", outcome=outcome, at=_short(await client.body.position()), to=_short(xyz))
            return outcome
        except Exception as exc:  # noqa: BLE001
            trail("walk_failed", error=type(exc).__name__)
            return "failed"

    async def walk_in(self, xyz):
        """The last steps into a zone door, as a player walks in, with X when the door asks
        for it. "in", "kept out", "scene" or "failed"."""
        client = self.client
        try:
            import world_state
            scene = await world_state.wait_out_scene(client)
            if scene:
                trail("walk_in_skipped", reason=f"{scene} still playing", to=_short(xyz))
                return "scene"
            zone = await client.zone_name()
            trail("walk_in", to=_short(xyz))
            await client.goto(xyz.x, xyz.y)
            await asyncio.sleep(0.5)
            if await client.zone_name() == zone and not await client.is_loading():
                # Not through yet: some doors want X pressed (a "Press X to enter" prompt).
                prompt = await _door_prompt(client)
                if prompt:
                    trail("door_press_x", to=_short(xyz), prompt=prompt[:60])
                    await client.send_key(Keycode.X, 0.1)
                    await asyncio.sleep(2)
                if await client.zone_name() == zone and not await client.is_loading():
                    now = await client.body.position()
                    if now.distance(xyz) > teleport_governor.limit("door_kept_out"):
                        trail("walk_in_failed", to=_short(xyz), left=round(now.distance(xyz)))
                        return "kept out"
            return "in"
        except Exception as exc:  # noqa: BLE001
            trail("walk_in_failed", error=type(exc).__name__)
            return "failed"

    async def ground(self, xyz):
        with contextlib.suppress(Exception):
            await remember_ground_near(self.client, xyz)

    async def jump(self, xyz, yaw, kwargs):
        await lifecycle.gate.check("teleport")
        await _direct_teleport(self.client, XYZ(xyz.x, xyz.y, xyz.z), yaw, **kwargs)


async def _teleport_recorded(self, xyz, yaw=None, **kwargs):
    """Client.teleport, for every caller: one move, made under the rulebook (teleport_governor)."""
    await lifecycle.gate.check("teleport")
    # The navigator teleports straight onto zone doors. Landing on the door's trigger
    # mid-teleport lost the client three times at the same door (Ravenwood's exit,
    # 2026-11-24): with walk_last_stretch on, he lands short of it and walks in.
    purpose = "door" if walk_last_stretch else "move"
    before = await _where(self)
    done = await teleport_governor.go(_Hands(self), xyz, yaw, purpose=purpose, kwargs=kwargs)
    if done != "skipped":   # a move the rulebook let go (not one it held back or skipped) that left him in place
        with contextlib.suppress(Exception):
            DEAD_MOVES.note(before, await _where(self), (xyz.x, xyz.y), time.time())
    if done in ("jumped", "walked in"):
        with contextlib.suppress(Exception):
            trail("teleport_done", at=_short(await self.body.position()))
    if after_teleport_pause and done != "walked":
        await asyncio.sleep(after_teleport_pause)
    return None


# Teleports in a row that left him where he stood: one of the signs that nothing works any more
# (last_resort.py; the engine reads it).
DEAD_MOVES = last_resort.DeadMoves()


async def _where(client):
    """(zone, x, y), or None when it cannot be read."""
    try:
        here = await client.body.position()
        return await client.zone_name(), here.x, here.y
    except Exception:  # noqa: BLE001
        return None


async def hop_over(client, xyz):
    """A teleport the engine wants made as one (a walk leg that would cross a zone door):
    never turned into a straight walk or a walk-mode walk; the rest of the rulebook applies."""
    await lifecycle.gate.check("teleport")
    return await teleport_governor.go(_Hands(client), xyz, purpose="hop over")


def note_client_lost(when=None):
    """The engine lost the client (first missed at `when`): count it against the last teleport
    if that was within the rulebook's lost_window."""
    seconds = teleport_governor.LEDGER.client_lost(time.time() if when is None else when)
    if seconds is not None:
        trail("teleport_outcome", outcome="client lost", seconds=round(seconds, 1))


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
