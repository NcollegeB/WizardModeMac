"""Look up every phrase of Engine/phrases.py in the game's own strings, to find the string ids
the table does not know yet.

It reads only the installed game's files (Root.wad's Locale/en-US/*.lang) and never attaches to
the game, so it can run at any time, also while the engine runs, with the Mac's own Python:

    python3 Tools/Probes/probe_phrase_ids.py [GAME_DATA_FOLDER] [--json]
    python3 Tools/Probes/probe_phrase_ids.py [GAME_DATA_FOLDER] --grep "friend"

GAME_DATA_FOLDER is the game's Data/GameData folder, found as the engine finds it when left out
(gear_data.find_game_data). It prints, for each phrase:
- the ids whose whole text is the phrase (a button label such as "No Thanks"),
- how many texts contain it, and the first few,
- the ids whose own name holds it (for the string tags in the table, such as "accesspasszones").
With --json it prints all of that as JSON instead, to paste back so the ids can go in the table.
With --grep it prints every string whose text holds the given words instead (a regular
expression, lower case), to find the game's own words for a window the table does not know yet
(a friend request's text, for one).

A phrase found as a whole text is most likely that string. A phrase found only inside longer
texts is a part of one of them; which one the engine meets is for the table's author to judge.
"""
import json
import os
import re
import sys

import probe_setup  # noqa: F401  (puts Engine/ on the import path)

import gear_data  # noqa: E402
import phrases  # noqa: E402

LOCALE = "Locale/en-US/"
SHOWN = 5        # ids or texts shown per phrase
_TAG = re.compile(r"<[^>]*>")


def plain(text) -> str:
    return " ".join(_TAG.sub(" ", text or "").split()).lower()


def strings(game_data):
    """[(string id, plain text)] of every Locale/en-US/*.lang in Root.wad (UTF-16 lines: a
    header, then key, note and text for each string), as zone_volumes.lang_table reads them."""
    archive = gear_data.Wad(os.path.join(game_data, "Root.wad"))
    out = []
    try:
        for name in sorted(archive.files):
            if not (name.startswith(LOCALE) and name.endswith(".lang")):
                continue
            file_name = name[len(LOCALE):]
            lines = archive.read(name).decode("utf-16", errors="ignore").splitlines()
            for i in range(1, len(lines) - 2, 3):
                if lines[i]:
                    out.append((f"{file_name} {lines[i]}", plain(lines[i + 2])))
    finally:
        archive.close()
    return out


def look_up(entry, word, table):
    phrase = word.strip()
    if entry.pattern:
        finder = re.compile(word)
        exact = []
    else:
        finder = re.compile(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)")
        exact = [string_id for string_id, text in table if text == phrase]
    inside = [(string_id, text) for string_id, text in table if finder.search(text)]
    # The table's string tags ("accesspasszones") are names, not texts: shorter words would find
    # names by chance ("go" in "Goal1").
    squashed = phrase.replace(" ", "").replace("_", "")
    by_name = [string_id for string_id, _text in table if len(squashed) >= 6
               and squashed in string_id.lower().replace(" ", "").replace("_", "").replace(".lang", "")]
    return {"entry": entry.name, "side": entry.side, "phrase": word, "exact": exact[:SHOWN],
            "exact_count": len(exact), "in_text_count": len(inside),
            "in_text": [[string_id, text[:140]] for string_id, text in inside[:SHOWN]], "by_name": by_name[:SHOWN],
            "known": list(entry.ids.get(word, ()))}


def main(argv):
    as_json = "--json" in argv
    grep = argv[argv.index("--grep") + 1] if "--grep" in argv[:-1] else None
    folders = [arg for i, arg in enumerate(argv) if not arg.startswith("--") and (i == 0 or argv[i - 1] != "--grep")]
    game_data = gear_data.find_game_data(folders[0] if folders else None)
    if not game_data:
        print("No game data found: pass the game's Data/GameData folder (the one holding Root.wad).")
        return 2
    table = strings(game_data)
    if grep:
        finder = re.compile(grep)
        for string_id, text in table:
            if finder.search(text):
                print(f"{string_id} | {text[:300]}")
        return 0
    found = [look_up(entry, word, table) for entry in phrases.TABLE for word in entry.words]
    if as_json:
        print(json.dumps({"strings": len(table), "phrases": found}, indent=1))
        return 0
    print(f"{len(table)} strings in {LOCALE}*.lang")
    for item in found:
        print(f"{item['side']:6} {item['entry']:22} {item['phrase']!r}: exact {item['exact_count']} "
              f"{item['exact'][:3]}  in {item['in_text_count']} texts  by name {item['by_name'][:3]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
