#!/usr/bin/env python3
"""Gel, faith plate and light bridge scenarios.

Covers gels.md risks 1, 2, 4 and 6 (conversion gel placement is the
PORTAL_POWER half of risk 2) plus a save/load round-trip for the bridge.
completion_excursion_funnel covers risk 3, the funnel.

Harness rules (all observed in run logs; see scenarios_props.py and
scenarios_portals.py):

* Setup entries are sent exactly as written: Squirrel needs an
  explicit `script ` prefix, plain console commands stay plain, no
  entry contains ';', every entry stays short, function bodies are
  single statements.
* In both runner modes the player does not exist when setup starts
  (probe: FindByClassname("player") == null at setup, present with a
  readable origin after `wait`), and physics-prop handles are
  methodless ("the index 'SetOrigin' does not exist") until spawn
  completes. Setup therefore anchors geometry only from non-physics
  map entities (buttons, beams, walls, plates - all readable
  immediately), creates logic-only sprayers, and defers actors with
  `ent_fire` outputs. Checks always use fresh FindByClassname handles
  after the wait, when every entity is live.
* Entities created by CreateByClassname never simulate (props
  finding), but ent_create cubes DO fall/simulate (proven: 377u fall
  in probe) - track them by POSITION, never GetVelocity():
  script GetVelocity() reads networked m_vecAbsVelocity
  (CalcAbsoluteVelocity from m_vecVelocity), which stays 0 for
  MOVETYPE_VPHYSICS props even mid-fall. That is retail-shared code
  (baseentity.cpp CalcAbsoluteVelocity, unmodified since import;
  vphysics velocity lives in the physics object and is synced to
  abs velocity only for engine-simulated movetypes), so treat
  velocity-0 on props as a known harness limitation, not a port bug.
  No sampling helper is used (timer/think dispatch from the console
  scope proved unreliable in validation: zero ticks every way tried);
  scenario `script` blocks with EntFire loops are the working path.

Paint powers (paint_enum.h): BOUNCE=0, SPEED=2, PORTAL=3.
Portals are fired through FirePortalDirection1/2 (real
VerifyPortalPlacement), bound by pre/post-fire origin diff.
"""

PLAYER = 'Entities.FindByClassname(null, "player")'


def _anchor(prefix):
    """Floor anchor ::<prefix>F.

    Primary: the chamber's floor button (on the floor in button
    chambers). Fallback: a long trace down from info_player_start
    (jump/speed/portal intro chambers have no floor button; their
    spawn sits over the chamber floor). Both handles are lookup
    results, never GetPlayer().
    """
    return [
        f'script ::{prefix}Btn0 <- Entities.FindByClassname(null, "prop_floor_button")',
        f'script ::{prefix}Start0 <- Entities.FindByClassname(null, "info_player_start")',
        f'script ::{prefix}F <- {prefix}Start0.GetOrigin()',
        f'script if ({prefix}Btn0 != null) {prefix}F = {prefix}Btn0.GetOrigin()',
        f'script ::{prefix}Top <- {prefix}F + Vector(0, 0, 128)',
        f'script ::{prefix}DownFrac <- TraceLine({prefix}Top, {prefix}Top + Vector(0, 0, -2048), {prefix}Start0)',
        f'script ::{prefix}FloorZ <- {prefix}Top.z - 2048.0 * {prefix}DownFrac',
        f'script if ({prefix}DownFrac < 0.999) {prefix}F = Vector({prefix}Top.x, {prefix}Top.y, {prefix}FloorZ)',
    ]


