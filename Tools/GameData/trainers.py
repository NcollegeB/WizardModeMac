#!/usr/bin/env python3
"""Print what spell training reads from the installed game's files: trainers, spells, doors, and the
potion vendors the potion trips use.

usage: trainers.py [--school NAME] [--world NAME] [--doors | --vendors] [--game-data DIR]

Spell training holds no list of its own. At runtime Engine/trainer_data.py reads every placed
trainer, the spells each teaches (level, school, what must be known first) and which zones need
a membership, and Engine/door_map.py works out the doors between zones. This script runs the
same code and prints the result as JSON, to look at after a game update or when a trip goes
somewhere unexpected.

Nothing here touches the running game; it only reads files. The game data folder is found as
the engine finds it (see gear_data.find_game_data), or given with --game-data or the
WIZARD101_GAME_DATA environment variable.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import door_map  # noqa: E402
import gear_data  # noqa: E402
import spell_plan  # noqa: E402
import trainer_data  # noqa: E402


def trainers(book, school=None, world=None) -> list:
    out = []
    for trainer in book.trainers():
        if world and trainer_data.world_of(trainer["zone"]).casefold() != world.casefold():
            continue
        spells = spell_plan.lessons(trainer, school) if school else sorted(trainer["spells"], key=lambda s: (s["school"], s["level"]))
        if not spells:
            continue
        out.append({"trainer": trainer["name"], "npc": trainer["npc"], "zone": trainer["zone"], "position": trainer["position"],
                    "freeToPlay": book.free_to_play(trainer["zone"]),
                    "spells": [{"name": s["name"], "template": s["template"], "school": s["school"], "level": s["level"],
                                "after": trainer_data.prerequisites(s["needs"], s["school"]),
                                "quests": [book.quest_title(q.get("title")) or q.get("quest") for q in
                                           trainer_data.evaluate(s["needs"], s["school"], set(trainer_data.prerequisites(s["needs"], s["school"])))[1]]}
                               for s in spells]})
    return out


def doors(game_data, worlds) -> list:
    known = door_map.DoorMap(game_data=game_data, navigator_dir=door_map.navigator_folder())
    return [dict(door, front=known.front(door)) for world in worlds for door in known.doors(world)]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--school", help="only this school's spells, as the game names it (Fire, Ice, Storm, Myth, Life, Death, Balance)")
    parser.add_argument("--world", help="only trainers in this world, such as WizardCity or Krokotopia")
    parser.add_argument("--doors", action="store_true", help="the doors spell training knows, instead of the trainers")
    parser.add_argument("--vendors", action="store_true", help="the potion vendors of every world, instead of the trainers")
    parser.add_argument("--game-data", help="the game's Data/GameData folder")
    args = parser.parse_args()
    game_data = gear_data.find_game_data(args.game_data)
    if not game_data:
        sys.exit("The game's data files were not found; pass --game-data or set WIZARD101_GAME_DATA.")
    book = trainer_data.TrainerBook(game_data)
    try:
        if args.vendors:
            result = [v for v in book.potion_vendors() if not args.world or trainer_data.world_of(v["zone"]) == args.world]
        elif args.doors:
            worlds = [args.world] if args.world else sorted({trainer_data.world_of(t["zone"]) for t in book.trainers()})
            result = doors(game_data, worlds)
        else:
            result = trainers(book, args.school, args.world)
    finally:
        book.close()
    json.dump(result, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
