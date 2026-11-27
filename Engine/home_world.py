"""The world side questing stays in, and getting back to it (not in Deimos).

With "Side quests in this world only" on, the engine never changes worlds itself, but a quest's
dialogue can. On 2026-11-26 (09:52Z) Baldur Goldpaws in Olde Town ended his talk by sending
the wizard to Grizzleheim. The Quest Finder there had nothing ("There are no available quests
in this world"), the main quest pointed at Krokotopia, and he stood in Grizzleheim's hub for
5 minutes.

So a world change made while the engine is in charge is written down as a pull: the world he
left ("home") and the world he was taken to ("into"). The engine then takes him home, and the
record goes once he is back. The record is kept between runs (the engine's learned-data store,
one per wizard), so a restart in the other world still knows the way home. A record that finds him in neither world at the start of a run
is dropped, because the player moved him while the engine was off.
"""
import json
import os


def after_change(record, before, after):
    """The record after a world change the engine saw happen while in charge (before -> after)."""
    if not after or not before or before == after:
        return record
    if record:
        if after == record.get("home"):
            return None   # back home
        return {"home": record["home"], "into": after}   # taken on from there: home stays home
    return {"home": before, "into": after}


def at_start(record, world):
    """The record the first time a run sees where he is: kept only while he is still where he
    was taken."""
    if record and world and world == record.get("into"):
        return record
    return None


def away(record, world) -> bool:
    """True when the record says he was taken out of home and he is not back."""
    return bool(record and record.get("home") and world and world != record["home"])


def load(source):
    """The record kept in `source`: the engine's learned-data store for it (state_store.Learned,
    per wizard and written whole), or a file path."""
    if hasattr(source, "read"):
        try:
            record = source.read()
        except Exception:  # noqa: BLE001 - an unreadable record is no record
            return None
    else:
        try:
            with open(source, encoding="utf-8") as f:
                record = json.load(f)
        except (OSError, ValueError):
            return None
    return record if isinstance(record, dict) and record.get("home") else None


def save(source, record):
    if hasattr(source, "write"):
        try:
            source.write(record)
        except Exception:  # noqa: BLE001 - kept in memory by the store, written with the next change
            pass
        return
    try:
        if record is None:
            if os.path.exists(source):
                os.remove(source)
            return
        with open(source, "w", encoding="utf-8") as f:
            json.dump(record, f)
    except OSError:
        pass
