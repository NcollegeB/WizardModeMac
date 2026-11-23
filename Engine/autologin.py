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


async def launch_and_login(credentials, should_stop, timeout: float = 90.0):
    """Start a client and type the login. Returns the new window handle, or None."""
    before = set(utils.get_all_wizard_handles())
    utils.start_instance()
    waited = 0.0
    new = set()
    while not new and waited < timeout:
        if should_stop():
            return None
        await asyncio.sleep(1)
        waited += 1
        new = set(utils.get_all_wizard_handles()) - before
    if not new:
        return None
    await asyncio.sleep(LOGIN_SCREEN_SECONDS)
    handle = next(iter(new))
    username, password = credentials
    utils.instance_login(handle, username, password)
    return handle
