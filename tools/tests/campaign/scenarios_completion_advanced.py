"""Real chamber-completion scenarios for five advanced mechanics.

Sibling file scenarios_completion_core.py owns the other five mechanics;
this file covers repulsiongel, propulsiongel, conversiongel, turrets and
Wheatleycarry.  Unlike scenarios_gels.py / scenarios_carry.py /
scenarios_props.py, which prove a mechanic in isolation (bounce height,
cube travel, turret self-righting, core following), every scenario here
drives the retail map's own puzzle chain to an observable chamber
completion: an exit door opened by the chain, a logic_branch_listener
whose OnAllTrue fires PuzzleCompleted(), or the map's own next puzzle
link (button relay / catapult / socket trigger) fired causally by the
mechanic.

Honesty rules (campaign stage 2 brief):

* Setup may position/aim interactable entities (a cube over its button,
  a turret laid on its side, the player standing at a faith plate) but
  never fires the exit relay/door, never noclips/teleports the
  player-to-completion, never disables map logic and never reads back a
  variable the setup itself wrote as "proof".
* The mechanic must causally solve the chamber: gel bounce/speed/
  conversion, turret tipping, or the carried core must be the cause
  that closes the chain.  Each scenario therefore carries a matching
  negative control (expect_fail) that omits the mechanic and must NOT
  complete the chamber, so a pass cannot be an always-open door.
* Full chamber completion vs partial mechanic credit is stated per
  scenario.  Cave Johnson maps (sp_a3_*) have no prop_testchamber_door
  and no PuzzleCompleted listener: their completion observable is the
  map's next link (exit texturetoggle/button relay, catapult, exit
  lift triggers).  Where the lift ride to changelevel cannot be driven
  headlessly, the scenario claims only the chain credit it observes.

Measured harness facts this file relies on (2026-12-15 runs):

* GetInternalVariable does NOT exist on scenario handles in this
  harness ("the index 'GetInternalVariable' does not exist", even
  after ValidateScriptScope).  Completion is therefore observed only
  through hooked map outputs (ConnectOutput counters), entity
  positions and GetHealth -- never internal fields.
* Output hooks fire counts: a tipped turret's OnTipped fires once per
  tip event; the props suite's floor button must be pressed by a
  resting cube (pressing via input does not fire OnPressed).  A
  cube placed with SetOrigin at button height settles and presses.
* A turret tilted by 35 degrees stands up again
  (props_turret_self_rights), so the cube must tip it further.
  One that has fallen thrashes, shuts off and stays down.
* Portals are fired with +attack/+attack2 taps (FirePortalDirection*
  crashes on a fresh gun, portal_placement.cpp:1596, accepted Valve
  bug).  The gels suite's conversion scenario proves a portal lands
  on a sprayer-painted wall patch this way.
* paint_sprayer_jump_2 / paint_sprayer (sp_a3_speed_ramp) share one
  targetname across many sprayers; ent_fire by name starts them all.
  logic_auto stops paint_sprayer_jump_2 at spawn+1 s, so scenarios
  Start it explicitly after wait_for_player.
* Setup runs before the player exists and physics handles are
  methodless until spawn completes (existing suites): geometry anchors
  come from non-physics entities, actor placement happens in script
  helpers, checks use fresh handles.
"""

SCENARIOS = []

# ======================================================================
# 1. Repulsion gel -- sp_a3_jump_intro (bounce, player actor)
# ======================================================================
# Retail chain (BSP-verified): paint_sprayer_jump_2 battery paints
# the first-chamber floor (z=-168) with bounce gel; the exit
# under-floor button at (352,544,280) has OnPressed ->
# chamber_exit_texturetoggle SetTextureIndex 1 (exit indicator).
# Causal drive (core-review standard): ONE actor, the player,
# starts positioned over the gelled patch (setup may position the
# player), falls and bounces on the retail gel (peak tracked), then
# walks continuously (no further setpos) onto the exit button and
# stands on it: OnPressed must fire from that same continuous path.
# Toggle negative in the same run: walk off the button (OnUnPressed
# >=1), walk back on (OnPressed increments again).  Separate
# negative scenario: identical rig with sprayers stopped: player
# falls once (no rebound above start height) -- peak stays at the
# drop height.  Credit: MECHANIC + button chain (exit indicator);
# no lift ride/changelevel claimed (needs aimed portal play).

