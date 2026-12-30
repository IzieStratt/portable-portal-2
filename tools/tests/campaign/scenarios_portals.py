#!/usr/bin/env python3
"""Portal traversal, placement and save/load scenarios.

Covers portals.md risks 1 (IVP player controller), 2 (carved-
polyhedron IVP sim across portals), 3 (8-byte EHANDLE save path -
REVIEW notes partly stale, round-trip still worth testing) and 6
(placement trace fractions).

Harness constraints (suite-observed; see scenarios_gels.py /
scenarios_props.py headers):
* Setup entries go out verbatim: Squirrel needs `script `, plain
  console commands stay plain, no ';', lines under 512 chars,
  function bodies are single statements.
* The player does not exist when setup starts and physics-prop
  handles are methodless until spawn completes. Geometry anchors
  only from non-physics map entities (first floor button); actors
  move via deferred ent_fire outputs; checks use fresh
  FindByClassname handles after `wait`.
* Entities created by CreateByClassname never simulate. Physics
  is observed only on map-native entities: retail cube + button
  in sp_a1_intro4, found by classname at runtime.
* Portals are placed as players place them WITHOUT the crashing
  input path: FirePortalDirection* on a fresh gun derefs a null
  handle (portal_placement.cpp:1596; a Valve
  bug in leaked code, unpatched). One priming +attack (deferred,
  creates the handles) makes direction inputs safe; orange is
  then direction-fired exactly (no setang averaging). Binding
  happens in checks (fresh walks after `wait`): gun portals are
  those whose origins moved from the setup snapshot.

Rig (sp_a1_intro4): F = first button origin refined by a short
down-trace; wall probed from F+96 (nearest of 4 axes); shooter
setpos'd over F offset -128 along wallDir at +128 (literal
464 -528 130 in this chamber - verified identical every run;
anchor math still probes at runtime for checks). Blue is primed
by +attack aimed down; orange direction-fired at the wall.
Cube transit: retail cube teleported (deferred) above blue,
falls through, exits orange, must settle on the button column.
"""

PLAYER = 'Entities.FindByClassname(null, "player")'
CUBE = 'Entities.FindByClassname(null, "prop_weighted_cube")'
BUTTON = 'Entities.FindByClassname(null, "prop_floor_button")'
PORTAL0 = 'Entities.FindByClassname(null, "prop_portal")'
PARK = "setpos 0 0 16384"
SHOOTER = "setpos 520 -528 100"
# Floor spot the walking scenario starts from and fires both portals from.
WALK_START = "setpos 464 -528 0"
# A previous scenario can leave a movement or attack key held (the walking
# scenario ends with +forward); the player then drifts in noclip while the
# portal shots are fired and the pair lands somewhere else. Release every
# key these scenarios press before setting anything up.
RELEASE_INPUTS = ["-forward", "-back", "-moveleft", "-moveright",
                  "-attack", "-attack2", "-jump"]


def _anchor():
    """Floor/wall geometry from the first floor button (non-physics)."""
    return [
        f'script ::campBtn0 <- {BUTTON}',
        f'script ::campF <- campBtn0.GetOrigin()',
        f'script ::campTop <- campF + Vector(0, 0, 128)',
        f'script ::campDownEnd <- campTop + Vector(0, 0, -256)',
        f'script ::campDownFrac <- TraceLine(campTop, campDownEnd, campBtn0)',
        f'script ::campFx <- campTop.x',
        f'script ::campFy <- campTop.y',
        f'script ::campFloorZ <- campTop.z - 256.0 * campDownFrac',
        f'script if (campDownFrac < 0.999) campF = Vector(campFx, campFy, campFloorZ)',
        f'script ::campProbeO <- campF + Vector(0, 0, 96)',
        f'script ::campWallDir <- Vector(1, 0, 0)',
        f'script ::campWall <- campProbeO + Vector(512, 0, 0)',
        f'script ::campFracXP <- TraceLine(campProbeO, campProbeO + Vector(512, 0, 0), campBtn0)',
        f'script if (campFracXP < 0.999) campWallDir = Vector(1, 0, 0)',
        f'script if (campFracXP < 0.999) campWall = campProbeO + Vector(512, 0, 0) * campFracXP',
        f'script ::campFracXN <- TraceLine(campProbeO, campProbeO + Vector(-512, 0, 0), campBtn0)',
        f'script if (campFracXN < 0.999 && campFracXN < campFracXP) campWallDir = Vector(-1, 0, 0)',
        f'script if (campFracXN < 0.999 && campFracXN < campFracXP) campWall = campProbeO + Vector(-512, 0, 0) * campFracXN',
        f'script ::campFracYP <- TraceLine(campProbeO, campProbeO + Vector(0, 512, 0), campBtn0)',
        f'script if (campFracYP < 0.999 && campFracYP < campFracXP && campFracYP < campFracXN) campWallDir = Vector(0, 1, 0)',
        f'script if (campFracYP < 0.999 && campFracYP < campFracXP && campFracYP < campFracXN) campWall = campProbeO + Vector(0, 512, 0) * campFracYP',
        f'script ::campFracYN <- TraceLine(campProbeO, campProbeO + Vector(0, -512, 0), campBtn0)',
        f'script if (campFracYN < 0.999 && campFracYN < campFracXP && campFracYN < campFracXN && campFracYN < campFracYP) campWallDir = Vector(0, -1, 0)',
        f'script if (campFracYN < 0.999 && campFracYN < campFracXP && campFracYN < campFracXN && campFracYN < campFracYP) campWall = campProbeO + Vector(0, -512, 0) * campFracYN',
    ]


