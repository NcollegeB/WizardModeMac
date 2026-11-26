"""Start the game client and log in, the way wizwalker does it on Windows.

The login never touches a file or a log: the front end reads it from the macOS
Keychain and writes one JSON line to this process's stdin; it is held in memory
for relaunches and handed to wizwalker's own instance_login().
"""
import asyncio
import ctypes
import json
import sys
from ctypes import wintypes

import pymem.process
from wizwalker import utils

CLIENT_EXE = "wizardgraphicalclient.exe"
LOGIN_SCREEN_SECONDS = 7  # upstream's wait; it has no check for the login screen either


def read_credentials_from_stdin():
    """One JSON line: {"username": "...", "password": "..."}; returns None if absent or empty."""
    try:
        line = sys.stdin.readline()
        data = json.loads(line) if line.strip() else {}
    except Exception:
        return None
    username, password = data.get("username"), data.get("password")
    if not username or not password:
        return None
    return str(username), str(password)


def remove_dead_clients() -> int:
    """A crashed client can stay behind as a process with no window, and blocks nothing but confusion."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = wintypes.HANDLE
    with_window = set()
    for handle in utils.get_all_wizard_handles():
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        with_window.add(pid.value)
    removed = 0
    for entry in pymem.process.list_processes():
        if entry.szExeFile.decode(errors="replace").lower() == CLIENT_EXE and entry.th32ProcessID not in with_window:
            process = kernel32.OpenProcess(0x0001, False, entry.th32ProcessID)  # PROCESS_TERMINATE
            if process and kernel32.TerminateProcess(ctypes.c_void_p(process), 1):
                removed += 1
            if process:
                kernel32.CloseHandle(ctypes.c_void_p(process))
    return removed


async def _visible_named(client, name):
    try:
        for window in await client.root_window.get_windows_with_name(name):
            if await window.is_visible():
                return window
    except Exception:
        pass  # the UI hook has nothing to read until the first frame after attaching
    return None


async def fill_login(client, credentials, emit, should_stop, timeout: float = 90.0) -> bool:
    """Fill the client's own login screen and submit it.

    wizwalker's instance_login types the username, a Tab, the password and Enter. This
    client build ignores that Tab, so both strings land in the username box. Here each
    box is clicked first, and the username box is read back before anything is submitted.
    The password box is never read.
    """
    username, password = credentials
    user32 = ctypes.windll.user32
    handle = client.window_handle
    waited = 0.0
    name_box = password_box = ok_button = None
    while waited < timeout:
        if should_stop():
            return False
        name_box = await _visible_named(client, "loginName")
        password_box = await _visible_named(client, "loginPassword")
        ok_button = await _visible_named(client, "okButton")
        if name_box and password_box and ok_button:
            break
        await asyncio.sleep(1)
        waited += 1
    else:
        emit("login_screen_not_found")
        return False

    def type_text(text):
        for _ in range(48):
            user32.SendMessageW(handle, 0x102, 8, 0)  # backspace: clear whatever is there
        for character in text:
            user32.SendMessageW(handle, 0x102, ord(character), 0)

    await asyncio.sleep(1)
    await client.mouse_handler.click_window(name_box)
    await asyncio.sleep(0.4)
    type_text(username)
    await asyncio.sleep(0.4)
    try:
        shown = await name_box.maybe_text()
    except Exception:
        shown = None
    if shown not in (None, "") and shown != username:
        emit("login_username_check_failed", shown_length=len(shown), expected_length=len(username))
        return False
    await client.mouse_handler.click_window(password_box)
    await asyncio.sleep(0.4)
    type_text(password)
    await asyncio.sleep(0.4)
    try:
        after = await name_box.maybe_text()
    except Exception:
        after = None
    if after not in (None, "") and after != username:
        # The password went into the username box after all. Clear it and give up without submitting.
        await client.mouse_handler.click_window(name_box)
        await asyncio.sleep(0.3)
        for _ in range(96):
            user32.SendMessageW(handle, 0x102, 8, 0)
        emit("login_password_box_not_focused")
        return False
    emit("login_submitted", username_verified=bool(shown))
    await client.mouse_handler.click_window(ok_button)
    return True
