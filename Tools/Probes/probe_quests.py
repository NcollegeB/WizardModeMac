"""List the wizard's quests from memory: id, name key, main or side, goals and where they lead,
and which one the quest helper follows. Read-only unless asked to track one.

usage: Tools/DeimosRuntime/run-engine.sh Tools/Probes/probe_quests.py [track QUEST_ID GOAL_ID]
Tracking writes the character registry's active quest and goal, as clicking the quest in the
quest book does; the quest helper then points at that goal.
"""
import asyncio, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import mac_adapter  # noqa
from wizwalker import utils
from wizwalker.client import Client


async def main():
    c = Client(utils.get_all_wizard_handles()[0])
    try:
        await c.activate_hooks(wait_for_ready=False)
        for _ in range(60):
            await asyncio.sleep(0.5)
            try:
                if await c.root_window.children() and await c.zone_name():
                    break
            except Exception:
                pass
        await asyncio.sleep(2)
        registry = await c.character_registry()
        print("zone", await c.zone_name(), flush=True)
        print("active quest", await registry.active_quest_id(), "active goal", await registry.active_goal_id(), flush=True)
        if len(sys.argv) >= 4 and sys.argv[1] == "track":
            await registry.write_active_quest_id(int(sys.argv[2]))
            await registry.write_active_goal_id(int(sys.argv[3]))
            await asyncio.sleep(3)
            print("now tracking", await registry.active_quest_id(), await registry.active_goal_id(), flush=True)
        manager = await c.quest_manager()
        quests = await manager.quest_data()
        print("quests", len(quests), flush=True)
        for qid, quest in quests.items():
            try:
                name = await quest.name_lang_key()
                main = await quest.mainline()
                level = await quest.quest_level()
                done = await quest.ready_to_turn_in()
                goals = []
                for gid, goal in (await quest.goal_data()).items():
                    try:
                        goals.append((gid, await goal.name_lang_key(), await goal.goal_destination_zone(), await goal.goal_status()))
                    except Exception as exc:
                        goals.append((gid, f"? {type(exc).__name__}"))
                print(f"Q {qid} main={main} level={level} ready={done} name={name}", flush=True)
                for g in goals:
                    print("    goal", g, flush=True)
            except Exception as exc:
                print("Q", qid, "unreadable", type(exc).__name__, flush=True)
    finally:
        await c.close()
        print("detached", flush=True)


asyncio.run(main())