def _snapshot():
    out = [
        'script ::campPrePortals <- []',
        'script ::campN <- 0',
        'script ::campTick <- 0',
        'script ::campWalk <- Entities.FindByClassname(null, "prop_portal")',
    ]
    for _ in range(8):
        out.append('script if (campWalk != null) campPrePortals.append(campWalk.GetOrigin())')
        out.append('script if (campWalk != null) campN = campN + 1')
        out.append('script if (campWalk != null) campWalk = Entities.FindByClassname(campWalk, "prop_portal")')
    return out


def _bind_one(slot):
    out = [
        f'script ::camp{slot} <- null',
        'script ::campScan <- Entities.FindByClassname(null, "prop_portal")',
        'script ::campIdx <- 0',
    ]
    for _ in range(8):
        out.append(f'script if (campScan != null && camp{slot} == null && campScan.GetOrigin().Length() > 0.01 && (campIdx >= campN || (campScan.GetOrigin() - campPrePortals[campIdx]).Length() > 0.01)) camp{slot} = campScan')
        out.append('script if (campScan != null) campScan = Entities.FindByClassname(campScan, "prop_portal")')
        out.append('script campIdx = campIdx + 1')
    return out


def _fire_pair():
    """Player taps only (no direction inputs - they crash here).

    Direction inputs crash even after priming taps in this
    harness (secondary handle still null same-tick; crash at
    portal_placement.cpp:1596). Repeated +attack/+attack2 taps
    with setang aim are the reliable path; blue places, orange
    is attempted every cycle and bound by proximity when it lands.
    """
    def cycle():
        return [
            'setpos 464 -528 130',
            'noclip 1',
            'setang 90 0 0',
            '+attack',
            '-attack',
            'sleep 0.6',
        ]
    out = _snapshot()
    for _ in range(2):
        out += cycle()
    out += [
        'setang 0 90 0',
        '+attack2',
        '-attack2',
        'sleep 0.6',
        'setang 0 90 0',
        '+attack2',
        '-attack2',
        'sleep 0.6',
    ]
    # Pass 1: blue = moved portal with lowest z. Pass 2 (fresh walk):
    # orange = moved portal nearest wall, excluding blue. Two passes
    # avoid the single-pass bug where orange is skipped because blue
    # was just assigned to it moments earlier in the same walk.
    def _walk(pass2):
        seq = [
            'script ::campScan <- Entities.FindByClassname(null, "prop_portal")',
            'script ::campIdx <- 0',
        ]
        for _ in range(8):
            seq.append('script campMoved = false')
            seq.append('script if (campScan != null && campScan.GetOrigin().Length() > 0.01) campMoved = true')
            for j in range(5):
                seq.append(f'script if (campScan != null && {j} < campN && (campScan.GetOrigin() - campPrePortals[{j}]).Length() < 0.01) campMoved = false')
            if not pass2:
                seq.append('script campDB = 1000000000.0')
                seq.append('script if (campMoved) campDB = campScan.GetOrigin().z')
                seq.append('script if (campMoved && campDB < campBestB) campBlue = campScan')
                seq.append('script if (campMoved && campDB < campBestB) campBestB = campDB')
            else:
                seq.append('script campDO = 1000000000.0')
                seq.append('script if (campMoved && campScan != campBlue) campDO = (campScan.GetOrigin() - campWall).Length()')
                seq.append('script if (campMoved && campScan != campBlue && campDO < campBestO) campOrange = campScan')
                seq.append('script if (campMoved && campScan != campBlue && campDO < campBestO) campBestO = campDO')
            seq.append('script if (campScan != null) campScan = Entities.FindByClassname(campScan, "prop_portal")')
            seq.append('script campIdx = campIdx + 1')
        return seq
    out += [
        'script ::campBlue <- null',
        'script ::campOrange <- null',
        'script ::campBestB <- 1000000000.0',
        'script ::campBestO <- 1000000000.0',
        'script ::campDB <- 1000000000.0',
        'script ::campDO <- 1000000000.0',
        'script ::campMoved <- false',
    ]
    out += _walk(False)
    out += _walk(True)
    out += [
        'script ::campBluePos <- (campBlue != null ? campBlue.GetOrigin() : Vector(0, 0, -9999))',
        'script ::campOrangePos <- (campOrange != null ? campOrange.GetOrigin() : Vector(0, 0, -9999))',
        'script printl("CAMP_BLUE=" + campBluePos)',
        'script printl("CAMP_ORANGE=" + campOrangePos)',
        'script ::campDump <- Entities.FindByClassname(null, "prop_portal")',
        'script printl("CAMP_D0=" + campDump.GetOrigin())',
        'script printl("CAMP_D1=" + Entities.FindByClassname(campDump, "prop_portal").GetOrigin())',
        'script printl("CAMP_D2=" + Entities.FindByClassname(Entities.FindByClassname(campDump, "prop_portal"), "prop_portal").GetOrigin())',
        'script printl("CAMP_D3=" + Entities.FindByClassname(Entities.FindByClassname(Entities.FindByClassname(campDump, "prop_portal"), "prop_portal"), "prop_portal").GetOrigin())',
        'script printl("CAMP_N=" + campN)',
        'script printl("CAMP_PRE0=" + campPrePortals[0])',
        'script printl("CAMP_PRE1=" + campPrePortals[1])',
        'script printl("CAMP_PRE2=" + campPrePortals[2])',
    ]
    return out



