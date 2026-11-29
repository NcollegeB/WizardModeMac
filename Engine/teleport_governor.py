"""One rulebook for every move of the wizard: walk, hop, jump, wait or refuse.

Every client lost on the night of 2026-11-25/26 had the same shape: the game refused or pulled
back a jump, and another teleport followed within seconds. Each loss got a rule of its own, in
whichever of travel.py, mac_adapter.py, world_state.py or engine.py was at hand, and the rules
did not know about each other. They all live here now, in LIMITS, each with the loss or the
measurement behind it, and two rules are new:

- a budget: at most `budget` teleports in any `budget_window` seconds, not only a gap between
  two of them;
- a cool-down: for `cool_down` seconds after any refused or pulled-back jump the wizard walks,
  and where walking cannot get there he waits until it is over. Every drop traced that night
  came within seconds of a refusal or a pull-back.

The Teleport-mode soak of PR #41 (2026-11-26) lost six clients and added three more:

- one long jump a minute (`long_jump`, `long_jump_every`); meanwhile, and in every chain of
  hops, a move goes in hops of `hop_reach`, as in Short hops mode;
- a move whose target lies in a zone door is made as a door: land short of it and walk in;
- a refused jump is reported as refused, not as made.

The second Teleport-mode soak (2026-11-26 19:34-21:20Z) lost seven, five of them at hops:

- a chain follows the zone's walking route and never goes back to where the same move has
  been (`hop_revisit`); one that gets no closer in `chain_stall` hops stops, and the rest of
  the move is walked. Three losses came in chains that hopped back and forth between two points;
- hops of a chain are `hop_gap` apart, and the next teleport after a long jump waits 15 s
  (`long_jump_extra`); in the long-jump minute no last jump is longer than a hop.

The 1-hour Teleport soak on 83b10c0 (2026-11-27) lost one, after a long jump at the end of a
nine-hop chain was refused:

- a travel budget: at most `travel_budget` units teleported in any `travel_window`;
- nothing moves him for `refusal_settle` seconds after a refused or pulled-back jump.

The 1-hour Teleport soak on 8e22c98 (2026-11-27 10:37-11:37Z) lost five, three of them at the
3rd to 5th hop of chains 6.2 s apart, and the rulebook was taken back off main (#59). Across the
37 losses traced since 2026-11-26, 31 came within 10 s of a teleport, and 23 of those were the
third or later teleport in 30 s. Spacing did not help: hops 3.3 s apart lost 5 of 144, hops
6.2 s apart 3 of 97. What helps is fewer teleports, and walking (about 550 units/s) is faster
than any chain. So:

- the budget is `budget` = 2 teleports in 30 s;
- Teleport mode makes one jump per move, never a chain: a hold is waited out, then he jumps
  (beyond jump_reach, to the farthest point of the route in reach, then on). A first version
  walked instead of waiting, and walking took him past mobs into fights a jump would have
  skipped (the user, 2026-11-28). Short hops mode still walks a hold longer than `travel_walk`;
- no teleport for `duel_quiet` seconds after a duel ends.

The 30-minute Teleport test of 42eb565 (2026-11-28 19:25-19:48Z), which walked a hold where the
game showed no mob, walked 16 times in 23 minutes; the user wants no walking in Teleport mode
unless it is necessary. That build's walking was taken out again, and the two older rules that
walked in Teleport mode no longer do:

- after a refused or pulled-back jump it waits out the cool-down, then jumps;
- near places where the game refused jumps before it jumps beside them, at least
  `refused_clear` from each and at most `refused_last_steps` from the target, and walks only
  that last stretch. It used to walk the whole way around: 8 of the 16 walks, one of 11,600
  units through Triton Avenue that ended in a duel 7 s later.

How it fits together. mac_adapter installs one wrapper as `Client.teleport`. Every call (Deimos's
questing, wisps, zone trips, the engine's own moves) ends up in go(), which reads the facts
through `hands` (mac_adapter's binding to the game), asks choose() for the next step, carries
it out, and asks again until the move is done, skipped or refused. choose() is plain logic on
plain values, and go() touches the game only through `hands`, so both run offline in tests.
The Ledger remembers what happened (teleports made, refusals, pull-backs, the zone clock).

Distances are flat (x and y), as wizwalker's XYZ.distance measures them; a height change counts
only where a rule says so.
"""
from __future__ import annotations

import collections
import math
from dataclasses import dataclass, field

import patrols
import travel


@dataclass(frozen=True)
class Limit:
    value: float
    unit: str
    why: str


