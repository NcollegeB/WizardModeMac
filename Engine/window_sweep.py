"""Any window left open over the world, found without knowing its name (not in Deimos).

On 2026-11-26 the wizard sat in a shop's sell page and nothing closed it: the engine only knew
a list of windows by their paths (MENU_EXITS), and the app's screen watchdog had no Screen
Recording permission, so it saw nothing either. The user's rule: anything that pops up gets
closed; and a stall must be caught and acted on.

So instead of a list, every visible window over the world is looked at: the top windows under
the game's root and under WorldView (the HUD excepted). Each one is read into a window tree
(snapshot), and window_policy.py decides what it is and what may be pressed on it: this module
keeps no words of its own. Left alone by the policy: the dialogue box and the NPC's menus, Team
Up windows, the duel, loading screens, pay-to-play windows (worlds.py answers those), and every
button that would buy, sell, accept or spend anything. A window that is still there after three
presses is left alone for an hour and logged.

Nothing here imports wizwalker, so the choices are tested on any Python.
"""
from __future__ import annotations

import contextlib
import re

import window_policy as policy

# Kept for callers that still name them here.
OK_LABELS = policy.OK_LABELS
ATTEMPTS_PER_WINDOW = policy.ATTEMPTS_PER_WINDOW
GIVE_UP_SECONDS = policy.GIVE_UP_SECONDS
Tracker = policy.Tracker

MAX_WINDOWS = 600
SNAPSHOT_LIMIT = 150
# Kinds the sweep never closes with a close button (they have rules or owners of their own).
NOT_CLOSED = (policy.SCREEN, policy.DIALOGUE, policy.TEAM_UP, policy.QUEST, policy.WALL, policy.UPSELL,
              policy.CONFIRM)


def skip_window(name, texts) -> bool:
    """True for a window the sweep must not close (see the module docstring)."""
    return policy.classify(policy.Window(name=name or "", texts=tuple(texts or ()))) in NOT_CLOSED


def is_never(name, label) -> bool:
    return policy.never_press(name, label)


def choose_button(buttons):
    """Index of the button to press in [(name, label)], or None."""
    return policy.pick_button(buttons)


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


async def snapshot(window, limit=SNAPSHOT_LIMIT, name=None) -> dict:
    """The visible part of one window as a tree: {"name", "text", "children", "_handle"}, at most
    `limit` windows. The format of Tests/EngineTests/fixtures/windows (window_policy.read_tree)."""
    root = {"name": await _name(window) if name is None else name, "_handle": window, "children": []}
    budget, stack = [limit], [(window, root)]
    while stack and budget[0] > 0:
        current, node = stack.pop()
        for child in await _children(current):
            if budget[0] <= 0:
                break
            if not await _visible(child):
                continue
            budget[0] -= 1
            entry = {"name": await _name(child), "_handle": child, "children": []}
            text = await _text(child)
            if text:
                entry["text"] = text
            node["children"].append(entry)
            stack.append((child, entry))
    return root


def _quick_skip(name) -> bool:
    """Big windows that are part of the screen, skipped before their tree is read."""
    return policy.classify(policy.Window(name=name)) in (policy.SCREEN, policy.DIALOGUE)


async def look(root):
    """Every visible top window over the world, as [(key, tree, Window)].

    The key is the window's path of names, which is how the same window is recognised from one
    look to the next. The HUD and the dialogue box are not read (the HUD is the biggest tree)."""
    tops = []
    for child in await _children(root):
        if not await _visible(child):
            continue
        name = await _name(child)
        if name == "WorldView":
            for inner in await _children(child):
                if await _visible(inner):
                    inner_name = await _name(inner)
                    tops.append((inner, "WorldView/" + inner_name, inner_name))
        else:
            tops.append((child, name, name))
    out = []
    for window, key, name in tops[:MAX_WINDOWS]:
        if _quick_skip(name):
            continue
        tree = await snapshot(window, name=name)
        out.append((key, tree, policy.read_tree(tree, key)))
    return out


async def open_windows(root):
    """Visible windows over the world that the sweep may close, with the button that closes them.

    Returns [{"key", "name", "texts", "kind", "button": (window, name, label), "tree", "window"}]."""
    found = []
    for key, tree, window in await look(root):
        kind = policy.classify(window)
        if kind in NOT_CLOSED:
            continue
        pick = policy.pick_button(window.buttons)
        if pick is None:
            continue
        name, label = window.buttons[pick]
        found.append({"key": key, "name": window.name, "texts": list(window.texts[:6]), "kind": kind,
                      "button": (window.handles[pick], name, label), "tree": tree, "window": window})
    return found
