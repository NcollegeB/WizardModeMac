"""One policy for every window and pop-up the engine may answer (not in Deimos).

Until 2026-11-26 six closers each kept their own words: the message box loop, the social panel
closer, the membership wall check, the window sweep (window_sweep.py), the screen watchdog
(screen_watch.py) and the stall doctor. Three of them had their own list of buttons never to
press, and they disagreed: one would press a lone OK on a box that another refused to touch.
Now every closer asks this module three things: what kind of window is this, may anything be
pressed on it, and which button.

The user's rules (2026-11-23 to 2026-11-26):
- Anything that pops up is closed.
- A box whose only button is OK gets its OK, even when it mentions a quest ("please hit the ok or
  exit out of the text box").
- Quest offers get Accept ("it should just hit accept", "accept every quest it can").
- Nothing is ever bought, sold or subscribed to. NEVER_PRESS below is the one list, and no other
  module keeps one (a test checks). "Accept" is on it too: only a quest offer may lift it.

What a decision looks like: leave the window, press one of its buttons, or wait until a set time
and look again. Every decision names the rule that made it, for the log. A window that no rule
can answer ("no_safe_button") is the one the engine records with its tree after a minute, so the
next fixture in Tests/EngineTests/fixtures/windows writes itself.

Windows a feature opened on purpose (the quest book, the spell trainer, the deck, the backpack, a
side task's shop) are left alone while that feature holds them: see Owners.

Nothing here imports wizwalker, so every decision is tested on any Python.
"""
from __future__ import annotations

import contextlib
import re
import time
from dataclasses import dataclass, field

import worlds   # the game's own words and window names for a paywall (it imports this module lazily)
# The English this module reads in labels and box texts: phrases.py, the one table of it, with the
# game's string ids. Other closers and the tests read these names here.
from phrases import (ACCEPT_LABELS, CHALLENGE_TEXT, CLOSE_LABELS, ENDORSE_TEXT, ERROR_TEXT,  # noqa: F401
                     MONEY_WORDS, NEVER_PRESS, NEXT_LABELS, OK_LABELS, QUEST_OFFER_MAY_PRESS, QUEST_TEXT, RECONNECT_LABEL,
                     RECONNECT_TEXT, SOCIAL_TEXT, TEAM_UP_TEXT)

# --- the one never-press list, and buttons that close ---------------------------------------
# The labels are phrases.py's. NEVER_PRESS: a button whose label or name says one of these is
# never pressed by any closer. QUEST_OFFER_MAY_PRESS: the only words a rule may lift, and only on
# a quest offer. MONEY_WORDS: words in a window that keep its Accept from being pressed even on a
# quest offer (a quest offer never asks for crowns; if a box does, it is not one). CLOSE_LABELS:
# buttons that close without agreeing to anything, in order of preference. A lone OK only
# acknowledges; next to anything else it may confirm it, so it is not pressed then.

# Parts of a button's name that forbid it whatever its label says (a "btnBuyCrowns" labelled Close).
NEVER_IN_NAMES = ("buy", "sell", "purchase", "crown", "accept", "confirm", "upgrade", "subscribe", "accesspass")
# Parts of a button's name, in order of preference ("Close_Button", "btnExit", "btnNoThanks").
CLOSE_NAME_PARTS = ("close", "exit", "nothanks", "decline", "cancel", "dismiss", "done")
# Whole words of a button's name that close it when it shows no label ("noButton", "btnX").
CLOSE_NAME_WORDS = ("no", "ignore", "skip", "later", "reject", "x")
OK_NAMES = ("ok", "btnok", "okbutton")

# --- window kinds -----------------------------------------------------------------------------

SCREEN = "screen"        # part of the normal screen: the HUD, chat, the duel, a loading screen
DIALOGUE = "dialogue"    # the NPC's dialogue box and service menu: the dialogue loop answers them
TEAM_UP = "team_up"      # Team Up windows: the Team Up code answers them
QUEST = "quest"          # a quest box: a quest offer gets Accept, a lone OK gets OK
WALL = "wall"            # a membership wall: the area needs a membership or crowns
UPSELL = "upsell"        # another pay-to-play offer (energy, castles)
CONFIRM = "confirm"      # the game's own confirm boxes the engine never answers (delete an item)
SOCIAL = "social"        # an invitation or request from another player, or the endorse panel
ERROR = "error"          # disconnected, reported, or "unable to find your zone" (Reconnect)
REWARD = "reward"        # a reward or level-up window
TUTORIAL = "tutorial"    # the game's lessons, tips and help pages: Next until they end, then Close
INFO = "info"            # a box whose only button is OK
SHOP = "shop"            # a shop, the bank, a book or another menu left open over the world
BOX = "box"              # a message box asking something else ("Are you sure?")
UNKNOWN = "unknown"

