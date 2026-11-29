"""Is the wizard idle in the world, with no scene still playing?

Deimos's is_free looks at a loading screen, a duel and the dialogue box. A cinematic gets
past all three: between two lines the dialogue box is gone while the camera, the actors and
the game's own "Interacting" state carry on. On 2026-11-25 (11:49:54Z) the deck page was
opened in such a gap, during the scene where Bartleby opens his mouth onto the Spiral
Chamber, and the teleport that followed it lost the client (11:50:02Z). The game log shows
the scene still playing through the whole deck update.

While the game plays a conversation or a cinematic it hides its HUD; "GUI manager has shown
all interactive HUDs" in the game log is it putting the HUD back. So "the HUD is on screen"
is the sign that the scene is over.

busy_reason(client) names what is going on, or None. The engine calls sample() twice a
second, which remembers when the world was last busy, so settled() can ask for a quiet
stretch: nothing going on for so many seconds. Every change is written to the flight
recorder, so a lost client's last actions show whether a scene was playing.
"""
from __future__ import annotations

import asyncio
import contextlib
import time

HUD = "windowHUD"
DIALOGUE_WINDOWS = ("wndDialogMain", "NPCServicesWin")
# Boxes and tips the game puts over the world (names from the game's GUI files). A deck
# page or backpack opened under one of them is how earlier deck updates failed.
POPUP_WINDOWS = ("MessageBoxModalWindow", "TipWindow", "TutorialWindow", "NewSpellbookLayoutWarningWindow",
                 "PopupWindow", "simplePopup", "HelpQuestingTips")
SCENES = ("cinematic", "dialogue",  # what a teleport waits out
          # The quest-goal toast: the client is "Interacting" while it shows. A 9,834-unit
          # hop made under it was refused and the client was lost 9 s later (2026-11-26
          # 07:38Z, Triton Avenue, right after a smith goal).
          "popup PopupWindow", "popup simplePopup")

UI_QUIET_SECONDS = 8.0        # deck, backpack and trainer work starts only after this long with nothing going on
SAMPLE_FRESH_SECONDS = 3.0
# How long a teleport waits after a scene, and how long for one to end, are rules of the teleport
# rulebook (teleport_governor: scene_quiet, scene_wait).

_seen = {"reason": "not sampled", "busy_at": time.time(), "sampled_at": 0.0, "since": time.time(), "scene_at": None,
         "loading_ended": 0.0, "duel_ended": None}
_hooks = {"trail": None}


def configure(trail=None):
    """The engine passes its flight recorder (mac_adapter.trail)."""
    _hooks["trail"] = trail


def _trail(kind, **data):
    if _hooks["trail"] is not None:
        with contextlib.suppress(Exception):
            _hooks["trail"](kind, **data)


async def _children(window):
    out = {}
    for child in await window.children():
        with contextlib.suppress(Exception):
            name = await child.name()
            out.setdefault(name, []).append(child)
    return out


async def _any_visible(windows) -> bool:
    for window in windows or ():
        with contextlib.suppress(Exception):
            if await window.is_visible():
                return True
    return False


async def busy_reason(client, details=None):
    """What keeps the wizard from being idle in the world: "duel", "loading", "dialogue",
    "popup <name>", "cinematic" or "no world view"; None when nothing does.

    `details`, a dict, receives the HUD's flags and alpha for the record."""
    if await client.in_battle():
        return "duel"
    top = await _children(client.root_window)
    if "PageFlip" in top:
        return "loading"
    for name in POPUP_WINDOWS:
        if await _any_visible(top.get(name)):
            return "popup " + name
    world = top.get("WorldView")
    if not world:
        return "no world view"
    inner = await _children(world[0])
    if "TransitionWindow" in inner:
        return "loading"
    for name in DIALOGUE_WINDOWS:
        if await _any_visible(inner.get(name)):
            return "dialogue"
    for name in POPUP_WINDOWS:
        if await _any_visible(inner.get(name)):
            return "popup " + name
    hud = inner.get(HUD)
    if details is not None and hud:
        with contextlib.suppress(Exception):
            details["hud_flags"] = hex(int(await hud[0].flags()))
            details["hud_alpha"] = round(await hud[0].target_alpha(), 2)
    if not await _any_visible(hud):
        return "cinematic"  # the game hides its HUD while it plays a scene
    return None


