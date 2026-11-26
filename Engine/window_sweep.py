"""Any window left open over the world, found without knowing its name (not in Deimos).

On 2026-11-26 the wizard sat in a shop's sell page and nothing closed it: the engine only knew
a list of windows by their paths (MENU_EXITS), and the app's screen watchdog had no Screen
Recording permission, so it saw nothing either. The user's rule: anything that pops up gets
closed, except quest boxes; and a stall must be caught and acted on.

So instead of a list, every visible window over the world is looked at: the top windows under
the game's root and under WorldView (the HUD excepted). One that holds a close-like button
(Exit, Close, Cancel, No Thanks, X) is a candidate. The engine closes a candidate that stays
open while the wizard makes no progress (idle_policy.py). Never closed:
- anything about a quest (the user's rule), the dialogue box and the NPC's quest/service menu
  (quest_menu_loop owns that), Team Up windows, the duel, loading screens;
- a pay-to-play window (worlds.py stops questing on it first);
- a button that would buy, sell, accept, confirm or spend anything: only close-like buttons are
  pressed, and a window that has none is left alone.
A window that is still there after three presses is left alone for an hour and logged.

Nothing here imports wizwalker, so the choices are tested on any Python.
"""
from __future__ import annotations

import contextlib
import re
import time

# Top windows that are part of the normal screen or have an owner elsewhere in the engine.
SKIP_NAMES = ("windowHUD", "wndDialogMain", "NPCServicesWin", "NPCRangeWin", "PageFlip", "TransitionWindow",
              "PayToPlay", "AccessPassOffer", "buyAccessPassWindow", "subscribeBG")
SKIP_WORDS = ("quest", "teamup", "team up", "dialog", "duel", "combat", "battle", "loading", "chat", "radar",
              "compass", "minimap", "hud", "cursor", "tooltip")
# A button is pressed only if its name or its label is one of these. "x" and "no" are labels only.
CLOSE_NAME_WORDS = ("exit", "close", "cancel", "nothanks", "decline", "dismiss", "done")
CLOSE_LABELS = ("exit", "close", "cancel", "no thanks", "no", "decline", "dismiss", "not now", "later", "done", "x")
# OK only closes a box that has nothing else to press: on a "sell this?" box it would sell.
OK_LABELS = ("ok", "okay")
# Never pressed, whatever else the button says.
NEVER_WORDS = ("buy", "sell", "purchase", "crown", "subscribe", "upgrade", "accept", "confirm", "yes", "trade",
               "teleport", "go", "play", "quit", "logout", "log out", "delete", "trash", "discard", "equip",
               "learn", "train", "pay", "rent", "spend", "gift", "send")
ATTEMPTS_PER_WINDOW = 3
GIVE_UP_SECONDS = 3600
MAX_WINDOWS = 600


def _squash(text) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _words(text) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip() + " "


def skip_window(name, texts) -> bool:
    """True for a window the sweep must leave alone (see the module docstring)."""
    if name in SKIP_NAMES:
        return True
    lowered = _squash(name)
    if any(_squash(word) in lowered for word in SKIP_WORDS):
        return True
    said = _words(" ".join(texts or ()))
    if " quest" in said or "team up" in said:
        return True  # quest boxes stay (user, 2026-11-23)
    return any(phrase in said for phrase in (" pay by zone ", " membership ", " access pass "))


def is_never(name, label) -> bool:
    said = _words(label) + _words(re.sub(r"([a-z])([A-Z])", r"\1 \2", name or ""))
    return any(f" {word} " in said for word in NEVER_WORDS) or any(
        word in _squash(name) for word in ("buy", "sell", "purchase", "crown", "accept", "confirm", "upgrade"))


def close_score(name, label):
    """How surely a button closes its window: 3 by its name, 2 by its label, None if it does not."""
    if is_never(name, label):
        return None
    squashed = _squash(name)
    if any(word in squashed for word in CLOSE_NAME_WORDS):
        return 3
    if _words(label).strip() in CLOSE_LABELS:
        return 2
    return None