# Window names and name parts that are the normal screen.
SCREEN_NAMES = ("windowHUD", "PageFlip", "TransitionWindow", "WorldView")
SCREEN_PARTS = ("hud", "chat", "radar", "compass", "minimap", "cursor", "tooltip", "loading", "duel", "combat",
                "battle")
DIALOGUE_NAMES = ("wndDialogMain", "NPCServicesWin", "NPCRangeWin")
# The game's lessons, tips and help pages (TUTORIAL), by a whole word of their name, digits after
# it allowed: Tutorial.gui's TutorialWindow, TipWindow, HelpQuestingTips, HintWindow, the
# GardeningHelp01 pages (the game's GUI files, Tools/Probes/probe_gui_layers.py). A window with
# a Next button that no other rule claims is one too, whatever its name: help pages are often
# unnamed. They used to be left alone as dialogue, and on 2026-11-29 a tutorial sat on screen
# with nothing pressing it (the user: "either hit next and then close"). Their words are no
# guide: the Duel Arena's lesson says "my friend" and was taken for a player's request (live run,
# 2026-11-26). SKIP TUTORIAL is never pressed: it asks whether to quit the game.
TUTORIAL_NAME_WORDS = ("tutorial", "tip", "tips", "hint", "hints", "help", "lesson", "ftue")
SOCIAL_NAME_PARTS = ("endorse", "friendrequest", "friendinvite")
# The texts that tell a window's kind are phrases.py's. A player's request (SOCIAL_TEXT)
# wins over quest words, so a player's invitation that names a quest is never accepted as a quest
# offer. A challenge to a duel is checked after the quest words instead: "Duel the Rattlebones" is
# a quest.
REWARD_NAME_PARTS = ("levelup", "leveledup", "reward")
SHOP_NAME_PARTS = ("shop", "vendor", "bank", "spellbook", "deckconfig", "backpack", "friendlist", "truefriend",
                   "trainer", "crafting", "housing")

# --- timing -----------------------------------------------------------------------------------

LINGER_SECONDS = 15.0      # a box asking something gets its safe button only after this long:
                           # a feature answering its own confirm does so within seconds
SWEEP_IDLE_SECONDS = 30.0  # a menu or unknown window is closed only once he has made no progress this long
UNKNOWN_AFTER_SECONDS = 60.0  # a window no rule answers is recorded (with its tree) after this long
ATTEMPTS_PER_WINDOW = 3    # presses before a window is left alone for GIVE_UP_SECONDS
GIVE_UP_SECONDS = 3600

LEAVE, PRESS, WAIT = "leave", "press", "wait"
NO_SAFE_BUTTON = "no_safe_button"

# Rules that leave a window by design (it has an owner or a loop of its own). Only NO_SAFE_BUTTON
# windows count as "no rule" for the unknown-window record.
BY_DESIGN = ("owned", "screen", "dialogue", "team_up", "quest_box", "confirm")

# Tutorials (TutorialSteps): Next presses on one window before only its close button is tried,
# Next presses in a row that changed nothing, and close presses before it is left alone.
TUTORIAL_PAGES = 40
TUTORIAL_NEXT_MISSES = 2
TUTORIAL_CLOSE_TRIES = 3


# --- text helpers ---------------------------------------------------------------------------

_TAG = re.compile(r"<[^>]*>")


def plain(text) -> str:
    """Window text without layout tags such as <center> or <color;...>."""
    return " ".join(_TAG.sub(" ", text or "").split())


def said(text) -> str:
    """Lower-case words of a label, single-spaced: "No, thanks!" -> "no thanks"."""
    return " ".join(re.sub(r"[^a-z0-9']+", " ", plain(text).lower().replace("'", "")).split())


