"""The engine's half of the screen watchdog (not in Deimos).

The app captures the game window every few seconds with ScreenCaptureKit, in the
background and without touching the pointer, and writes what it saw to
`watchdog.json` in the run folder:

    {"updated": 1795400000.5, "windowSeen": true, "frozenSeconds": 0,
     "popup": {"id": "...", "kind": "endorse", "text": "...", "button": "Close"},
     "crashDialog": null}

Memory reads are fast but only see windows whose names the code knows. The screen
sees whatever is drawn. So the app says *what* is on screen and the engine finds
the game window that shows that text and presses its closing button through the
same background mouse hook every other click uses.

The engine also closes Wine's "Program Error" crash box. While that box is up the
crashed client keeps its window, so the engine believes it is alive and the screen
just stops changing; once the box is closed the client exits and automatic login
(when on) starts it again.

Nothing here imports wizwalker, so the decisions can be tested on any Python.
"""
import contextlib
import json
import re
import time

import phrases
import window_policy as policy
import window_sweep

REPORT_MAX_AGE = 15.0           # an older report is from an app that stopped watching
FREEZE_NOTICE_SECONDS = 60      # screen unchanged this long while the engine also saw no progress
FREEZE_RESTART_SECONDS = 180    # with "restart a frozen game" on, close the client after this long
POPUP_ATTEMPTS = 3              # presses per sighting before the engine gives up and tells the user
POPUP_RETRY_SECONDS = 4.0

# User rule, 2026-11-24: any box that pops up is closed. Every kind the app reports is pressed with
# a safe close button and logged. "reconnect" is the game's "Unable to find your zone on server"
# box: its Reconnect is pressed.
# "tutorial": a lesson, tip or help page with a Next button (Next until it ends, then its close
# button, as window_policy decides for a TUTORIAL window).
CLOSABLE_KINDS = {"endorse", "friend", "invitation", "upsell", "reconnect", "modal", "disconnected", "reported",
                  "tutorial"}
# Generic boxes may belong to something the engine is doing itself (a spell trainer or shop
# confirm). Those are answered within seconds, so these kinds are only pressed once a box has
# stayed up this long.
LINGER_KINDS = {"modal", "disconnected", "reported"}
LINGER_SECONDS = 15.0
# The user hears about these even though they are closed.
NOTIFY_KINDS = {
    "disconnected": "The game showed a disconnect message. The engine is closing it.",
    "reported": "The game says another player reported your account. The engine closed the warning and carried on.",
}
MAX_PANEL_BUTTONS = 8          # a pop-up has a few buttons; the HUD has dozens
# Which button closes a pop-up, and which may never be pressed, is window_policy.py's: this
# module keeps no words of its own.


def read_report(path, now=None):
    """The app's latest report, or None if it is missing, half written or stale."""
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as f:
            report = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(report, dict):
        return None
    now = time.time() if now is None else now
    if now - float(report.get("updated") or 0) > REPORT_MAX_AGE:
        return None
    return report


_TAG = re.compile(r"<[^>]*>")


def plain(text):
    """Window text without layout tags such as <center> or <color;...>."""
    return " ".join(_TAG.sub(" ", text or "").split())


def words(text):
    return [w for w in re.findall(r"[a-z0-9']+", plain(text).lower()) if len(w) >= 3]


def text_matches(seen, window_text):
    """True when a game window's text is what the screen showed.

    OCR drops and merges letters, so this is a word overlap, not equality: most of the
    window's words (at least two) must be among the words read from the screen, or the
    whole short label must appear in it.
    """
    mine = words(window_text)
    if not mine:
        return False
    screen = set(words(seen))
    if len(mine) == 1:
        return len(mine[0]) >= 6 and mine[0] in screen
    found = sum(1 for w in mine if w in screen)
    return found >= 2 and found / len(mine) >= 0.6


def pick_close_button(buttons, preferred=None):
    """buttons: [(handle, name, text)]. Returns the one that closes without agreeing to anything."""
    index = policy.pick_button([(b[1], plain(b[2])) for b in buttons], preferred)
    return None if index is None else buttons[index]


def is_button(name):
    return policy.is_button(name)


async def _read(window):
    name = ""
    with contextlib.suppress(Exception):
        name = await window.name() or ""
    return name, await window_sweep.read_text(window, name)   # short button labels read right