LIMITS = {
    # --- how far one teleport may go -----------------------------------------------------
    "jump_reach": Limit(10000.0, "units", "Teleport mode's one jump. Measured on the live client 2026-11-22: about 12,000 is "
                        "accepted and 16,000 or more is silently undone; a 12,000-unit jump then lost the client in Triton "
                        "Avenue (2026-11-25, PR #25), so there is no slack above this any more."),
    "hop_reach": Limit(1500.0, "units", "Every hop of a chain (Short hops and Walk mode; Teleport mode makes one jump). probe_travel.py in the Commons, 2026-11-25: 131 "
                       "hops of 1,500, 3 s apart, no client lost. Chains of longer hops lost it again and again: two ~9,900 "
                       "3 s apart (2026-11-26 01:30Z, 07:43Z), five ~4,900 4.3 s apart (08:03Z), and in the soak of PR #41 "
                       "a 4,950 hop then a jump 5 s later (18:08Z) and three ~4,900 hops 4.3 s apart (18:18Z)."),
    "final_jump_hops": Limit(2.0, "hops", "Hops and walk mode: when no chain of hops gets closer, the last jump is at most this "
                             "many hops long, never the 12,000 that lost the client in Triton (2026-11-25, PR #6)."),
    "chain_most": Limit(16.0, "hops", "Hops in one move at most; a winding street that needs more is walked."),
    "hop_progress": Limit(500.0, "units", "Each hop of a chain gets at least this much closer to the target."),
    "hop_revisit": Limit(400.0, "units", "A hop never goes back this close to a place the same move has already been. In the "
                         "second Teleport-mode soak of PR #41 (2026-11-26) chains went back and forth between two points about "
                         "1,100 units apart in Triton Avenue, 'left' stuck near 23,400 and 13,800, for up to 13 hops; three of the "
                         "seven clients were lost in them (20:37Z, 20:59Z, 21:01Z). The hop nearest the goal led to a point from "
                         "which only the walking route went on, back through the point before (see plan_hop)."),
    "chain_stall": Limit(4.0, "hops", "A chain that has not got hop_progress closer to the goal than its best in this many "
                         "hops stops, and the rest is walked (the same three losses)."),
    "hop_shortest": Limit(300.0, "units", "A hop along the walking route shorter than this ends the chain (it is going nowhere)."),
    # --- what is walked instead of teleported ----------------------------------------------
    "short_step": Limit(300.0, "units", "A level move shorter than this is walked in every mode. Chasing a mob made seven "
                        "teleports of 12 to 281 units in 30 s; the next was refused and the client was lost 4 s later "
                        "(2026-11-26 07:57Z, Unicorn Way)."),
    "short_step_rise": Limit(60.0, "units", "...unless it climbs or drops this much: a lift out of the ground stays a teleport."),
    "indoor_step": Limit(1500.0, "units", "Inside a building a move shorter than this is walked. In the Library a 777-unit jump "
                         "landed, was pulled back to the door, the next was refused and the client was lost (2026-11-26 "
                         "09:47Z, PR #30). Rooms are small and stairs change the floor height a little."),
    "indoor_step_rise": Limit(200.0, "units", "...for a height change up to this; higher is a teleport."),
    "step_arrived": Limit(80.0, "units", "A straight walk that ends farther than this from its target did not get there, and "
                          "the move goes on by the rules for a teleport."),
    "walk_from": Limit(300.0, "units", "Walk mode and the cool-down walk only moves longer than this. A shorter one that is "
                       "not a level step is a lift out of the ground or a step onto an NPC: a teleport."),
    "walk_most": Limit(180.0, "seconds", "A walk is given up after this long and the move goes on by the other rules."),
    "door_clearance": Limit(260.0, "units", "A walk that would pass this close to a zone door is not walked (a door volume is a "
                            "sphere of about 200). Walking to the Ravenwood gate went back out through the Nightside portal "
                            "six times in two minutes and the client was lost (2026-11-26 09:07Z). A move whose target is this close "
                            "to a door's centre is a trip through the door, made as one (land short, walk in)."),
    "door_is_target": Limit(500.0, "units", "A door this close to the target is the one the move is meant to take."),
    "off_graph": Limit(2500.0, "units", "A target farther than this from every walkable point of the zone (its navigation "
                       "graph) is not in this zone, and is not jumped to. On 2026-11-28 (20:26Z) a door took him out of "
                       "Unicorn Way mid-search, the search went on with Unicorn Way's points, and seven jumps of 4,000 to "
                       "9,500 units took him 27,000 units out into the void beside the dorm, where nothing got him back."),
    # --- places the game refused ----------------------------------------------------------
    "refused_near": Limit(1500.0, "units", "Remembered refusals within this distance of a target count for it. Triton Avenue's "
                          "far west lost the client on 2026-11-24, 11-25 and 11-26 08:03Z, the jump refused 4 s before."),
    "refusals_before_walking": Limit(2.0, "refusals", "Near this many remembered refusals the wizard walks there instead. One "
                                     "snap-back in a busy hub is not a pattern: one in The Commons made every trip there walk, "
                                     "straight back through the Nightside portal (2026-11-26 09:10Z). Never indoors: a "
                                     "room is smaller than refused_near and has no paths, so twelve refusals at the dorm's "
                                     "door kept him home for two hours (2026-11-27 08:11Z)."),
    "refused_walk_from": Limit(600.0, "units", "...for moves longer than this; shorter ones are not worth a walk around."),
    "refused_clear": Limit(600.0, "units", "Teleport mode does not walk around them: it jumps to a point of the zone's route at "
                           "least this far from every remembered refusal (for a door, the landing short of it)..."),
    "refused_last_steps": Limit(1200.0, "units", "...and at most this far from the target, and walks only the rest. Walking "
                                "around refusals made 8 of the 16 walks in 23 minutes of the Teleport test of 2026-11-28 "
                                "(19:25-19:48Z), one of 11,600 units through Triton Avenue into a duel 7 s later (19:31:57Z), and "
                                "the user wants no walking in Teleport mode unless it is necessary. With no such point he jumps "
                                "to the target itself, by the other rules."),
    "target_cell": Limit(200.0, "units", "Size of the grid a target is filed under for refusal counts."),
    "target_failures": Limit(2.0, "failures", "A target refused, pulled back or out of reach this many times..."),
    "target_block_seconds": Limit(120.0, "seconds", "...is left alone for this long. Jumping at the Nightside gate again every "
                                  "few seconds is how the client was lost there (2026-11-25)."),
    "blocked_pause": Limit(2.0, "seconds", "A refused move holds its caller this long, so a loop retrying it does not spin."),
    "door_blocked_pause": Limit(3.0, "seconds", "The same for a door that kept him out."),
    # --- when a teleport may go ------------------------------------------------------------
    "hop_gap": Limit(6.0, "seconds", "After a hop of a chain the next teleport waits this long instead of the gap. Chains of "
                     "1,000 to 1,500-unit hops 3.3 s apart lost the client at their sixth hop twice in the second Teleport-mode "
                     "soak of PR #41 (2026-11-26 20:32Z; 20:59Z, a back-and-forth chain); 5 of its 144 hops lost the client. "
                     "Spacing is what kept chains alive in the probe: 3 of 31 hops 1 s apart lost it, none of 131 3 s apart."),
    "gap": Limit(3.0, "seconds", "Between two teleports, counted from the end of the last one. Hops 1 s apart lost the "
                 "client 3 times in 31; 3 s apart, none in 131 (probe_travel.py, 2026-11-25). A call that hopped for 10 s "
                 "was followed by another jump 0.4 s later, then a third, and the client was lost (2026-11-25 23:19Z)."),
    "long_jump": Limit(3000.0, "units", "A teleport longer than this is a long jump: the gap after it is long_jump_extra "
                       "longer, and another comes only after long_jump_every."),
    "long_jump_extra": Limit(12.0, "seconds", "Added to the gap after a long jump, so the next teleport waits 15 s. The client "
                             "crashes while the game streams the old place out after a long move (probe_travel.py, 2026-11-25: "
                             "every loss came seconds after one, the game log ending in 'RemoveStaticGeometry failed to find "
                             "body'). In the second Teleport-mode soak of PR #41 (2026-11-26): a 2,985-unit jump 4 s after a "
                             "4,176 one, refused 9 s later, client lost (21:20Z); a 399 jump 3 s after a 3,815 one, then a hop, "
                             "client lost (20:23Z)."),
    "long_jump_every": Limit(60.0, "seconds", "At most one long jump in this time; meanwhile Teleport mode waits for it, a move "
                             "in Short hops mode goes in short hops, and a last jump goes at most hop_reach (21:20Z in the second soak: 2,985 4 s after 4,176). Every "
                             "client lost in the Teleport-mode soak of PR #41 (2026-11-26, 6 in 3 h) came after two or more "
                             "jumps of 3,600 to 9,900 units within 30 s: 8,367 and 8,524 26 s apart (17:26Z), 6,367, 8,348 "
                             "and 8,524 within 60 s (17:42Z), 8,582 then a 4,950 hop 17 s later (18:08Z), eight of 3,600 to "
                             "8,500 in 70 s (18:18Z). So did 10:46Z: 4,800-unit jumps every 8.6 s."),
    "budget": Limit(2.0, "teleports", "At most this many teleports in any budget_window. Of the 37 client losses traced on 2026-11-26/27, 31 came within 10 s of a teleport, and 23 of "
                    "those were the third or later teleport in 30 s (16 the fourth or later): chains of hops at their 3rd to 6th "
                    "hop (2026-11-27 10:46Z, 11:01Z, 11:35Z; 2026-11-26 20:32Z, 20:59Z), seven short teleports in 30 s (07:57Z). "
                    "It was 6, and chains 6.2 s apart still lost 3 clients in 97 hops in one hour (2026-11-27)."),
    "budget_window": Limit(30.0, "seconds", "The window the budget counts over."),
    "travel_budget": Limit(12000.0, "units", "At most this many units teleported in any travel_window. A jump that would go "
                           "over waits (Teleport mode), a move in Short hops mode goes in hops, and a hop that would go over is walked or waits. The jump refused before the loss in the "
                           "1-hour Teleport soak of PR #41 (2026-11-27 07:08Z, 9,476 units) came straight after nine hops: "
                           "21,600 units in 60 s. The refused jumps before the 17:42Z and 18:08Z losses (2026-11-26) ended about "
                           "23,000 units in 60 s and 20,400 in 22 s. Two hops and a 9,230 jump, 11,700 units in 14 s, landed "
                           "(2026-11-27 07:07Z)."),
    "travel_window": Limit(60.0, "seconds", "The window the travel budget counts over."),
    "travel_walk": Limit(6.0, "seconds", "In Short hops mode a hold on teleports longer than this (the zone clock, the gap "
                         "after a long jump, the budget, the travel budget) is walked instead, along the zone's paths; Teleport "
                         "mode waits it out (walking took him into fights a jump would have skipped, 2026-11-28). Walking covered about 550 "
                         "units/s in the second soak's trail (2026-11-26 20:26Z, Triton Avenue), faster than any chain of hops "
                         "(about 220 units/s at hop_gap), and the probe of 2026-11-25 lost no client in 55 walked routes. In the "
                         "first 20 s of a zone a walk gets farther than waiting and then jumping: the first jump in a zone, 25 "
                         "to 35 s after its loading screen, came before 9 of the 37 losses (2026-11-27 11:04Z: a 4,772-unit "
                         "landing after four loading screens in 90 s)."),
    "refusal_settle": Limit(10.0, "seconds", "After a refused or pulled-back jump nothing moves him, not even a walk, for this "
                            "long; then the cool-down's walk may start. A refused jump is one the game's movement step did not "
                            "take (mac_adapter): the game had hold of him, or the client had stopped. In the 1-hour Teleport "
                            "soak of PR #41 (2026-11-27 07:08Z) a walk began 2.6 s after a refused jump, did not move him, and "
                            "the client was lost 2 s later; on 2026-11-26 it was lost 4 s (07:57Z) and 4.5 s (17:42Z) after one."),
    "cool_down": Limit(30.0, "seconds", "After a refused or pulled-back jump, moves are walked (or wait) this long, counted "
                       "from the jump (a pull-back is noticed at the next move; counted from then, the hold reached 45 s, "
                       "2026-11-29, and the user asked for 10 to 30 s). Every "
                       "drop traced on 2026-11-26 came within seconds of one: 07:57Z refused then lost 4 s later; 08:03Z a "
                       "known refused spot; 09:45Z refused right after a scene; 09:48Z pulled back, then refused indoors. "
                       "Replaces the 8 s hold after a refusal, which was shorter than the gap to the next drop."),
    "zone_settle": Limit(20.0, "seconds", "No teleport and no zone-change key in a zone's first seconds. A zone change soon "
                         "after the previous one is refused by the server and the client hangs or dies (2026-11-24 05:32Z: "
                         "Ravenwood's door 8 s after arriving; going home 8 s after leaving the dorm got 'Unable to find "
                         "your zone on server'). The clock also restarts when a loading screen ends that no teleport saw: "
                         "2026-11-26 11:00Z, a 6,951-unit jump 1.5 s after walking out of a house was undone and the client "
                         "was lost)."),
    "loading_wait": Limit(30.0, "seconds", "A loading screen is waited out this long; after that the move is dropped (moving "
                          "him then left a zone change stuck on its loading screen for good, 2026-11-25)."),
    "scene_quiet": Limit(5.0, "seconds", "After a dialogue, a cinematic or the quest-goal popup, the next teleport waits this "
                         "long. 2 s was not enough: after Harold Argleston's dialogue and the goal popup a jump 2 s later was "
                         "refused and the client was lost (2026-11-26 09:45Z, PR #29). Counted from the last time the "
                         "engine's twice-a-second look saw the scene, not only from scenes seen during the call."),
    "scene_wait": Limit(20.0, "seconds", "A scene still playing after this long drops the move."),
    "duel_quiet": Limit(5.0, "seconds", "After a duel ends, the next teleport waits this long. The game takes the duel's "
                        "circle down then, and the client dies while it removes static geometry ('RemoveStaticGeometry failed "
                        "to find body'). In the 1-hour soak of 2026-11-27 a 4,164-unit jump made in the same millisecond a "
                        "duel ended was refused and the client was lost 5 s later (11:23Z), and a chain begun the moment "
                        "another duel ended lost it at its 5th hop (11:35Z)."),
    "request_wait_most": Limit(90.0, "seconds", "One move waits at most this long in all (zone, gap, budget, cool-down); then it "
                               "is dropped and its caller decides again."),
    # --- what a teleport did ----------------------------------------------------------------
    "landed_within": Limit(300.0, "units", "A teleport that ends this close to where it aimed landed."),
    "pulled_back_start": Limit(300.0, "units", "Back within this distance of where it started..."),
    "pulled_back_from": Limit(600.0, "units", "...and farther than this from where it aimed: the game pulled it back "
                              "(2026-11-26, The Commons' smith: landed back where it started)."),
    "outcome_window": Limit(30.0, "seconds", "A jump is checked for a pull-back at the next move within this long."),
    "pulled_back_reach": Limit(0.5, "of its length", "After the game pulls back a jump longer than hop_reach, Teleport mode's jumps "
                               "in that zone go at most this share of its length (never under hop_reach)... In the Teleport test "
                               "of 2026-11-28 (21:15-21:36Z) every long jump across the Commons toward Cyclops Lane was pulled back, "
                               "the same jump was made again after each cool-down, and he made no progress for 20 minutes."),
    "reach_cut_seconds": Limit(600.0, "seconds", "...for this long after the last pull-back there. A jump of hop_reach or less "
                               "pulled back in that time makes walking necessary: Teleport mode walks during the cool-down."),
    "lost_window": Limit(10.0, "seconds", "A client lost within this long of a teleport is counted against that teleport."),
    # --- zone doors: land short and walk in ----------------------------------------------------
    "door_stop_short": Limit(450.0, "units", "A jump toward a zone door lands about this far short of it and he walks in. Landing "
                             "on the door's trigger mid-teleport lost the client three times at Ravenwood's exit (2026-11-24)."),
    "door_jump_margin": Limit(200.0, "units", "Nearer the door than door_stop_short plus this, he only walks in."),
    # --- inside a dungeon or a small room: up to the enemies in the way (dungeon.py) ---------------
    "guard_walk_most": Limit(2500.0, "units", "Inside, an enemy in the way this near is walked up to; a farther one alone gets "
                             "one jump that lands guard_stop_short before it. With a team he always walks. In the Sunken City "
                             "tower (2026-11-29 02:10Z) a 1,822-unit jump past the wraiths to the quest arrow was pulled back, "
                             "and the wraiths' duel started 2.5 s later at the door."),
    "unread_target": Limit(1.0, "units", "A target this near the map's origin on every axis is a position that was never read, "
                           "and is not jumped to. Live, 2026-11-29 (Krokotopia's hub): a wisp gone by the time the wisp run "
                           "reached it read as (0,0,0), the jump went for the Spiral door room's entrance beside the origin, "
                           "and he walked into that room. No door, gate or place in the navigator's data lies within 5 units of it."),
    "guard_stop_short": Limit(600.0, "units", "...on the line from the enemy back towards him, never past it (the user, 2026-11-28: "
                              "never overshoot)."),
    "landing_nearest": Limit(250.0, "units", "The landing is a walkable point of the zone at least this far from the door..."),
    "landing_farthest": Limit(900.0, "units", "...and at most this far (a point on the straight line can hang over nothing: near "
                              "the Nightside gate it put him in the clouds off the edge of the Commons, 2026-11-25)..."),
    "landing_rise": Limit(300.0, "units", "...and within this height of the door."),
    "level_change": Limit(150.0, "units", "No teleport lands more than this higher or lower than where he stands: a change of "
                          "level is walked along the zone's route, and a jump or hop goes to the farthest route point on "
                          "his own level instead. On 2026-11-29 (03:22-03:23Z, Krokotopia's Chamber of Fire) a 6,307-unit "
                          "jump climbing 613 units was pulled back, then a hop climbing 609 units \"landed\": the client "
                          "logged \"CAMERA BUG: CAMERA DISTANCE IS HUGE\" and was lost 29 s later. Every landing is "
                          "checked against the zone's map before he jumps (the user: \"why don't we check where the hops "
                          "are gonna go before\"). It was 300 at first: at 04:01:53Z the same night a 2,999-unit hop in "
                          "the Krokotopia hub climbing exactly 300 units logged the same CAMERA BUG and the client was "
                          "lost 26 s later."),
    "level_near": Limit(1500.0, "units", "...for a jump or landing longer than this, flat: a lift out of the ground, another "
                        "floor of a room or a ledge beside him stays a teleport, as before. A hop on the way is checked "
                        "whatever its length: on 2026-11-29 (03:50-03:52Z) a chain of 1,100-unit hops climbed 700 units "
                        "each."),
    "climb_walk": Limit(3500.0, "units", "Where the route changes level, only the climb is walked: to the first point of the "
                        "route past the change of level, at most this far along the route; then the move goes on by the "
                        "rules. On 2026-11-29 (03:52-03:58Z) a change of level 20,000 units away was walked the whole way, "
                        "three times."),
    "climbs_most": Limit(4.0, "climbs", "Climbs walked in one move at most."),
    "hold_walk_from": Limit(10.0, "seconds", "Teleport mode: a hold at least this long (the long-jump minute, the budget) is "
                            "walked along the route meanwhile, around the mobs and their patrol paths (mob_clear), on his "
                            "level, until the jump is allowed; then he jumps. The holds were most of the travel time on "
                            "2026-11-29 (\"a long jump was made only now\", 30-45 s each). The user's pick on 2026-11-28 was "
                            "to wait a hold out, never walk (PR #61); on 2026-11-29 (05:47Z), asked about walking where it is "
                            "safe: \"sure I mean 2,000 is a bit much but yeah I like that idea\", then \"cant he just walk "
                            "around that said path\" \"until he can jump\"."),
    "hold_walk_speed": Limit(400.0, "units/s", "...as far as he walks in the hold at about this speed (he walks about 550)..."),
    "mob_clear": Limit(2000.0, "units", "...and only where every point of that walk is farther than this from every mob, "
                       "its heading and its patrol path (patrols.py), flat. The user's pick, 2026-11-29 (05:56Z): \"okay "
                       "maybe yeah keep it to be 2000\". Mobs pulled him into fights from 544 to 1,127 units away while "
                       "he stood still after hops that night."),
    "route_mob_cost": Limit(4.0, "times", "A walk's route is steered around the mobs: a link of the route that comes nearer "
                            "than mob_clear to a mob or its path costs this many times the shortfall on top of its length, "
                            "so a way around up to about 8,000 units longer is taken instead."),
    "walk_leave": Limit(500.0, "units", "A walk never goes through a mob's patrol path (mob_clear of it): the user, "
                        "2026-11-29, \"As long as he isn't walking in paths of monsters which should be a no no unless he "
                        "needs the monster for a quest or something\" \"just avoid those at all costs\". A route that "
                        "does is not walked (\"patrol in the way\"): the move goes on by map-checked jumps, or waits. "
                        "Only the first this-many units, leaving where he stands, do not count."),
    "patrol_sample": Limit(3.0, "seconds", "During a move (holds, hops, walks) the zone's mobs are read at most this often; "
                           "each read adds to their patrol paths."),
    "patrol_wait_ahead": Limit(1500.0, "units", "A walk waits while a mob stands or heads within mob_clear of this much of "
                               "the way ahead (from 300 units out), for it to pass (the user: \"wait for the patrol to "
                               "pass\")..."),
    "patrol_wait_most": Limit(20.0, "seconds", "...at most this long for one walk, and a jump's landing waits at most this "
                              "long for the mobs to move off it; then he goes on."),
    "target_mob_room": Limit(1500.0, "units", "Mobs and paths this near the move's target are not avoided: what is there, he "
                             "meets anyway, and a quest that wants a fight wants him there. A move on a \"Defeat\" step or in "
                             "a dungeon avoids none (its guards are fought, as before)."),
    "landing_mob_clear": Limit(2000.0, "units", "A hop, a jump on his level or a landing short of a target is moved off the "
                               "mobs: when a mob, its heading or its patrol path comes nearer than this to the planned spot, "
                               "the nearest walkable point that is clear is used instead (the user, 2026-11-29: \"after jumping "
                               "make sure hes not in line with the parth\"). Failing that, a point clear of where the mobs "
                               "are and head now; failing that, he waits (patrol_wait_most) for them to move off. The jump "
                               "onto the target itself is never moved: a quest that wants a mob fought wants him there."),
    "landing_mob_move": Limit(1200.0, "units", "...for a landing short of a target, at most this far from the planned spot "
                              "and no farther from the target than it plus this..."),
    "hop_mob_move": Limit(3000.0, "units", "...for a hop or a jump on his level, at most this far from the planned spot "
                          "(beside it or back along the route), no longer a jump than it plus a hop's slack, and still "
                          "getting closer."),
    "climb_reached": Limit(120.0, "units", "A climb walk that ends farther than this from its point did not get there, whatever "
                           "the walk reports: on 2026-11-29 (04:55Z) walks up the Chamber of Fire's ramp stopped 160 to 190 "
                           "units short (walk_blocked), counted as arrived, and he went back and forth between two points "
                           "for minutes. Such a point is left alone for a while (target_block_seconds)."),
    "climb_jump": Limit(700.0, "units", "Where walking up a change of level is blocked, one short jump up the route instead: "
                        "to the farthest route point at most this far, flat..."),
    "climb_jump_rise": Limit(500.0, "units", "...and at most this much higher or lower. Short climbing jumps along a route "
                             "landed on 2026-11-29 (03:50-03:52Z, 1,100 units each, about 700 up); the client losses that "
                             "night came at long ones (2,999 and 3,035 units)."),
    "walk_last": Limit(3500.0, "units", "Outside buildings, no hop is made toward a target this close: the rest is walked "
                       "along the zone's route (the user, 2026-11-29: \"once its like 30-40 he could just walk\", after two "
                       "hops of about 3,000 units lost the client). About 6 s of walking. One jump onto the target, checked "
                       "against the map, is still made; where walking cannot get there, the hop is made."),
    "landing_side": Limit(60.0, "degrees", "...and on his side of it: within this angle of the line from the door back to him, "
                          "when the zone has no walking route to the door (with one, the landing is a point of that route). "
                          "On 2026-11-28 (21:17-21:35Z) the point picked for the Cyclops Lane door of the Commons lay 536 units "
                          "past it, behind the gate: 15 jumps there, from 5,800 and from 4,000 units, were all put back."),
    "landed_swap": Limit(500.0, "units", "A hop goes to a point he has landed on before instead when one lies this close to "
                         "the planned one (and no more than half of this farther from the target)."),
    "landing_cell": Limit(100.0, "units", "Landings are remembered one per square of this size and zone (state_store's "
                          "teleport-landings), enough to tell the walkable points the game has taken him to."),
    "landed_near": Limit(150.0, "units", "A point this close to one he has landed on before counts as tried and good: landings "
                         "and hops prefer such points (the user, 2026-11-28: map the area and hop more precisely)."),
    "landing_settle": Limit(1.0, "seconds", "Wait this long after the landing jump before checking where he is."),
    "landing_missed": Limit(400.0, "units", "A landing farther than this from where it aimed did not land: no walk in."),
    "door_kept_out": Limit(250.0, "units", "Still this far from the door after walking in: the door kept him out."),
    # --- every other jump: short of the target, never past it ------------------------------
    "short_from": Limit(900.0, "units", "A jump onto a target farther than this lands short of it, on his side, and he walks the "
                        "rest (the user, 2026-11-28: \"it should never overshoot\" \"if anything undershoot and walk\" "
                        "\"overshooting is a no no\" \"in most cases\"). Nearer, he jumps onto the target itself."),
    "short_stop": Limit(300.0, "units", "The landing short of a target is a walkable point about this far from it..."),
    "short_nearest": Limit(150.0, "units", "...at least this far (nearer, the walk is hardly worth the landing)..."),
    "short_farthest": Limit(600.0, "units", "...and at most this far, within landing_rise in height, and nearer to him than the "
                            "target is: a point of the walking route there first, else one within landing_side of the line "
                            "back to him. With none (indoors, a target high above the paths) he jumps onto the target."),
    # --- callers ---------------------------------------------------------------------------
    "search_pause": Limit(2.0, "seconds", "A zone search pauses this long after each of its jumps (the losses on 2026-11-23/24 "
                          "came a second or two after search jumps)."),
    "search_jump_gap": Limit(20.0, "seconds", "A walk along the zone's graph jumps at most once in this long, over a wall or into "
                             "a part of the zone it cannot reach (2026-11-24: fourteen walks into the same ledge, never a run "
                             "of jumps)."),
}