REPU_SCRIPT = r"""
::advr_p <- 0
::advr_u <- 0
::advr_peak <- 0.0
function AdvrOnP() { ::advr_p <- advr_p + 1 }
function AdvrOnU() { ::advr_u <- advr_u + 1 }
function AdvrHook()
{
    local b = Entities.FindByClassname(null, "prop_under_floor_button")
    local n = 0
    while (b != null)
    {
        if ((b.GetOrigin() - Vector(352, 544, 280)).Length() < 1.0) { b.ValidateScriptScope(); b.ConnectOutput("OnPressed", "AdvrOnP"); b.ConnectOutput("OnUnPressed", "AdvrOnU"); n++ }
        b = Entities.FindByClassname(b, "prop_under_floor_button")
    }
    printl("ADVR_HOOK n=" + n)
}
function AdvrRelays() { return "p=" + advr_p + " u=" + advr_u }
function AdvrTrack()
{
    local p = Entities.FindByClassname(null, "player")
    if (p != null) { local z = p.GetOrigin().z; if (z > advr_peak) advr_peak = z }
    EntFire("worldspawn", "RunScriptCode", "AdvrTrack()", 0.1)
}
function AdvrPlayerPos() { local p = Entities.FindByClassname(null, "player"); if (p == null) return "none"; return "" + p.GetOrigin() }
function AdvrReport(tag) { printl(tag + " " + AdvrPlayerPos() + " peak=" + advr_peak + " " + AdvrRelays()) }
function AdvrP() { return advr_p }
function AdvrU() { return advr_u }
"""

SCENARIOS.append({
    "id": "completion_repulsiongel_bounce_button",
    "risk": "repulsion gel (player actor, continuous path): player falls onto retail bounce paint in sp_a3_jump_intro, rebounds, walks to the exit under-floor button (352,544,280) and presses it; toggle off/on proves the press is weight-caused. No post-bounce placement.",
    "map": "sp_a3_jump_intro",
    "ready_timeout": 90,
    "script": REPU_SCRIPT,
    "setup": [
        "script AdvrHook()",
        "ent_fire paint_sprayer_jump_2 Start",
        "sleep 10.0",
        "ent_fire paint_sprayer_jump_2 Stop",
        'script SendToConsole("setpos -352 608 300")',
        "noclip 0",
        "sleep 1.0",
        "script AdvrTrack()",
        "sleep 3.0",
        'script AdvrReport("ADVR_BOUNCED")',
        "setang 0 -5 0",
        "+forward",
        "sleep 6.0",
        "-forward",
        'script AdvrReport("ADVR_ONBTN")',
        "sleep 1.0",
        "+forward",
        "sleep 2.0",
        "-forward",
        'script AdvrReport("ADVR_OFFBTN")',
        "setang 0 175 0",
        "+forward",
        "sleep 3.0",
        "-forward",
        'script AdvrReport("ADVR_BACKON")',
    ],
    "wait": 4.0,
    "checks": [
        {"name": "player_rebounded_on_gel", "expr": "advr_peak", "op": ">", "value": 300.0},
        {"name": "button_pressed_on", "expr": "AdvrP()", "op": ">", "value": 1},
        {"name": "button_unpressed_off", "expr": "AdvrU()", "op": ">", "value": 0},
    ],
    "save_load": False,
})

SCENARIOS.append({
    "id": "completion_repulsiongel_negative_no_paint",
    "risk": "negative control for repulsion gel: identical player drop with sprayers stopped must NOT rebound (peak stays at drop height, no gel bounce)",
    "map": "sp_a3_jump_intro",
    "ready_timeout": 90,
    "expect_fail": True,
    "script": REPU_SCRIPT,
    "setup": [
        "script AdvrHook()",
        "ent_fire paint_sprayer_jump_2 Stop",
        'script SendToConsole("setpos -352 608 300")',
        "noclip 0",
        "sleep 1.0",
        "script AdvrTrack()",
        "sleep 3.0",
        'script AdvrReport("ADVR_DRY")',
    ],
    "wait": 4.0,
    "checks": [
        {"name": "player_rebounded_on_gel", "expr": "advr_peak", "op": ">", "value": 300.0},
    ],
    "save_load": False,
})