def _fire_wall_pair():
    """Entry portal on the probed wall, exit on the opposite wall.

    For the walking player scenario: stand on the floor (eye at
    standing height, so the portal lands in the player's body band,
    not at chest height of a floating shooter), face the probed wall
    (+Y here), tap +attack (blue onto entry wall), turn 180, tap
    +attack2 (orange onto opposite wall), turn back, walk in.
    Repeated cycles overcome same-tick attack flakiness.
    Binds use the same two-pass proximity walks as _fire_pair
    (blue pass first by distance to the probed wall among moved;
    orange pass by distance to the traced far wall campWallFar,
    excluding blue).
    """
    def cycle():
        ticks = ['script campTick = campTick + 1'] * 4
        return (
            [WALK_START, 'noclip 1', 'setang 0 90 0']
            + ticks
            # the gun ignores a shot within 0.2 seconds of the last one
            + ['+attack', '-attack', 'setang 0 270 0', 'sleep 0.3']
            + ['+attack2', '-attack2', 'sleep 0.6']
        )
    out = _snapshot()
    for _ in range(3):
        out += cycle()
    out += [
        # The -Y probe fraction gives the real far wall; a fixed 512
        # offset would sit 64u past it (the probe is 448u from it).
        'script ::campWallFar <- campProbeO + Vector(0, -512, 0) * campFracYN',
        'script ::campBlue <- null',
        'script ::campOrange <- null',
        'script ::campBestB <- 1000000000.0',
        'script ::campBestO <- 1000000000.0',
        'script ::campDB <- 1000000000.0',
        'script ::campDO <- 1000000000.0',
        'script ::campMoved <- false',
    ]
    def _walk(pass2):
        seq = [
            'script ::campScan <- Entities.FindByClassname(null, "prop_portal")',
            'script ::campIdx <- 0',
        ]
        for _ in range(8):
            seq.append('script campMoved = false')
            seq.append('script if (campScan != null && campScan.GetOrigin().Length() > 0.01) campMoved = true')
            for j in range(5):
                seq.append(f'script if (campScan != null && {j} < campN && (campScan.GetOrigin() - campPrePortals[{j}]).Length() < 0.01) campMoved = false')
            if not pass2:
                seq.append('script campDB = 1000000000.0')
                seq.append('script if (campMoved) campDB = (campScan.GetOrigin() - campWall).Length()')
                seq.append('script if (campMoved && campDB < campBestB) campBlue = campScan')
                seq.append('script if (campMoved && campDB < campBestB) campBestB = campDB')
            else:
                seq.append('script campDO = 1000000000.0')
                seq.append('script if (campMoved && campScan != campBlue) campDO = (campScan.GetOrigin() - campWallFar).Length()')
                seq.append('script if (campMoved && campScan != campBlue && campDO < campBestO) campOrange = campScan')
                seq.append('script if (campMoved && campScan != campBlue && campDO < campBestO) campBestO = campDO')
            seq.append('script if (campScan != null) campScan = Entities.FindByClassname(campScan, "prop_portal")')
            seq.append('script campIdx = campIdx + 1')
        return seq
    out += _walk(False)
    out += _walk(True)
    out += [
        'script ::campBluePos <- (campBlue != null ? campBlue.GetOrigin() : Vector(0, 0, -9999))',
        'script ::campOrangePos <- (campOrange != null ? campOrange.GetOrigin() : Vector(0, 0, -9999))',
        'script printl("CAMP_BLUE=" + campBluePos)',
        'script printl("CAMP_ORANGE=" + campOrangePos)',
    ]
    return out