_SET = {}


def limit(name) -> float:
    """The value of one rule. Raises KeyError for a name that is not in the table."""
    return _SET.get(name, LIMITS[name].value)


def set_limit(name, value):
    """For probes and tests: use another value for one rule (None puts the table's back)."""
    if name not in LIMITS:
        raise KeyError(name)
    if value is None:
        _SET.pop(name, None)
    else:
        _SET[name] = float(value)


def flat(a, b) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def reach(mode) -> float:
    """The longest single teleport the travel mode allows."""
    return limit("jump_reach") if mode == "jump" else limit("hop_reach")


def final_reach(mode) -> float:
    """How far the one jump at the end of a move may go when no chain of hops got closer."""
    if mode == "jump":
        return limit("jump_reach")
    return limit("hop_reach") * limit("final_jump_hops")


def _cell(xyz):
    size = limit("target_cell")
    return (round(xyz.x / size), round(xyz.y / size))


def count_near(spots, zone, xyz) -> int:
    """How many remembered refusals (zone, x, y) lie within refused_near of xyz in that zone."""
    radius = limit("refused_near")
    return sum(1 for z, x, y in spots if z == zone and math.hypot(x - xyz.x, y - xyz.y) < radius)


class Ledger:
    """What happened to the wizard's moves in this engine process."""

    def __init__(self):
        self.made = collections.deque()      # when each teleport went, for the budget
        self.moved = collections.deque()     # (when, length) of each teleport, for the travel budget
        self.last_at = 0.0                   # end of the last teleport (or the slot just taken for the next)
        self.last_length = 0.0
        self.last_hop = False                # the last teleport was a hop of a chain
        self.long_at = -1e18                 # when the last long jump went
        self.zone, self.zone_since = None, 0.0
        self.cool_from, self.cool_why = -1e18, None
        self.failures = {}                   # target cell -> (count, when), in failures_zone
        self.failures_zone = None
        self.reach_cut = {}                  # zone -> (reach, when): Teleport mode's shorter jumps after pull-backs
        self.pulled_short = {}               # zone -> when a jump of hop_reach or less was pulled back
        self.expected = None                 # the last jump, to check where it left him
        self.refusals = 0
        self.outcomes = collections.Counter()

    # the zone clock, shared by teleports and the zone-change keys
    def see_zone(self, zone, now, loading_ended=0.0):
        """The zone he is in now, and when the last loading screen ended (world_state's
        samples). A door walked through and back out is a zone change no teleport saw: the
        clock counts from the end of its loading screen too."""
        if zone != self.zone:
            if zone and self.failures and self.failures_zone not in (None, zone):
                # The targets that failed were places of the zone he left: they say nothing here.
                self.failures.clear()
            self.zone, self.zone_since = zone, now
        if loading_ended and self.zone_since < loading_ended <= now:
            self.zone_since = loading_ended

    def zone_settle_left(self, now) -> float:
        return self.zone_since + limit("zone_settle") - now

    # gap and budget
    def gap_after(self, length, hop=False) -> float:
        return limit("hop_gap" if hop else "gap") + (limit("long_jump_extra") if length > limit("long_jump") else 0.0)

    def budget_left(self, now) -> float:
        window, most = limit("budget_window"), int(limit("budget"))
        while self.made and now - self.made[0] >= window:
            self.made.popleft()
        if most <= 0 or len(self.made) < most:
            return 0.0
        return self.made[-most] + window - now

    def wait_before_teleport(self, now):
        """(seconds, why) until a teleport may go, by the zone clock, the gap and the budget."""
        waits = [(self.zone_settle_left(now), "the zone was entered only now"),
                 (self.last_at + self.gap_after(self.last_length, self.last_hop) - now, "the last teleport was only now"),
                 (self.budget_left(now), f"{int(limit('budget'))} teleports in {int(limit('budget_window'))} s")]
        return max(waits, key=lambda w: w[0])

    def take_slot(self, now, length, hop=False):
        """A teleport is about to go: it counts from now, so a second caller waits its turn."""
        self.last_at, self.last_length, self.last_hop = now, length, hop
        self.made.append(now)
        self.moved.append((now, length))
        if length > limit("long_jump"):
            self.long_at = now

    def travel_room(self, now) -> float:
        """Units that may still be teleported now under the travel budget."""
        while self.moved and now - self.moved[0][0] >= limit("travel_window"):
            self.moved.popleft()
        return limit("travel_budget") - sum(length for _, length in self.moved)

    def travel_wait(self, now, length) -> float:
        """Seconds until a teleport of `length` fits the travel budget."""
        room, need, wait = self.travel_room(now), min(length, limit("travel_budget")), 0.0
        for when, made in self.moved:
            if room >= need:
                break
            room += made
            wait = when + limit("travel_window") - now
        return wait

    def long_jump_left(self, now) -> float:
        """Seconds until a long jump may go again (0 or less: now)."""
        return self.long_at + limit("long_jump_every") - now

    def teleport_ended(self, now):
        # The gap counts from the end of a teleport, not from when it was asked for.
        self.last_at = max(self.last_at, now)

    # refusals, pull-backs and targets that failed
    def cooling(self, now) -> float:
        return self.cool_from + limit("cool_down") - now

    def settle_left(self, now) -> float:
        """Seconds until anything may move him again after a refused or pulled-back jump."""
        return self.cool_from + limit("refusal_settle") - now

    def failed(self, target, now):
        if self.zone:
            self.failures_zone = self.zone
        count, _ = self.failures.get(_cell(target), (0, 0.0))
        self.failures[_cell(target)] = (count + 1, now)

    def failures_at(self, target, now) -> int:
        count, when = self.failures.get(_cell(target), (0, 0.0))
        if count and now - when >= limit("target_block_seconds"):
            self.failures.pop(_cell(target), None)
            return 0
        return count

    def refused(self, target, now):
        """The game did not apply a teleport (mac_adapter's walk-key step found it refused)."""
        self.refusals += 1
        self.outcomes["refused"] += 1
        self.cool_from, self.cool_why = now, "a jump was refused"
        if target is not None:
            self.failed(target, now)

    def pulled_back(self, target, now, length=0.0, zone=None, made_at=None):
        """The game put him back where a jump of `length` started. In that zone, Teleport mode's
        jumps are cut short for a while (jump_reach_in); one no longer than hop_reach pulled back
        makes walking necessary (walk_needed).

        made_at: when that jump was made. The settle and the cool-down count from it, not from
        now: a pull-back is noticed only at the next move, and counted from then the hold ran
        to 45 s while he stood still (2026-11-29 01:5xZ, the Sunken City tower, until two
        Wailing Wraiths pulled him into a duel; the user: "can it be 10-30 seconds instead").
        The cool-down still runs at least refusal_settle from now, so a pull-back noticed late
        is not jumped straight past."""
        self.outcomes["pulled back"] += 1
        since = now if made_at is None else max(min(made_at, now), now - (limit("cool_down") - limit("refusal_settle")))
        self.cool_from, self.cool_why = since, "a jump was pulled back"
        self.failed(target, now)
        zone = zone or self.zone
        if not zone or length <= 0:
            return
        if length > limit("hop_reach") * 1.05:
            shorter = min(self.jump_reach_in(zone, now), length) * limit("pulled_back_reach")
            self.reach_cut[zone] = (max(limit("hop_reach"), shorter), now)
        else:
            self.pulled_short[zone] = now

    def jump_reach_in(self, zone, now) -> float:
        """Teleport mode's longest jump in `zone` now: jump_reach, or less after pull-backs there."""
        cut = self.reach_cut.get(zone)
        if cut is None or now - cut[1] >= limit("reach_cut_seconds"):
            return limit("jump_reach")
        return cut[0]

    def walk_needed(self, zone, now) -> bool:
        """Even a jump of hop_reach was pulled back in `zone` lately: only walking gets on."""
        return now - self.pulled_short.get(zone, -1e18) < limit("reach_cut_seconds")

    def expect(self, start, target, zone, now):
        self.expected = {"start": start, "target": target, "zone": zone, "at": now, "zone_age": now - self.zone_since}

    def check_jump(self, here, zone, now):
        """Where the last jump left him, judged now: "landed", "pulled back" (also starts the
        cool-down and counts against the target), "moved on", or None when there is nothing
        to judge (none made, too long ago, or he is in another zone now). A jump is judged once."""
        jump, self.expected = self.expected, None
        if jump is None or here is None or zone != jump["zone"] or now - jump["at"] > limit("outcome_window"):
            return None
        if flat(here, jump["start"]) <= limit("pulled_back_start") and flat(here, jump["target"]) > limit("pulled_back_from"):
            self.pulled_back(jump["target"], now, length=flat(jump["start"], jump["target"]), zone=jump["zone"],
                             made_at=jump["at"])
            return "pulled back"
        outcome = "landed" if flat(here, jump["target"]) <= limit("landed_within") else "moved on"
        self.outcomes[outcome] += 1
        return outcome

    def after_way_out(self, now, why="a way out was taken only now"):
        """The engine took him out of a place nothing else got him out of (last_resort.py): the
        targets that failed before are forgotten, and the next teleport waits out the cool-down
        (Teleport mode waits; no chain of jumps right after)."""
        self.failures.clear()
        self.expected = None
        self.cool_from, self.cool_why = now, why

    def client_lost(self, now):
        """Seconds since the last teleport when the client was lost within lost_window of it, else None."""
        self.expected = None
        if self.last_at and 0 <= now - self.last_at <= limit("lost_window"):
            self.outcomes["client lost"] += 1
            return now - self.last_at
        return None