def squash(text) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def name_words(name) -> list:
    """"btnNoThanks" -> ["btn", "no", "thanks"]; "Close_Button" -> ["close", "button"]."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name or "")
    return said(spaced).split()


def _has_words(words, phrase) -> bool:
    return f" {phrase} " in f" {' '.join(words)} "


# --- buttons --------------------------------------------------------------------------------

def never_press(name, label, allow=()) -> bool:
    """True for a button no closer may press. `allow` lifts words of QUEST_OFFER_MAY_PRESS only."""
    allow = tuple(word for word in allow if word in QUEST_OFFER_MAY_PRESS)
    words = said(label).split() + name_words(name)
    if any(_has_words(words, phrase) for phrase in NEVER_PRESS if phrase not in allow):
        return True
    squashed = squash(name)
    return any(part in squashed for part in NEVER_IN_NAMES if part not in allow)


def is_ok(name, label) -> bool:
    return said(label) in OK_LABELS or squash(name) in OK_NAMES


def close_rank(name, label):
    """How surely a button closes its window without agreeing to anything (lower is surer), or
    None when it does not close it. By its name first, then by its label, then (with no label) by a
    word of its name. Never-press buttons are not ranked here: see pick_button."""
    squashed = squash(name)
    for n, part in enumerate(CLOSE_NAME_PARTS):
        if part in squashed:
            return 0, n
    label = said(label)
    if label in CLOSE_LABELS:
        return 1, CLOSE_LABELS.index(label)
    if not label and any(word in CLOSE_NAME_WORDS for word in name_words(name)):
        return 2, 0
    return None


def pick_button(buttons, preferred=None):
    """Index of the button that closes without agreeing to anything, in [(name, label)], or None.

    A lone OK is pressed. Next to any other button it is not, since it may confirm that one.
    `preferred` is a label the screen read on the button it would press; it is used when it is a
    closing label and a safe button carries it."""
    buttons = [(name or "", label or "") for name, label in buttons]
    if len(buttons) == 1 and is_ok(*buttons[0]) and not never_press(*buttons[0]):
        return 0
    safe = [i for i, button in enumerate(buttons) if not never_press(*button)]
    wanted = said(preferred)
    if wanted in CLOSE_LABELS:
        for i in safe:
            if said(buttons[i][1]) == wanted:
                return i
    ranked = [(close_rank(*buttons[i]), i) for i in safe]
    ranked = [(rank, i) for rank, i in ranked if rank is not None]
    return min(ranked)[1] if ranked else None


def is_next(name, label) -> bool:
    """A button that turns a tutorial's page: labelled Next (or Continue), or named so with no label."""
    label = said(label)
    return label in NEXT_LABELS or (not label and "next" in name_words(name))


def is_skip(name, label) -> bool:
    """A Skip button. On a tutorial it may skip the whole lesson (SKIP TUTORIAL asks whether to quit
    the game), so it is never a tutorial's way out."""
    return "skip" in said(label).split() or "skip" in name_words(name)


def next_button(buttons):
    """Index of the Next button in [(name, label)], or None. Never a never-press or Skip button."""
    for i, (name, label) in enumerate(buttons):
        name, label = name or "", label or ""
        if is_next(name, label) and not is_skip(name, label) and not never_press(name, label):
            return i
    return None


def tutorial_close_button(buttons, preferred=None):
    """Index of the button that closes a tutorial (Close, Exit, X, Done, a lone OK), or None.
    Next and Skip buttons are not among them, and a lone OK beside a Skip button is still lone."""
    allowed = [i for i, (name, label) in enumerate(buttons)
               if not is_skip(name or "", label or "") and not is_next(name or "", label or "")]
    if is_skip("", preferred or ""):
        preferred = None
    pick = pick_button([buttons[i] for i in allowed], preferred)
    return None if pick is None else allowed[pick]


def accept_button(buttons):
    """Index of a quest offer's Accept button in [(name, label)], or None."""
    for i, (name, label) in enumerate(buttons):
        if never_press(name, label, allow=QUEST_OFFER_MAY_PRESS):
            continue
        if said(label) in ACCEPT_LABELS or (not said(label) and "accept" in squash(name)):
            return i
    return None


def reconnect_button(buttons):
    """Index of the Reconnect button of the game's "Unable to find your zone" box, or None."""
    for i, (name, label) in enumerate(buttons):
        if said(label) == RECONNECT_LABEL and not never_press(name, label):
            return i
    return None


# --- windows --------------------------------------------------------------------------------

