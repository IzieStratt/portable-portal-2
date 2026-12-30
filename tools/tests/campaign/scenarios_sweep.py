#!/usr/bin/env python3
"""Sweep scenarios: one per retail map (generated).

Generated from the loose retail BSPs
(portal2/maps sp_* + mp_*, portal2_dlc1/maps, portal2_dlc2/maps). The
generator is not in this repository. `devtest` (in maplist.txt) has no BSP anywhere and is
excluded; puzzlemaker maps are out of scope. `e1912` (trailer map) has its own
file, scenarios_e1912.py.

Design:
each scenario loads the map fresh with `map`, waits up to 20 s until every
check has held for 3 s in a row at the player's own spawn (no teleport:
Portal 2 spawns include deep starts, elevator falls and lifts, so any fixed
probe point or z gate is meaningless), then
checks: `GetMapName()` matches (load), a player entity exists (spawn), and
the player has settled (`GetVelocity().Length() < 25`, spawn). Single-player
maps then save/load at that settled spawn and must settle again after load
(save/load); run.py proves the round trip on disk and in console.log and,
for single-player, displaces the player after saving and requires the load
to restore it to the saved anchor, so a no-op load cannot pass. Co-op
maps are loaded the way players start them, with `ss_map <map> *mp`, so
both robot slots spawn and the retail partner-wait cannot disconnect the session; checks then require
two player entities (spawn). Co-op maps skip save/load entirely: retail
refuses multiplayer saves ("Can't save multiplayer games.").
ERROR_PATTERNS failures come from run.py.
"""

PLAYER = 'Entities.FindByClassname(null, "player")'