LEDGER = Ledger()


@dataclass
class Facts:
    """What the game says right now."""
    here: object
    zone: str
    loading: bool = False
    duel: bool = False
    indoors: bool = False
    scene: str = None                  # a dialogue, cinematic or goal popup playing now
    scene_quiet: float = math.inf      # seconds since one was last seen
    duel_quiet: float = math.inf       # seconds since a duel ended (infinite: none seen)
    walking: bool = False              # another walk is under way
    refusals_near: int = 0             # remembered refusals near the target
    loading_ended: float = 0.0         # when the last loading screen ended (0: none seen)
    door_at_target: bool = False       # the target lies in a zone door (its volume, from the zone's files)
    refused_spots: tuple = ()          # (x, y) of the remembered refusals of this zone near the target
    target_off_graph: float = 0.0      # the target's distance from the zone's nearest walkable point (0: not known)


@dataclass
class ZoneMap:
    vertices: list = field(default_factory=list)
    graph: object = None
    landed: list = field(default_factory=list)   # (x, y) of points of this zone he has landed on before


@dataclass
class Attempt:
    """What one move has tried so far. choose() also notes its own timers and dead ends here."""
    zone: str = None
    step: object = None        # True/False once a straight walk was tried
    walk: str = None           # the outcome of a walk along the zone's graph
    walk_reason: str = None
    landed: str = None         # door approach: "landed", or why not
    short: bool = False        # the landing was short of the target (short_landing): the rest is walked
    hops: int = 0
    hop_off: bool = False      # a hop of this move did not land
    no_hop: bool = False       # no hop gets closer
    been: list = field(default_factory=list)   # where this move has hopped from
    best_left: float = math.inf
    since_best: int = 0        # hops since the chain last got hop_progress closer
    assessed: int = -1         # the hop count at which progress was last judged
    zone_map: ZoneMap = None
    waited: float = 0.0
    held: str = None           # the last reason a wait was written to the trail for
    loading_since: float = None
    scene_since: float = None
    steps: int = 0
    climbs: int = 0            # changes of level walked on the way, after which the move goes on (_level_checked)
    climb_blocked: bool = False   # a climb walk of this move stopped short (climb_reached)
    hold_walked: bool = False     # this move walked during a hold once (hold_walk_point)
    avoid: bool = False           # this move keeps clear of the mobs and their patrol paths (go())
    mob_spots: list = field(default_factory=list)   # the mobs at the last read (x, y, z)
    mobs_read_at: float = None


@dataclass
class Step:
    kind: str                  # one of the names below
    reason: str = ""
    seconds: float = 0.0
    point: object = None
    count: int = 0
    avoid_doors: bool = False


SKIP, WAIT, BLOCKED, DONE, STEP, WALK, MAP, LAND, WALK_IN, HOP, JUMP, TOO_FAR = (
    "skip", "wait", "blocked", "done", "step", "walk", "map", "land", "walk in", "hop", "jump", "too far")
MOVES = (STEP, WALK, LAND, WALK_IN, HOP, JUMP)   # the steps that move him
TRAVELLED = "the last minute's teleports went far enough"
WALK_ENDED = ("arrived", "interrupted", "scene")   # a walk outcome after which nothing is left to do
PURPOSES = ("move", "door", "landing", "hop over")
SHORT = "short of the target"           # a LAND step's reason: the jump lands short and he walks the rest
LAST_STEPS = "the last steps after landing short"


def plan_hop(here, target, zone_map, most, been=()):
    """The next hop toward target, at most `most` from here, or None: the navigation point
    furthest along the walking route that is in reach, or where the zone has no route there,
    the point nearest the target among those in reach that get hop_progress closer. The route
    goes first: straight-line hops get stuck where a street winds (2026-11-26 Triton Avenue),
    and a point that only looks nearer can be a dead end. In the second soak of PR #41 the
    chain hopped to such a point, the route from there led back through the point before, the
    nearer point drew it out again, and it went back and forth until the client was lost. No
    hop goes within hop_revisit of `been` (where this move has hopped from)."""
    vertices = zone_map.vertices if zone_map else []
    if not vertices:
        return None

    def fresh(point):
        return all(flat(point, old) > limit("hop_revisit") for old in been)

    if zone_map.graph is not None:
        hop = travel.route_hop(zone_map.graph, here, target, most, avoid=lambda v: not fresh(v))
        if hop is not None and flat(here, hop) >= limit("hop_shortest"):
            return _tried_point_near(hop, here, target, zone_map, most, fresh) or hop
    remaining = flat(here, target)
    closer = [v for v in vertices if flat(here, v) <= most and flat(v, target) < remaining - limit("hop_progress")
              and fresh(v)]
    if not closer:
        return None
    hop = min(closer, key=lambda v: flat(v, target))
    return _tried_point_near(hop, here, target, zone_map, most, fresh) or hop


def _tried_point_near(hop, here, target, zone_map, most, fresh):
    """A point he has landed on before, close to the planned hop and no farther from the target:
    hops go to places the game has taken him to (the user, 2026-11-28: hop more precisely)."""
    if not zone_map.landed:
        return None
    left = flat(hop, target)
    tried = [v for v in zone_map.vertices if landed_before(v, zone_map.landed) and flat(v, hop) <= limit("landed_swap")
             and flat(here, v) <= most and flat(v, target) <= left + limit("landed_swap") / 2 and fresh(v)]
    return min(tried, key=lambda v: flat(v, target)) if tried else None


def clear_of(xyz, spots) -> bool:
    """At least refused_clear from every remembered refusal (x, y)."""
    return all(math.hypot(xyz.x - x, xyz.y - y) >= limit("refused_clear") for x, y in spots)


def beside_refusals(target, spots, zone_map):
    """Teleport mode, a target near remembered refusals: the zone's route point nearest to it
    that is clear of them (clear_of), within refused_last_steps and landing_rise of it, or None."""
    best = None
    for v in (zone_map.vertices if zone_map else []):
        away = flat(v, target)
        if away <= limit("refused_last_steps") and abs(v.z - target.z) < limit("landing_rise") and clear_of(v, spots):
            if best is None or away < best[0]:
                best = (away, v)
    return best[1] if best is not None else None


def landed_before(v, landed) -> bool:
    """He has landed within landed_near of v before (the zone's remembered landings)."""
    return any(math.hypot(v.x - x, v.y - y) <= limit("landed_near") for x, y in landed)


def on_his_side(v, here, door) -> bool:
    """v lies on the side of the door he comes from (landing_side), not past it."""
    dx, dy, vx, vy = here.x - door.x, here.y - door.y, v.x - door.x, v.y - door.y
    span, away = math.hypot(dx, dy), math.hypot(vx, vy)
    if span < 1.0 or away < 1.0:
        return True
    return (dx * vx + dy * vy) / (span * away) >= math.cos(math.radians(limit("landing_side")))