@dataclass(frozen=True)
class Window:
    """What a closer saw of one window. Built by read_tree from a window tree, or by hand."""
    name: str = ""                   # the window's own name
    key: str = ""                    # its path of names, how the same window is known again
    texts: tuple = ()                # what it says (button labels not included)
    buttons: tuple = ()              # ((name, label), ...)
    names: frozenset = frozenset()   # every window name inside it
    handles: tuple = field(default=(), compare=False)  # the live button windows, parallel to buttons
    empty: bool = False              # read from its tree, and nothing visible inside it and no text


def is_button(name) -> bool:
    """A pressable window by its name. "exitButtons" is a container of buttons, not one."""
    lowered = (name or "").lower()
    return (bool(re.search(r"button(?!s)", lowered)) or lowered.startswith("btn") or lowered.endswith("btn")
            or lowered in ("exit", "close", "cancel", "x", "ok"))


def read_tree(tree, key="") -> Window:
    """A Window from a window tree: {"name", "text", "visible" (default true), "children"}.

    The same trees are recorded in Tests/EngineTests/fixtures/windows and read live by
    window_sweep.snapshot, so a fixture test runs the code the engine runs. A tree node may carry
    "_handle", the live window, which ends up in Window.handles."""
    texts, buttons, handles, names = [], [], [], set()
    stack = list(reversed(tree.get("children") or []))
    while stack:
        node = stack.pop()
        if not node.get("visible", True):
            continue
        name, text = node.get("name") or "", plain(node.get("text"))
        names.add(name)
        if is_button(name):
            buttons.append((name, text))
            handles.append(node.get("_handle"))
        elif text:
            texts.append(text)
        stack.extend(reversed(node.get("children") or []))
    return Window(name=tree.get("name") or "", key=key or tree.get("name") or "", texts=tuple(texts),
                  buttons=tuple(buttons), names=frozenset(names), handles=tuple(handles),
                  empty=not names and not plain(tree.get("text")))


def _wall_kind(window):
    if window.name in worlds.WALL_WINDOWS:
        button_names = [name for name, _ in window.buttons]
        if (window.name == "buyAccessPassWindow" and "AccessPassWindow" not in window.names
                and "btnBuy" not in button_names):
            # ConfirmWithWordWindow.gui and ConfirmWith3DView.gui borrow the name for a Confirm or
            # Delete question. Not a wall, and not the engine's to answer.
            return CONFIRM
        area = (window.name == "buyAccessPassWindow" or any(name in worlds.AREA_BUTTONS for name in button_names)
                or any(worlds.is_wall_text(text) for text in window.texts))
        return WALL if area else UPSELL
    if any(worlds.is_wall_text(text) for text in window.texts):
        return WALL
    return None


def tutorial_named(name) -> bool:
    """True for a window whose name says it is a lesson, tip or help page (TUTORIAL_NAME_WORDS)."""
    return any(re.sub(r"\d+$", "", word) in TUTORIAL_NAME_WORDS for word in name_words(name))


def lone_ok(window) -> bool:
    return len(window.buttons) == 1 and is_ok(*window.buttons[0]) and not never_press(*window.buttons[0])


def classify(window) -> str:
    """The kind of a window (the constants above)."""
    name = squash(window.name)
    words = " " + said(" ".join(window.texts)) + " "
    labels = [said(label) for _, label in window.buttons]
    if window.name in SCREEN_NAMES or any(part in name for part in SCREEN_PARTS):
        return SCREEN
    if window.name in DIALOGUE_NAMES or "dialog" in name:
        return DIALOGUE
    wall = _wall_kind(window)
    if wall:
        return wall
    if tutorial_named(window.name):
        return TUTORIAL
    if RECONNECT_TEXT in words or RECONNECT_LABEL in labels:
        return ERROR
    if "endorse" in name or ENDORSE_TEXT in words or any(part in name for part in SOCIAL_NAME_PARTS):
        return SOCIAL   # the endorse panel after a Team Up is a player's, not the Team Up code's
    if "teamup" in name or TEAM_UP_TEXT.search(words):
        return TEAM_UP
    if SOCIAL_TEXT.search(words):
        return SOCIAL
    if "quest" in name or QUEST_TEXT.search(words):
        return QUEST
    if CHALLENGE_TEXT.search(words):
        return SOCIAL
    if any(text in words for text in ERROR_TEXT):
        return ERROR
    if any(part in name for part in REWARD_NAME_PARTS):
        return REWARD
    if lone_ok(window):
        return INFO
    if any(part in name for part in SHOP_NAME_PARTS):
        return SHOP
    if "messagebox" in name or any("messagebox" in squash(inner) for inner in window.names):
        return BOX
    if next_button(window.buttons) is not None:
        return TUTORIAL   # a page with a Next button: a help page whatever its name
    if window.empty:
        # A top window with nothing visible inside it and nothing to read: a layer the client keeps
        # over the world, with nothing to answer. The live check (2026-11-26) recorded two on every
        # run, the speech balloon layer and the patcher's window. None of the game's 975 layouts
        # (GUI/*.gui, Tools/Probes/probe_gui_layers.py) defines either: the client builds them
        # itself, and their trees held only their names. Only a window read from its tree counts
        # (read_tree), so one built from a name alone is never taken for a layer.
        return SCREEN
    return UNKNOWN