async def find_popup(root, seen_text, max_windows=1500):
    """Walk the visible game windows for the panel that shows `seen_text`.

    Returns (panel_name, [(handle, name, text)] buttons in that panel) or None. The panel is
    the nearest ancestor of a matching text window that also holds a button.
    """
    pending = [(root, ())]
    visited = 0
    while pending and visited < max_windows:
        window, ancestors = pending.pop(0)
        visited += 1
        with contextlib.suppress(Exception):
            if not await window.is_visible():
                continue
        name, text = await _read(window)
        chain = ancestors + ((window, name),)
        if text and not is_button(name) and text_matches(seen_text, text):
            for depth in range(2, min(len(chain), 6) + 1):
                panel, panel_name = chain[-depth]
                buttons = await _buttons_in(panel)
                if len(buttons) > MAX_PANEL_BUTTONS:
                    break  # climbed past the pop-up into the HUD
                if buttons:
                    return panel_name, buttons
        children = []
        with contextlib.suppress(Exception):
            children = await window.children()
        pending.extend((child, chain) for child in children)
    return None


async def _buttons_in(panel, limit=40):
    found, stack, looked = [], [panel], 0
    while stack and looked < 400 and len(found) < limit:
        window = stack.pop()
        looked += 1
        children = []
        with contextlib.suppress(Exception):
            children = await window.children()
        for child in children:
            with contextlib.suppress(Exception):
                if not await child.is_visible():
                    continue
            name, text = await _read(child)
            if is_button(name):
                found.append((child, name, plain(text)))
            stack.append(child)
    return found


class Watch:
    """What the engine has already done about the app's reports."""

    def __init__(self):
        self.popup_id = None
        self.popup_attempts = 0
        self.popup_last = 0.0
        self.popup_given_up = set()
        self.popup_first_seen = {}
        self.popup_notified = set()
        self.freeze_noticed = False
        self.freeze_restarted = False
        self.static_while_moving_noted = False
        self.crash_reported = None

    def freeze_verdict(self, report, engine_idle_seconds, restart_allowed):
        """"restart", "notice", "static_but_moving" or None.

        A still picture alone is not a freeze: macOS can stop redrawing a covered window.
        It counts only when the engine has also seen no progress for most of that time.
        """
        frozen = float(report.get("frozenSeconds") or 0) if report else 0.0
        if frozen < FREEZE_NOTICE_SECONDS:
            self.freeze_noticed = self.freeze_restarted = self.static_while_moving_noted = False
            return None
        if engine_idle_seconds < frozen * 0.75:
            if not self.static_while_moving_noted:
                self.static_while_moving_noted = True
                return "static_but_moving"
            return None
        if restart_allowed and frozen >= FREEZE_RESTART_SECONDS and not self.freeze_restarted:
            self.freeze_restarted = True
            return "restart"
        if not self.freeze_noticed:
            self.freeze_noticed = True
            return "notice"
        return None

    def forget(self):
        """No pop-up on screen. Attempts and give-ups were per sighting: the endorse panel after
        every Team Up has the same text, and after three of them it was never closed again."""
        self.popup_id, self.popup_attempts, self.popup_last = None, 0, 0.0
        self.popup_given_up.clear()
        self.popup_first_seen.clear()
        self.popup_notified.clear()

    def popup_due(self, popup, now):
        """True when this sighting should get a press now."""
        if not popup or popup.get("kind") not in CLOSABLE_KINDS:
            return False
        pid = popup.get("id")
        if pid in self.popup_given_up:
            return False
        if pid != self.popup_id:
            self.popup_id, self.popup_attempts, self.popup_last = pid, 0, float("-inf")
        first = self.popup_first_seen.setdefault(pid, now)
        if popup.get("kind") in LINGER_KINDS and now - first < LINGER_SECONDS:
            return False
        return now - self.popup_last >= POPUP_RETRY_SECONDS

    def popup_pressed(self, now):
        """Returns True when the attempts for this sighting are used up."""
        self.popup_attempts += 1
        self.popup_last = now
        if self.popup_attempts >= POPUP_ATTEMPTS:
            self.popup_given_up.add(self.popup_id)
            return True
        return False