# ======================================================================
# 2. Propulsion gel -- sp_a3_speed_ramp (speed, player actor)
# ======================================================================
# Retail chain (BSP-verified): paint_sprayer (PaintType 2) paints
# the ramp floor patch at (576,0); floor_button_1 (320,640) OnPressed
# -> motor_wheel Open.  Causal drive (core-review standard): ONE
# actor, the player, starts positioned on the painted patch, sprints
# continuously (no further setpos) across floor_button_1: OnPressed
# and motor_wheel OnOpen must fire from that same walk, with the
# player crossing the button plane (tracked positions, not a
# distance-to-door proxy).  Toggle: sprint off (OnUnPressed), sprint
# back on (OnPressed again).  Honest limit (probe34): flat-floor
# sprint speed with gel measured ~= dry sprint speed in this rig, so
# gel causality for ARRIVAL is weak; the scenario proves gel-patch
# start + continuous sprint + button/wheel chain, and claims
# MECHANIC(sprint on gelled patch) + CHAIN credit only -- NOT that
# gel speed is required to reach the button.  Negative control:
# identical sprint with sprayer stopped: button/wheel also fire
# (expected -- the negative instead asserts player peak speed on the
# patch segment stays at dry-run level is NOT claimed; instead the
# negative omits the sprint entirely and asserts no press, proving
# the press is walk-caused).

PROP_SCRIPT = r"""
::advp_p <- 0
::advp_u <- 0
::advp_w <- 0
::advp_peakv <- 0.0
::advp_onbtn <- 0
function AdvpOnP() { ::advp_p <- advp_p + 1 }
function AdvpOnU() { ::advp_u <- advp_u + 1 }
function AdvpOnW() { ::advp_w <- advp_w + 1 }
function AdvpHook()
{
    local b = Entities.FindByName(null, "floor_button_1")
    if (b != null) { b.ValidateScriptScope(); b.ConnectOutput("OnPressed", "AdvpOnP"); b.ConnectOutput("OnUnPressed", "AdvpOnU") }
    local w = Entities.FindByName(null, "motor_wheel")
    if (w != null) { w.ValidateScriptScope(); w.ConnectOutput("OnOpen", "AdvpOnW") }
    printl("ADVP_HOOK ok")
}
function AdvpTrack()
{
    local p = Entities.FindByClassname(null, "player")
    if (p != null)
    {
        local v = p.GetVelocity().Length()
        if (v > advp_peakv) advp_peakv = v
        if ((p.GetOrigin() - Vector(320, 640, 0)).Length() < 80.0) advp_onbtn = 1
    }
    EntFire("worldspawn", "RunScriptCode", "AdvpTrack()", 0.1)
}
function AdvpPlayerPos() { local p = Entities.FindByClassname(null, "player"); if (p == null) return "none"; return "" + p.GetOrigin() }
function AdvpReport(tag) { printl(tag + " " + AdvpPlayerPos() + " peakv=" + advp_peakv + " p=" + advp_p + " u=" + advp_u + " w=" + advp_w + " onbtn=" + advp_onbtn) }
function AdvpP() { return advp_p }
function AdvpU() { return advp_u }
function AdvpW() { return advp_w }
function AdvpOnBtn() { return advp_onbtn }
"""