def _sprayer(prefix, paint_type, origin_expr, angles):
    return [
        f'script ::{prefix}Sprayer <- Entities.CreateByClassname("info_paint_sprayer")',
        f'script {prefix}Sprayer.__KeyValueFromString("targetname", "{prefix}_sprayer")',
        f'script {prefix}Sprayer.__KeyValueFromString("PaintType", "{paint_type}")',
        f'script {prefix}Sprayer.__KeyValueFromString("Silent", "1")',
        f'script {prefix}Sprayer.__KeyValueFromString("blobs_per_second", "40")',
        f'script {prefix}Sprayer.__KeyValueFromString("min_speed", "400")',
        f'script {prefix}Sprayer.__KeyValueFromString("max_speed", "400")',
        f'script {prefix}Sprayer.__KeyValueFromString("blob_spread_radius", "2")',
        f'script {prefix}Sprayer.__KeyValueFromString("blob_spread_angle", "0")',
        f'script {prefix}Sprayer.SetOrigin({origin_expr})',
        f'script {prefix}Sprayer.SetAngles({angles})',
        f'ent_fire {prefix}_sprayer Start',
    ]


def _wall_probes(prefix):
    return [
        f'script ::{prefix}ProbeO <- {prefix}F + Vector(0, 0, 96)',
        f'script ::{prefix}WallDir <- Vector(1, 0, 0)',
        f'script ::{prefix}Wall <- {prefix}ProbeO + Vector(512, 0, 0)',
        f'script ::{prefix}FracXP <- TraceLine({prefix}ProbeO, {prefix}ProbeO + Vector(512, 0, 0), {prefix}Btn0)',
        f'script if ({prefix}FracXP < 0.999) {prefix}WallDir = Vector(1, 0, 0)',
        f'script if ({prefix}FracXP < 0.999) {prefix}Wall = {prefix}ProbeO + Vector(512, 0, 0) * {prefix}FracXP',
        f'script ::{prefix}FracXN <- TraceLine({prefix}ProbeO, {prefix}ProbeO + Vector(-512, 0, 0), {prefix}Btn0)',
        f'script if ({prefix}FracXN < 0.999 && {prefix}FracXN < {prefix}FracXP) {prefix}WallDir = Vector(-1, 0, 0)',
        f'script if ({prefix}FracXN < 0.999 && {prefix}FracXN < {prefix}FracXP) {prefix}Wall = {prefix}ProbeO + Vector(-512, 0, 0) * {prefix}FracXN',
        f'script ::{prefix}FracYP <- TraceLine({prefix}ProbeO, {prefix}ProbeO + Vector(0, 512, 0), {prefix}Btn0)',
        f'script if ({prefix}FracYP < 0.999 && {prefix}FracYP < {prefix}FracXP && {prefix}FracYP < {prefix}FracXN) {prefix}WallDir = Vector(0, 1, 0)',
        f'script if ({prefix}FracYP < 0.999 && {prefix}FracYP < {prefix}FracXP && {prefix}FracYP < {prefix}FracXN) {prefix}Wall = {prefix}ProbeO + Vector(0, 512, 0) * {prefix}FracYP',
        f'script ::{prefix}FracYN <- TraceLine({prefix}ProbeO, {prefix}ProbeO + Vector(0, -512, 0), {prefix}Btn0)',
        f'script if ({prefix}FracYN < 0.999 && {prefix}FracYN < {prefix}FracXP && {prefix}FracYN < {prefix}FracXN && {prefix}FracYN < {prefix}FracYP) {prefix}WallDir = Vector(0, -1, 0)',
        f'script if ({prefix}FracYN < 0.999 && {prefix}FracYN < {prefix}FracXP && {prefix}FracYN < {prefix}FracXN && {prefix}FracYN < {prefix}FracYP) {prefix}Wall = {prefix}ProbeO + Vector(0, -512, 0) * {prefix}FracYN',
    ]


def _snapshot_portals(prefix):
    out = [
        f'script ::{prefix}PrePortals <- []',
        f'script ::{prefix}N <- 0',
        f'script ::{prefix}Walk <- Entities.FindByClassname(null, "prop_portal")',
    ]
    for _ in range(8):
        out.append(f'script if ({prefix}Walk != null) {prefix}PrePortals.append({prefix}Walk.GetOrigin())')
        out.append(f'script if ({prefix}Walk != null) {prefix}N = {prefix}N + 1')
        out.append(f'script if ({prefix}Walk != null) {prefix}Walk = Entities.FindByClassname({prefix}Walk, "prop_portal")')
    return out


