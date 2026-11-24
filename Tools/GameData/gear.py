#!/usr/bin/env python3
"""Show equipment as the installed game's data files describe it, and how auto equip rates it.

usage: gear.py [--school Death] [--level 10] [--health 700] [--game-data DIR] ID_OR_NAME...

Each argument is a template id (4697) or part of an item's name ("offset dagger"). Prints the
item's slot, requirements and stats, whether a wizard of that school and level may wear it,
and the number `Engine/gear_chooser.py` gives it. A name search reads every item file once
(about 15 seconds). Nothing here touches the running game.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import gear_chooser  # noqa: E402
import gear_data  # noqa: E402


def by_name(library, words):
    root, found = library._root(), []
    for name in root.files:
        if not (name.startswith("ObjectData/") and name.endswith(".xml")):
            continue
        raw = root.read(name)
        if raw[:4] != b"BINd":
            continue
        try:
            item = library.load_file(name)
        except (ValueError, IndexError):
            continue
        if item.slot and any(word in item.name.casefold() for word in words):
            found.append(item)
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--school", default="Death")
    parser.add_argument("--level", type=int, default=10)
    parser.add_argument("--health", type=int, default=700)
    parser.add_argument("--game-data")
    parser.add_argument("items", nargs="+")
    args = parser.parse_args()
    library = gear_data.GearLibrary(args.game_data)
    if not library.available():
        sys.exit("the game's data files were not found")
    items = [library.item(int(word)) for word in args.items if word.isdigit()]
    words = [word.casefold() for word in args.items if not word.isdigit()]
    if words:
        items += by_name(library, words)
    for item in items:
        if item is None:
            print("no such item")
            continue
        ok, why = gear_chooser.eligible(item, args.level, args.school)
        points, parts = gear_chooser.score(item, args.school, args.health)
        print(json.dumps({"name": item.name, "template": item.template_id, "file": item.file, "slot": item.slot,
                          "stats": gear_chooser.describe_stats(item),
                          "needs": gear_chooser.describe_requirements(item.requirements) or "nothing",
                          "eligible": ok, **({"why": why} if why else {}), "score": points, "parts": parts}, indent=1))


if __name__ == "__main__":
    main()