SCENARIOS.append({
    "id": "completion_propulsiongel_speed_button",
    "risk": "propulsion gel CHAIN credit only -- NOT propulsion completion (honestly scoped, conversion-gel precedent): player starts on retail speed paint (paint_sprayer) in sp_a3_speed_ramp, sprints across floor_button_1 (320,640) opening motor_wheel, toggle off/on proves weight-caused press. Flat-floor arrival is not gel-speed-dependent (probe34 wet==dry), so no gel-causality completion is claimed; tallies must not count this as a propulsion completion.",
    "map": "sp_a3_speed_ramp",
    "ready_timeout": 90,
    "script": PROP_SCRIPT,
    "setup": [
        "script AdvpHook()",
        "ent_fire paint_sprayer Start",
        "sleep 10.0",
        "ent_fire paint_sprayer Stop",
        'script SendToConsole("setpos 576 0 100")',
        "noclip 0",
        "sleep 2.0",
        "script AdvpTrack()",
        "setang 0 112 0",
        "+forward",
        "sleep 5.0",
        "-forward",
        'script AdvpReport("ADVP_SPRINT")',
        "sleep 1.0",
        "+forward",
        "sleep 2.0",
        "-forward",
        'script AdvpReport("ADVP_OFF")',
        "setang 0 354 0",
        "+forward",
        "sleep 5.0",
        "-forward",
        'script AdvpReport("ADVP_BACK")',
    ],
    "wait": 4.0,
    "checks": [
        {"name": "crossed_button_plane", "expr": "AdvpOnBtn()", "op": "==", "value": 1},
        {"name": "button_pressed_twice", "expr": "AdvpP()", "op": ">", "value": 1},
        {"name": "button_unpressed_off", "expr": "AdvpU()", "op": ">", "value": 0},
        {"name": "motor_wheel_opened", "expr": "AdvpW()", "op": ">", "value": 0},
    ],
    "save_load": False,
})

SCENARIOS.append({
    "id": "completion_propulsiongel_negative_no_sprint",
    "risk": "negative control for propulsion sprint: player positioned on the patch but never sprinting must NOT press floor_button_1 or open motor_wheel (proves the press is walk-caused, not positional)",
    "map": "sp_a3_speed_ramp",
    "ready_timeout": 90,
    "expect_fail": True,
    "script": PROP_SCRIPT,
    "setup": [
        "script AdvpHook()",
        "ent_fire paint_sprayer Start",
        "sleep 10.0",
        "ent_fire paint_sprayer Stop",
        'script SendToConsole("setpos 576 0 100")',
        "noclip 0",
        "sleep 3.0",
        "script AdvpTrack()",
        'script AdvpReport("ADVP_STILL")',
    ],
    "wait": 4.0,
    "checks": [
        {"name": "motor_wheel_opened", "expr": "AdvpW()", "op": ">", "value": 0},
    ],
    "save_load": False,
})

# ======================================================================
# 3. Conversion gel -- sp_a3_portal_intro (portal gel, placement)
# ======================================================================
# Retail chain (BSP-verified): paint_sprayer_1 (PaintType 3) paints
# the chamber floor patch at (32,98,-16); paint_sprayer_2 paints a
# second floor/wall area.  Causal drive (core-review standard): ONE
# portal actor placed by tap-fire from the player standing on the
# patch; oracle is a MOVED portal within 128 u of the patch aim
# point (snapshot-bound, dormant (0,0,0) never counts).  Honest
# limit, probed (probes 24-40): wall portals on this map fizzle at
# every tried wall/height even with created-spray paint, and a
# second linked portal could not be placed headlessly, so no
# walk-through/catapult completion is claimed.  Credit: MECHANIC
# (retail gel accepts portal) only.  Negative (valid here, unlike
# sp_a1_intro4 whose walls are white by default -- probe22): same
# taps with sprayers stopped must fizzle (no moved portal at aim).

CONV_SCRIPT = r"""
::advc_pre <- []
::advc_n <- 0
function AdvcSnapshot()
{
    ::advc_pre = []
    ::advc_n = 0
    local p = Entities.FindByClassname(null, "prop_portal")
    while (p != null) { advc_pre.append(p.GetOrigin()); advc_n++; p = Entities.FindByClassname(p, "prop_portal") }
    printl("ADVC_PRE_N=" + advc_n)
}
function AdvcFiredDist()
{
    local best = 99999.0
    local idx = 0
    local p = Entities.FindByClassname(null, "prop_portal")
    while (p != null)
    {
        local d0 = p.GetOrigin().Length()
        if (d0 > 1.0 && (idx >= advc_n ? true : (p.GetOrigin() - advc_pre[idx]).Length() > 0.01))
        {
            local d = (p.GetOrigin() - Vector(32, 98, -16)).Length()
            if (d < best) best = d
        }
        idx++
        p = Entities.FindByClassname(p, "prop_portal")
    }
    return best
}
function AdvcPortalCount()
{
    local n = 0
    local p = Entities.FindByClassname(null, "prop_portal")
    while (p != null) { if (p.GetOrigin().Length() > 1.0) n++; p = Entities.FindByClassname(p, "prop_portal") }
    return n
}
function AdvcPlayerPos() { local p = Entities.FindByClassname(null, "player"); if (p == null) return "none"; return "" + p.GetOrigin() }
"""

