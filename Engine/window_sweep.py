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

import asyncio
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
# Every read of a window is a read of the game's memory that holds the event loop while it runs.
# A fresh look at every window took 31 s at a time on 2026-11-29 (00:52-00:58Z, stalled on a
# photo quest), and combat, dialogue and the stall watch all waited each time. So a look lets
# the other loops run between windows.
YIELD_EVERY = 10
# Kinds the sweep never closes with a close button (they have rules or owners of their own).
# Tutorials are stepped through page by page instead (engine.step_through_tutorials): a close
# button picked from all of a tutorial's buttons could be its Skip.
NOT_CLOSED = (policy.SCREEN, policy.DIALOGUE, policy.TEAM_UP, policy.QUEST, policy.WALL, policy.UPSELL,
              policy.CONFIRM, policy.TUTORIAL)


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


def _readable(text) -> str:
    """The text if it reads like text, else nothing: a wrong read comes back as stray symbols."""
    text = (text or "").replace("\x00", "")
    return text if all(ch == "\n" or " " <= ch <= "~" or ch in "\u2018\u2019\u201c\u201d\u2026" for ch in text) else ""


async def _wide_string(window, offset) -> str:
    """A window's text read the way the client stores it: up to seven characters sit inside the
    string object itself, longer ones behind a pointer. wizwalker's maybe_text always follows the
    pointer, so short labels ("OK", "Yes", "No", "Accept", "Close") came back empty or as stray
    symbols (found by the spell trainer, Docs/Spell-Training.md; spell_training.py reads the same way)."""
    from wizwalker.constants import Primitive

    base = await window.read_base_address() + offset
    length = await window.read_typed(base + 16, Primitive.int32)
    capacity = await window.read_typed(base + 24, Primitive.int32)
    if not 0 < length <= 4096:
        return ""
    address = base if capacity < 8 else await window.read_typed(base, Primitive.int64)
    return (await window.read_bytes(address, length * 2)).decode("utf-16-le", errors="replace")


async def _text(window, label=False) -> str:
    """A window's text without layout tags. label=True for a button: its short label is read where
    the client keeps it (_wide_string), then as wizwalker reads it."""
    if label:
        with contextlib.suppress(Exception):
            kind = await window.maybe_read_type_name()
            text = _readable(await _wide_string(window, 712 if kind in ("ControlText", "ControlList") else 736))
            if text:
                return re.sub(r"<[^>]+>", "", text).strip()
    with contextlib.suppress(Exception):
        text = await window.maybe_text()
        text = _readable(text) if label else (text or "").replace("\x00", "")
        return re.sub(r"<[^>]+>", "", text).strip()
    return ""


async def read_text(window, name=None) -> str:
    """A window's text; a button's label is read so that short labels come out right."""
    name = await _name(window) if name is None else name
    return await _text(window, label=policy.is_button(name))


async def snapshot(window, limit=SNAPSHOT_LIMIT, name=None) -> dict:
    """The visible part of one window as a tree: {"name", "text", "children", "_handle"}, at most
    `limit` windows. The format of Tests/EngineTests/fixtures/windows (window_policy.read_tree)."""
    root = {"name": await _name(window) if name is None else name, "_handle": window, "children": []}
    budget, stack = [limit], [(window, root)]
    looked_at = 0
    while stack and budget[0] > 0:
        current, node = stack.pop()
        for child in await _children(current):
            if budget[0] <= 0:
                break
            looked_at += 1
            if looked_at % YIELD_EVERY == 0:
                await asyncio.sleep(0)   # the other loops run between windows (YIELD_EVERY)
            if not await _visible(child):
                continue
            budget[0] -= 1
            child_name = await _name(child)
            entry = {"name": child_name, "_handle": child, "children": []}
            text = await read_text(child, child_name)
            if text:
                entry["text"] = text
            node["children"].append(entry)
            stack.append((child, entry))
    return root


def tree_size(tree) -> int:
    """How many windows a snapshot read (for the log of a slow look)."""
    count, stack = 0, list(tree.get("children") or [])
    while stack:
        node = stack.pop()
        count += 1
        stack.extend(node.get("children") or [])
    return count


def _quick_skip(name) -> bool:
    """Big windows that are part of the screen, skipped before their tree is read."""
    return policy.classify(policy.Window(name=name)) in (policy.SCREEN, policy.DIALOGUE)


async def look(root, cache=None):
    """Every visible top window over the world, as [(key, tree, Window)].

    The key is the window's path of names, which is how the same window is recognised from one
    look to the next. The HUD and the dialogue box are not read (the HUD is the biggest tree).
    With `cache` (a dict kept by the caller), a window seen at the last look is not read again,
    which keeps a look every few seconds cheap; clear it to read everything afresh."""
    tops = []
    for index, child in enumerate(await _children(root)):
        if index % YIELD_EVERY == YIELD_EVERY - 1:
            await asyncio.sleep(0)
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
        if cache is not None and key in cache:
            out.append(cache[key])
            continue
        await asyncio.sleep(0)   # between windows, the other loops run (YIELD_EVERY)
        tree = await snapshot(window, name=name)
        out.append((key, tree, policy.read_tree(tree, key)))
    if cache is not None:
        cache.clear()
        cache.update({entry[0]: entry for entry in out})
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