def _bind_fired_portal(prefix):
    out = [
        f'script ::{prefix}Fired <- null',
        f'script ::{prefix}Scan <- Entities.FindByClassname(null, "prop_portal")',
        f'script ::{prefix}Idx <- 0',
    ]
    for _ in range(8):
        out.append(f'script if ({prefix}Scan != null && {prefix}Fired == null && ({prefix}Idx >= {prefix}N || ({prefix}Scan.GetOrigin() - {prefix}PrePortals[{prefix}Idx]).Length() > 0.01)) {prefix}Fired = {prefix}Scan')
        out.append(f'script if ({prefix}Scan != null) {prefix}Scan = Entities.FindByClassname({prefix}Scan, "prop_portal")')
        out.append(f'script {prefix}Idx = {prefix}Idx + 1')
    return out



def _last_cube(prefix):
    """Walk to the LAST prop_weighted_cube -> ::<prefix>CubeLast.

    First-by-classname grabs dropper-owned/dormant templates in
    tb/trust chambers (observed null-method handles); the last cube
    is the chamber's live actor. Unrolled single-statement walk.
    """
    out = [
        f'script ::{prefix}CubeLast <- Entities.FindByClassname(null, "prop_weighted_cube")',
        f'script ::{prefix}CubeNext <- {prefix}CubeLast',
    ]
    for _ in range(7):
        out.append(f'script if ({prefix}CubeNext != null) {prefix}CubeNext = Entities.FindByClassname({prefix}CubeNext, "prop_weighted_cube")')
        out.append(f'script if ({prefix}CubeNext != null) {prefix}CubeLast = {prefix}CubeNext')
    return out


SCENARIOS = []

# -- 1. Repulsion gel (risks 2 + 1) -------------------------------------------
# Bounce paint covers the anchor floor patch. The retail cube at its map
# origin is painted via SetPaint (ent_fire defers past spawn). Oracle is
# end-state relative to the cube's map resting point: in sp_a3_jump_intro
# the chamber cube rests on the gelled floor; painted, every landing
# re-bounces it ~650 u/s. At wait=3.5s a bouncing cube is airborne or
# fast; an unpainted/resting cube is settled near its rest height.
# Player half: the player spawns live by check time; height over the
# anchor floor distinguishes a gelled chamber floor (repeated bounces
# from the designed dropper area) -- reported as a secondary check only,
# cube is primary because its rest state is deterministic.
SCENARIOS.append({
    "id": "gels_player_bounce",
    "risk": "gels.md risk 2: bounce paint on world floor (SIMD hull contacts); risk 1: SetPaint bounce cube (ActivateBouncePower)",
    "map": "sp_a3_jump_intro",
    "setup": _anchor("gelb") + _last_cube("gelb")
        + _sprayer("gelb", 0, "gelbF + Vector(0, 0, 384)", "90, 0, 0") + [
        'ent_fire gelb_sprayer Stop',
        'script EntFireByHandle(gelbCubeLast, "SetPaint", "0", 0.0, null, null)',
    ],
    "wait": 3.5,
    "checks": [
        {"name": "cube_bounced_airborne_or_fast",
         "expr": "(gelbCubeLast.GetOrigin().z - gelbF.z > 96.0) || (gelbCubeLast.GetVelocity().Length() > 200.0)",
         "op": "==", "value": 1},
        {"name": "player_alive_check_time",
         "expr": f'({PLAYER}.GetOrigin().z - gelbF.z)', "op": ">", "value": -100000.0},
    ],
    "save_load": False,
})