def _pick_landing(here, goal, zone_map, nearest, farthest, stop, avoid=(), avoid_farthest=None, strict=False):
    """A walkable point of the zone `nearest` to `farthest` from goal, within landing_rise in
    height, nearest to `stop` away, never past it (nearer to him than goal is), and on his side:
    a point of the walking route there when the zone has one (travel.approach), else one within
    landing_side of the line back to him. A point he has landed on before comes first. With
    `avoid` (remembered refusals, x and y), a point clear of them comes first (clear_of), up to
    avoid_farthest away; with `strict`, only such a point. None when no point fits."""
    vertices = zone_map.vertices if zone_map else []
    landed = zone_map.landed if zone_map else []
    span = flat(here, goal)

    def fits(v, most):
        return (nearest <= flat(v, goal) <= most and abs(v.z - goal.z) < limit("landing_rise")
                and flat(here, v) < span)

    widest = max(farthest, avoid_farthest or 0.0) if avoid else farthest
    route = travel.approach(zone_map.graph, here, goal, widest) if zone_map and zone_map.graph is not None else []
    side = [v for v in vertices if fits(v, widest) and on_his_side(v, here, goal)]
    pools = []
    for candidates in (route, side):
        if avoid:
            pools.append([v for v in candidates if fits(v, widest) and clear_of(v, avoid)])
    for candidates in (() if strict and avoid else (route, side)):
        pools.append([v for v in candidates if fits(v, farthest)])
    for pool in pools:
        if pool:
            return min(pool, key=lambda v: (not landed_before(v, landed), abs(flat(v, goal) - stop)))
    return None


def short_landing(here, target, zone_map, avoid=()):
    """Where a jump onto a target farther than short_from lands instead, before he walks the rest:
    a point short_nearest to short_farthest short of it, never past it and clear of remembered
    refusals (_pick_landing), or None."""
    return _pick_landing(here, target, zone_map, limit("short_nearest"), limit("short_farthest"),
                         limit("short_stop"), avoid=avoid, strict=True)


def landing_point(here, door, zone_map, point=None, avoid=()):
    """Where to land before walking into a door: a walkable point of the zone landing_nearest to
    landing_farthest from it, nearest to door_stop_short away, on his side of it and never past it
    (_pick_landing). Else the point door_stop_short short of the door on the straight line.
    `point` builds a point (wizwalker's XYZ); by default the door's own type. With `avoid`
    (remembered refusals, x and y), a point clear of them comes first, up to refused_last_steps
    from the door."""
    found = _pick_landing(here, door, zone_map, limit("landing_nearest"), limit("landing_farthest"),
                          limit("door_stop_short"), avoid=avoid, avoid_farthest=limit("refused_last_steps"))
    if found is not None:
        return found
    make = point or type(door)
    span = max(flat(here, door), 1.0)
    part = (span - limit("door_stop_short")) / span
    return make(here.x + (door.x - here.x) * part, here.y + (door.y - here.y) * part, door.z)


def same_level(a, b) -> bool:
    """b is within level_change of a in height."""
    return abs(a.z - b.z) <= limit("level_change")


def same_level_hop(here, target, zone_map, most, been=()):
    """The farthest point of the walking route from here toward target that is within `most`
    of here and still on his level (same_level), up to where the route first leaves it; None
    when the route leaves his level straight away, there is no route, or the point gets no
    hop_progress closer."""
    graph = zone_map.graph if zone_map else None
    if graph is None or not graph.v:
        return None
    start, goal = graph.nearest(here, height=True), graph.nearest(target, height=True)
    path = graph.route(start, goal)
    if not path or len(path) < 2:
        return None
    best = None
    for index in path[1:]:
        point = graph.v[index]
        if not same_level(here, point):
            break   # the route changes level here: the rest is walked
        if (flat(here, point) <= most and all(flat(point, old) > limit("hop_revisit") for old in been)
                and flat(point, target) < flat(here, target) - limit("hop_progress")):
            best = point
    if best is not None and flat(here, best) < limit("hop_shortest"):
        return None
    return best


def _hop_walked(step, facts, target, purpose, attempt):
    """`step`, unless it is a hop toward a target within walk_last outside buildings: then a walk
    along the route (and the move ends once walked), or the hop when walking cannot start."""
    if (step.kind != HOP or purpose != "move" or facts.indoors or flat(facts.here, target) > limit("walk_last")):
        return step
    if attempt.walk in WALK_ENDED:
        return Step(DONE, "walked")
    if attempt.walk is None and not facts.walking:
        return Step(WALK, "the last stretch is walked, not hopped", avoid_doors=True)
    return step


def as_danger(mobs):
    """A patrols.Danger from mob spots (x, y, z), or `mobs` itself when it is one already."""
    if isinstance(mobs, patrols.Danger):
        return mobs
    return patrols.Danger([(m[0], m[1]) for m in (mobs or ())])


def _xy(point):
    return (point.x, point.y)


def route_extra(danger):
    """Graph.route's extra cost that steers a walk around `danger`: a link from a to b whose end
    or middle comes nearer than mob_clear to it costs route_mob_cost times the shortfall. None
    when there is nothing to steer around."""
    danger = as_danger(danger)
    if not danger:
        return None
    clear, times, kept = limit("mob_clear"), limit("route_mob_cost"), {}

    def shortfall(x, y):
        key = (round(x / 50), round(y / 50))
        if key not in kept:
            kept[key] = max(0.0, clear - danger.clearance((x, y), clear))
        return kept[key]

    def extra(a, b):
        return times * max(shortfall(b.x, b.y), shortfall((a.x + b.x) / 2, (a.y + b.y) / 2))

    return extra


def crosses_patrols(start, points, mobs, first=None):
    """How near a walk from `start` along `points` comes to the mobs and their patrol paths, when
    nearer than mob_clear (the walk is not to be made), else None. `mobs` are spots (x, y, z) or a
    patrols.Danger. The first walk_leave units from where he stands do not count. With `first`,
    only the way from `first` along `points` is looked at (a part of a longer walk from start)."""
    danger = as_danger(mobs)
    if not danger:
        return None
    clear_by, leave = limit("mob_clear"), limit("walk_leave")
    last = first if first is not None else start
    for point in points:
        for xy in [_xy(last)] + patrols._along(_xy(last), _xy(point), 200.0):
            if math.hypot(xy[0] - start.x, xy[1] - start.y) <= leave:
                continue
            room = danger.clearance(xy, clear_by)
            if room <= clear_by:
                return room
        last = point
    return None


def clear_landing(here, point, target, zone_map, mobs, same_floor, move=None, mobs_now=None):
    """`point`, or the walkable point nearest it that is clear of the mobs (see landing_mob_clear);
    `point` itself when none fits. `mobs` are their spots (x, y, z) or a patrols.Danger with their
    patrol paths; `mobs_now` (a Danger of where they stand and head now) is the fallback when no
    spot clears the paths. `same_floor(v)` says whether v is on the level the landing must stay on."""
    return landing_off_mobs(here, point, target, zone_map, mobs, same_floor, move, mobs_now)[0]


def landing_off_mobs(here, point, target, zone_map, mobs, same_floor, move=None, mobs_now=None):
    """(the landing, how it was picked, its clearance from the mobs, now and with their paths).
    How: "clear" (the planned spot is), "moved" (to a clear one), "clear of the mobs now" (no spot
    clears every path; this one clears where the mobs are and head now), "nearest is best" (none
    clears even that; the least near is the planned spot or one well clearer)."""
    danger = as_danger(mobs)
    now = as_danger(mobs_now) if mobs_now is not None else danger
    need = limit("landing_mob_clear")
    cap = need * 2

    def room(v, d):
        return d.clearance(_xy(v), cap)

    planned = room(point, danger)
    if not danger or planned > need:
        return point, "clear", room(point, now), planned
    move = limit("landing_mob_move") if move is None else move
    left = flat(here, target)
    candidates = [v for v in (zone_map.vertices if zone_map else [])
                  if flat(v, point) <= move and same_floor(v)
                  and flat(here, v) <= flat(here, point) + limit("hop_shortest")
                  and flat(v, target) <= flat(point, target) + move
                  and flat(v, target) < left - limit("hop_shortest")]
    clear = [v for v in candidates if room(v, danger) > need]
    if clear:
        best = min(clear, key=lambda v: flat(v, point))
        return best, "moved", room(best, now), room(best, danger)
    clear_now = [v for v in candidates if room(v, now) > need]
    if room(point, now) > need:
        return point, "clear of the mobs now", room(point, now), planned
    if clear_now:
        best = min(clear_now, key=lambda v: flat(v, point))
        return best, "clear of the mobs now", room(best, now), room(best, danger)
    roomiest = max(candidates, key=lambda v: room(v, now), default=None)
    if roomiest is not None and room(roomiest, now) >= room(point, now) + 300:
        return roomiest, "nearest is best", room(roomiest, now), room(roomiest, danger)
    return point, "nearest is best", room(point, now), planned


def hold_walk_point(here, target, zone_map, seconds, mobs):
    """Where to walk while a hold of `seconds` runs: the farthest point of the walking route
    toward target that he reaches in that time (hold_walk_speed) without leaving his level,
    the route steered around the mobs and their patrol paths (route_extra), and the way never
    within mob_clear of them past its first walk_leave units (crosses_patrols); else None.
    `mobs` are spots (x, y, z) or a patrols.Danger."""
    graph = zone_map.graph if zone_map else None
    if graph is None or not graph.v or seconds < limit("hold_walk_from"):
        return None
    danger = as_danger(mobs)
    clear_by = limit("mob_clear")
    start, goal = graph.nearest(here, height=True), graph.nearest(target, height=True)
    path = graph.route(start, goal, route_extra(danger))
    if not path or len(path) < 2:
        return None
    budget = seconds * limit("hold_walk_speed")
    walked, last, best = 0.0, here, None

    def clear(a, b):
        return crosses_patrols(here, [b], danger, first=a) is None

    for index in path[1:]:
        point = graph.v[index]
        walked += flat(last, point)
        if walked > budget or not same_level(here, point) or not clear(last, point):
            break
        if flat(point, target) < flat(here, target) and danger.clearance(_xy(point), clear_by) > clear_by:
            best = point   # a walk ends clear of them, or is not made
        last = point
    if best is None or flat(here, best) < limit("walk_from"):
        return None
    return best


def climb_jump_point(here, target, zone_map, blocked=lambda point: False):
    """The farthest point of the walking route toward target within climb_jump of here, flat,
    and climb_jump_rise in height, not one that failed lately; None when there is none."""
    graph = zone_map.graph if zone_map else None
    if graph is None or not graph.v:
        return None
    start, goal = graph.nearest(here, height=True), graph.nearest(target, height=True)
    path = graph.route(start, goal)
    best = None
    for index in path or []:
        point = graph.v[index]
        if flat(here, point) > limit("climb_jump"):
            break
        if (abs(point.z - here.z) <= limit("climb_jump_rise") and flat(point, target) < flat(here, target)
                and flat(here, point) > limit("short_step") / 2 and not blocked(point)):
            best = point
    return best


def climb_end(here, target, zone_map, blocked=lambda point: False):
    """Where a walk up (or down) a change of level ends: the first point of the walking route
    toward target past the point where it leaves his level, once the route stays level again
    for a stretch, at most climb_walk along the route; the target itself when it is that near.
    None when there is no route."""
    graph = zone_map.graph if zone_map else None
    if graph is None or not graph.v:
        return None
    start, goal = graph.nearest(here, height=True), graph.nearest(target, height=True)
    path = graph.route(start, goal)
    if not path:
        return None
    walked, last, left_level, end = 0.0, here, False, None
    for index in path:
        point = graph.v[index]
        walked += flat(last, point)
        if walked > limit("climb_walk"):
            break
        if blocked(point):
            break   # walking there was blocked lately: no further
        if not same_level(here, point):
            left_level = True
        elif left_level:
            end = point
            break
        if left_level:
            end = point
        last = point
    if end is None or flat(end, target) <= limit("hop_shortest"):
        return target
    return end


