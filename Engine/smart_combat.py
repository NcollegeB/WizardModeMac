"""SprintyCombat steered by a per-round plan (combat_brain.plan_round).

The Deimos config format and every clicking path stay as upstream. Each round
this class reads the duel (health, pips, what is hanging on whom, the castable
cards and their real damage), asks the planner for one action, then walks the
config's priority lines as usual: the line that can cast the planned card is
pointed at the planned card and target, and the lines that would cast
something else are skipped. Lines the planner does not cover (enchants,
willcast, named members, enemy(2), gambit/clear/echo/swap/req_met, auras,
multi-target spells) behave exactly as upstream. If the plan is "defer" or any
read fails, the round is stock Deimos.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Callable, Dict, FrozenSet, List, Optional, Tuple

from loguru import logger

from wizwalker.combat import CombatMember
from wizwalker.combat.card import CombatCard
from wizwalker.memory.memory_objects.enums import EffectTarget, SpellEffects
from wizwalker.memory.memory_objects.spell_effect import (
    CompoundSpellEffect, ConditionalSpellEffect, HangingConversionSpellEffect, RandomSpellEffect, VariableSpellEffect,
)
from wizwalker.extensions.wizsprinter.sprinty_combat import (
    SprintyCombat, get_inner_card_effects, damage_effects, heal_effects, charm_effects, ward_effects,
    ally_targets, enemy_targets, aoe_targets,
)
from wizwalker.extensions.wizsprinter.combat_backends.combat_config_parser import (
    TargetType, TemplateSpell, NamedSpell, SpellType, MoveConfig, GambitSpec, ClearSpec, EchoSpec, SwapSpec,
)

import combat_brain as brain

# Lines the planner needs to be able to act on. The planner decides when; the
# health thresholds live in the combat mode, not in the config.
PLANNER_LINES = ("any<heal> @ self", "any<ward> @ self")
IMMEDIATE_DAMAGE = damage_effects - {SpellEffects.damage_over_time, SpellEffects.deferred_damage}
_POST_FILTERS = (GambitSpec, ClearSpec, EchoSpec, SwapSpec)

# What each kind of enemy (by name) has really taken per school, learned from hits
# and kept for the life of the engine, so the second Bastilla fight starts informed.
TAKEN: Dict[str, Dict[str, float]] = {}


def smart_config(config: str, stock_default: str) -> str:
    """Add the heal and shield lines to the stock default config (after "Mass"
    and the willcast/enchant chain). A player's own config is left as written."""
    if config != stock_default:
        return config
    parts = [p.strip() for p in stock_default.split("|")]
    for line in reversed(PLANNER_LINES):
        if line not in parts:
            parts.insert(2, line)
    return " | ".join(parts)


def _lines(config) -> List[MoveConfig]:
    out = []
    rounds = list(config.specific_rounds.values()) + list(config.infinite_rounds)
    for line in rounds:
        for mc in line.priorities:
            if isinstance(mc.move, list):
                out.extend(MoveConfig(m, t) for m, t in zip(mc.move, mc.target))
            else:
                out.append(mc)
    return out


def allowed_actions(config) -> FrozenSet[str]:
    """Which planned actions this config has an unconditional line for."""
    found = set()
    for mc in _lines(config):
        spell, target = mc.move.card, mc.target
        if mc.condition is not None or not isinstance(spell, TemplateSpell) or mc.move.enchant is not None:
            continue
        if any(isinstance(r, _POST_FILTERS) for r in spell.requirements):
            continue
        reqs = set(r for r in spell.requirements if isinstance(r, SpellType))
        if SpellType.type_req_met in reqs:
            continue
        ttype = target.target_type if target is not None else None
        plain = target is not None and target.extra_data is None
        if SpellType.type_damage in reqs:
            if ttype is TargetType.type_aoe:
                found.add("aoe")
            elif ttype is TargetType.type_enemy and plain:
                found.add("attack")
        elif SpellType.type_trap in reqs and ttype is TargetType.type_enemy and plain:
            found.add("trap")
        elif SpellType.type_blade in reqs and ttype is TargetType.type_self:
            found.add("blade")
        elif SpellType.type_heal in reqs and ttype is TargetType.type_self:
            found.add("heal")
        elif SpellType.type_ward in reqs and ttype is TargetType.type_self:
            found.add("ward")
    return frozenset(found)


def _enemy_damage(et, tgt) -> bool:
    return et in IMMEDIATE_DAMAGE and tgt in enemy_targets