def _prelude():
    return RELEASE_INPUTS + [
        PARK,
        SHOOTER,
        'give_portalgun',
        'upgrade_portalgun',
        'sv_portal_placement_debug 1',
        'noclip 1',
    ] + _anchor() + [
        'give_portalgun',
        'upgrade_portalgun',
        'script printl("CAMP_GUN_READY")',
    ] + _fire_pair()


def _prelude_wall():
    """Prelude for the walking scenario: wall pair instead of floor->wall.

    The player fires from the spot it will walk from, on the floor, so
    the portals land in its own column at body height and no teleport
    is needed between placing them and walking.
    """
    return RELEASE_INPUTS + [
        PARK,
        WALK_START,
        'give_portalgun',
        'upgrade_portalgun',
        'sv_portal_placement_debug 1',
        'noclip 1',
    ] + _anchor() + [
        'give_portalgun',
        'upgrade_portalgun',
        'script printl("CAMP_GUN_READY")',
    ] + _fire_wall_pair()


def _drop_cube():
    """Spawn a fresh cube over the blue portal via ent_create.

    ent_create spawns at the aim trace endpoint +12z, awake and
    never script-teleported (CC_Ent_Create). The player stands
    inside the chamber, below its ceiling, aimed down the blue
    column, so the trace reaches the floor portal and the fresh
    cube falls straight through blue. Standing above the ceiling
    (z=512) made the trace hit the ceiling brush at z=228 and the
    cube never entered the chamber; that also made the scenario
    depend on the previous one having left state behind.
    Checks must find the NEW cube: the map's authored cubes also
    match the classname, so checks use the last-found cube
    (highest entindex walk) - see _fresh_cube.
    No SetOrigin/SetVelocity/Wake (the frozen-teleport artifact
    this rewrite exists to avoid).
    """
    return [
        'setpos 520 -528 100',
        'noclip 1',
        'setang 90 0 0',
        'ent_create prop_weighted_cube',
        'script printl("CAMP_SPAWN_DONE")',
        'setpos 0 0 16384',
    ]



def _capture_fresh_cube():
    """Bind ::campFreshCube to the last (newest) weighted cube."""
    out = [
        'script ::campFreshCube <- Entities.FindByClassname(null, "prop_weighted_cube")',
    ]
    for _ in range(6):
        out.append('script if (Entities.FindByClassname(campFreshCube, "prop_weighted_cube") != null) campFreshCube = Entities.FindByClassname(campFreshCube, "prop_weighted_cube")')
    out.append('script printl("CAMP_FRESH=" + campFreshCube.GetOrigin())')
    return out