@dataclass(frozen=True)
class Decision:
    action: str                 # LEAVE, PRESS or WAIT
    kind: str
    rule: str                   # which rule decided, for the log ("ok_only", "social", ...)
    button: int | None = None   # with PRESS: the index into Window.buttons
    until: float | None = None  # with WAIT: when to look again
    owner: str | None = None    # with rule "owned": who holds the window


def decide(window, now=None, first_seen=None, idle=0.0, owners=None, popup=False, preferred=None,
           next_spent=False) -> Decision:
    """What to do about one window now.

    now: the clock. first_seen: when this window was first seen (now if unknown). idle: seconds
    since the wizard last made progress. owners: the Owners registry (None: nobody holds anything).
    popup: the window came up as a pop-up (a message box, or the screen watchdog's report) rather
    than being found by the sweep, so an unknown one is answered like a box. preferred: the label
    the screen read on the button it would press. next_spent: a tutorial's Next presses are used up
    (TutorialSteps), so only its close button is pressed.
    """
    now = time.time() if now is None else now
    first_seen = now if first_seen is None else first_seen
    kind = classify(window)
    owner = owners.owner(kind, now) if owners is not None else None
    if not owner and owners is not None and kind == TUTORIAL and not tutorial_named(window.name):
        # Known as a tutorial only by its Next button: a feature's own window (held as unknown)
        # is not stepped through.
        owner = owners.owner(UNKNOWN, now)
    if owner:
        return Decision(LEAVE, kind, "owned", owner=owner)
    if kind in (SCREEN, DIALOGUE, TEAM_UP, CONFIRM):
        return Decision(LEAVE, kind, kind)
    buttons = window.buttons
    if kind == TUTORIAL:
        # Next until it ends, then Close, Exit or X (the user, 2026-11-29). Never Skip.
        turn = None if next_spent else next_button(buttons)
        if turn is not None:
            return Decision(PRESS, kind, "tutorial_next", turn)
        close = tutorial_close_button(buttons, preferred)
        if close is not None:
            return Decision(PRESS, kind, "tutorial_close", close)
        return Decision(LEAVE, kind, NO_SAFE_BUTTON)
    if kind in (WALL, UPSELL):
        choice = pick_button(buttons)
        return Decision(PRESS, kind, kind, choice) if choice is not None else Decision(LEAVE, kind, NO_SAFE_BUTTON)
    if kind == ERROR:
        again = reconnect_button(buttons)
        if again is not None:
            return Decision(PRESS, kind, "reconnect", again)
    if kind == QUEST:
        words = said(" ".join(window.texts) + " " + " ".join(label for _, label in buttons)).split()
        accept = accept_button(buttons)
        if accept is not None and not any(word in MONEY_WORDS for word in words):
            return Decision(PRESS, kind, "quest_offer", accept)
        if lone_ok(window):
            return Decision(PRESS, kind, "ok_only", 0)
        return Decision(LEAVE, kind, "quest_box")
    choice = pick_button(buttons, preferred)
    if choice is None:
        return Decision(LEAVE, kind, NO_SAFE_BUTTON)
    if kind in (SOCIAL, INFO, ERROR, REWARD):
        return Decision(PRESS, kind, "ok_only" if lone_ok(window) else kind, choice)
    if kind == BOX or (popup and kind == UNKNOWN):
        if now - first_seen < LINGER_SECONDS:
            return Decision(WAIT, kind, "box_lingered", choice, until=first_seen + LINGER_SECONDS)
        return Decision(PRESS, kind, "box_lingered", choice)
    # SHOP and UNKNOWN: a menu left open over the world, closed once he has stopped making progress.
    if idle < SWEEP_IDLE_SECONDS:
        return Decision(WAIT, kind, "left_open", choice, until=now + SWEEP_IDLE_SECONDS - idle)
    return Decision(PRESS, kind, "left_open", choice)