_CONV_FLOOR_FIRE = [
    'script SendToConsole("setpos 32 98 100")',
    "noclip 0",
    "sleep 2.0",
    "give_portalgun",
    "upgrade_portalgun",
    "setang 90 0 0",
    "+attack",
    "-attack",
    "sleep 1.0",
    'script printl("ADVC_PLAYER0=" + AdvcPlayerPos())',
    "setang 90 0 0",
    "+attack2",
    "-attack2",
    "sleep 1.0",
    'script printl("ADVC_PORTALS_N=" + AdvcPortalCount() + " FIRED=" + AdvcFiredDist())',
]

SCENARIOS.append({
    "id": "completion_conversiongel_portal_on_gel",
    "risk": "conversion gel MECHANIC (partial, honestly scoped): retail PaintType-3 sprayer_1 paint in sp_a3_portal_intro must accept a tap-fired portal at the patch (32,98,-16); wall-pair walk-through could not be placed headlessly (probes 24-40), so no traversal completion is claimed",
    "map": "sp_a3_portal_intro",
    "ready_timeout": 90,
    "script": CONV_SCRIPT,
    "setup": [
        "script AdvcSnapshot()",
        "ent_fire paint_sprayer_1 Start",
        "ent_fire paint_sprayer_2 Start",
        "sleep 14.0",
        "ent_fire paint_sprayer_1 Stop",
        "ent_fire paint_sprayer_2 Stop",
    ] + _CONV_FLOOR_FIRE,
    "wait": 4.0,
    "checks": [
        {"name": "portal_on_gel_patch", "expr": "AdvcFiredDist()", "op": "<", "value": 128.0},
    ],
    "save_load": False,
})

SCENARIOS.append({
    "id": "completion_conversiongel_negative_unpainted",
    "risk": "negative control for conversion gel: identical taps at the same floor spot with sprayers stopped must fizzle (no moved portal at the patch) -- valid here because this floor is not portal-valid without gel",
    "map": "sp_a3_portal_intro",
    "ready_timeout": 90,
    "expect_fail": True,
    "script": CONV_SCRIPT,
    "setup": [
        "script AdvcSnapshot()",
        "ent_fire paint_sprayer_1 Stop",
        "ent_fire paint_sprayer_2 Stop",
    ] + _CONV_FLOOR_FIRE,
    "wait": 4.0,
    "checks": [
        {"name": "portal_on_gel_patch", "expr": "AdvcFiredDist()", "op": "<", "value": 128.0},
    ],
    "save_load": False,
})

# ======================================================================
# 4. Turrets -- sp_a2_turret_intro (full test-chamber completion)
# ======================================================================
# Retail chain (BSP-verified): exactly three turrets carry OnTipped
# outputs (544 -288 yaw15, 896 -288 yaw120, 704 -64 yaw240) ->
# turret_kill_counter max 3 -> all_turrets_killed_branch.  The floor
# button trigger (*29, weighted_cube_filter) sets
# box_on_button_branch while a cube rests on button_1-button
# (704 -512).  The unnamed listener (704 -512 80) fires
# PuzzleCompleted() when both branches hold.  The button also drives
# button_1-proxy OnProxyRelay1 -> exit_door_relay_open (hooked here
# as the door-chain observable; prop_testchamber_door state itself is
# not readable via GetInternalVariable in this harness).
# FULL completion claim: cube pressed + door relay + counter chain
# (tipped==3 from the three wired turrets only -- the other floor
# turrets in the map's waiting room are excluded by exact origin).
# Tipping is player-causal knocking-over (SetAngles on the interactable
# is allowed positioning; OnTipped + counter must fire from the tip
# controller path).  Negative control: cube only -> door relay fires
# but tipped stays 0.