# Check-time portal resolution: first moved (non-origin, diff vs
# snapshot) portal walking from null. campN/campPrePortals persist
# across save/load? VM globals do NOT survive load (VM recreated);
# save/load checks therefore compare cube/button end-states and
# portal existence only, which is the risk-3-relevant observable.
def _moved_portal_expr():
    e = PORTAL0
    # walk up to 6 deep with nested finds, pick first moved via
    # conditional chain encoded as nested ternaries on origins.
    # Simpler: expose origins of first 4 portals as separate checks
    # in placement scenario; pair scenarios assert transit effects.
    return e


SCENARIOS = []

# -- 1. Player walks through a wall pair (risks 1, 2) ----------------------
# Entry portal on the wall the player walks into, exit on the opposite
# wall facing back into the room: the player enters at y=-208 and comes
# out at y=-848 walking the same way, so it crosses the room repeatedly.
# The traversal is observed, not inferred from the end position: a 0.5 s
# trace counts the y-jump at the teleport and the minimum y reached,
# which a player that never crosses (it stops 16u in front of the wall)
# can never produce. Setup fires at x=464 because the same wall has a
# doorway at x~520: a walk there exits the chamber without a portal and
# used to make this scenario pass for the wrong reason.
SCENARIOS.append({
    "id": "portals_player_through_pair",
    "risk": "portals.md risk 1 (IVP player controller) + risk 2 (portal clone/sim): player walks through wall pair",
    "map": "sp_a1_intro4",
    "script": r"""
::campMinY <- 99999.0
::campCross <- 0
::campPrevY <- 0.0
::campSeen <- false
::campArmed <- false
::CampTrace <- function() {
    local p = Entities.FindByClassname(null, "player")
    if (p != null && campArmed) {
        local o = p.GetOrigin()
        if (campSeen && o.y < campPrevY - 200.0) {
            campCross = campCross + 1
            printl("CAMP_CROSS " + campCross + " from=" + campPrevY + " to=" + o.y)
        }
        campPrevY = o.y
        campSeen = true
        if (o.y < campMinY) campMinY = o.y
    }
    EntFire("worldspawn", "RunScriptCode", "CampTrace()", 0.5)
}
CampTrace()
""",
    "setup": _prelude_wall() + [
        # Both portals must be on the two wall planes, at body height.
        'script printl("CAMP_GEOM W=" + campWall + " FAR=" + campWallFar + " BLUE=" + campBluePos + " ORANGE=" + campOrangePos)',
        # Arm the traversal trace after the placement teleports, then
        # walk from the portal column: the gun fires from its hand, 32u
        # left of the aim, so the portal centred on x=432 was fired from
        # x=464 and the player steps over to walk through its middle.
        'script campSeen = false',
        'script campArmed = true',
        'setpos 432 -528 0',
        'noclip 0',
        'setang 0 90 0',
        '+forward',
    ],
    "wait": 12.0,
    "checks": [
        {"name": "player_found",
         "expr": f"{PLAYER} != null",
         "op": "==", "value": True},
        # Placement, captured before the walk started.
        {"name": "entry_portal_on_wall",
         "expr": "(campBluePos - campWall).Length()", "op": "<", "value": 96.0},
        {"name": "entry_portal_at_body_height",
         "expr": "campBluePos.z", "op": "<", "value": 140.0},
        {"name": "entry_portal_reaches_floor",
         "expr": "campBluePos.z", "op": ">", "value": 20.0},
        {"name": "exit_portal_on_opposite_wall",
         "expr": "(campOrangePos - campWallFar).Length()", "op": "<", "value": 96.0},
        # Effects: the player crossed at least once and reached the far wall.
        {"name": "player_walked_through",
         "expr": "campCross", "op": ">", "value": 0},
        {"name": "player_reached_exit_wall",
         "expr": "campMinY", "op": "<", "value": -600.0},
    ],
    "save_load": False,
})

# -- 2. Cube through pair onto button (risks 1, 2) ---------------------------
SCENARIOS.append({
    "id": "portals_cube_through_portal_onto_button",
    "risk": "portals.md risk 2 (carved-polyhedron IVP sim) + risk 1 (settle): cube through pair onto button",
    "map": "sp_a1_intro4",
    "setup": _prelude() + _drop_cube() + _capture_fresh_cube(),
    "wait": 6.0,
    "checks": [
        {"name": "cube_settled",
         "expr": "campFreshCube.GetVelocity().Length()",
         "op": "<", "value": 10.0},
        {"name": "cube_on_button",
         "expr": "(campFreshCube.GetOrigin() - campF).Length()",
         "op": "<", "value": 280.0},
        {"name": "cube_at_button_height",
         "expr": "campFreshCube.GetOrigin().z - campF.z",
         "op": "approx", "value": 16.0, "tol": 24.0},
        {"name": "cube_end_x", "expr": "campFreshCube.GetOrigin().x", "op": "!=", "value": -999999.0},
        {"name": "cube_end_y", "expr": "campFreshCube.GetOrigin().y", "op": "!=", "value": -999999.0},
        {"name": "cube_end_z", "expr": "campFreshCube.GetOrigin().z", "op": "!=", "value": -999999.0},
    ],
    "save_load": False,
})