def after_press(before, after) -> str:
    """What a press on a window did, from a fresh look: "gone" (after is None: no longer open),
    "turned" (it says or offers something else now), or "nothing"."""
    if after is None:
        return "gone"
    if (after.texts, after.buttons) != (before.texts, before.buttons):
        return "turned"
    return "nothing"


class TutorialSteps:
    """Where the closer is with each tutorial, tip or help window, so each press is checked.

    Next is pressed while each press turns the page. After TUTORIAL_NEXT_MISSES presses in a row
    that changed nothing, or TUTORIAL_PAGES pages, only its close button is pressed. A window still
    there after TUTORIAL_CLOSE_TRIES close presses is left alone for GIVE_UP_SECONDS and reported:
    pressing on and on is no use (the user's rule: check each action took, never retry blindly)."""

    def __init__(self):
        self.windows = {}      # key -> {"pages", "misses", "closes"}
        self.left_alone = {}   # key -> when it was left alone

    def _of(self, key):
        return self.windows.setdefault(key, {"pages": 0, "misses": 0, "closes": 0})

    def open_now(self, keys):
        """The tutorials open now; the ones that closed are forgotten (one coming back is new)."""
        for key in list(self.windows):
            if key not in keys:
                del self.windows[key]

    def may_act(self, key, now=None) -> bool:
        now = time.time() if now is None else now
        return now - self.left_alone.get(key, -GIVE_UP_SECONDS - 1) >= GIVE_UP_SECONDS

    def next_spent(self, key) -> bool:
        steps = self._of(key)
        return steps["pages"] >= TUTORIAL_PAGES or steps["misses"] >= TUTORIAL_NEXT_MISSES

    def pages(self, key) -> int:
        return self._of(key)["pages"]

    def note(self, key, rule, outcome, now=None) -> str:
        """Count one checked press (rule "tutorial_next" or "tutorial_close", outcome from
        after_press). Returns "closed", "turned", "again" (try once more) or "stuck" (left alone)."""
        now = time.time() if now is None else now
        steps = self._of(key)
        if outcome == "gone":
            self.windows.pop(key, None)
            return "closed"
        if rule == "tutorial_next":
            if outcome == "turned":
                steps["pages"] += 1
                steps["misses"] = 0
                return "turned"
            steps["misses"] += 1
            return "again"
        if outcome == "turned":
            return "turned"   # its close button led to another page (a last "Are you done?")
        steps["closes"] += 1
        if steps["closes"] >= TUTORIAL_CLOSE_TRIES:
            self.left_alone[key] = now
            self.windows.pop(key, None)
            return "stuck"
        return "again"


def no_rule(decision) -> bool:
    """True for a decision that leaves a window nobody answers: it is recorded after a minute."""
    return decision.action == LEAVE and decision.rule == NO_SAFE_BUTTON


# --- who holds the game's windows -----------------------------------------------------------

# Kinds a feature can open on purpose. Invitations, paywalls and error boxes are never opened on
# purpose, so a hold never covers them: a friend request is declined even during spell training.
OPENED_ON_PURPOSE = (QUEST, SHOP, REWARD, INFO, BOX, UNKNOWN)
# A tutorial is the game's, and is opened by nobody on purpose: only a hold that names TUTORIAL
# covers one (the NPC hunt stepping through a lesson itself, the player at the keyboard).
HOLD_SECONDS = 300.0