def _own_damage(et, tgt) -> bool:
    return et in IMMEDIATE_DAMAGE and tgt is EffectTarget.self


def _heal_on_me(et, tgt) -> bool:
    # heals that can be cast on the caster; "not me" heals are no use to a solo wizard
    return et in heal_effects and tgt in ally_targets and tgt is not EffectTarget.friendly_single_not_me


async def damage_range(effect, counts=_enemy_damage) -> Optional[Tuple[float, float, float]]:
    """(lowest, average, highest) immediate enemy damage of one effect tree.
    With `counts` it sums whatever else that test picks out (own damage, heals).

    Random and Variable effects pick ONE child (Dark Sprite: 65/75/85/95/105),
    so they are not summed. Effect lists add up. Returns None when part of the
    tree cannot be judged (conversions)."""
    cls = type(effect)
    if issubclass(cls, (RandomSpellEffect, VariableSpellEffect)):
        kids = [await damage_range(e, counts) for e in await effect.effects_list()]
        if any(k is None for k in kids):
            return None
        kids = [k for k in kids if k[2] > 0] or [(0.0, 0.0, 0.0)]
        return (min(k[0] for k in kids), sum(k[1] for k in kids) / len(kids), max(k[2] for k in kids))
    if issubclass(cls, CompoundSpellEffect):
        total = [0.0, 0.0, 0.0]
        for e in await effect.effects_list():
            k = await damage_range(e, counts)
            if k is None:
                return None
            total = [a + b for a, b in zip(total, k)]
        return tuple(total)
    if issubclass(cls, ConditionalSpellEffect):
        kids = [await damage_range(await el.effect(), counts) for el in await effect.elements()]
        if not kids or any(k is None for k in kids):
            return None
        return (min(k[0] for k in kids), sum(k[1] for k in kids) / len(kids), max(k[2] for k in kids))
    if issubclass(cls, HangingConversionSpellEffect):
        return None
    et, tgt = await effect.effect_type(), await effect.effect_target()
    if counts(et, tgt):
        v = float(max(0, await effect.effect_param()))
        return (v, v, v)
    return (0.0, 0.0, 0.0)


async def own_damage_and_heal(top) -> Tuple[float, Optional[float]]:
    """Average damage a card does to its caster, and the health it heals (None if unreadable),
    both read from the card's own effects, so any card of any school is judged the same way."""
    own, healed = 0.0, 0.0
    for e in top:
        hurt = await damage_range(e, _own_damage)
        if hurt is None:
            hurt = (0.0, 0.0, 0.0)   # a conversion: its outcome can't be read ahead, counted as none
        own += hurt[1]
        gain = await damage_range(e, _heal_on_me)
        if gain is None:
            healed = None
        elif healed is not None:
            healed += gain[1]
    return own, (healed if healed else None)