def _level_checked(step, facts, target, purpose, attempt, mode="jump", ledger=None, now=0.0):
    """`step`, unless it teleports him onto another level (level_change): a jump or landing
    longer than level_near, or any hop on the way. Then a hop to the farthest route point on his
    level (same_level_hop), no longer than a jump (or a hop in Short hops mode) may be; else a
    walk up the change of level only (climb_end), after which the move goes on; else the end of
    the move when walking went as far as it goes."""
    if step.kind not in (HOP, JUMP, LAND) or step.point is None or purpose not in ("move", "door"):
        return step
    here = facts.here
    if same_level(here, step.point) or (step.kind != HOP and flat(here, step.point) <= limit("level_near")):
        return step
    if attempt.zone_map is None:
        return Step(MAP)
    most = ledger.jump_reach_in(facts.zone, now) if (ledger is not None and mode == "jump") else limit("hop_reach")
    reach = min(max(flat(here, step.point), limit("hop_shortest")), most)
    hop = same_level_hop(here, target, attempt.zone_map, reach, attempt.been + [here])
    rise = round(step.point.z - here.z)
    if hop is not None and flat(here, hop) < limit("level_near") and not attempt.climb_blocked:
        # A short way along his level where the route then climbs: walked with the climb, not
        # jumped (2026-11-29 05:14Z: jumps of 500 units every 8 to 22 s up the Chamber's ramp).
        hop = None
    if hop is not None and not facts.indoors:
        why = f"on his own level ({rise:+d} at the {step.kind} point)"
        if mode == "jump" and ledger is not None:
            # Teleport mode makes one jump per move, never a chain (2026-11-29 04:18Z: five
            # same-level hops 6 s apart): the jump on his level ends the move, under the holds
            # a jump of its length has.
            length = flat(here, hop)
            long_wait = ledger.long_jump_left(now)
            if length > limit("hop_reach") and long_wait > 0:
                return Step(WAIT, "a long jump was made only now", long_wait)
            if length > ledger.travel_room(now):
                return Step(WAIT, TRAVELLED, ledger.travel_wait(now, length))
            return Step(JUMP, why, point=hop)
        attempt.been.append(here)
        return Step(HOP, why, point=hop)
    def failed_lately(point):
        return ledger is not None and ledger.failures_at(point, now) > 0

    if attempt.climb_blocked:
        up = climb_jump_point(here, target, attempt.zone_map, failed_lately)
        if up is not None:
            return Step(JUMP, "a short jump up the climb (walking was blocked)", point=up)
        return Step(DONE, "the climb is blocked here")
    if attempt.walk in WALK_ENDED:
        return Step(DONE, "walked")
    if attempt.walk is None and not facts.walking and attempt.climbs < limit("climbs_most"):
        end = climb_end(here, target, attempt.zone_map, failed_lately) or target
        if end is not target and failed_lately(end):
            end = target
        return Step(WALK, f"a change of level ({rise:+d}) is walked", point=None if end is target else end,
                    avoid_doors=purpose != "door")
    return Step(DONE, "walked as far as walking goes")


def choose(facts, target, purpose, mode, ledger, now, attempt) -> Step:
    """The next step of a move to `target`; nothing that moves him in the first seconds after a
    refused or pulled-back jump (refusal_settle).

    purpose: "move" (an ordinary call), "door" (land short of a zone door and walk in), and
    "landing" or "hop over" (a teleport the engine wants made as one: never walked straight
    or in walk mode, though the cool-down and refused places still apply)."""
    step = _level_checked(_choose(facts, target, purpose, mode, ledger, now, attempt), facts, target, purpose, attempt,
                          mode, ledger, now)
    step = _hop_walked(step, facts, target, purpose, attempt)
    settle = ledger.settle_left(now)
    if step.kind in MOVES and settle > 0:
        return Step(WAIT, f"settling: {ledger.cool_why or 'a jump was refused'}", settle)
    return step


def _choose(facts, target, purpose, mode, ledger, now, attempt) -> Step:
    """choose(), before the settle after a refusal."""
    here = facts.here
    distance = flat(here, target)
    rise = abs(here.z - target.z)
    lift = distance <= limit("walk_from")   # a lift or a step onto an NPC: nothing to walk
    if facts.duel:
        return Step(SKIP, "in a duel")
    if facts.loading:
        attempt.loading_since = now if attempt.loading_since is None else attempt.loading_since
        if now - attempt.loading_since >= limit("loading_wait"):
            return Step(SKIP, "still loading")
        return Step(WAIT, "a loading screen", 0.25)
    attempt.loading_since = None
    if attempt.zone is not None and facts.zone != attempt.zone:
        return Step(DONE, "a door took him to another zone")
    # A point of another zone (off_graph): not jumped to, in any mode.
    if purpose in ("move", "hop over") and facts.target_off_graph > limit("off_graph"):
        return Step(SKIP, "the target is not on this zone's map", limit("blocked_pause"))

    # Landed short of the target (_final_jump): walk the rest.
    if purpose == "move" and attempt.short:
        if attempt.landed != "landed":
            return Step(DONE, attempt.landed)
        if attempt.walk in WALK_ENDED:
            return Step(DONE, "walked")
        if attempt.walk is None and not facts.walking:
            return Step(WALK, LAST_STEPS, avoid_doors=True)
        return Step(DONE, "walked as far as walking goes")

    # A zone door: once landed short of it, or when it is that close already, walk in.
    if purpose == "door":
        failures = ledger.failures_at(target, now)
        if failures >= limit("target_failures"):
            return Step(BLOCKED, "the door kept him out", limit("door_blocked_pause"), count=failures)
        if attempt.landed is not None and attempt.landed != "landed":
            return Step(DONE, attempt.landed)
        if attempt.landed == "landed" or distance <= limit("door_stop_short") + limit("door_jump_margin"):
            # Walking into a door is a zone change: not in a zone's first zone_settle seconds
            # (the landing may have been walked, sooner than the 20 s a jump waits).
            settle = ledger.zone_settle_left(now)
            return Step(WAIT, "the zone was entered only now", settle) if settle > 0 else Step(WALK_IN)

    # A short level move, or one inside a room, is walked straight, in every mode.
    if purpose == "move" and attempt.step is None:
        if distance < limit("short_step") and rise < limit("short_step_rise"):
            return Step(STEP, "short step")
        if facts.indoors and distance < limit("indoor_step") and rise < limit("indoor_step_rise"):
            return Step(STEP, "indoors")

    # Just after a refused or pulled-back jump: walk, or wait until the cool-down is over.
    # Teleport mode waits, then jumps (the user, 2026-11-28: no walking unless necessary).
    cooling = ledger.cooling(now)
    if cooling > 0:
        if attempt.walk in WALK_ENDED:
            return Step(DONE, "walked")
        if ((mode != "jump" or ledger.walk_needed(facts.zone, now)) and attempt.walk is None and not lift
                and not facts.indoors and not facts.walking):
            return Step(WALK, "cool-down", avoid_doors=True)
        return Step(WAIT, ledger.cool_why or "cool-down", cooling)

    # Walk mode: on foot along the zone's paths; what walking cannot reach goes by teleport.
    if mode == "walk" and purpose == "move":
        if attempt.walk is None and not lift and not facts.indoors and not facts.walking:
            return Step(WALK, "walk mode")
        if attempt.walk_reason == "walk mode" and attempt.walk in WALK_ENDED:
            return Step(DONE, "walked")

    # Near places where the game refused jumps before: walk around them, never jump there.
    # Not indoors: a room is smaller than refused_near and has no paths to walk, so remembered
    # refusals there stopped every move. On 2026-11-27 (08:11-10:22Z) twelve refusals left at the
    # dorm's door from the night before turned each try to leave into a walk that could not start
    # ("off the graph"), and he stayed home for two hours. Indoors a move teleports, under the
    # cool-down and the other rules.
    near_refusals = (facts.refusals_near >= limit("refusals_before_walking") and distance > limit("refused_walk_from")
                     and not facts.indoors)
    if near_refusals and mode == "jump":
        # Teleport mode jumps beside them and walks only the last steps (refused_last_steps);
        # a door's landing keeps clear of them (below). A target clear of them, or one with no
        # clear point near it, is jumped to by the rules.
        if purpose == "move" and not clear_of(target, facts.refused_spots):
            if attempt.landed is not None:
                if attempt.landed != "landed":
                    return Step(DONE, attempt.landed)
                if attempt.walk in WALK_ENDED:
                    return Step(DONE, "walked")
                if attempt.walk is None and not facts.walking:
                    return Step(WALK, "the last steps, beside where the game refused a jump", avoid_doors=True)
                return Step(DONE, "walked as far as walking goes")
            if attempt.zone_map is None:
                return Step(MAP)
            beside = beside_refusals(target, facts.refused_spots, attempt.zone_map)
            if beside is not None:
                return Step(LAND, "the game refused a jump near here before", point=beside)
    elif near_refusals:
        if attempt.walk is None:
            return Step(WALK, "the game refused a jump near here before", avoid_doors=True)
        if attempt.walk != "door in the way":
            return Step(DONE, "walked as far as walking goes")
        # Walking would change zones on the way: teleport after all.

    # A zone door farther away: land short of it first (then walk in, above).
    if purpose == "door":
        if attempt.zone_map is None:
            return Step(MAP)
        return Step(LAND, point=landing_point(here, target, attempt.zone_map,
                                              avoid=facts.refused_spots if mode == "jump" and near_refusals else ()))

    # A teleport.
    if attempt.walk in WALK_ENDED:
        return Step(DONE, "walked")
    failures = ledger.failures_at(target, now)
    if failures >= limit("target_failures"):
        return Step(BLOCKED, "refused there lately", limit("blocked_pause"), count=failures)
    seconds, why = ledger.wait_before_teleport(now)
    if seconds > limit("travel_walk") and not lift and mode != "jump":
        # Short hops: a long hold (the zone clock, the gap after a long jump, the budget) is
        # walked. Teleport mode waits it out and jumps: walking took him past mobs and into
        # fights a jump would have skipped (the user, 2026-11-28).
        return _walk_or_wait(facts, purpose, attempt, seconds, why)
    if facts.scene:
        attempt.scene_since = now if attempt.scene_since is None else attempt.scene_since
        if now - attempt.scene_since >= limit("scene_wait"):
            return Step(SKIP, f"{facts.scene} still playing")
        if seconds < 0.25:
            seconds, why = 0.25, f"{facts.scene} playing"
    elif facts.scene_quiet < limit("scene_quiet") and limit("scene_quiet") - facts.scene_quiet > seconds:
        seconds, why = limit("scene_quiet") - facts.scene_quiet, "a scene ended only now"
    if facts.duel_quiet < limit("duel_quiet") and limit("duel_quiet") - facts.duel_quiet > seconds:
        seconds, why = limit("duel_quiet") - facts.duel_quiet, "a duel ended only now"
    if seconds > 0:
        return Step(WAIT, why, seconds)
    if mode == "jump":
        return _one_jump(facts, target, purpose, ledger, now, attempt)
    # One long jump a minute: until then a move goes in short hops.
    single, final = reach(mode), final_reach(mode)
    long_wait = ledger.long_jump_left(now)
    room = ledger.travel_room(now)
    if long_wait > 0 or distance > room:
        single, final = min(single, limit("hop_reach")), min(final, limit("hop_reach"))
    if distance > single and attempt.hops < limit("chain_most") and not attempt.hop_off and not attempt.no_hop:
        if attempt.zone_map is None:
            return Step(MAP)
        if attempt.assessed != attempt.hops:
            attempt.assessed = attempt.hops
            if distance < attempt.best_left - limit("hop_progress"):
                attempt.best_left, attempt.since_best = distance, 0
            else:
                attempt.since_best += 1
        hop = None
        if attempt.since_best < limit("chain_stall"):
            hop = plan_hop(here, target, attempt.zone_map, limit("hop_reach"), attempt.been + [here])
        if hop is not None:
            if flat(here, hop) > room:
                return _walk_or_wait(facts, purpose, attempt, ledger.travel_wait(now, flat(here, hop)), TRAVELLED)
            attempt.been.append(here)
            return Step(HOP, point=hop)
        attempt.no_hop = True
    if distance > final:
        # What hops cannot get closer is walked along the zone's paths, as walk mode does it.
        if attempt.walk in WALK_ENDED:
            return Step(DONE, "walked")
        if (attempt.walk is None and purpose in ("move", "landing") and not lift and not facts.indoors
                and not facts.walking):
            return Step(WALK, "the hops got no closer" if attempt.hops else "no hop gets closer", avoid_doors=True)
        if long_wait > 0 and distance <= final_reach(mode):
            return Step(WAIT, "a long jump was made only now", long_wait)
        if distance > room and distance <= final_reach(mode):
            return Step(WAIT, TRAVELLED, ledger.travel_wait(now, distance))
        return Step(TOO_FAR, f"{round(distance)} units, more than {round(final)}")
    if distance > room:
        return _walk_or_wait(facts, purpose, attempt, ledger.travel_wait(now, distance), TRAVELLED)
    return _final_jump(facts, target, purpose, mode, attempt)


