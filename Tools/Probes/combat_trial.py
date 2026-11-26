"""Milestone 1 trial: teleport onto a named mob, let Deimos's combat handle the duel, record evidence.

usage: combat_trial.py <evidence.jsonl> [mob template name]
"""
import asyncio, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_setup  # noqa  (puts Engine/ on the import path)
import bootstrap  # noqa
import mac_adapter  # noqa
from wizwalker import utils
from wizwalker.client import Client
from wizwalker.extensions.wizsprinter.sprinty_combat import SprintyCombat
from src.config_combat import StrCombatConfigProvider, default_config
from src.utils import override_wiz_install_using_handle

OUT = open(sys.argv[1], "a", encoding="utf-8")
MOB = sys.argv[2] if len(sys.argv) > 2 else "Ghost-Blue-L01"


def emit(kind, **data):
    data.update(kind=kind, t=time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + f".{int(time.time() * 1000) % 1000:03d}Z")
    OUT.write(json.dumps(data, sort_keys=True, default=str) + "\n")
    OUT.flush()
    print(kind, {k: v for k, v in data.items() if k not in ("kind", "t")}, flush=True)


class LoggedCombat(SprintyCombat):
    async def snapshot(self, label):
        members = []
        for m in await self.get_members():
            try:
                members.append({"name": await m.name(), "health_text": await (await m.get_health_text_window()).maybe_text(),
                                "health": await m.health(), "client": await m.is_client(), "monster": await m.is_monster()})
            except Exception as exc:
                members.append({"error": repr(exc)[:120]})
        try:
            phase = str(await self.client.duel.duel_phase())
        except Exception as exc:
            phase = repr(exc)
        emit(label, round=await self.round_number(), phase=phase, members=members, foreground=self.client.is_foreground)

    async def handle_round(self):
        cards = []
        for c in await self.get_cards():
            try:
                cards.append({"name": await c.name(), "castable": await c.is_castable()})
            except Exception as exc:
                cards.append({"error": repr(exc)})
        emit("hand", cards=cards)
        await self.snapshot("round_start")
        await super().handle_round()
        await self.snapshot("round_submitted")

    async def wait_until_next_round(self, current_round, sleep_time=0.5):
        await super().wait_until_next_round(current_round, sleep_time)
        if await self.in_combat():
            await self.snapshot("round_resolved")


async def nearest(c, name):
    me = await c.body.position()
    best = None
    for e in await c.get_base_entity_list():
        try:
            t = await e.object_template()
            if t and await t.object_name() == name:
                loc = await e.location()
                if best is None or me.distance(loc) < best[0]:
                    best = (me.distance(loc), loc)
        except Exception:
            continue
    return best


async def main():
    override_wiz_install_using_handle()
    c = Client(utils.get_all_wizard_handles()[0])
    try:
        await c.activate_hooks(wait_for_ready=True, timeout=15)
        emit("start", zone=await c.zone_name(), position=str(await c.body.position()), health=await c.stats.current_hitpoints(),
             mana=await c.stats.current_mana(), foreground=c.is_foreground, mob=MOB)
        deadline = time.time() + 60
        while not await c.in_battle() and time.time() < deadline:
            found = await nearest(c, MOB)
            if found is None:
                emit("no_mob_in_range")
                await asyncio.sleep(2)
                continue
            emit("teleport_to_mob", distance=round(found[0]), target=str(found[1]))
            await c.teleport(found[1])
            for _ in range(15):
                if await c.in_battle():
                    break
                await asyncio.sleep(0.2)
        if not await c.in_battle():
            emit("no_duel")
            return
        emit("duel_joined", position=str(await c.body.position()))
        battle = LoggedCombat(c, StrCombatConfigProvider(default_config), True)
        await asyncio.wait_for(battle.wait_for_combat(), 600)
        emit("duel_over", health=await c.stats.current_hitpoints(), mana=await c.stats.current_mana(), in_battle=await c.in_battle())
    except Exception as exc:
        import traceback
        emit("error", error=repr(exc), trace=traceback.format_exc()[-1500:])
    finally:
        await c.close()
        emit("closed", game_running=c.is_running())

asyncio.run(main())