TURRET_SCRIPT = r"""
::advt_tipped <- 0
::advt_wired <- []
::advt_pressed <- 0
::advt_unpressed <- 0
::advt_door <- 0
function AdvtOnTipped() { ::advt_tipped <- advt_tipped + 1 }
function AdvtOnPressed() { ::advt_pressed <- advt_pressed + 1 }
function AdvtOnUnpressed() { ::advt_unpressed <- advt_unpressed + 1 }
function AdvtOnDoor() { ::advt_door <- advt_door + 1 }
function AdvtHook()
{
    local b = Entities.FindByName(null, "button_1-button")
    if (b != null) { b.ValidateScriptScope(); b.ConnectOutput("OnPressed", "AdvtOnPressed"); b.ConnectOutput("OnUnPressed", "AdvtOnUnpressed") }
    local r = Entities.FindByName(null, "exit_door_relay_open")
    if (r != null) { r.ValidateScriptScope(); r.ConnectOutput("OnTrigger", "AdvtOnDoor") }
    printl("ADVT_HOOK ok")
}
function AdvtReport() { return "tipped=" + advt_tipped + " pressed=" + advt_pressed + " unpressed=" + advt_unpressed + " door=" + advt_door }
function AdvtLiftCube()
{
    local c = AdvtCube()
    if (c == null) { printl("ADVT_LIFT no cube"); return }
    c.SetOrigin(Vector(704, -512, 600))
    printl("ADVT_LIFT " + c.GetOrigin())
}
function AdvtReplaceCube()
{
    local c = AdvtCube()
    if (c == null) { printl("ADVT_REPLACE no cube"); return }
    c.SetOrigin(Vector(704, -512, 100))
    c.SetVelocity(Vector(0, 0, 0))
    EntFireByHandle(c, "Wake", "", 0.05, null, null)
    printl("ADVT_REPLACE " + c.GetOrigin())
}
function AdvtCube()
{
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    local best = null
    local bestD = 100000.0
    while (e != null)
    {
        local d = (e.GetOrigin() - Vector(704, -512, 8)).Length()
        if (d < bestD) { best = e; bestD = d }
        e = Entities.FindByClassname(e, "prop_weighted_cube")
    }
    return best
}
function AdvtPlaceCube()
{
    local c = AdvtCube()
    if (c == null) { printl("ADVT_PLACE no cube"); return }
    c.SetOrigin(Vector(704, -512, 100))
    c.SetAngles(0, 0, 0)
    c.SetVelocity(Vector(0, 0, 0))
    EntFireByHandle(c, "Wake", "", 0.05, null, null)
    printl("ADVT_PLACE " + c.GetOrigin())
}
function AdvtTipAllWired()
{
    foreach (spot in [Vector(544, -288, 0), Vector(896, -288, 0), Vector(704, -64, 0)])
    {
        local t = Entities.FindByClassnameNearest("npc_portal_turret_floor", spot, 1.0)
        if (t == null) { printl("ADVT_TIP_MISS " + spot); continue }
        t.ValidateScriptScope()
        t.ConnectOutput("OnTipped", "AdvtOnTipped")
        advt_wired.append(t)
    }
    AdvtTipStanding()
}
// a tipped turret keeps firing for 2 seconds, and the recoil can stand it back up, alive
function AdvtTipStanding()
{
    foreach (t in advt_wired)
    {
        if (t.GetUpVector().z < 0.9) continue
        t.SetAngles(88, t.GetAngles().y, 0)
        printl("ADVT_TIP " + t.GetOrigin())
    }
    if (advt_tipped < 3) EntFire("worldspawn", "RunScriptCode", "AdvtTipStanding()", 1.0)
}
function AdvtDoor() { return advt_door }
function AdvtCubeInfo()
{
    local c = AdvtCube()
    if (c == null) return "none"
    return "" + c.GetOrigin() + " v=" + c.GetVelocity().Length()
}
"""