async def handle_popup(client, report, watch, emit, notify, now=None, idle=None, owners=None):
    """Answer the pop-up the screen shows as window_policy.decide says.

    idle: seconds since the wizard last made progress (None: unknown). owners: the engine's
    window_policy.Owners, so a box a feature opened on purpose is left to it."""
    popup = (report or {}).get("popup")
    now = time.time() if now is None else now
    if not popup:
        watch.forget()  # it went away: the same box coming back later is a new sighting
        return None
    text = plain(popup.get("text"))
    if policy.classify(policy.Window(texts=(text,))) in (policy.TEAM_UP, policy.DIALOGUE):
        return None  # Team Up windows and the dialogue have code of their own (the queue has a Cancel button)
    if popup.get("kind") not in CLOSABLE_KINDS and popup.get("id") != watch.popup_id:
        watch.popup_id = popup.get("id")
        emit("screen_popup_seen", popup_kind=popup.get("kind"), text=text[:200])
        return None
    if popup.get("kind") in NOTIFY_KINDS and popup.get("id") not in watch.popup_notified:
        watch.popup_notified.add(popup.get("id"))
        emit("screen_popup_seen", popup_kind=popup.get("kind"), text=text[:200])
        notify(NOTIFY_KINDS[popup["kind"]])
    if not watch.popup_due(popup, now):
        return None
    found = await find_popup(client.root_window, popup.get("text") or "")
    if not found:
        exhausted = watch.popup_pressed(now)
        emit("screen_popup_unmatched", popup_kind=popup["kind"], text=text[:200], gave_up=exhausted)
        if exhausted:
            notify(f"A pop-up is on screen that the engine could not close: “{text[:80]}”")
        return None
    panel, buttons = found
    window = policy.Window(name=panel or "", key=panel or "", texts=(text,),
                           buttons=tuple((b[1], plain(b[2])) for b in buttons))
    decision = policy.decide(window, now=now, first_seen=watch.popup_first_seen.get(popup.get("id"), now),
                             idle=policy.SWEEP_IDLE_SECONDS if idle is None else idle, owners=owners,
                             popup=True, preferred=popup.get("button"))
    if decision.action == policy.WAIT or decision.rule in policy.BY_DESIGN:
        return None   # its owner or its own code answers it, or not yet
    exhausted = watch.popup_pressed(now)
    if decision.action != policy.PRESS:
        emit("screen_popup_no_safe_button", popup_kind=popup["kind"], panel=panel, buttons=[(b[1], b[2]) for b in buttons],
             rule=decision.rule)
        if exhausted:
            notify(f"A pop-up is on screen with no safe button to close it: “{text[:80]}”")
        return None
    button = buttons[decision.button]
    await client.mouse_handler.click_window(button[0])
    emit("screen_popup_closed", popup_kind=popup["kind"], panel=panel, button=button[1], label=button[2],
         text=text[:200], attempt=watch.popup_attempts, rule=decision.rule, window_kind=decision.kind)
    return button[2] or button[1]


# --- Wine's crash box -------------------------------------------------------------

CRASH_TITLES = phrases.CRASH_TITLES   # Wine's title for it (phrases.py)
CRASH_PROGRAMS = ("wizardgraphicalclient", "wizard101")


def is_crash_box(title, texts):
    """Wine's debugger box: title "Program Error", text naming the game's program."""
    if (title or "").strip().lower() not in CRASH_TITLES:
        return False
    body = " ".join(texts).lower()
    return any(program in body for program in CRASH_PROGRAMS)


def close_crash_dialogs(emit):
    """Close every Wine crash box for the game client. Returns how many were closed."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found = []

    def text_of(hwnd):
        length = user32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(max(length, 0) + 1)
        user32.GetWindowTextW(hwnd, buffer, len(buffer))
        return buffer.value

    def on_top(hwnd, _):
        if user32.IsWindowVisible(hwnd) and text_of(hwnd).strip().lower() in CRASH_TITLES:
            found.append(hwnd)
        return True

    user32.EnumWindows(enum_proc(on_top), 0)
    closed = 0
    for hwnd in found:
        texts = []

        def on_child(child, _):
            texts.append(text_of(child))
            return True

        user32.EnumChildWindows(hwnd, enum_proc(on_child), 0)
        if is_crash_box(text_of(hwnd), texts):
            user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
            closed += 1
            emit("crash_dialog_closed", text=" ".join(t for t in texts if t)[:300])
    return closed


def terminate_client(window_handle):
    """End a frozen client's process so automatic login can start a fresh one."""
    import ctypes
    from ctypes import wintypes

    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(window_handle, ctypes.byref(pid))
    return terminate_process(pid.value)


def terminate_process(pid) -> bool:
    """End one process of the game's runtime by its id. The one place the engine does this."""
    import ctypes
    from ctypes import wintypes

    if not pid:
        return False
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = wintypes.HANDLE
    process = kernel32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
    if not process:
        return False
    try:
        return bool(kernel32.TerminateProcess(ctypes.c_void_p(process), 1))
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(process))