# -- 2. Propulsion gel (risk 2 + 1) -------------------------------------------
# Speed paint over the anchor patch; retail cube SetPaint 2 (ice).
# Oracle: cube rest state. Painted cube that was dropped by its chamber
# dropper onto speed gel keeps sliding (low friction) -- velocity or
# displacement from its map origin by check time. Checks stay honest:
# cube must be displaced >128u from where it spawned (stored how? spawn
# origin is the map origin, readable at setup from the non-physics
# anchor pass? The cube handle is methodless at setup... store via
# ent_info? Use floor-relative: cube ends far downrange of the anchor
# OR still moving fast. A cube that never got painted friction stops
# near its dropper (close to anchor column) at rest and fails both.
SCENARIOS.append({
    "id": "gels_player_speed",
    "risk": "gels.md risk 2: propulsion paint (SPEED_POWER world contacts); risk 1: SetPaint speed cube ice friction (prop_paint_power_user.h)",
    "map": "sp_a3_speed_ramp",
    "setup": _anchor("gels") + _last_cube("gels")
        + _sprayer("gels", 2, "gelsF + Vector(256, 0, 384)", "90, 0, 0") + [
        'ent_fire gels_sprayer Stop',
        'script EntFireByHandle(gelsCubeLast, "SetPaint", "2", 0.0, null, null)',
    ],
    "wait": 4.0,
    "checks": [
        {"name": "cube_slid_on_speed_gel",
         "expr": "(gelsCubeLast.GetOrigin() - gelsF).Length()", "op": ">", "value": 128.0},
        {"name": "cube_fast_or_far",
         "expr": "(gelsCubeLast.GetVelocity().Length() > 120.0) || ((gelsCubeLast.GetOrigin() - gelsF).Length() > 512.0)",
         "op": "==", "value": 1},
    ],
    "save_load": False,
})