class Owners:
    """Who is using the game's windows on purpose.

    A feature that opens a window (the quest book reading the Quest Finder's answers, the spell
    trainer, the deck, the backpack, a shop on a side task) holds it, and every closer leaves
    windows of the kinds it holds alone until it is released or its time runs out. A hold past its
    time is let go and reported once (take_overdue), so a feature that hangs cannot keep a window
    up forever.

    hold()/release()/holding() are for features that know when they start and end. follow() is for
    a state the engine already keeps (the side task's name, the Team Up queue): it counts as a hold
    while the check returns something true, timed from when it turned true."""

    def __init__(self):
        self._holds = {}     # name -> (since, seconds or None, kinds)
        self._follows = {}   # name -> (check, seconds or None, kinds)
        self._since = {}     # followed name -> when its check turned true
        self._overdue = []   # (name, seconds held) not yet taken
        self._spent = set()  # followed names past their time, until their check turns false

    def hold(self, name, seconds=HOLD_SECONDS, kinds=OPENED_ON_PURPOSE, now=None):
        now = time.time() if now is None else now
        self._holds[name] = (now, seconds, tuple(kinds))

    def release(self, name):
        self._holds.pop(name, None)

    @contextlib.contextmanager
    def holding(self, name, seconds=HOLD_SECONDS, kinds=OPENED_ON_PURPOSE):
        self.hold(name, seconds, kinds)
        try:
            yield
        finally:
            self.release(name)

    def follow(self, name, check, seconds=None, kinds=OPENED_ON_PURPOSE):
        self._follows[name] = (check, seconds, tuple(kinds))

    def owner(self, kind=None, now=None):
        """The name of whoever holds windows of `kind` now (any kind when None), or None. Every hold
        is looked at, so each one's time is kept even while another one answers."""
        now = time.time() if now is None else now
        found = None
        for name, (since, seconds, kinds) in list(self._holds.items()):
            if seconds is not None and now - since > seconds:
                del self._holds[name]
                self._overdue.append((name, round(now - since)))
            elif found is None and (kind is None or kind in kinds):
                found = name
        for name, (check, seconds, kinds) in self._follows.items():
            value = None
            with contextlib.suppress(Exception):
                value = check()
            if not value:
                self._since.pop(name, None)
                self._spent.discard(name)
                continue
            since = self._since.setdefault(name, now)
            if name in self._spent:
                continue
            if seconds is not None and now - since > seconds:
                self._spent.add(name)
                self._overdue.append((name, round(now - since)))
            elif found is None and (kind is None or kind in kinds):
                found = value if isinstance(value, str) else name
        return found

    def active(self, now=None) -> list:
        """Every name holding something now, for the status."""
        now = time.time() if now is None else now
        names = [name for name, (since, seconds, _) in self._holds.items() if seconds is None or now - since <= seconds]
        for name, (check, _, _) in self._follows.items():
            with contextlib.suppress(Exception):
                if check() and name not in self._spent:
                    names.append(name)
        return names

    def take_overdue(self) -> list:
        """[(name, seconds)] of holds let go since the last call, for the incident log."""
        out, self._overdue = self._overdue, []
        return out


OWNERS = Owners()


# --- how long each window has been up -------------------------------------------------------

class Tracker:
    """How long each open window has been seen, how often it was pressed, and which ones were
    recorded as unknown."""

    def __init__(self):
        self.first_seen = {}
        self.pressed = {}
        self.left_alone = {}
        self.recorded = set()

    def seen(self, keys, now=None):
        """The windows open now; forgets the ones that closed. Returns {key: seconds open}."""
        now = time.time() if now is None else now
        for key in list(self.first_seen):
            if key not in keys:
                del self.first_seen[key]
                self.pressed.pop(key, None)
        return {key: now - self.first_seen.setdefault(key, now) for key in keys}

    def since(self, key, now=None):
        """When `key` was first seen (now if it was not)."""
        return self.first_seen.get(key, time.time() if now is None else now)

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

    def record_due(self, key, decision, now=None) -> bool:
        """True once per window (per run) when no rule answers it and it has been up a minute."""
        now = time.time() if now is None else now
        if key in self.recorded or not no_rule(decision):
            return False
        if now - self.first_seen.get(key, now) < UNKNOWN_AFTER_SECONDS:
            return False
        self.recorded.add(key)
        return True


def record(window, tree, decision, seconds) -> dict:
    """The unknown-window record: what was seen, in the fixture format (see fixtures/windows)."""
    return {"name": f"unknown window {window.key or window.name}", "kind": decision.kind, "rule": decision.rule,
            "seconds": round(seconds), "tree": strip_handles(tree),
            "expect": {"action": "?", "note": "fill in what should happen, redact player names, then add it"}}


def strip_handles(tree, limit=300):
    """A copy of a window tree without live handles, cut to `limit` nodes and short texts."""
    budget = [limit]

    def copy(node):
        budget[0] -= 1
        out = {"name": node.get("name") or ""}
        if node.get("text"):
            out["text"] = plain(node["text"])[:300]
        if node.get("visible", True) is False:
            out["visible"] = False
        children = []
        for child in node.get("children") or []:
            if budget[0] <= 0:
                break
            children.append(copy(child))
        if children:
            out["children"] = children
        return out

    return copy(tree)