def choose_button(buttons):
    """Index of the button to press in [(name, label)], or None."""
    if len(buttons) == 1 and not is_never(*buttons[0]) and (
            _words(buttons[0][1]).strip() in OK_LABELS or _squash(buttons[0][0]) in ("ok", "btnok", "okbutton")):
        return 0
    best, best_score = None, 0
    for index, (name, label) in enumerate(buttons):
        score = close_score(name, label)
        if score is not None and score > best_score:
            best, best_score = index, score
    return best


class Tracker:
    """How long each open window has been seen, and how often it was pressed."""

    def __init__(self):
        self.first_seen = {}
        self.pressed = {}
        self.left_alone = {}

    def seen(self, keys, now=None):
        """The windows open now; forgets the ones that closed. Returns {key: seconds open}."""
        now = time.time() if now is None else now
        for key in list(self.first_seen):
            if key not in keys:
                del self.first_seen[key]
                self.pressed.pop(key, None)
        return {key: now - self.first_seen.setdefault(key, now) for key in keys}

    def may_press(self, key, now=None) -> bool:
        now = time.time() if now is None else now
        if now - self.left_alone.get(key, -GIVE_UP_SECONDS - 1) < GIVE_UP_SECONDS:
            return False
        return self.pressed.get(key, 0) < ATTEMPTS_PER_WINDOW

    def press(self, key, now=None) -> bool:
        """Counts a press; True when this was the last one before the window is left alone."""
        now = time.time() if now is None else now
        self.pressed[key] = self.pressed.get(key, 0) + 1
        if self.pressed[key] >= ATTEMPTS_PER_WINDOW:
            self.left_alone[key] = now
            return True
        return False


# --- reading the game's windows (any object with async name/is_visible/children/maybe_text) ---

async def _name(window) -> str:
    with contextlib.suppress(Exception):
        return await window.name() or ""
    return ""


async def _visible(window) -> bool:
    with contextlib.suppress(Exception):
        return bool(await window.is_visible())
    return False


async def _children(window) -> list:
    with contextlib.suppress(Exception):
        return list(await window.children())
    return []


async def _text(window) -> str:
    with contextlib.suppress(Exception):
        text = await window.maybe_text()
        return re.sub(r"<[^>]+>", "", text or "").strip()
    return ""


def _is_button(name) -> bool:
    lowered = (name or "").lower()
    return "button" in lowered or "btn" in lowered or lowered in ("exit", "close", "cancel", "x")


async def describe(window, limit=120):
    """Texts and visible buttons [(window, name, label)] inside one window."""
    texts, buttons, stack, looked = [], [], [window], 0
    while stack and looked < limit:
        current = stack.pop()
        looked += 1
        for child in await _children(current):
            if not await _visible(child):
                continue
            name, text = await _name(child), await _text(child)
            if text:
                texts.append(text)
            if _is_button(name):
                buttons.append((child, name, text))
            stack.append(child)
    return texts, buttons


async def open_windows(root):
    """Visible windows over the world with a close-like button, minus the skipped ones.

    Returns [{"key", "name", "texts", "button": (window, name, label)}]. The key is the
    window's path of names, which is how the same window is recognised from one look to the next."""
    found, tops = [], []
    for child in await _children(root):
        if not await _visible(child):
            continue
        name = await _name(child)
        if name == "WorldView":
            for inner in await _children(child):
                if await _visible(inner):
                    tops.append((inner, "WorldView/" + await _name(inner), await _name(inner)))
        else:
            tops.append((child, name, name))
    for window, key, name in tops[:MAX_WINDOWS]:
        if name in SKIP_NAMES:
            continue
        texts, buttons = await describe(window)
        if skip_window(name, texts):
            continue
        pick = choose_button([(n, label) for _, n, label in buttons])
        if pick is None:
            continue
        found.append({"key": key, "name": name, "texts": texts[:6], "button": buttons[pick]})
    return found