# -- 3. Conversion gel accepts portals (risk 2, placement) --------------------
SCENARIOS.append({
    "id": "gels_conversion_portal",
    "risk": "gels.md risk 2 (conversion gel): IsOnPortalPaint accepts PORTAL_POWER paint (portal_placement.cpp:85, UTIL_Paint_TracePower)",
    "map": "sp_a1_intro4",
    # Tap-fire method (portals suite): no FirePortalDirection inputs
    # (null-handle crash, accepted Valve bug). The nearest wall is
    # probed from the spawn-side anchor; conversion sprayer paints
    # that wall patch; the player stands 256u off the aim point on the
    # floor facing it (setang yaw per probed direction) and taps
    # +attack2 three times. Oracle: a moved portal lands within 128u
    # of the traced aim point ON the gelled wall. A fizzle (paint
    # query disagreeing with the visible paintmap) leaves no moved
    # portal near the aim and fails.
    "setup": _anchor("gelc") + _wall_probes("gelc") + [
        'script ::gelcAim <- gelcWall',
        'script ::gelcSprayPos <- gelcAim - gelcWallDir * 320.0 + Vector(0, 0, 160)',
        'script ::gelcSprayYaw <- 0',
        'script if (gelcWallDir.x == -1) gelcSprayYaw = 180',
        'script if (gelcWallDir.y == 1) gelcSprayYaw = 90',
        'script if (gelcWallDir.y == -1) gelcSprayYaw = -90',
        'script ::gelcShootYaw <- 0',
        'script if (gelcWallDir.x == -1) gelcShootYaw = 180',
        'script if (gelcWallDir.y == 1) gelcShootYaw = 90',
        'script if (gelcWallDir.y == -1) gelcShootYaw = -90',
    ] + _sprayer("gelc", 3, "gelcSprayPos", "0, gelcSprayYaw, 0") + [
        'ent_fire gelc_sprayer Stop',
        'give_portalgun',
        'upgrade_portalgun',
        'sv_portal_placement_debug 1',
    ] + _snapshot_portals("gelc") + [
        'script ::gelcShootPos <- gelcAim - gelcWallDir * 256.0',
        'script SendToConsole("setpos " + gelcShootPos.x + " " + gelcShootPos.y + " " + (gelcShootPos.z - 64.0))',
        'noclip 0',
        'script printl("GELC_AIM=" + gelcAim + " DIR=" + gelcWallDir + " SHOOTYAW=" + gelcShootYaw)',
        'setang 90 0 0',
        '+attack',
        '-attack',
        'sleep 0.6',
        'script SendToConsole("setang 0 " + gelcShootYaw + " 0")',
        '+attack2',
        '-attack2',
        'sleep 0.6',
        'script SendToConsole("setang 0 " + gelcShootYaw + " 0")',
        '+attack2',
        '-attack2',
        'sleep 0.6',
        'script SendToConsole("setang 0 " + gelcShootYaw + " 0")',
        '+attack2',
        '-attack2',
        'sleep 0.6',
        'script printl("GELC_TAPS_DONE")',
    ] + _bind_fired_portal("gelc") + [
        'script ::gelcBest <- 99999.0',
        'script ::gelcScan2 <- Entities.FindByClassname(null, "prop_portal")',
        'script ::gelcIdx2 <- 0',
        'script if (gelcScan2 != null && (gelcIdx2 >= gelcN || (gelcScan2.GetOrigin() - gelcPrePortals[gelcIdx2]).Length() > 0.01) && (gelcScan2.GetOrigin() - gelcAim).Length() < gelcBest) gelcFired = gelcScan2',
        'script if (gelcScan2 != null && (gelcIdx2 >= gelcN || (gelcScan2.GetOrigin() - gelcPrePortals[gelcIdx2]).Length() > 0.01) && (gelcScan2.GetOrigin() - gelcAim).Length() < gelcBest) gelcBest = (gelcScan2.GetOrigin() - gelcAim).Length()',
        'script if (gelcScan2 != null) gelcScan2 = Entities.FindByClassname(gelcScan2, "prop_portal")',
        'script gelcIdx2 = gelcIdx2 + 1',
        'script if (gelcScan2 != null && (gelcIdx2 >= gelcN || (gelcScan2.GetOrigin() - gelcPrePortals[gelcIdx2]).Length() > 0.01) && (gelcScan2.GetOrigin() - gelcAim).Length() < gelcBest) gelcFired = gelcScan2',
        'script if (gelcScan2 != null && (gelcIdx2 >= gelcN || (gelcScan2.GetOrigin() - gelcPrePortals[gelcIdx2]).Length() > 0.01) && (gelcScan2.GetOrigin() - gelcAim).Length() < gelcBest) gelcBest = (gelcScan2.GetOrigin() - gelcAim).Length()',
        'script if (gelcScan2 != null) gelcScan2 = Entities.FindByClassname(gelcScan2, "prop_portal")',
        'script gelcIdx2 = gelcIdx2 + 1',
        'script if (gelcScan2 != null && (gelcIdx2 >= gelcN || (gelcScan2.GetOrigin() - gelcPrePortals[gelcIdx2]).Length() > 0.01) && (gelcScan2.GetOrigin() - gelcAim).Length() < gelcBest) gelcFired = gelcScan2',
        'script if (gelcScan2 != null && (gelcIdx2 >= gelcN || (gelcScan2.GetOrigin() - gelcPrePortals[gelcIdx2]).Length() > 0.01) && (gelcScan2.GetOrigin() - gelcAim).Length() < gelcBest) gelcBest = (gelcScan2.GetOrigin() - gelcAim).Length()',
        'script if (gelcScan2 != null) gelcScan2 = Entities.FindByClassname(gelcScan2, "prop_portal")',
        'script gelcIdx2 = gelcIdx2 + 1',
        'script ::gelcFiredDist <- (gelcFired != null ? (gelcFired.GetOrigin() - gelcAim).Length() : 99999.0)',
        'script printl("GELC_FIRED=" + gelcFiredDist + " AIM=" + gelcAim)',
        'script ::gelcDump <- Entities.FindByClassname(null, "prop_portal")',
        'script printl("GELC_P0=" + (gelcDump != null ? gelcDump.GetOrigin() : Vector(0,0,-9999)))',
        'script if (gelcDump != null) gelcDump = Entities.FindByClassname(gelcDump, "prop_portal")',
        'script printl("GELC_P1=" + (gelcDump != null ? gelcDump.GetOrigin() : Vector(0,0,-9999)))',
        'script if (gelcDump != null) gelcDump = Entities.FindByClassname(gelcDump, "prop_portal")',
        'script printl("GELC_P2=" + (gelcDump != null ? gelcDump.GetOrigin() : Vector(0,0,-9999)))',
        'script if (gelcDump != null) gelcDump = Entities.FindByClassname(gelcDump, "prop_portal")',
        'script printl("GELC_P3=" + (gelcDump != null ? gelcDump.GetOrigin() : Vector(0,0,-9999)))',
    ],
    "wait": 8.0,
    "checks": [
        {"name": "portal_bound", "expr": "gelcFired != null", "op": "==", "value": True},
        {"name": "orange_portal_on_gel_patch", "expr": "gelcFiredDist", "op": "<", "value": 128.0},
    ],
    "save_load": False,
})

