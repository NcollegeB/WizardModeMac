"""Where the wizard is when the engine thinks he is playing, and what to do when it is not
the world. Pure, so it is tested anywhere.

On 2026-11-25 he sat in a menu with no quest running and nothing brought him back. The stall
check (stuck_policy.py) only ran while the game's reads worked and questing was on, and a
restart of the loops does not press Play or close a menu. This covers the places he can be
left in while the engine still counts as running:

- "character": the character screen (the game sent him back there, or a login ended there).
  Play is pressed; if that does not get him in, the game is restarted.
- "login": the login screen. Automatic login logs in again through a fresh client; without it
  the user is told.
- "menu": a shop, the spellbook, the friends list or another window left open in the world,
  with no side task using it. It is closed.
- "unreadable": the game's reads have failed for a long time. With the restart setting the
  game is restarted, otherwise the user is told.
"""

CHARACTER_GRACE_SECONDS = 15   # a login passing through the character screen presses Play itself
PLAY_RETRY_SECONDS = 20
PLAY_ATTEMPTS = 3
LOGIN_GRACE_SECONDS = 20
MENU_GRACE_SECONDS = 45        # a potion trip or a quest menu is shorter than this
MENU_RETRY_SECONDS = 30
MENU_ATTEMPTS = 3              # after that the stall check's restarts take over
UNREADABLE_SECONDS = 180


def place(play_visible, login_visible, menu_open, readable):
    """Name where he is from what the engine could see."""
    if play_visible:
        return "character"
    if login_visible:
        return "login"
    if not readable:
        return "unreadable"
    if menu_open:
        return "menu"
    return "world"


def next_step(where, seconds, attempts, since_attempt, auto_login, can_restart):
    """What to do now, or None to wait.

    where: from place(). seconds: how long he has been there. attempts: how many times this
    stretch was already acted on, since_attempt: seconds since the last one. auto_login: the
    engine has a saved login. can_restart: the user allows game restarts (automatic login and
    "Restart the game if it freezes, dies or stays stuck").
    Returns "press_play", "close_menus", "restart_game", "relogin", "tell_user" or None.
    """
    if where == "character":
        if seconds < CHARACTER_GRACE_SECONDS:
            return None
        if attempts < PLAY_ATTEMPTS:
            return "press_play" if attempts == 0 or since_attempt >= PLAY_RETRY_SECONDS else None
        if since_attempt < PLAY_RETRY_SECONDS:
            return None
        if can_restart and attempts == PLAY_ATTEMPTS:
            return "restart_game"
        return "tell_user" if attempts == PLAY_ATTEMPTS else None
    if where == "login":
        if seconds < LOGIN_GRACE_SECONDS or attempts:
            return None
        return "relogin" if auto_login else "tell_user"
    if where == "menu":
        if seconds < MENU_GRACE_SECONDS or attempts >= MENU_ATTEMPTS:
            return None
        return "close_menus" if attempts == 0 or since_attempt >= MENU_RETRY_SECONDS else None
    if where == "unreadable":
        if seconds < UNREADABLE_SECONDS or attempts:
            return None
        return "restart_game" if can_restart else "tell_user"
    return None
