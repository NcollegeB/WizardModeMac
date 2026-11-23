"""Mac adapter for the pinned wizwalker hooks.

The official Wizard101 Mac app runs the Windows client on a bundled Wine-based
runtime. Three upstream assumptions do not hold there, so they are replaced at
import time. Everything else in wizwalker/Deimos runs unmodified.

1. PlayerStatHook read RCX *after* a call to a CRT rounding helper. RCX is
   volatile; real Windows happens to preserve it, this runtime does not. The
   hook now captures RCX at the function's first use of it.
2. MouselessCursorMoveHook used 1200 bytes of user32!GetClassInfoExA as a code
   cave and jumped there from GetCursorPos. The runtime's user32 is different
   code, so that would corrupt neighbouring functions. GetCursorPos here is
   long enough to hold the whole replacement in place, so no cave is used.
3. One of the two "mouse left the window" flags moved registers in the current
   client build; the pattern is widened to match both encodings.
4. A cross-process write that spans two memory pages can be refused by the
   runtime although each page is writable. Writes are split at page borders.
"""
import struct

from wizwalker.errors import PatternFailed, PatternMultipleResults
from wizwalker.memory import hooks

from wizwalker.memory.memory_reader import MemoryReader

GAME = "WizardGraphicalClient.exe"

# --- 4. page-sized writes ----------------------------------------------------------
#
# A cross-process write that spans two memory pages can be refused by the runtime
# although each page is writable, so writes are split at page borders.
#
# Suspending the client around code writes was tried on 2026-11-22 and removed: the
# client still died during a burst of teleports. The approach now is to not write
# to running code at all once the hooks are in (see section 8).

_PAGE = 0x1000
_write_bytes = MemoryReader.write_bytes


async def _write_bytes_by_page(self, address: int, value: bytes):
    offset = 0
    while offset < len(value):
        step = min(len(value) - offset, _PAGE - ((address + offset) % _PAGE))
        await _write_bytes(self, address + offset, value[offset:offset + step])
        offset += step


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


async def _mouse_hook(self):
    self._hooked_instances += 1
    address = await self.get_jump_address()
    original = await self.read_bytes(address, 27)
    if not (original.startswith(_GETCURSORPOS_PREFIX) and original.endswith(_GETCURSORPOS_TAIL)):
        raise RuntimeError("GetCursorPos in this runtime is not the expected code; refusing to patch")
    await self.set_mouse_pos_addr()
    body = (
        b"\x48\xA1" + struct.pack("<Q", self.mouse_pos_addr) +  # mov rax, [mouse_pos]
        b"\x48\x89\x01"  # mov [rcx], rax
        b"\xB8\x01\x00\x00\x00"  # mov eax, TRUE
        b"\xC3"  # ret
    )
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

from wizwalker.client import Client

MAX_TELEPORT_HOP = 10000.0
_HOP_SETTLE_SECONDS = 1.0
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


async def _teleport_in_hops(self, xyz, yaw=None, **kwargs):
    try:
        current = await self.body.position()
        if current.distance(xyz) > MAX_TELEPORT_HOP:
            zone, vertices = await _zone_vertices(self)
            for _ in range(8):
                remaining = current.distance(xyz)
                if remaining <= MAX_TELEPORT_HOP or not vertices:
                    break
                closer = [v for v in vertices if current.distance(v) <= MAX_TELEPORT_HOP and v.distance(xyz) < remaining - 500]
                if not closer:
                    break
                hop = min(closer, key=lambda v: v.distance(xyz))
                await _direct_teleport(self, hop, **kwargs)
                await asyncio.sleep(_HOP_SETTLE_SECONDS)
                if await self.in_battle() or await self.is_loading() or await self.zone_name() != zone:
                    return  # a duel or a door took over; the caller looks again afterwards
                landed = await self.body.position()
                if landed.distance(hop) > 300:
                    break  # this hop was refused; do not keep trying from a stale position
                current = landed
    except Exception:
        pass  # any trouble planning hops falls back to the plain teleport
    return await _direct_teleport(self, xyz, yaw, **kwargs)


Client.teleport = _teleport_in_hops


# --- 8. teleport without touching running code -------------------------------------
#
# Upstream forces the client to report a teleported position by patching two
# conditional jumps in its movement function before every teleport, and the hook
# writes the original bytes back from inside the game each time. Under this runtime
# every change to code that is executing risks the client: it died twice on
# 2026-11-22, both times during rapid teleports, once with an access violation at
# the first instruction of that movement function. Here the hook only places the
# new position, and the report is triggered the way a player would: a short turn
# left and right (what Deimos's own teleport_move_adjust calls "jitter").

from wizwalker import Keycode
from wizwalker.errors import ExceptionalTimeout
from wizwalker.memory.hooks import MovementTeleportHook
from wizwalker.utils import maybe_wait_for_value_with_timeout

TELEPORT_NUDGE_SECONDS = 0.05


async def _teleport_bytecode_without_patching(self, packed_exports):
    packed_should_update = bytearray(packed_exports[0][1])
    packed_should_update[0] += 12
    packed_z = bytearray(packed_exports[0][1])
    packed_z[0] += 8
    packed_target_addr = bytearray(packed_exports[0][1])
    packed_target_addr[0] += 13

    # Kept so upstream's unhook restores exactly what was there.
    jes = await self.hook_handler.client._get_je_instruction_forward_backwards()
    self._old_jes_bytes = (await self.hook_handler.read_bytes(jes[0], 8), await self.hook_handler.read_bytes(jes[1], 8))

    return (
        b"\x50"  # push rax
        b"\x48\xa1" + packed_target_addr +  # mov rax,[target_object_addr]
        b"\x48\x39\xC1"  # cmp rcx,rax
        b"\x58"  # pop rax
        b"\x0F\x84\x05\x00\x00\x00"  # je +5 (local client object)
        b"\xE9\x46\x00\x00\x00"  # jmp to the original bytes
        b"\x50"  # push rax
        b"\xA0" + packed_should_update +  # mov al,[should_update]
        b"\x84\xC0"  # test al,al
        b"\x58"  # pop rax
        b"\x0F\x85\x05\x00\x00\x00"  # jne +5 (should_update is set)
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


async def _teleport_object_without_patching(self, object_address, xyz, wait_on_inuse=True, wait_on_inuse_timeout=1.0,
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
    try:
        await maybe_wait_for_value_with_timeout(self._teleport_helper.should_update, value=False,
                                                timeout=purge_on_after_unuser_fixer_timeout)
    except ExceptionalTimeout:
        await self._teleport_helper.write_should_update(False)
        return
    await self.send_key(Keycode.A, TELEPORT_NUDGE_SECONDS)
    await self.send_key(Keycode.D, TELEPORT_NUDGE_SECONDS)


MovementTeleportHook.bytecode_generator = _teleport_bytecode_without_patching
Client._teleport_object = _teleport_object_without_patching