MAPS = [
    ("sp_a1_intro1", "SP"),
    ("sp_a1_intro2", "SP"),
    ("sp_a1_intro3", "SP"),
    ("sp_a1_intro4", "SP"),
    ("sp_a1_intro5", "SP"),
    ("sp_a1_intro6", "SP"),
    ("sp_a1_intro7", "SP"),
    ("sp_a1_wakeup", "SP"),
    ("sp_a2_intro", "SP"),
    ("sp_a2_laser_intro", "SP"),
    ("sp_a2_laser_stairs", "SP"),
    ("sp_a2_dual_lasers", "SP"),
    ("sp_a2_laser_over_goo", "SP"),
    ("sp_a2_catapult_intro", "SP"),
    ("sp_a2_trust_fling", "SP"),
    ("sp_a2_pit_flings", "SP"),
    ("sp_a2_fizzler_intro", "SP"),
    ("sp_a2_sphere_peek", "SP"),
    ("sp_a2_ricochet", "SP"),
    ("sp_a2_bridge_intro", "SP"),
    ("sp_a2_bridge_the_gap", "SP"),
    ("sp_a2_turret_intro", "SP"),
    ("sp_a2_laser_relays", "SP"),
    ("sp_a2_turret_blocker", "SP"),
    ("sp_a2_laser_vs_turret", "SP"),
    ("sp_a2_pull_the_rug", "SP"),
    ("sp_a2_column_blocker", "SP"),
    ("sp_a2_laser_chaining", "SP"),
    ("sp_a2_triple_laser", "SP"),
    ("sp_a2_bts1", "SP"),
    ("sp_a2_bts2", "SP"),
    ("sp_a2_bts3", "SP"),
    ("sp_a2_bts4", "SP"),
    ("sp_a2_bts5", "SP"),
    ("sp_a2_bts6", "SP"),
    ("sp_a2_core", "SP"),
    ("sp_a3_00", "SP"),
    ("sp_a3_01", "SP"),
    ("sp_a3_03", "SP"),
    ("sp_a3_jump_intro", "SP"),
    ("sp_a3_bomb_flings", "SP"),
    ("sp_a3_crazy_box", "SP"),
    ("sp_a3_transition01", "SP"),
    ("sp_a3_speed_ramp", "SP"),
    ("sp_a3_speed_flings", "SP"),
    ("sp_a3_portal_intro", "SP"),
    ("sp_a3_end", "SP"),
    ("sp_a4_intro", "SP"),
    ("sp_a4_tb_intro", "SP"),
    ("sp_a4_tb_trust_drop", "SP"),
    ("sp_a4_tb_wall_button", "SP"),
    ("sp_a4_tb_polarity", "SP"),
    ("sp_a4_tb_catch", "SP"),
    ("sp_a4_stop_the_box", "SP"),
    ("sp_a4_laser_catapult", "SP"),
    ("sp_a4_laser_platform", "SP"),
    ("sp_a4_speed_tb_catch", "SP"),
    ("sp_a4_jump_polarity", "SP"),
    ("sp_a4_finale1", "SP"),
    ("sp_a4_finale2", "SP"),
    ("sp_a4_finale3", "SP"),
    ("sp_a4_finale4", "SP"),
    ("sp_a5_credits", "SP"),
    ("mp_coop_start", "COOP"),
    ("mp_coop_lobby_2", "COOP"),
    ("mp_coop_doors", "COOP"),
    ("mp_coop_race_2", "COOP"),
    ("mp_coop_laser_2", "COOP"),
    ("mp_coop_rat_maze", "COOP"),
    ("mp_coop_laser_crusher", "COOP"),
    ("mp_coop_teambts", "COOP"),
    ("mp_coop_fling_3", "COOP"),
    ("mp_coop_infinifling_train", "COOP"),
    ("mp_coop_come_along", "COOP"),
    ("mp_coop_fling_1", "COOP"),
    ("mp_coop_catapult_1", "COOP"),
    ("mp_coop_multifling_1", "COOP"),
    ("mp_coop_fling_crushers", "COOP"),
    ("mp_coop_fan", "COOP"),
    ("mp_coop_wall_intro", "COOP"),
    ("mp_coop_wall_2", "COOP"),
    ("mp_coop_catapult_wall_intro", "COOP"),
    ("mp_coop_wall_block", "COOP"),
    ("mp_coop_catapult_2", "COOP"),
    ("mp_coop_turret_walls", "COOP"),
    ("mp_coop_turret_ball", "COOP"),
    ("mp_coop_wall_5", "COOP"),
    ("mp_coop_tbeam_redirect", "COOP"),
    ("mp_coop_tbeam_drill", "COOP"),
    ("mp_coop_tbeam_catch_grind_1", "COOP"),
    ("mp_coop_tbeam_laser_1", "COOP"),
    ("mp_coop_tbeam_polarity", "COOP"),
    ("mp_coop_tbeam_polarity2", "COOP"),
    ("mp_coop_tbeam_polarity3", "COOP"),
    ("mp_coop_tbeam_maze", "COOP"),
    ("mp_coop_tbeam_end", "COOP"),
    ("mp_coop_paint_come_along", "COOP"),
    ("mp_coop_paint_redirect", "COOP"),
    ("mp_coop_paint_bridge", "COOP"),
    ("mp_coop_paint_walljumps", "COOP"),
    ("mp_coop_paint_speed_fling", "COOP"),
    ("mp_coop_paint_red_racer", "COOP"),
    ("mp_coop_paint_speed_catch", "COOP"),
    ("mp_coop_paint_longjump_intro", "COOP"),
    ("mp_coop_credits", "COOP"),
    ("mp_coop_2paints_1bridge", "COOP-DLC1"),
    ("mp_coop_bridge_catch", "COOP-DLC1"),
    ("mp_coop_catapult_catch", "COOP-DLC1"),
    ("mp_coop_laser_tbeam", "COOP-DLC1"),
    ("mp_coop_lobby_3", "COOP-DLC1"),
    ("mp_coop_paint_conversion", "COOP-DLC1"),
    ("mp_coop_paint_crazy_box", "COOP-DLC1"),
    ("mp_coop_paint_rat_maze", "COOP-DLC1"),
    ("mp_coop_separation_1", "COOP-DLC1"),
    ("mp_coop_tripleaxis", "COOP-DLC1"),
    ("mp_coop_community_hub", "COOP-DLC2"),
]

def _scenario(map_name, kind):
    scenario = {
        "id": "sweep_" + map_name,
        "risk": "map sweep (%s): load, settled spawn, console errors" % kind
               + (", save/load at settled spawn" if kind == "SP" else ", ss_map two-player spawn, no save (coop)"),
        "map": map_name,
        "ready_timeout": 45,
        # retail's map calls AdvanceVGUIIndex() without the argument its script needs
        "expect_fail": "AN ERROR HAS OCCURED [wrong number of parameters]" if map_name == "mp_coop_credits" else False,
        "launch_options": ["*mp"] if kind != "SP" else [],
        "steady": 3.0,
        "wait": 20.0,
        "checks": [
            {"name": "map_loaded", "expr": 'GetMapName() == "%s"' % map_name,
             "op": "==", "value": True},
            {"name": "spawn_exists", "expr": "%s != null" % PLAYER,
             "op": "==", "value": True},
            {"name": "settled_speed",
             "expr": '(Entities.FindByClassname(null, "player") != null ? Entities.FindByClassname(null, "player").GetVelocity().Length() : 99999.0)',
             "op": "<", "value": 25.0},
        ] + ([{"name": "two_players", "expr": '(Entities.FindByClassname(null, "player") == null ? 0 : (Entities.FindByClassname(Entities.FindByClassname(null, "player"), "player") == null ? 1 : 2))',
               "op": "==", "value": 2}] if kind != "SP" else []),
        "save_load": kind == "SP",
        "after_load_wait": 20.0,
    }
    return scenario


SCENARIOS = [_scenario(m, c) for (m, c) in MAPS]