class SmartCombat(SprintyCombat):
    def __init__(self, client, config_provider, handle_mouseless: bool = False,
                 on_decision: Optional[Callable[..., None]] = None, mode: str = brain.DEFAULT_MODE):
        super().__init__(client, config_provider, handle_mouseless)
        self._on_decision = on_decision or (lambda event, **data: None)
        self.mode = brain.get_mode(mode)
        try:
            self._allowed = allowed_actions(config_provider.config)
        except Exception:
            self._allowed = frozenset()
        self._forced_card: Optional[Tuple[object, str, bool]] = None
        self._forced_target: Optional[Tuple[object, CombatMember]] = None
        self._plan_key = None
        self._plan: Optional[brain.Plan] = None
        self._card_cache: Dict[Tuple[str, bool], brain.Card] = {}
        self._last_health: Optional[Tuple[int, int]] = None   # (round, my health) at the last plan
        self._incoming = 0.0
        self._pending_hits: List[Tuple[int, object, str, str, float, int]] = []   # round, key, name, school, expected, hp

    # ---- reading the duel ------------------------------------------------

    async def _modifiers_of(self, member: CombatMember) -> List[brain.Modifier]:
        mods = []
        participant = await member.get_participant()
        for eff in await participant.hanging_effects():
            try:
                etype = await eff.effect_type()
                mods.append(brain.Modifier(
                    template_id=await eff.spell_template_id(),
                    effect=getattr(etype, "name", str(etype)),
                    param=await eff.effect_param(),
                    school=await eff.string_damage_type(),
                ))
            except Exception:
                continue
        return mods

    async def _member(self, member: CombatMember, with_pips: bool = False) -> brain.Member:
        pips = None
        if with_pips:
            try:
                pips = await member.normal_pips() + 2 * await member.power_pips()
            except Exception:
                pips = None
        return brain.Member(key=member, name=await member.name(), health=await member.health(),
                            max_health=await member.max_health(), is_boss=await member.is_boss(),
                            modifiers=await self._modifiers_of(member), pips=pips)

    async def _card(self, card: CombatCard) -> brain.Card:
        name = await card.name()
        enchanted = await card.is_enchanted()
        cached = self._card_cache.get((name, enchanted))
        if cached is not None:
            return brain.Card(**{**cached.__dict__, "key": card})

        top = await card.get_spell_effects()
        effects = await get_inner_card_effects(card)
        try:
            template_id = await card.template_id()
        except Exception:
            template_id = None
        top_targets = [await e.effect_target() for e in top]
        parsed = brain.Card(key=card, name=name, kind="other", enchanted=enchanted)
        try:
            parsed.self_damage, parsed.heal = await own_damage_and_heal(top)
        except Exception:
            pass

        if EffectTarget.spell in top_targets:
            parsed.kind = "enchant"
        elif any(t in (EffectTarget.multi_target_enemy, EffectTarget.multi_target_friendly) for t in top_targets):
            parsed.kind = "other"
        else:
            hits = [e for e in effects
                    if await e.effect_type() in damage_effects and await e.effect_target() in enemy_targets]
            if hits:
                parsed.kind = "damage"
                parsed.school = await hits[0].string_damage_type()
                # An area attack hits only teams. A card that also hits one chosen enemy needs a
                # target, and the config's `any<damage & aoe> @ aoe` line turns it down (as
                # wizsprinter does), so it is planned as a single-target attack.
                parsed.aoe = all([await e.effect_target() in aoe_targets for e in hits])
                ranges = [await damage_range(e) for e in top]
                if all(r is not None for r in ranges):
                    low, avg = sum(r[0] for r in ranges), sum(r[1] for r in ranges)
                    if avg > 0:
                        parsed.damage, parsed.damage_low = avg, low
                for e in hits:
                    if await e.effect_type() is SpellEffects.steal_health:
                        try:
                            parsed.drain = float(await e.heal_modifier()) or 0.5
                        except Exception:
                            parsed.drain = 0.5
            else:
                for e in effects:
                    et, tgt = await e.effect_type(), await e.effect_target()
                    param, rounds = await e.effect_param(), await e.num_rounds()
                    mod = brain.Modifier(template_id, et.name, param, await e.string_damage_type())
                    if et in heal_effects and tgt in ally_targets:
                        parsed.kind = "heal"
                        break
                    if et in ward_effects and tgt in enemy_targets and param > 0 and rounds == 0:
                        parsed.kind, parsed.aoe, parsed.places = "trap", tgt in aoe_targets, mod
                    elif et in ward_effects and tgt in ally_targets and param > 0 and rounds == 0:
                        parsed.self_mod = mod            # Feint's +30% on the caster
                    elif et in charm_effects and tgt in ally_targets and param > 0 and rounds == 0 \
                            and parsed.kind != "trap":
                        parsed.kind, parsed.aoe, parsed.places = "blade", tgt in aoe_targets, mod
                    elif et in ward_effects and tgt in ally_targets and param < 0 and rounds == 0 \
                            and parsed.kind not in ("trap", "blade"):
                        parsed.kind, parsed.places = "ward", mod
                    elif parsed.kind == "other" and (et in charm_effects or et in ward_effects):
                        parsed.kind = "buff"
                if parsed.kind != "trap":
                    parsed.self_mod = None

        try:
            parsed.accuracy = max(0.05, min(1.0, (await card.accuracy()) / 100.0))
        except Exception:
            parsed.accuracy = 0.85 if parsed.kind == "damage" else 1.0
        try:
            rank = await (await card.wait_for_graphical_spell()).pip_cost()
            parsed.pips = await rank.spell_rank() if rank is not None else None
        except Exception:
            parsed.pips = None
        self._card_cache[(name, enchanted)] = parsed
        return parsed

    async def _current_plan(self) -> brain.Plan:
        key = (await self.round_number(), await self.get_num_card_windows())
        if key == self._plan_key and self._plan is not None:
            return self._plan
        me = await self._member(await self.get_client_member(), with_pips=True)
        round_no = key[0]
        if self._last_health is not None and round_no > self._last_health[0]:
            self._incoming = max(self._incoming, float(self._last_health[1] - me.health))
        if self._last_health is None or round_no > self._last_health[0]:
            self._last_health = (round_no, me.health)
        me.incoming = self._incoming
        try:
            me.potions = float(await self.client.stats.potion_charge())
        except Exception:
            me.potions = 0.0
        if me.potions >= 1:
            # A potion is planned only when the duel shows its button (2026-11-29: planned with
            # it hidden, nothing drunk, and the fight lost) and the flask holds one.
            try:
                from src.paths import potion_usage_path
                from src.utils import is_visible_by_path
                me.potion_ready = bool(await is_visible_by_path(self.client, potion_usage_path))
            except Exception:
                me.potion_ready = False
        foes = [await self._member(m) for m in await self.get_enemies()]
        self._learn_from_hits(round_no, foes)
        for f in foes:
            f.taken = dict(TAKEN.get(f.name, {}))
        # The whole hand: greyed cards (not enough pips yet) are planned for later rounds,
        # never cast now, so a cheap hit can wait for Banshee instead of using the traps up.
        cards, whole = [], []
        for c in await self.get_cards():
            ready = await c.is_castable()
            parsed = replace(await self._card(c), ready=ready)   # a copy: the parse cache stays clean
            cards.append(parsed)
            whole.append(f"{parsed.name}{'' if ready else ' (grey)'}")
        plan = brain.plan_round(me, foes, cards, self.mode, self._allowed)
        self._plan_key, self._plan = key, plan
        self._remember_hit(round_no, plan, me, foes)
        self._on_decision("combat_plan", mode=self.mode.name, action=plan.action,
                          card=plan.card.name if plan.card else None,
                          target=plan.target.name if plan.target else None, reason=plan.reason,
                          score=plan.score, options=plan.options, health=me.health, pips=me.pips,
                          incoming=self._incoming, potions=me.potions, potion_ready=me.potion_ready,
                          heal_line="heal" in self._allowed,
                          enemies=[(f.name, f.health, len(f.traps())) for f in foes],
                          hand=whole, castable=[f"{c.name}:{c.kind}" for c in cards if c.ready],
                          taken={f.name: f.taken for f in foes if f.taken})
        return plan

    def _remember_hit(self, round_no: int, plan: brain.Plan, me: brain.Member, foes: List[brain.Member]):
        """Note what the planned attack should do, to compare with what it did next round."""
        if plan.action not in ("attack", "aoe") or plan.card is None or not plan.card.damage:
            return
        hit = [plan.target] if plan.action == "attack" else brain.living(foes)
        for f in hit:
            if f is None:
                continue
            base = brain._scale(plan.card.damage, plan.card.school, me.modifiers, f.modifiers)[0]
            self._pending_hits.append((round_no, f.key, f.name, brain.norm_school(plan.card.school), base, f.health))

    def _learn_from_hits(self, round_no: int, foes: List[brain.Member]):
        keep = []
        for hit in self._pending_hits:
            when, key, name, school, expected, before = hit
            if round_no <= when:
                keep.append(hit)
                continue
            now = next((f for f in foes if f.key is key), None) or next((f for f in foes if f.name == name), None)
            if now is None or now.health <= 0:
                continue          # killed: the overkill hides how hard it hit
            known = TAKEN.setdefault(name, {})
            lost = before - now.health
            learned = brain.learn_taken(known.get(school), expected, lost)
            if learned is not None and lost > 0:   # a miss teaches nothing, so log nothing
                known[school] = learned
                self._on_decision("combat_learned", enemy=name, school=school, expected=round(expected),
                                  lost=lost, factor=learned)
        self._pending_hits = keep

    # ---- steering Deimos -------------------------------------------------

    async def try_get_spell(self, spell, only_enchants=False, only_enchantable: bool = False,
                            castable: bool = True, multi: bool = False):
        forced = self._forced_card
        if forced is not None and spell is forced[0] and castable and not multi and not only_enchants:
            for card in await self.get_castable_cards():
                if await card.name() == forced[1] and await card.is_enchanted() == forced[2]:
                    return card
            return None
        return await super().try_get_spell(spell, only_enchants=only_enchants, only_enchantable=only_enchantable,
                                           castable=castable, multi=multi)

    async def try_get_config_target(self, target):
        forced = self._forced_target
        if forced is not None and target is forced[0]:
            return forced[1]
        return await super().try_get_config_target(target)

    async def _round_report(self, round_no: int):
        """One event per round with what the hand read returned, before anything else runs.
        Live on build r815378 (2026-11-25) the wizard passed every round and no plan was ever made;
        this shows whether the card windows were found at all."""
        info = {"round": round_no}
        try:
            windows = await self.client.root_window.get_windows_with_type("SpellCheckBox")
            info["card_windows"] = len(windows)
            cards = await self.get_cards()
            info["cards"] = len(cards)
            names = []
            for c in cards:
                try:
                    names.append(f"{await c.name()}{'' if await c.is_castable() else ' (grey)'}")
                except Exception as exc:
                    names.append(f"? ({type(exc).__name__})")
            info["hand"] = names
            info["deck"] = await self.get_card_counts()
        except Exception as exc:
            info["error"] = repr(exc)[:200]
        self._on_decision("combat_round", **info)

    async def _start_of_round(self):
        """Once a round: the round report, and leaving a duel that can no longer be won.

        Cards are never thrown away (the user, 2026-11-24: "lets get rid of discards"; "if it
        can't play a card I'd rather it just pass"). A hand with nothing useful passes."""
        round_no = await self.round_number()
        if getattr(self, "_round_seen", None) == round_no:
            return
        self._round_seen = round_no
        self._fled = False
        await self._round_report(round_no)
        me = await self._member(await self.get_client_member())
        hand = [await self._card(c) for c in await self.get_cards()]
        try:
            deck_left = (await self.get_card_counts())[0]
        except Exception:
            deck_left = None
        heals = [c for c in hand if c.kind == "heal"]
        if brain.out_of_attacks(hand, deck_left) and not (heals and me.health_share <= self.mode.heal_below):
            # Nothing can hurt the enemy any more: leave the duel instead of passing until defeat.
            await self.client.mouse_handler.click_window_with_name("Flee")
            self._on_decision("combat_flee", reason="no attack in hand and the deck is empty",
                              hand=[c.name for c in hand], health=me.health)
            self._fled = True

    async def try_execute_config(self, move_config: MoveConfig, willcasted: bool = False):
        if getattr(self, "_fled", False):
            return True          # the flee is this round's move
        try:
            await self._start_of_round()
        except Exception as exc:
            logger.debug(f"smart combat round start failed: {exc!r}")
        if getattr(self, "_fled", False):
            return True
        try:
            if await self._maybe_drink():
                return True
        except Exception as exc:
            logger.debug(f"smart combat potion step failed: {exc!r}")
        if isinstance(move_config.move, list):
            return await super().try_execute_config(move_config, willcasted)
        if move_config.condition is not None and not await self.evaluate_condition(move_config.condition):
            return False
        try:
            verdict = await self._steer(move_config)
        except Exception as exc:  # never let a read failure stop the fight
            logger.debug(f"smart combat fell back to stock for {move_config.move}: {exc!r}")
            self._forced_card = self._forced_target = None
            verdict = None
        if verdict == "skip":
            return False
        if self._forced_card is None:
            # Deimos picks the card itself on this line. Whatever the plan did or failed to do,
            # it must not be one whose own damage could kill him (the user's rule, 2026-11-26).
            try:
                if await self._stock_card_kills_me(move_config):
                    return False
            except Exception as exc:
                logger.debug(f"smart combat could not check {move_config.move} for self-damage: {exc!r}")
        try:
            return await super().try_execute_config(move_config, willcasted)
        finally:
            self._forced_card = self._forced_target = None

    async def _maybe_drink(self) -> bool:
        """Drink a potion as this round's move when the plan says so. If the flask
        does not go down, the plan is dropped and the round continues as stock."""
        plan = await self._current_plan()
        if plan.action != "potion":
            return False
        from src.paths import potion_usage_path
        from src.utils import click_window_by_path, is_visible_by_path
        before = await self.client.stats.potion_charge()
        if not await is_visible_by_path(self.client, potion_usage_path):
            self._plan = brain.Plan("defer", reason="potion button not shown in this duel")
            self._on_decision("combat_potion", used=False, reason="button not visible")
            return False
        await click_window_by_path(self.client, potion_usage_path, True)
        for _ in range(20):
            await asyncio.sleep(0.1)
            if await self.client.stats.potion_charge() < before:
                self._on_decision("combat_potion", used=True, before=before)
                self.was_pass = True      # no card left the hand; don't count it as a fizzle
                return True
        self._plan = brain.Plan("defer", reason="potion click had no effect")
        self._on_decision("combat_potion", used=False, reason="flask did not go down")
        return False

    async def _stock_card_kills_me(self, move_config: MoveConfig) -> bool:
        spell = move_config.move.card
        if not isinstance(spell, (NamedSpell, TemplateSpell)):
            return False
        if isinstance(spell, NamedSpell) and spell.name in ("pass", "none", "willcast", "discard"):
            return False
        matches = await super().try_get_spell(spell, only_enchantable=move_config.move.enchant is not None, multi=True)
        if not matches or isinstance(matches, str):
            return False
        return await self._kills_me(matches if isinstance(matches, list) else [matches])

    async def _kills_me(self, matches) -> bool:
        """Would the card this line casts (Deimos takes the first match) kill him with its own damage?"""
        card = await self._card(matches[0])
        if card.self_damage <= 0:
            return False
        me = await self._member(await self.get_client_member())
        me.incoming = self._incoming
        if brain.would_kill_me(card, me):
            self._on_decision("combat_skip_self_kill", card=card.name, own_damage=card.self_damage,
                              health=me.health, worst_hit=self._incoming)
            return True
        return False

    async def _steer(self, move_config: MoveConfig) -> Optional[str]:
        """"skip" to pass over this priority line; None to let Deimos run it,
        after pointing it at the planned card and target when it is the line
        that casts the plan."""
        move = move_config.move
        spell = move.card
        if not isinstance(spell, (NamedSpell, TemplateSpell)):
            return None
        if isinstance(spell, NamedSpell) and spell.name in ("pass", "none", "willcast", "discard"):
            return None
        if isinstance(spell, TemplateSpell) and any(
                r is SpellType.type_req_met or isinstance(r, _POST_FILTERS) for r in spell.requirements):
            return None
        target = move_config.target
        ttype = target.target_type if target is not None else None
        if ttype in (TargetType.type_spell, TargetType.type_ally, TargetType.type_allies):
            return None   # enchants and helping allies stay as the config says
        if ttype in (TargetType.type_named, TargetType.type_select, TargetType.type_enemies) or (
                ttype is TargetType.type_enemy and target.extra_data is not None):
            # Lines that pick their own enemy. They used to run untouched, and the default
            # config's late "any<damage> @ enemies" line cast Dark Sprite in rounds the plan
            # said to wait (live, 2026-11-25). With a plan in hand they no longer cast attacks,
            # traps, blades or heals; with no plan (defer) they run as written.
            plan = await self._current_plan()
            matches = await super().try_get_spell(spell, only_enchantable=move.enchant is not None, multi=True)
            if not matches or isinstance(matches, str):
                return None
            matches = matches if isinstance(matches, list) else [matches]
            if plan.action == "defer":
                return None
            kinds = {(await self._card(c)).kind for c in matches}
            return "skip" if kinds & {"damage", "trap", "blade", "heal", "ward"} else None

        matches = await super().try_get_spell(spell, only_enchantable=move.enchant is not None, multi=True)
        if not matches or isinstance(matches, str):
            return None
        matches = matches if isinstance(matches, list) else [matches]
        cards = [await self._card(c) for c in matches]
        kinds = {c.kind for c in cards}
        if len(kinds) != 1 or kinds & {"enchant", "other"}:
            return None
        kind = kinds.pop()

        plan = await self._current_plan()
        if plan.action == "defer":
            return None
        planned = plan.card
        has_planned = planned is not None and any(
            c.name == planned.name and c.enchanted == planned.enchanted for c in cards)
        target_is_boss = plan.target is not None and plan.target.is_boss

        wanted = {"damage": ("attack", "aoe"), "trap": ("trap",), "blade": ("blade",),
                  "ward": ("ward",), "heal": ("heal",)}.get(kind, ())
        ok = plan.action in wanted and has_planned
        if ok and kind == "damage":
            ok = (plan.action == "aoe" and ttype is TargetType.type_aoe) or (
                plan.action == "attack" and (ttype is TargetType.type_enemy
                                             or (ttype is TargetType.type_boss and target_is_boss)))
        if ok and kind == "trap":
            ok = ttype is TargetType.type_enemy or (ttype is TargetType.type_boss and target_is_boss)
        if ok and kind in ("blade", "ward", "heal"):
            ok = ttype in (TargetType.type_self, None)
        if not ok:
            return "skip"

        if move.enchant is None:
            self._forced_card = (spell, planned.name, planned.enchanted)
        if plan.action in ("attack", "trap") and plan.target is not None and ttype is TargetType.type_enemy:
            self._forced_target = (target, plan.target.key)
        return None