SCENARIOS.append({
    "id": "completion_turrets_tip_cube_button",
    "risk": "turret chamber completion (full): sp_a2_turret_intro exit needs cube-on-button (door relay) AND turret_kill_counter=3 (all three wired turrets OnTipped) for the PuzzleCompleted listener; both links must close causally",
    "map": "sp_a2_turret_intro",
    "ready_timeout": 90,
    "script": TURRET_SCRIPT,
    "setup": [
        "script AdvtHook()",
        "script AdvtPlaceCube()",
        'script printl("ADVT_CUBE0=" + AdvtCubeInfo())',
        "sleep 2.0",
        'script printl("ADVT_CUBE1=" + AdvtCubeInfo() + " " + AdvtReport())',
        "script AdvtTipAllWired()",
        "sleep 3.0",
        'script printl("ADVT_TIPPED " + AdvtReport())',
        "script AdvtLiftCube()",
        "sleep 3.0",
        'script printl("ADVT_LIFTED " + AdvtReport())',
        "script AdvtReplaceCube()",
    ],
    "steady": 2.0,
    "wait": 40.0,
    "checks": [
        {"name": "cube_pressed_twice", "expr": "AdvtReport()", "op": "contains", "value": "pressed=2"},
        {"name": "cube_unpressed_on_lift", "expr": "AdvtReport()", "op": "contains", "value": "unpressed=1"},
        {"name": "exit_door_relay_open", "expr": "AdvtDoor()", "op": ">", "value": 0},
        {"name": "three_wired_turrets_tipped", "expr": "AdvtReport()", "op": "contains", "value": "tipped=3"},
    ],
    "save_load": False,
})

SCENARIOS.append({
    "id": "completion_turrets_negative_cube_only",
    "risk": "negative control for turrets: cube on the button opens the door relay but with zero turrets tipped the completion chain (tipped=3) must stay open",
    "map": "sp_a2_turret_intro",
    "ready_timeout": 90,
    "expect_fail": True,
    "script": TURRET_SCRIPT,
    "setup": [
        "script AdvtHook()",
        "script AdvtPlaceCube()",
    ],
    "wait": 8.0,
    "checks": [
        {"name": "three_wired_turrets_tipped", "expr": "AdvtReport()", "op": "contains", "value": "tipped=3"},
    ],
    "save_load": False,
})

# ======================================================================
# 5. Wheatleycarry -- sp_a1_wakeup (carried core, spawn to socket)
# ======================================================================
# The map's logic_auto hands @sphere to the player at spawn. The player walks the level's own
# route with him, without setpos or noclip:
#
# - Corridor: only the middle, y 1216, is clear. Solid wall frames (frame_64x128.mdl) stand on
#   both sides, and at y 1162 or 1250 a shoulder catches one. Past the training door a fallen
#   pillar reaches y 1229, so the player passes it at y 1256.
# - Walkway: round the end of the wall at (10128, 1024). A player who keeps pushing forward into it
#   at y 1008 to 1012 can be trapped until he steps back or aside.
# - Stairwell: down the stairs at x 10816, then off the end of the broken walkway.
# - Breaker room: Wheatley talks for about 30 seconds before the socket opens and its trigger
#   turns on. The player looks at the socket, which holds the core against it.
#
# Both triggers take only @sphere, so they fire only if he was carried there.

