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

# --- 4. page-sized writes ----------------------------------------------------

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
