"""Every English phrase the engine and the app look for in the game's text, in one table.

The engine reads button labels, box texts, quest objectives, the quest book's title, the spell
trainer's list and the login screen's realm list, and the app's screen watchdog reads the text
of a frame (ScreenWatchdog.swift, PopupClassifier). All of that is English: the app supports
the English game client only. Each entry below says what its words find, who reads
them, and the game's own string ids where they are known: the key in the client's
Locale/en-US/*.lang file whose text the words come from ("GUI.lang PayToPlay"). With every id
known, a client in another language could be read through its own strings instead of these
words. Tools/Probes/probe_phrase_ids.py looks each phrase up in the game's string files and
prints the ids it finds, to fill in the rest.

Not phrases, because they read the same in every language: window names ("btnClose",
"wndQuestList"), string tags such as <string;GUI_Training>, zone paths, and values of the game's
data (a quest's activity type). Deimos's own code matches some English of its own too (in its
questing); that is upstream's and is not listed here.

The engine's constants (window_policy.NEVER_PRESS, worlds.WALL_PHRASES, ...) are these entries,
imported under their old names. The app's words are listed for the record: the app keeps its
own copy in Swift, and Tests/EngineTests/test_phrases.py checks that the two agree.

Nothing here imports wizwalker.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

ENGINE, APP = "engine", "app"


@dataclass(frozen=True)
class Phrases:
    name: str            # the constant built from it below (engine) or the app's list (app)
    words: tuple         # as matched: lower case; for a pattern, the regular-expression parts
    finds: str           # what the words find
    read_by: tuple       # the modules (engine) or Swift files (app) that read them
    ids: tuple = ()      # the game's string ids the words come from, "File.lang Key"
    side: str = ENGINE
    pattern: bool = False   # the words are parts of a regular expression


TABLE = (
    # --- buttons: what may be pressed (window_policy.py, used by every closer) ---------------
    Phrases("NEVER_PRESS", (
        # money and membership
        "buy", "sell", "purchase", "crown", "crowns", "pay", "spend", "rent", "subscribe", "upgrade", "unlock",
        "member", "become a member", "gift",
        # agreeing to something (a quest offer may lift "accept": see QUEST_OFFER_MAY_PRESS)
        "accept", "confirm", "yes", "join", "trade", "add friend", "endorse", "send",
        # moving him or leaving the game
        "teleport", "go", "play", "quit", "logout", "log out",
        # changing what he has
        "delete", "trash", "discard", "equip", "learn", "train",
    ), "Button labels no closer ever presses.", ("window_policy",)),
    Phrases("QUEST_OFFER_MAY_PRESS", ("accept",),
            "The one never-press word a quest offer lifts.", ("window_policy",)),
    Phrases("MONEY_WORDS", ("buy", "sell", "purchase", "crown", "crowns", "gold", "pay", "subscribe", "membership",
                            "member", "upgrade", "unlock", "rent", "trade"),
            "Words in a box that keep its Accept from being pressed even on a quest offer.", ("window_policy",)),
    Phrases("CLOSE_LABELS", ("close", "not now", "no thanks", "no", "decline", "reject", "ignore", "cancel", "skip",
                             "later", "dismiss", "exit", "done", "x"),
            "Labels of buttons that close without agreeing to anything, in order of preference.", ("window_policy",)),
    Phrases("OK_LABELS", ("ok", "okay"), "A lone OK, which only acknowledges.", ("window_policy",)),
    Phrases("ACCEPT_LABELS", ("accept", "accept quest"), "A quest offer's Accept.", ("window_policy",)),
    Phrases("RECONNECT_LABEL", ("reconnect",),
            "The Reconnect button of the \"Unable to find your zone\" box.", ("window_policy",)),

    # --- box texts: what kind of window it is (window_policy.py) -----------------------------
    Phrases("RECONNECT_TEXT", ("unable to find your zone",),
            "The box shown when the client cannot reach its zone's server (Reconnect is pressed).",
            ("window_policy",)),
    Phrases("ERROR_TEXT", ("disconnected", "you have been reported", "lost connection", "connection to the server"),
            "Disconnect messages and the \"You have been reported!\" warning.", ("window_policy",)),
    Phrases("ENDORSE_TEXT", (" endorse",), "The panel asking to endorse a wizard after a Team Up.",
            ("window_policy",)),
    Phrases("SOCIAL_TEXT", ("friends?", "trade", "group", r"invit\w*", "join", "teleport to", r"endorse\w*"),
            "A request from another player (whole words). It wins over QUEST_TEXT, so an "
            "invitation that names a quest is never accepted as a quest offer.", ("window_policy",), pattern=True),
    Phrases("CHALLENGE_TEXT", ("spar", "duel"),
            "A challenge to a duel (whole words), checked after QUEST_TEXT: \"Duel the Rattlebones\" is a quest.",
            ("window_policy",), pattern=True),
    Phrases("TEAM_UP_TEXT", ("team ?up",), "Team Up windows, which the Team Up code answers.",
            ("window_policy",), pattern=True),
    Phrases("QUEST_TEXT", ("quests?",), "Quest boxes.", ("window_policy",), pattern=True),

    # --- the membership wall (worlds.py) -------------------------------------------------------
    Phrases("WALL_PHRASES", ("pay by zone", "upgrade to a membership", "access pass holders",
                             "only available to subscribers", "zone is for subscribers only", "premium zone",
                             "unlocks these premium areas",
                             # the same strings still as the tags a window can hold
                             "accesspasszones", "gui_premiumarea", "subscriberonlyzone"),
            "The game's words for an area it wants paid for, plain or as string tags.", ("worlds",),
            ids=("GUI.lang AccessPassZones", "GUI.lang PayToPlay", "GUI.lang PremiumArea", "GUI.lang 00000756",
                 "WizardZone.lang SubscriberOnlyZoneText")),
    Phrases("WALL_PLACE", (r"to play in (.+?) you will need",),
            "The area a wall names: \"To play in the Pyramid of the Sun you will need to either Pay by Zone OR "
            "upgrade to a Membership!\".", ("worlds",), pattern=True),

    # --- quest objectives (engine.py, team_up_rules.py) ---------------------------------------
    Phrases("ARROW_QUEST_PREFIXES", ("talk ", "go to ", "leave ", "enter "),
            "How objectives that always have a quest arrow begin (\"Talk To Olivia Dawnwillow\").", ("engine",)),
    Phrases("DEFEAT", ("defeat",), "How a fight's objective begins (\"Defeat 3 Rattlebones\").",
            ("engine", "team_up_rules")),
    Phrases("COLLECT", ("collect",), "The word of a collect objective (\"Collect 5 Pages\").", ("engine",)),

    # --- the quest book (quest_book.py) ---------------------------------------------------------
    Phrases("QUEST_BOOK_TITLE", ("quests", "quest"),
            "The last word of the quest book's title, after the world's name (\"Wizard City Quests\").",
            ("quest_book",)),

    # --- the spell trainer (spell_plan.py) ------------------------------------------------------
    Phrases("TRAINER_ENTRY", (r"\btrain", r"\bspells?\b"),
            "The trainer's menu entry for spells (any case).", ("spell_plan",), pattern=True),
    Phrases("TRAINER_FREE", ("free",), "The cost column of a spell that costs no training point.",
            ("spell_plan",)),

    # --- the login screen and Team Up (engine.py) -----------------------------------------------
    Phrases("REALM_LOAD", ("perfect", "normal", "busy", "crowded", "full"),
            "How full each realm is on the realm list, quietest first.", ("engine",)),
    Phrases("TEAM_UP_LEAVE", ("cancel", "leave", "quit"),
            "Buttons of the Team Up queue that leave it.", ("engine",)),

    # --- doors (mac_adapter.py) -----------------------------------------------------------------
    Phrases("DOOR_PROMPT", ("to enter",), "The \"Press X to enter\" prompt of a door.", ("mac_adapter",)),
    Phrases("DOOR_PROMPT_NOT", ("spiral",), "The Spiral door's prompt, which is not walked through.",
            ("mac_adapter",)),

    # --- Wine, not the game (screen_watch.py) ---------------------------------------------------
    Phrases("CRASH_TITLES", ("program error",),
            "The title of Wine's crash box (Wine's own words, not the game's).", ("screen_watch",)),

    # --- the app's screen watchdog (ScreenWatchdog.swift, PopupClassifier) ----------------------
    Phrases("closeLabels", ("close", "not now", "no thanks", "no", "decline", "ignore", "cancel", "skip", "later",
                            "ok", "done"),
            "Labels of buttons that close a pop-up read off the screen.", ("ScreenWatchdog.swift",), side=APP),
    Phrases("otherLabels", ("yes", "accept", "endorse", "join", "add friend", "trade", "confirm", "buy", "teleport",
                            "reconnect", "quit"),
            "Other button labels, read so they are not taken for the box's text.", ("ScreenWatchdog.swift",),
            side=APP),
    Phrases("login", ("password", "login", "account"), "The game's own login box (left to automatic login).",
            ("ScreenWatchdog.swift",), side=APP),
    Phrases("quest and Team Up", ("quest", "quests", "team up", "teamup"),
            "Quest boxes and Team Up windows (left to questing and the Team Up code).", ("ScreenWatchdog.swift",),
            side=APP),
    Phrases("reconnect", ("unable to find your zone", "connect too long", "reconnect"),
            "The \"Unable to find your zone on server (connect too long?)\" box.", ("ScreenWatchdog.swift",),
            side=APP),
    Phrases("reported", ("you have been reported", "account suspension", "inappropriate language"),
            "The \"You have been reported!\" warning.", ("ScreenWatchdog.swift",), side=APP),
    Phrases("disconnected", ("disconnected", "lost connection", "connection to the server",
                             "connection has been lost"),
            "Disconnect messages.", ("ScreenWatchdog.swift",), side=APP),
    Phrases("endorse", ("endorse",), "The endorse panel.", ("ScreenWatchdog.swift",), side=APP),
    Phrases("friend", ("friend request", "wants to be your friend", "would like to be your friend", "be friends",
                       "true friend", "add you as a friend"),
            "Friend requests.", ("ScreenWatchdog.swift",), side=APP),
    Phrases("invitation", ("invited you", "invites you", "wants to trade", "would like to trade",
                           "join their group", "join the group", "group invite", "challenges you", "spar"),
            "Invitations and challenges from other players.", ("ScreenWatchdog.swift",), side=APP),
    Phrases("upsell", ("become a member", "membership", "upgrade now"), "Membership offers.",
            ("ScreenWatchdog.swift",), side=APP),
    Phrases("modal buttons", ("ok", "cancel", "yes", "no", "close"),
            "The only buttons a plain message box has.", ("ScreenWatchdog.swift",), side=APP),
    Phrases("crash title", ("program error",), "The title of Wine's crash box.", ("ScreenWatchdog.swift",),
            side=APP),
)

BY_NAME = {entry.name: entry for entry in TABLE if entry.side == ENGINE}


def words(name) -> tuple:
    return BY_NAME[name].words


def _whole_words(name):
    return re.compile(r"\b(" + "|".join(words(name)) + r")\b")


# --- the engine's constants, from the table ------------------------------------------------------

NEVER_PRESS = words("NEVER_PRESS")
QUEST_OFFER_MAY_PRESS = words("QUEST_OFFER_MAY_PRESS")
MONEY_WORDS = words("MONEY_WORDS")
CLOSE_LABELS = words("CLOSE_LABELS")
OK_LABELS = words("OK_LABELS")
ACCEPT_LABELS = words("ACCEPT_LABELS")
RECONNECT_LABEL = words("RECONNECT_LABEL")[0]
RECONNECT_TEXT = words("RECONNECT_TEXT")[0]
ERROR_TEXT = words("ERROR_TEXT")
ENDORSE_TEXT = words("ENDORSE_TEXT")[0]
SOCIAL_TEXT = _whole_words("SOCIAL_TEXT")
CHALLENGE_TEXT = _whole_words("CHALLENGE_TEXT")
TEAM_UP_TEXT = _whole_words("TEAM_UP_TEXT")
QUEST_TEXT = _whole_words("QUEST_TEXT")
WALL_PHRASES = words("WALL_PHRASES")
WALL_PLACE = re.compile(words("WALL_PLACE")[0], re.IGNORECASE)
ARROW_QUEST_PREFIXES = words("ARROW_QUEST_PREFIXES")
DEFEAT = words("DEFEAT")[0]
COLLECT = words("COLLECT")[0]
QUEST_BOOK_TITLE = words("QUEST_BOOK_TITLE")
TRAINER_ENTRY = re.compile("|".join(words("TRAINER_ENTRY")), re.IGNORECASE)
TRAINER_FREE = words("TRAINER_FREE")[0]
REALM_LOAD = words("REALM_LOAD")
TEAM_UP_LEAVE = words("TEAM_UP_LEAVE")
DOOR_PROMPT = words("DOOR_PROMPT")[0]
DOOR_PROMPT_NOT = words("DOOR_PROMPT_NOT")[0]
CRASH_TITLES = words("CRASH_TITLES")


def known_ids() -> dict:
    """{entry name: its string ids} for the entries whose ids are known."""
    return {entry.name: entry.ids for entry in TABLE if entry.ids}