async def sample(client):
    """Called by the engine twice a second. Returns the current reason (None when idle)."""
    details = {}
    try:
        reason = await busy_reason(client, details)
    except Exception as exc:  # noqa: BLE001
        reason = "unreadable"
        details["error"] = type(exc).__name__
    now = time.time()
    _seen["sampled_at"] = now
    if reason is not None:
        _seen["busy_at"] = now
    if reason in SCENES:
        _seen["scene_at"] = now
    if reason != _seen["reason"]:
        _trail("world_" + ("idle" if reason is None else "busy"), reason=reason, was=_seen["reason"],
               lasted=round(now - _seen["since"], 1), **details)
        if _seen["reason"] == "loading":
            _seen["loading_ended"] = now
        if _seen["reason"] == "duel":
            _seen["duel_ended"] = now
        _seen.update(reason=reason, since=now)
    return reason


def loading_ended_at() -> float:
    """When the samples last saw a loading screen end (0 if none was seen). The rulebook's
    zone clock counts from it too: a door walked through is a zone change no teleport saw
    (2026-11-26 11:00Z: a 6,951-unit jump 1.5 s after walking out of a house was undone, and
    the client was lost)."""
    return _seen["loading_ended"]


def quiet_for() -> float:
    """Seconds since anything kept the wizard busy, as far as the samples tell."""
    return time.time() - _seen["busy_at"]


def scene_quiet_for() -> float:
    """Seconds since a sample last saw a scene (a dialogue, a cinematic, the goal popup);
    infinite when none was seen. The engine samples twice a second, so a scene that ended
    just before a teleport was asked for still counts (2026-11-26 09:45Z: the jump 2 s after
    a dialogue was asked for when the dialogue was already gone, and it was refused)."""
    return float("inf") if _seen["scene_at"] is None else time.time() - _seen["scene_at"]


def duel_quiet_for() -> float:
    """Seconds since a sample last saw a duel end; infinite when none was seen. The rulebook
    holds teleports for a few seconds after (teleport_governor: duel_quiet): a jump made in the
    same millisecond a duel ended was refused and the client was lost (2026-11-27 11:23Z)."""
    return float("inf") if _seen["duel_ended"] is None else time.time() - _seen["duel_ended"]


async def settled(client, quiet=UI_QUIET_SECONDS) -> bool:
    """Idle in the world now, and for the last `quiet` seconds."""
    if time.time() - _seen["sampled_at"] > SAMPLE_FRESH_SECONDS:
        # Nobody is sampling (a probe, or the engine's loop is held up): watch for a moment here.
        for _ in range(4):
            await sample(client)
            await asyncio.sleep(0.5)
    if await sample(client) is not None:
        return False
    return quiet_for() >= quiet


async def wait_out_scene(client, quiet=None, timeout=None):
    """Before a walk or a walk into a door: wait while a conversation or cinematic plays, and
    `quiet` seconds after it (teleport_governor's scene_quiet by default; scenes seen by the
    engine's own samples count too). Returns None when clear, or the scene still playing
    after `timeout` seconds (scene_wait). Teleports wait for scenes in the rulebook itself."""
    import teleport_governor
    quiet = teleport_governor.limit("scene_quiet") if quiet is None else quiet
    timeout = teleport_governor.limit("scene_wait") if timeout is None else timeout
    deadline = time.time() + timeout
    last_scene = _seen["scene_at"]
    waited = False
    while True:
        reason = await sample(client)
        if reason in SCENES:
            last_scene = time.time()
        elif last_scene is None or time.time() - last_scene >= quiet:
            if waited:
                _trail("scene_waited", seconds=round(timeout - (deadline - time.time()), 1))
            return None
        if time.time() >= deadline:
            return reason if reason in SCENES else "scene"
        waited = True
        await asyncio.sleep(0.25)