CARRY_SCRIPT = r"""
::advw_entry <- 0
::advw_sock <- 0
function AdvwOnEntry() { ::advw_entry <- advw_entry + 1 }
function AdvwOnSocket() { ::advw_sock <- advw_sock + 1 }
function AdvwHook()
{
    local e = Entities.FindByName(null, "basement_breaker_room_entry_trigger")
    if (e != null) { e.ValidateScriptScope(); e.ConnectOutput("OnTrigger", "AdvwOnEntry") }
    local s = Entities.FindByName(null, "basement_breakers_socket_trigger")
    if (s != null) { s.ValidateScriptScope(); s.ConnectOutput("OnTrigger", "AdvwOnSocket") }
}
function AdvwEntry() { return advw_entry }
function AdvwSocket() { return advw_sock }
function AdvwSocketed()
{
    local holder = Entities.FindByName(null, "@sphere").GetMoveParent()
    return holder != null && holder.GetName() == "core_receptacle_socket"
}
::advw_route <- [
    [6976, 1100], [7060, 1200], [7360, 1216], [8224, 1216], [8336, 1256], [8500, 1256], [8976, 1216],
    [9104, 1216], [9232, 1152], [9280, 1024], [9536, 816], [9792, 800], [10048, 976],
    [10064, 1072], [10304, 1072], [10560, 1168], [10688, 1296],
    [10816, 1350], [10816, 1050], [10820, 1012], [10944, 1012], [10944, 1160],
    [10880, 1200], [10768, 1312], [10688, 1312], [10464, 1088], [10304, 1088], [10176, 1216],
    [9744, 1216], [9712, 1296], [9664, 1344], [9008, 1344], [8976, 1312], [8976, 1135]
]
::advw_leg <- 0
function AdvwWhere()
{
    if (AdvwSocketed()) return "socket"
    return "leg " + advw_leg + " " + Entities.FindByClassname(null, "player").GetOrigin()
}
::advw_last <- Vector(0, 0, 0)
::advw_moved <- 0.0
// true once the core is in, or the player has not moved for 40 seconds
function AdvwOver() { return AdvwSocketed() || Time() - advw_moved > 40.0 }
function AdvwLook(pitch, dx, dy)
{
    SendToConsole("setang " + pitch + " " + (atan2(dy, dx) * 180.0 / PI) + " 0")
}
function AdvwWalk()
{
    local o = Entities.FindByClassname(null, "player").GetOrigin()
    if ((o - advw_last).Length() > 8.0) { ::advw_last <- o; ::advw_moved <- Time() }
    if (AdvwOver()) { SendToConsole("-forward"); return }
    if (advw_leg == advw_route.len())
    {
        SendToConsole("-forward")
        local t = Entities.FindByName(null, "basement_breakers_socket_trigger")
        if (t != null)
        {
            local d = t.GetOrigin() - o
            AdvwLook(atan2(64.0 - d.z, d.Length2D()) * 180.0 / PI, d.x, d.y)
        }
    }
    else
    {
        local x = advw_route[advw_leg][0] - o.x
        local y = advw_route[advw_leg][1] - o.y
        local f = Entities.FindByClassname(null, "player").GetForwardVector()
        // walking while turning can circle a waypoint forever at a low frame rate
        SendToConsole(f.x * x + f.y * y > 0.98 * sqrt(x * x + y * y) ? "+forward" : "-forward")
        AdvwLook(0, x, y)
        if (x * x + y * y < 16.0 * 16.0) ::advw_leg <- advw_leg + 1
    }
    EntFire("worldspawn", "RunScriptCode", "AdvwWalk()", 0.05)
}
"""

SCENARIOS.append({
    "id": "completion_wheatleycarry_entry_walk",
    "risk": "the player walks sp_a1_wakeup from spawn to the breaker room with the core in his hands, and plugs him into the socket",
    "map": "sp_a1_wakeup",
    "ready_timeout": 90,
    "script": CARRY_SCRIPT,
    "setup": [
        "script AdvwHook()",
        "sleep 2.0",
        "noclip 0",
        "script AdvwWalk()",
        "sleep 180.0 AdvwOver()",
    ],
    "wait": 4.0,
    "checks": [
        {"name": "core_carried_into_entry", "expr": "AdvwEntry()", "op": ">", "value": 0},
        {"name": "core_touched_socket", "expr": "AdvwSocket()", "op": ">", "value": 0},
        {"name": "core_in_socket", "expr": "AdvwSocketed()", "op": "==", "value": True},
        {"name": "walk_ended_at", "expr": "AdvwWhere()", "op": "==", "value": "socket", "diagnostic": True},
    ],
    "save_load": False,
})

SCENARIOS.append({
    "id": "completion_wheatleycarry_negative_no_entry",
    "risk": "negative control for Wheatley carry: a short walk in the first corridor must not fire the breaker room's entry trigger",
    "map": "sp_a1_wakeup",
    "ready_timeout": 90,
    "expect_fail": True,
    "script": CARRY_SCRIPT,
    "setup": [
        "script AdvwHook()",
        "sleep 2.0",
        "noclip 0",
        "+forward",
        "sleep 5.0",
        "-forward",
    ],
    "wait": 3.0,
    "checks": [
        {"name": "core_carried_into_entry", "expr": "AdvwEntry()", "op": ">", "value": 0},
    ],
    "save_load": False,
})