def _final_jump(facts, target, purpose, mode, attempt):
    """The jump that ends a move. Farther than short_from it lands short of the target, on his
    side and never past it (short_landing), and he walks the rest; nearer, or where no such point
    exists, it aims at the target itself. The user, 2026-11-28: "it should never overshoot" "if
    anything undershoot and walk is a better idea" "but overshooting is a no no" "in most cases"."""
    if (purpose == "move" and mode != "walk" and attempt.walk is None and not facts.indoors
            and flat(facts.here, target) > limit("short_from")):
        if attempt.zone_map is None:
            return Step(MAP)
        point = short_landing(facts.here, target, attempt.zone_map, avoid=facts.refused_spots)
        if point is not None:
            return Step(LAND, SHORT, point=point)
    return Step(JUMP, point=target)


def _one_jump(facts, target, purpose, ledger, now, attempt):
    """Teleport mode, once no rule holds a teleport: one jump onto the target, never a chain of
    short hops (chains lost the client at their 3rd to 5th hop, 2026-11-27). A jump over
    hop_reach in the long-jump minute, or one the travel budget cannot take, waits for it. A
    target beyond jump_reach is reached by a jump to the farthest point of the walking route
    within it, and after the long-jump minute the jump onto the target."""
    here = facts.here
    if attempt.hop_off:
        return Step(DONE, "the jump on the way did not land")
    point, kind = target, JUMP
    reach = ledger.jump_reach_in(facts.zone, now)   # shorter after pull-backs in this zone
    if flat(here, target) > reach:
        if attempt.zone_map is None:
            return Step(MAP)
        point, kind = plan_hop(here, target, attempt.zone_map, reach, attempt.been + [here]), HOP
        failures = ledger.failures_at(point, now) if point is not None else 0
        if failures:
            # The same point on the way did not take him lately: not again (2026-11-26 10:56Z,
            # the same hop refused six times in 25 s, and the client was lost).
            return Step(BLOCKED, "the jump on the way failed there lately", limit("blocked_pause"), count=failures)
        if point is None:
            if attempt.walk in WALK_ENDED:
                return Step(DONE, "walked")
            if attempt.walk is None and purpose in ("move", "landing") and not facts.indoors and not facts.walking:
                return Step(WALK, "no jump gets closer", avoid_doors=True)
            return Step(TOO_FAR, f"{round(flat(here, target))} units, more than {round(reach)}")
    length = flat(here, point)
    long_wait = ledger.long_jump_left(now)
    if length > limit("hop_reach") and long_wait > 0:
        return Step(WAIT, "a long jump was made only now", long_wait)
    if length > ledger.travel_room(now):
        return Step(WAIT, TRAVELLED, ledger.travel_wait(now, length))
    if kind == HOP:
        attempt.been.append(here)
        return Step(HOP, point=point)
    return _final_jump(facts, target, purpose, "jump", attempt)


def _walk_or_wait(facts, purpose, attempt, seconds, why):
    """A rule holds the next teleport for `seconds` (`why`): walk on meanwhile where a walk
    along the zone's paths can go, else wait."""
    if (seconds > limit("travel_walk") and attempt.walk is None and purpose in ("move", "landing")
            and not facts.indoors and not facts.walking):
        return Step(WALK, why, avoid_doors=True)
    return Step(WAIT, why, seconds)


def unread(xyz) -> bool:
    """A position that was never read: the map's origin (limit "unread_target")."""
    most = limit("unread_target")
    return abs(xyz.x) < most and abs(xyz.y) < most and abs(xyz.z) < most


def _short(xyz):
    return f"({xyz.x:.0f},{xyz.y:.0f},{xyz.z:.0f})"


async def go(hands, target, yaw=None, purpose="move", mode=None, ledger=None, kwargs=None):
    """Make one move under the rules, through `hands`. Returns what was done: "jumped",
    "refused" (the jump was made and the game did not take it), "walked", "walked in", "skipped",
    "blocked", "too far" or "done".

    `hands` provides: now(), sleep(seconds), trail(kind, **data), read() -> Facts or None,
    zone_map() -> ZoneMap, step(xyz) -> arrived, walk(xyz, avoid_doors) -> outcome,
    walk_in(xyz) -> "in" | "kept out" | "scene" | "failed", ground(xyz), jump(xyz, yaw, kwargs),
    refused_spot(zone, xyz) (remember a place the game refused), point(x, y, z)."""
    ledger = LEDGER if ledger is None else ledger
    kwargs = kwargs or {}
    if unread(target):
        hands.trail("teleport_skipped", reason="the target is the map's origin: a position that was never read", to=_short(target))
        await hands.sleep(1.0)   # callers loop on this; do not let them spin
        return "skipped"
    facts = await hands.read(target)
    if facts is None:
        hands.trail("teleport_skipped", reason="where he stands could not be read", to=_short(target))
        await hands.sleep(1.0)   # callers loop on this; do not let them spin
        return "skipped"
    hands.trail("teleport", zone=facts.zone, start=_short(facts.here), to=_short(target),
                distance=round(flat(facts.here, target)), purpose=purpose)
    if purpose == "move" and facts.door_at_target and (travel.mode() if mode is None else mode) != "walk":
        # A jump onto a zone door changes zones mid-teleport. Questing aims at the door when its
        # quest is in the next zone: in the soak of PR #41 (2026-11-26) three of the six losses
        # came after runs of such jumps, one zone every 24 s (17:26Z, 17:34Z, 17:42Z), and the
        # jumps refused just before two of them were aimed at doors. Land short and walk in.
        purpose = "door"
        hands.trail("teleport_to_door", to=_short(target))
    ledger.see_zone(facts.zone, hands.now(), facts.loading_ended)
    _judge_last_jump(hands, ledger, facts)
    attempt = Attempt(zone=facts.zone)
    attempt.avoid = purpose == "move" and hasattr(hands, "mobs") and getattr(hands, "avoiding", lambda zone: True)(facts.zone)
    result = "done"
    while True:
        attempt.steps += 1
        now = hands.now()
        if attempt.avoid:
            await _read_mobs(hands, attempt, now)   # each read adds to the patrol paths (patrols.py)
        # The travel mode is read at every step: the user can switch it in the app mid-move.
        how = travel.mode() if mode is None else mode
        step = Step(SKIP, "too many steps") if attempt.steps > 600 else choose(facts, target, purpose, how, ledger, now, attempt)
        if (step.kind == WAIT and how == "jump" and attempt.avoid and step.seconds >= limit("hold_walk_from")
                and not facts.indoors and not facts.walking and not attempt.hold_walked):
            attempt.hold_walked = True   # once a move: the next look comes after the walk
            if attempt.zone_map is None:
                attempt.zone_map = await hands.zone_map() or ZoneMap()
            danger = _danger(hands, attempt, facts.zone, target)
            point = hold_walk_point(facts.here, target, attempt.zone_map, step.seconds, danger)
            if point is not None:
                hands.trail("walked_while_holding", reason=step.reason, seconds=round(step.seconds, 1),
                            to=_short(point), length=round(flat(facts.here, point)), left=round(flat(point, target)),
                            mob_points=len(danger))
                await _walk(hands, point, True, danger)
                fresh = await hands.read(target)
                if fresh is None:
                    return result
                facts = fresh
                continue
        if step.kind == WAIT:
            seconds = max(0.25, step.seconds)
            if attempt.waited >= limit("request_wait_most"):
                step = Step(SKIP, f"waited {round(attempt.waited)} s ({step.reason})")
            else:
                if attempt.held != step.reason:
                    attempt.held = step.reason
                    hands.trail("teleport_held", reason=step.reason, seconds=round(step.seconds, 1), to=_short(target))
                pause = min(seconds, 1.0)
                await hands.sleep(pause)
                attempt.waited += pause
        if step.kind == SKIP:
            hands.trail("teleport_skipped", reason=step.reason, to=_short(target))
            if step.seconds > 0:
                await hands.sleep(step.seconds)   # a caller that asks again at once does not spin
            return "skipped"
        if step.kind == BLOCKED:
            hands.trail("door_blocked" if purpose == "door" else "teleport_blocked", to=_short(target), failures=step.count)
            await hands.sleep(step.seconds)
            return "blocked"
        if step.kind == DONE:
            return result if result != "done" else ("walked" if attempt.walk in WALK_ENDED else "done")
        if step.kind == TOO_FAR:
            # The server undoes a jump this long, and the caller retrying it is how the client
            # froze (2026-11-24, 36,000 units in Triton Avenue, three times in a row).
            hands.trail("teleport_too_far", distance=round(flat(facts.here, target)), to=_short(target))
            ledger.failed(target, now)
            hands.refused_spot(attempt.zone, target)   # the next try near here walks
            return "too far"
        if step.kind == MAP:
            attempt.zone_map = await hands.zone_map() or ZoneMap()
        elif step.kind == STEP:
            hands.trail("short_step_walked", distance=round(flat(facts.here, target)), why=step.reason)
            attempt.step = bool(await hands.step(target))
            if attempt.step:
                return "walked"
        elif step.kind == WALK:
            if step.reason.startswith("the game refused"):
                hands.trail("teleport_avoided", reason=step.reason, to=_short(target))
            elif step.reason == "cool-down":
                hands.trail("teleport_avoided", reason=ledger.cool_why or "cool-down", to=_short(target),
                            seconds=round(ledger.cooling(now), 1))
            elif step.reason == LAST_STEPS:
                hands.trail("short_walked", left=round(flat(facts.here, target)), to=_short(target))
            elif step.reason != "walk mode":   # walked instead of hops, a jump or a hold
                hands.trail("hops_walked", reason=step.reason, hops=attempt.hops, left=round(flat(facts.here, target)),
                            to=_short(target))
            attempt.walk_reason = step.reason
            if step.point is not None:
                # Up a change of level only (climb_end); then the move goes on by the rules.
                attempt.climbs += 1
                outcome = await _walk(hands, step.point, step.avoid_doors, _danger(hands, attempt, facts.zone, target))
                fresh = await hands.read(target)
                if fresh is None:
                    return result
                short = flat(fresh.here, step.point) > limit("climb_reached") or not same_level(fresh.here, step.point)
                if outcome == "arrived" and short:
                    outcome = "blocked"
                    hands.trail("climb_blocked", at=_short(fresh.here), to=_short(step.point),
                                left=round(flat(fresh.here, step.point)))
                if outcome != "arrived":
                    ledger.failed(step.point, hands.now())
                    attempt.climb_blocked = True
                attempt.walk = None
                facts = fresh
                continue
            attempt.walk = await _walk(hands, target, step.avoid_doors, _danger(hands, attempt, facts.zone, target))
            if attempt.walk in WALK_ENDED and not attempt.short:
                result = "walked"
        elif step.kind == LAND:
            if step.reason == SHORT and attempt.avoid:
                step = await _off_mobs(hands, facts, step, target, attempt)
                if step is None:
                    return "skipped"
            if step.reason == SHORT:   # short of the target, then the rest on foot (_final_jump)
                attempt.short = True
                hands.trail("teleport_short", to=_short(target), at=_short(step.point),
                            length=round(flat(facts.here, step.point)), left=round(flat(step.point, target)))
            elif step.reason:   # Teleport mode, beside remembered refusals: a jump there, then the last steps
                hands.trail("teleport_beside", reason=step.reason, to=_short(target), at=_short(step.point),
                            left=round(flat(step.point, target)))
            skipped = "walk_in_skipped" if purpose == "door" else ("short_skipped" if attempt.short else "beside_skipped")
            attempt.landed = await _land(hands, ledger, step.point, target, mode, kwargs, skipped=skipped)
            if attempt.short and attempt.landed in ("landed", "refused"):
                result = "jumped" if attempt.landed == "landed" else "refused"   # the move's jump, then the rest walked
        elif step.kind == WALK_IN:
            outcome = await hands.walk_in(target)
            if outcome == "kept out":
                ledger.failed(target, hands.now())   # two of these leave the door alone for a while
            return "walked in"
        elif step.kind in (HOP, JUMP):
            if (step.kind == HOP or step.reason) and attempt.avoid:
                step = await _off_mobs(hands, facts, step, target, attempt)
                if step is None:
                    return "skipped"
            if step.kind == HOP or (step.kind == JUMP and step.reason):
                hands.trail("hop" if step.kind == HOP else "jump_on_his_level", to=_short(step.point),
                            length=round(flat(facts.here, step.point)), left=round(flat(step.point, target)),
                            **({"why": step.reason} if step.reason else {}))
            outcome = await _teleport(hands, ledger, facts, step.point, yaw if step.kind == JUMP else None, kwargs, step.kind)
            if step.kind == JUMP:
                if outcome == "refused":
                    hands.trail("teleport_outcome", outcome="refused", to=_short(step.point))
                    return "refused"
                return "jumped"
            attempt.hops += 1
            if outcome != "refused":
                await hands.sleep(ledger.gap_after(flat(facts.here, step.point), hop=True))
        fresh = await hands.read(target)
        if fresh is None:
            return result
        if step.kind == HOP:
            if fresh.duel or fresh.loading or fresh.zone != attempt.zone:
                return "jumped"   # a duel or a door took over; the caller looks again afterwards
            if outcome != "refused":
                outcome = _hop_outcome(ledger, facts.here, step.point, fresh.here, hands.now())
                hands.trail("teleport_outcome", outcome=outcome, to=_short(step.point))
            if outcome != "landed":
                _hop_missed(hands, attempt, step.point, target, outcome)
            else:
                _note_landed(hands, attempt.zone, step.point)
        facts = fresh
        ledger.see_zone(facts.zone, hands.now(), facts.loading_ended)