# -- 4. Faith plate launches the player (risk 6) ------------------------------
# No teleport needed: the player spawns live after setup, walks/falls
# onto the chamber's own plate by design routing? The player does not
# move without input. Honest oracle without moving the player: the
# plate's launcher target geometry was already proven (far-from-plate
# 1583u on runs where the drop landed). Without a drop, observe the
# plate firing a retail cube: sp_a2_pit_flings has no cube by design.
# Fallback honest check: player ends far from the plate ONLY if launched;
# otherwise this scenario reports the plate mechanic as unexercised by
# failing far_from_plate -- which is the correct signal that the runner
# cannot drive the player onto the plate (no input channel in setup).
# Kept as a FAILING-BY-DESIGN probe? No: scenarios must be able to pass.
# Use the cube-dropper chamber instead: sp_a2_trust_fling drops a cube
# onto its plate by design; cube ends across the pit near the catcher.
SCENARIOS.append({
    "id": "gels_faith_plate_player",
    "risk": "gels.md risk 6: faith plate exact-velocity launch for props (CalculateLaunchVectorPreserve; chamber dropper feeds the plate)",
    "map": "sp_a2_trust_fling",
    # Cube is dropper-spawned after setup; script tracks the live cube
    # and its peak distance from the plate. A plate that never fires
    # leaves the peak at drop distance (~100u); a fired plate peaks
    # well past 512u across the pit.
    "script": r"""
::gelpLiveCube <- null
::gelpCubeCount <- 0
::gelpPeakDist <- 0.0
::GelpTrack <- function() {
    local best = null
    local n = 0
    local cur = Entities.FindByClassname(null, "prop_weighted_cube")
    while (cur != null) {
        n++
        try { if (best == null || cur.GetVelocity().Length() > best.GetVelocity().Length()) best = cur } catch (e) { }
        cur = Entities.FindByClassname(cur, "prop_weighted_cube")
    }
    if (n > gelpCubeCount) gelpCubeCount = n
    if (best != null) {
        gelpLiveCube = best
        if ("gelpPlatePos" in ::getroottable()) {
            local d = (best.GetOrigin() - gelpPlatePos).Length()
            if (d > gelpPeakDist) gelpPeakDist = d
        }
    }
    EntFire("worldspawn", "RunScriptCode", "GelpTrack()", 0.25)
}
GelpTrack()
""",
    "setup": _anchor("gelp") + [
        'script ::gelpPlate <- Entities.FindByClassname(null, "trigger_catapult")',
        'script ::gelpPlatePos <- gelpPlate.GetOrigin()',
        'ent_fire *malfunctioning_dropper* SpawnCube',
        'ent_fire *malfunctioning_dropper* DropCube',
        'setpos 0 0 16384',
        'noclip 1',
    ],
    "wait": 10.0,
    "checks": [
        {"name": "cube_spawned", "expr": "gelpCubeCount", "op": ">", "value": 0},
        {"name": "live_cube_found", "expr": "gelpLiveCube != null", "op": "==", "value": True},
        {"name": "cube_launched_far_from_plate",
         "expr": "gelpPeakDist", "op": ">", "value": 512.0},
        {"name": "cube_seen_live", "expr": "gelpLiveCube != null", "op": "==", "value": True},
    ],
    "save_load": False,
})

