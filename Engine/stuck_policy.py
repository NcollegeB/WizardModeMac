"""When the wizard counts as stuck, and what to do about it. Pure, so it is tested anywhere.

Three clocks, all reset by the engine:
- idle: nothing at all changed (zone, objective, fight, health, position, toggles).
- circling: moving, but the same objective; time in a fight or on a trip to heal is not counted.
  Fights used to start this clock over, and the count of stalls too: on 2026-11-28 duels every
  few minutes on one collect step meant the step was never flagged, so never dropped.
- looping: the same objective, fights included. Before fights paused the circling clock, a
  wizard who lost the same fight at a zone entrance, healed in the dorm and came back (the
  Electric Eel at the Triton Avenue entrance, 2026-11-24, for hours) was never counted as stuck.

Each time he is stuck the loops are restarted (the second time from the dorm, see
restart_loops). After RESTARTS_BEFORE_FAILED restarts on one objective, the game itself is
restarted if the user allowed that (automatic login and "Restart the game if it freezes,
dies or stays stuck"), at most GAME_RESTARTS_PER_OBJECTIVE times; after that the engine keeps
restarting the loops and tells the user he may need a hand.
"""

STALL_SECONDS = 180       # nothing at all changed for this long
HOME_EXIT_FAILS = 4       # tries in a row to walk out of home that left him home
CIRCLING_SECONDS = 900    # moving, but the same objective for this long, fights not counted
LOOPING_SECONDS = 1500    # the same objective for this long, fights included
RESTARTS_BEFORE_FAILED = 3
GAME_RESTARTS_PER_OBJECTIVE = 2


def stuck_reason(idle, circling, looping, questing, home_exit_fails=0):
    """Why he counts as stuck, or None."""
    reason = home_exit_reason(home_exit_fails)
    if reason:
        return reason
    if idle > STALL_SECONDS:
        return "nothing changed"
    if questing and circling > CIRCLING_SECONDS:
        return "same objective and no fight"
    if questing and looping > LOOPING_SECONDS:
        return "same objective for 25 minutes, fights included"
    return None


def home_exit_reason(home_exit_fails):
    """Stuck at home, or None. Each try moves him (and the game's home teleport between tries puts
    him back), so neither the idle clock nor a hold's limit ever ran out: on 2026-11-27 he tried
    to leave the dorm from 08:11Z and the stall check fired 7,851 s later. Counted whatever holds
    questing, since leaving home is what every hold is waiting on too."""
    if home_exit_fails >= HOME_EXIT_FAILS:
        return f"could not leave home ({home_exit_fails} tries)"
    return None


def escalation(count, can_restart_game, game_restarts):
    """"restart_loops", "restart_game" or "give_up" (restart the loops and tell the user)."""
    if count <= RESTARTS_BEFORE_FAILED:
        return "restart_loops"
    if can_restart_game and game_restarts < GAME_RESTARTS_PER_OBJECTIVE:
        return "restart_game"
    return "give_up"