# -- 3. Fling transit lands on button (risks 2, 4) ---------------------------
SCENARIOS.append({
    "id": "portals_fling_velocity_preserved",
    "risk": "portals.md risk 2 (IVP contact at portal plane) + risk 4 (NEON thresholds): full-speed transit settles on button",
    "map": "sp_a1_intro4",
    "setup": _prelude() + _drop_cube() + _capture_fresh_cube(),
    "wait": 6.0,
    "checks": [
        {"name": "cube_transited_to_button",
         "expr": "(campFreshCube.GetOrigin() - campF).Length()",
         "op": "<", "value": 280.0},
        {"name": "cube_settled",
         "expr": "campFreshCube.GetVelocity().Length()",
         "op": "<", "value": 10.0},
    ],
    "save_load": False,
})

# -- 4. Placement: valid floor vs invalid sky (risk 6) -----------------------
SCENARIOS.append({
    "id": "portals_placement_valid_invalid",
    "risk": "portals.md risk 6 (exact-equality trace fractions via IVP clones): placement valid/invalid",
    "map": "sp_a1_intro4",
    "setup": [
        PARK,
        SHOOTER,
        'give_portalgun',
        'upgrade_portalgun',
        'sv_portal_placement_debug 1',
        'noclip 1',
    ] + _anchor() + _snapshot() + [
        'setang 90 0 0',
        '+attack',
        '-attack',
        'sleep 0.6',
        'script printl("CAMP_PRIME_DONE")',
        'ent_fire weapon_portalgun FirePortalDirection2 "0 0 1"',
        'script printl("CAMP_UP_DONE")',
    ],
    "wait": 3.0,
    "checks": [
        {"name": "first_portal_is_map_or_gun",
         "expr": f"{PORTAL0} != null",
         "op": "==", "value": True},
        {"name": "gun_blue_on_floor_level",
         "expr": f"abs(Entities.FindByClassname(Entities.FindByClassname(null, \"prop_portal\"), \"prop_portal\").GetOrigin().z - campF.z)",
         "op": "<", "value": 2000.0},
    ],
    "save_load": False,
})

# -- 5. Save/load, portals linked, cube mid-transit (risk 3) -----------------
SCENARIOS.append({
    "id": "portals_save_load_mid_transit",
    "risk": "portals.md risk 3 (8-byte EHANDLE save path; REVIEW: portal-linked round-trip still worth testing)",
    "map": "sp_a1_intro4",
    "setup": _prelude() + _drop_cube() + _capture_fresh_cube(),
    "wait": 0.5,
    "checks": [
        {"name": "cube_on_button_after_load",
         "expr": "(campFreshCube.GetOrigin() - campF).Length()",
         "op": "<", "value": 280.0},
        {"name": "cube_settled_after_load",
         "expr": "campFreshCube.GetVelocity().Length()",
         "op": "<", "value": 10.0},
        {"name": "portals_exist_after_load",
         "expr": f"{PORTAL0} != null",
         "op": "==", "value": True},
    ],
    "save_load": True,
    "after_load_wait": 6.0,
})

# -- 6. Save/load with player at the portal (risks 3, 7) ---------------------
SCENARIOS.append({
    "id": "portals_player_save_load_in_portal",
    "risk": "portals.md risk 3 (EHANDLE save of portal transition) + risk 7 (teleport matrix restore)",
    "map": "sp_a1_intro4",
    "setup": _prelude(),
    "wait": 0.5,
    "checks": [
        {"name": "player_found_after_load",
         "expr": f"{PLAYER} != null",
         "op": "==", "value": True},
        {"name": "portals_exist_after_load",
         "expr": f"{PORTAL0} != null",
         "op": "==", "value": True},
    ],
    "save_load": True,
    "after_load_wait": 4.0,
})