async def _read_mobs(hands, attempt, now, force=False):
    """The zone's mobs (x, y, z), read at most every patrol_sample seconds during a move."""
    if force or attempt.mobs_read_at is None or now - attempt.mobs_read_at >= limit("patrol_sample"):
        attempt.mob_spots = list(await hands.mobs() or [])
        attempt.mobs_read_at = hands.now()
    return attempt.mob_spots


def _danger(hands, attempt, zone, target, paths=True, moving=False):
    """What this move keeps clear of, a patrols.Danger: the mobs where they stand and head, with
    `paths` their patrol paths, with `moving` only the ones that walk. None when the move avoids
    no mobs (a dungeon, a "Defeat" step: hands.danger says so)."""
    if not attempt.avoid:
        return None
    if hasattr(hands, "danger"):
        return hands.danger(zone, target, paths=paths, moving=moving)
    spare = limit("target_mob_room")
    return patrols.Danger([(m[0], m[1]) for m in attempt.mob_spots
                           if not moving and math.hypot(m[0] - target.x, m[1] - target.y) > spare])


async def _walk(hands, point, avoid_doors, danger):
    """hands.walk, steered around `danger` when there is some (route_extra, the patrol look)."""
    if danger is None:
        return await hands.walk(point, avoid_doors)
    return await hands.walk(point, avoid_doors, avoid=danger)


def _room(value):
    return None if value == math.inf else round(value)


async def _off_mobs(hands, facts, step, target, attempt):
    """`step` with its spot moved off the mobs and their patrol paths (landing_off_mobs). When no
    spot clears even where the mobs stand and head now and a walking one is near it, he first
    waits (patrol_wait_most at most, reading them again) for it to move off. A trail line when
    the spot moved or he waited; None when a duel or a loading screen came meanwhile."""
    zone_map = attempt.zone_map
    danger = _danger(hands, attempt, facts.zone, target)
    if zone_map is None or danger is None:
        return step
    here = facts.here
    if step.kind == LAND:
        move = limit("landing_mob_move")

        def same_floor(v):
            return abs(v.z - step.point.z) < limit("landing_rise")
    else:
        move = limit("hop_mob_move")

        def same_floor(v):
            return same_level(here, v)
    waited, need = 0.0, limit("landing_mob_clear")
    while True:
        now_danger = _danger(hands, attempt, facts.zone, target, paths=False)
        point, how, room_now, room_paths = landing_off_mobs(here, step.point, target, zone_map, danger, same_floor,
                                                            move, now_danger)
        walkers = _danger(hands, attempt, facts.zone, target, paths=False, moving=True)
        if (how != "nearest is best" or waited >= limit("patrol_wait_most") or not walkers
                or walkers.clearance(_xy(point), need) > need):
            break
        if not waited:
            hands.trail("landing_waits_for_mobs", at=_short(point), mob=_room(room_now))
        await hands.sleep(2.0)
        waited += 2.0
        fresh = await hands.read(target)
        if fresh is None or fresh.duel or fresh.loading or fresh.zone != attempt.zone:
            hands.trail("teleport_skipped", reason="a duel or a loading screen came while the landing waited",
                        to=_short(target))
            return None
        await _read_mobs(hands, attempt, hands.now(), force=True)
        danger = _danger(hands, attempt, facts.zone, target)
    if how == "clear" and not waited:
        return step
    hands.trail("landing_off_mobs", how=how, was=_short(step.point), to=_short(point),
                moved=round(flat(point, step.point)), mob=_room(room_now), path=_room(room_paths), waited=round(waited, 1))
    return Step(step.kind, step.reason, step.seconds, point, step.count, step.avoid_doors)


def _hop_missed(hands, attempt, hop, target, outcome):
    """A hop of the chain did not land: the chain ends (do not keep hopping from a position
    that is not where it should be), and the hop and the goal are remembered as refused, so
    the next try near either walks. On 2026-11-26 (10:56Z, Unicorn Way) the same 4,800-unit hop
    toward a goal 16,000 units off was refused six times in 25 s, each retry aimed a few
    hundred units apart so none counted as the same target, and the client was lost.
    A hop the game refused outright is already remembered where it was refused (the walk-key
    step, mac_adapter), so only its goal is added here."""
    attempt.hop_off = True
    hands.trail("hop_refused", to=_short(hop), goal=_short(target), outcome=outcome)
    if outcome != "refused":
        hands.refused_spot(attempt.zone, hop)
    hands.refused_spot(attempt.zone, target)


def _hop_outcome(ledger, start, hop, now_at, now):
    if flat(now_at, hop) <= limit("landed_within"):
        ledger.outcomes["landed"] += 1
        return "landed"
    if flat(now_at, start) <= limit("pulled_back_start") and flat(now_at, hop) > limit("pulled_back_from"):
        ledger.pulled_back(hop, now, length=flat(start, hop))
        return "pulled back"
    ledger.outcomes["moved on"] += 1
    return "landed elsewhere"


def _judge_last_jump(hands, ledger, facts):
    """Was the previous jump undone? He is back where it started and not where it went."""
    jump = ledger.expected
    outcome = ledger.check_jump(facts.here, facts.zone, hands.now())
    if outcome is None:
        return
    hands.trail("teleport_outcome", outcome=outcome, to=_short(jump["target"]))
    if outcome == "pulled back":
        hands.trail("teleport_snapped_back", to=_short(jump["target"]))
        _trail_pullback(hands, jump, facts.here)
        hands.refused_spot(jump["zone"], jump["target"])
        _trail_reach(hands, ledger, jump["zone"])
    elif outcome == "landed":
        _note_landed(hands, jump["zone"], jump["target"])


def _note_landed(hands, zone, xyz):
    """A jump that landed: the spot is remembered as one the game takes (ZoneMap.landed)."""
    note = getattr(hands, "landed_spot", None)
    if note is not None:
        note(zone, xyz)


def _trail_pullback(hands, jump, back_at):
    """Everything known about a jump the game put back (the user, 2026-11-28: "is there anyway to
    diagnose and fix that part"): from where, to where, how long, how soon after entering the zone,
    and where and how many seconds later he was seen back."""
    hands.trail("teleport_pullback", start=_short(jump["start"]), aimed=_short(jump["target"]),
                length=round(flat(jump["start"], jump["target"])), back_at=_short(back_at),
                seconds_after=round(hands.now() - jump["at"], 1), zone_age=round(jump.get("zone_age", -1.0), 1))


def _trail_reach(hands, ledger, zone):
    now = hands.now()
    if ledger.walk_needed(zone, now):
        hands.trail("teleport_reach_cut", zone=zone, reach=0, why="even a short jump was pulled back: walking")
    elif ledger.jump_reach_in(zone, now) < limit("jump_reach"):
        hands.trail("teleport_reach_cut", zone=zone, reach=round(ledger.jump_reach_in(zone, now)))


async def _teleport(hands, ledger, facts, point, yaw, kwargs, kind):
    """One teleport. Returns "refused" when the game did not take it, else "made"."""
    length = flat(facts.here, point)
    ledger.take_slot(hands.now(), length, hop=kind == HOP)
    refusals = ledger.refusals
    await hands.ground(point)
    ledger.expect(facts.here, point, facts.zone, hands.now())
    try:
        await hands.jump(point, yaw, kwargs)
    finally:
        ledger.teleport_ended(hands.now())
    if ledger.refusals > refusals:
        ledger.expected = None   # already judged: refused
        return "refused"
    if kind == HOP:
        ledger.expected = None   # a hop is judged at once, after its settle
    return "made"


async def _land(hands, ledger, landing, door, mode, kwargs, skipped="walk_in_skipped") -> str:
    """The jump that lands short of a door, short of a target (_final_jump) or, in Teleport mode,
    beside remembered refusals near a target, made as a move of its own. "landed", or why not.
    `skipped` names the trail line written when it does not land."""
    done = await go(hands, landing, purpose="landing", mode=mode, ledger=ledger, kwargs=kwargs)
    if done == "walked":
        facts = await hands.read(door)
        if facts is not None and flat(facts.here, landing) <= limit("landing_missed"):
            return "landed"
        hands.trail(skipped, reason="the walk did not get there", to=_short(door))
        return "walked short"
    if done == "refused":
        hands.trail(skipped, reason="the landing was refused", to=_short(door))
        ledger.failed(door, hands.now())
        return "refused"
    if done != "jumped":
        hands.trail(skipped, reason=f"the landing was {done}", to=_short(door))
        return done
    await hands.sleep(limit("landing_settle"))
    facts = await hands.read(door)
    if facts is None or facts.duel or facts.loading:
        return "skipped"
    if flat(facts.here, landing) > limit("landing_missed"):
        hands.trail(skipped, reason="the jump did not land", to=_short(door))
        jump = ledger.expected
        outcome = ledger.check_jump(facts.here, facts.zone, hands.now())
        if outcome == "pulled back":
            hands.trail("teleport_snapped_back", to=_short(landing))
            _trail_pullback(hands, jump, facts.here)
            hands.refused_spot(facts.zone, landing)
            _trail_reach(hands, ledger, facts.zone)
        ledger.failed(door, hands.now())
        return "missed"
    _note_landed(hands, facts.zone, landing)
    return "landed"
