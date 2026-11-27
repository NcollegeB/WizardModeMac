"""When to enter a boss or dungeon entrance through Team Up (pure rules, no game access).

Two options (Team Up is the one exception to playing solo):

- After a loss (teamUpAfterLoss, off by default): once the wizard has lost a duel, the next entrance on the
  same objective is entered through Team Up, for up to ARMED_FOR seconds.
- Always first (teamUpAlways, on by default; user 2026-11-26): Team Up is tried first, once per objective,
  without waiting for a loss. It applies when questing itself enters a sigil (it pressed X),
  and on the way to a fight ("Defeat ..." objectives) so walk-in entrances are caught too.
  An objective that only passes an entrance is left alone.

Whether an entrance offers Team Up at all is read from the game (its Team Up button); there
is no list of bosses here.
"""
import phrases

ARMED_FOR = 45 * 60


def objective_key(objective) -> str:
    """The objective text without the game's markup ("Defeat X <color...>")."""
    return (objective or "").split("<")[0].strip()


def armed_for(armed, objective, now) -> bool:
    """A loss armed Team Up for this very objective, recently enough."""
    if not armed or not objective or now - armed.get("at", 0) > ARMED_FOR:
        return False
    return objective_key(armed.get("objective")) == objective_key(objective)


def looks_like_a_fight(objective) -> bool:
    return objective_key(objective).lower().startswith(phrases.DEFEAT)


def enabled(flags) -> bool:
    return bool(flags.get("teamUpAfterLoss") or flags.get("teamUpAlways"))


def due(flags, armed, spent, objective, now, entering=False) -> bool:
    """Should this objective's next entrance be entered through Team Up?

    spent holds the objective keys Always mode already had its one try on (queued, no button
    at the entrance, or a duel came first); a loss on an objective takes it out again.
    """
    if not objective:
        return False
    if flags.get("teamUpAfterLoss") and armed_for(armed, objective, now):
        return True
    return (bool(flags.get("teamUpAlways")) and objective_key(objective) not in spent
            and (entering or looks_like_a_fight(objective)))
