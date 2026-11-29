"""When to enter a boss or dungeon entrance through Team Up (pure rules, no game access).

One setting, "Dungeons and bosses": Team Up or Solo (teamUpAlways; Team Up by default). The user,
2026-11-29: "gotta get rid of team up after a boss loss and instead have it be a toggle between
team up or solo". The separate after-a-loss option is gone.

- Team Up (teamUpAlways on): Team Up is tried first, once per objective, without waiting for a
  loss. It applies when questing itself enters a sigil (it pressed X), and on the way to a fight
  ("Defeat ..." objectives) so walk-in entrances are caught too. An objective that only passes an
  entrance is left alone. A lost duel frees its objective again, and the next entrance on it, for
  up to ARMED_FOR seconds, is entered through Team Up too (the rematch).
- Solo (teamUpAlways off): he never queues.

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
    """Team Up, not Solo, is picked for dungeons and bosses."""
    return bool(flags.get("teamUpAlways"))


def due(flags, armed, spent, objective, now, entering=False) -> bool:
    """Should this objective's next entrance be entered through Team Up?

    spent holds the objective keys Always mode already had its one try on (queued, no button
    at the entrance, or a duel came first); a loss on an objective takes it out again.
    """
    if not objective or not enabled(flags):
        return False   # Solo: never queued
    if armed_for(armed, objective, now):
        return True    # the rematch after a loss
    return objective_key(objective) not in spent and (entering or looks_like_a_fight(objective))