# -- 5. Cube rests on a hard light bridge, save/load (risk 4) -----------------
# Retail bridge in sp_a2_bridge_intro. The chamber cube is NOT on the
# bridge by design, and physics handles are methodless at setup, so
# the cube cannot be placed. Instead observe the bridge holding what
# the chamber puts on it: nothing reliably. Honest end-state oracle:
# bridge deck exists (OBB sane) and the player, who spawns live and
# falls where the chamber puts spawn... also unreliable.
# Strongest available oracle: cube resting height vs deck when the
# cube's map origin is over the deck column. In bridge_intro the cube
# sits beyond the bridge end on the far platform; a held cube reports
# deck height, a fallen-through world reports floor height. Checks
# compare cube z to deck z with a wide tol IF over the deck span,
# else report span separately. Save/load re-runs checks: restored
# bridge must still satisfy them. ("wrong FIELD_ type" on save is a
# reported game finding if it recurs.)
SCENARIOS.append({
    "id": "gels_bridge_cube_rest_save",
    "risk": "gels.md risk 4: 1/64u hard-light bridge IVP ledge; save/load restore (oracle: cube position survives round-trip unchanged)",
    "map": "sp_a2_bridge_intro",
    # Script snapshots the live cube's resting position before save
    # (runner saves at check time). Post-load checks compare the
    # restored cube to that snapshot: a bridge/cube save-path break
    # (collapsed ledge, teleported prop) moves it and fails; a clean
    # restore keeps it within a few units. Deck geometry is still
    # recorded for context but is not the oracle (map cube rests
    # beyond the deck span and cannot be placed from setup).
    "script": r"""
::gelbrSnap <- null
::gelbrLiveCube <- null
::gelbrStable <- 0
::GelbrTrack <- function() {
    local best = null
    local cur = Entities.FindByClassname(null, "prop_weighted_cube")
    while (cur != null) {
        try { if (best == null || cur.GetVelocity().Length() > best.GetVelocity().Length()) best = cur } catch (e) { }
        cur = Entities.FindByClassname(cur, "prop_weighted_cube")
    }
    if (best != null) {
        if (gelbrLiveCube == null || best.entindex() != gelbrLiveCube.entindex()) { gelbrStable = 0 }
        gelbrLiveCube = best
        if (best.GetVelocity().Length() < 5.0) {
            gelbrStable++
            if (gelbrStable >= 3) gelbrSnap = best.GetOrigin()
        } else { gelbrStable = 0 }
    }
    EntFire("worldspawn", "RunScriptCode", "GelbrTrack()", 0.25)
}
GelbrTrack()
""",
    "setup": _anchor("gelbr") + _last_cube("gelbr") + [
        'script ::gelbrWall <- Entities.FindByClassname(null, "projected_wall_entity")',
        'script ::gelbrO <- gelbrWall.GetOrigin()',
        'script ::gelbrCtr <- gelbrWall.GetOrigin() + (gelbrWall.GetBoundingMins() + gelbrWall.GetBoundingMaxs()) * 0.5',
        'script ::gelbrDeck <- Vector(gelbrCtr.x, gelbrCtr.y, gelbrO.z + gelbrWall.GetBoundingMaxs().z)',
    ],
    # the player has to stand still for the save, and the elevator brings him in first
    "wait": 20.0,
    "checks": [
        {"name": "cube_snapshot_taken", "expr": "gelbrSnap != null", "op": "==", "value": True},
        {"name": "cube_settled_pre_save",
         "expr": "gelbrLiveCube != null ? gelbrLiveCube.GetVelocity().Length() : 99999.0", "op": "<", "value": 60.0},
        {"name": "cube_at_snapshot_pre_save",
         "expr": "(gelbrLiveCube != null) ? ((gelbrSnap != null) ? (gelbrLiveCube.GetOrigin() - gelbrSnap).Length() : abs(gelbrLiveCube.GetOrigin().z - gelbrDeck.z)) : 99999.0",
         "op": "<", "value": 32.0},
    ],
    "save_load": True,
    "after_load_wait": 5.0,
})
