#!/usr/bin/env python3
"""The five core puzzle parts, each in the chamber that teaches it.

Each scenario takes the chamber's own dropper cube through the part it tests. The puzzle parts must
do the work: the checks count the map's own outputs (OnPressed, OnPowered, OnFullyOpen) and measure
how far the cube went.

* Cube: it holds the button down, the button comes up when the cube is lifted, and goes down again.
* Laser: the player walks through the trigger that starts it. A reflection cube turns it into the
  catcher, which raises the stairs. Taking the cube away unpowers the catcher.
* Light bridge: it holds the cube, and the player carries the cube across it.
* Funnel: it carries the cube.
* Faith plate: it launches the cube.

The last three then lift the cube and put it on the button, which must open the exit. A script can
not play the part in between, so these do not show that a chamber can be finished.

A prop moved with SetOrigin needs a Wake. `sleep N` waits N seconds, in game time on Linux.
"""


READY = 90


def _check(name, expr, op, value, diagnostic=False):
    # diagnostic=True: recorded and printed, but never decides PASS/FAIL.
    # Used for walker-stuck so a stuck timeout can never read as success.
    check = {"name": name, "expr": expr, "op": op, "value": value}
    if diagnostic:
        check["diagnostic"] = True
    return check


# ---------------------------------------------------------------------------
# 1. Cube and button (sp_a1_intro1)
# button_1 OnPressed fires its proxy, then button_pressed_relay, then door_open_rl_1
# ---------------------------------------------------------------------------
CUBE_BUTTON_SCRIPT = r"""
::cc_pressed <- 0
::cc_unpressed <- 0
::cc_door <- 0
::cc_exit_open <- 0
::cc_exit_fully <- 0
::cc_appr <- 0
::cc_touch <- 0
::cc_relay <- 0
function OnPressed() { ::cc_pressed <- cc_pressed + 1 }
function OnUnpressed() { ::cc_unpressed <- cc_unpressed + 1 }
function OnDoor() { ::cc_door <- cc_door + 1 }
function OnExitOpen() { ::cc_exit_open <- cc_exit_open + 1 }
function OnExitFully() { ::cc_exit_fully <- cc_exit_fully + 1 }
function OnAppr() { ::cc_appr <- cc_appr + 1 }
function OnTouch() { ::cc_touch <- cc_touch + 1 }
function OnRelay() { ::cc_relay <- cc_relay + 1 }
function Hook()
{
    local b = Entities.FindByName(null, "button_1-button")
    if (b == null) { printl("CC_HOOK missing button"); return }
    b.ValidateScriptScope()
    b.ConnectOutput("OnPressed", "OnPressed")
    b.ConnectOutput("OnUnPressed", "OnUnpressed")
    local r = Entities.FindByName(null, "door_open_rl_1")
    if (r != null) {
        r.ValidateScriptScope()
        r.ConnectOutput("OnTrigger", "OnDoor")
    }
    local d = Entities.FindByName(null, "@exit_door-testchamber_door")
    if (d != null) {
        d.ValidateScriptScope()
        d.ConnectOutput("OnOpen", "OnExitOpen")
        d.ConnectOutput("OnFullyOpen", "OnExitFully")
    }
    local rel = Entities.FindByName(null, "@exit_door-door_open_relay")
    if (rel != null) {
        rel.ValidateScriptScope()
        rel.ConnectOutput("OnTrigger", "OnRelay")
    }
    local t = Entities.FindByName(null, "@exit_door-player_in_door_trigger")
    if (t != null) {
        t.ValidateScriptScope()
        t.ConnectOutput("OnStartTouch", "OnTouch")
    }
    local ap = Entities.FindByClassname(null, "trigger_once")
    while (ap != null) {
        if ((ap.GetOrigin() - Vector(-687.5, 4007, 2737)).Length() < 2) {
            ap.ValidateScriptScope()
            ap.ConnectOutput("OnTrigger", "OnAppr")
            ap.ConnectOutput("OnStartTouch", "OnAppr")
            printl("CC_APPR_HOOKED " + ap.GetOrigin())
        }
        ap = Entities.FindByClassname(ap, "trigger_once")
    }
    printl("CC_HOOK ok")
}
function Spawn()
{
    local m = Entities.FindByName(null, "entity_box_maker_rm1")
    if (m == null) { printl("CC_SPAWN missing maker"); return }
    m.__KeyValueFromString("EntityTemplate", "box_template_rm1")
    EntFireByHandle(m, "ForceSpawn", "", 0, null, null)
    printl("CC_SPAWN fired")
}
function Place()
{
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    if (e == null) { printl("CC_PLACE no cube"); return }
    e.SetOrigin(Vector(-624, 4432, 2722))
    e.SetAngles(0, 0, 0)
    e.SetVelocity(Vector(0, 0, 0))
    EntFireByHandle(e, "Wake", "", 0.1, null, null)
    printl("CC_PLACE " + e.GetOrigin())
}
function Lift()
{
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    if (e == null) return
    e.SetOrigin(Vector(-624, 4432, 3100))
    EntFireByHandle(e, "Wake", "", 0, null, null)
    printl("CC_LIFT " + e.GetOrigin())
}
function PressedN() { return cc_pressed }
function UnpressedN() { return cc_unpressed }
function DoorN() { return cc_door }
function Distance()
{
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    if (e == null) return 9999.0
    return (e.GetOrigin() - Vector(-624, 4432, 2680)).Length()
}

"""

# ---------------------------------------------------------------------------
# 2. Laser and catcher (sp_a2_laser_stairs)
# the trigger at (-1120,-352,-32) turns 04_laser on after 4.5 s, and catcher_1 raises the stairs
# ---------------------------------------------------------------------------
LASER_STAIRS_SCRIPT = r"""
::cl_powered <- 0
::cl_unpowered <- 0
::cl_exit_open <- 0
::cl_exit_fully <- 0
::cl_exit_button <- 0
::cl_exit_unpressed <- 0
::cl_turntrig <- 0
::cl_touch <- 0
function OnPowered() { ::cl_powered <- cl_powered + 1 }
function OnUnpowered() { ::cl_unpowered <- cl_unpowered + 1 }
function OnExitOpen() { ::cl_exit_open <- cl_exit_open + 1 }
function OnExitFully() { ::cl_exit_fully <- cl_exit_fully + 1 }
function OnExitButton() { ::cl_exit_button <- cl_exit_button + 1 }
function OnExitUnpressed() { ::cl_exit_unpressed <- cl_exit_unpressed + 1 }
function OnTurnTrig() { ::cl_turntrig <- cl_turntrig + 1 }
function OnTouch() { ::cl_touch <- cl_touch + 1 }
function Hook()
{
    local c = Entities.FindByName(null, "catcher_1")
    if (c == null) { c = Entities.FindByClassname(null, "prop_laser_catcher") }
    if (c == null) { printl("CL_HOOK missing catcher"); return }
    c.ValidateScriptScope()
    c.ConnectOutput("OnPowered", "OnPowered")
    c.ConnectOutput("OnUnpowered", "OnUnpowered")
    local d = Entities.FindByName(null, "door_1-testchamber_door")
    if (d != null) {
        d.ValidateScriptScope()
        d.ConnectOutput("OnOpen", "OnExitOpen")
        d.ConnectOutput("OnFullyOpen", "OnExitFully")
    }
    local b = Entities.FindByName(null, "exit_button-button")
    if (b != null) {
        b.ValidateScriptScope()
        b.ConnectOutput("OnPressed", "OnExitButton")
        b.ConnectOutput("OnUnPressed", "OnExitUnpressed")
    }
    local t = Entities.FindByClassname(null, "trigger_once")
    while (t != null) {
        if ((t.GetOrigin() - Vector(-1120, -352, -32)).Length() < 2) {
            t.ValidateScriptScope()
            t.ConnectOutput("OnStartTouch", "OnTurnTrig")
            printl("CL_TURN_HOOKED " + t.GetOrigin())
        }
        t = Entities.FindByClassname(t, "trigger_once")
    }
    local dt = Entities.FindByName(null, "door_1-player_in_door_trigger")
    if (dt != null) {
        dt.ValidateScriptScope()
        dt.ConnectOutput("OnStartTouch", "OnTouch")
    }
    printl("CL_HOOK catcher=" + c.GetOrigin())
}
function SpawnCube()
{
    local m = Entities.FindByName(null, "cube_dropper_01-cube_dropper_box_spawner")
    if (m == null) { printl("CL_SPAWN missing dropper"); return }
    EntFireByHandle(m, "ForceSpawn", "", 0, null, null)
    printl("CL_SPAWN fired")
}
function AimInBeam()
{
    local e = Entities.FindByName(null, "cube_dropper_01-cube_dropper_box")
    if (e == null) { e = Entities.FindByClassname(null, "prop_weighted_cube") }
    if (e == null) { printl("CL_AIM no cube"); return }
    local l = Entities.FindByName(null, "04_laser")
    if (l == null) { l = Entities.FindByClassname(null, "env_portal_laser") }
    local c = Entities.FindByName(null, "catcher_1")
    if (c == null) { c = Entities.FindByClassname(null, "prop_laser_catcher") }
    if (l == null || c == null) { printl("CL_AIM missing laser/catcher"); return }
    local lo = l.GetOrigin()
    local co = c.GetOrigin()
    e.SetOrigin(Vector(50, -192, -64))
    e.SetAngles(0, 123.9, 0)
    e.SetVelocity(Vector(0, 0, 0))
    EntFireByHandle(e, "Wake", "", 0.1, null, null)
    printl("CL_AIM laser=" + lo + " catcher=" + co + " cube=" + e.GetOrigin())
}
function RemoveCube()
{
    local e = Entities.FindByName(null, "cube_dropper_01-cube_dropper_box")
    if (e == null) { e = Entities.FindByClassname(null, "prop_weighted_cube") }
    if (e == null) return
    e.SetOrigin(Vector(0, -2000, 500))
    e.SetVelocity(Vector(0, 0, 0))
    printl("CL_REMOVE " + e.GetOrigin())
}
function PoweredN() { return cl_powered }
function UnpoweredN() { return cl_unpowered }
function TurnTrigN() { return cl_turntrig }
function StairsZ()
{
    local a = Entities.FindByName(null, "door_armfollow_move03_14")
    if (a == null) return -9999.0
    return a.GetOrigin().z
}

"""

# ---------------------------------------------------------------------------
# 3. Light bridge (sp_a2_bridge_the_gap)
# the deck of projector3 is at z 1382, x 480 to 544, y -448 to 320
# the player has to pick the cube up from its south side, or he walks it into a wall
# ---------------------------------------------------------------------------
BRIDGE_SCRIPT = r"""
::cb_pressed <- 0
::cb_unpressed <- 0
::cb_exit_open <- 0
::cb_exit_fully <- 0
::cb_deck_z <- 0.0
::cb_cube_peak_z <- -99999.0
::cb_on_deck <- 0
::cb_cube <- null
::cb_minbtn <- 99999.0
::cb_start <- null
::cb_max_travel <- 0.0
::cb_btn_pos <- Vector(-128, 448, 904)
::cb_toggle_done <- 0
::cb_min_before_toggle <- 99999.0
::cb_pressed_before_toggle <- 0
function OnPressed() { ::cb_pressed <- cb_pressed + 1 }
function OnUnpressed() { ::cb_unpressed <- cb_unpressed + 1 }
function OnExitOpen() { ::cb_exit_open <- cb_exit_open + 1 }
function OnExitFully() { ::cb_exit_fully <- cb_exit_fully + 1 }
function Hook()
{
    local b = Entities.FindByName(null, "button_1-button")
    if (b != null) {
        ::cb_btn_pos <- b.GetOrigin()
        b.ValidateScriptScope()
        b.ConnectOutput("OnPressed", "OnPressed")
        b.ConnectOutput("OnUnPressed", "OnUnpressed")
    }
    local d = Entities.FindByName(null, "@exit_door-testchamber_door")
    if (d != null) {
        d.ValidateScriptScope()
        d.ConnectOutput("OnOpen", "OnExitOpen")
        d.ConnectOutput("OnFullyOpen", "OnExitFully")
    }
    ::cb_cube <- Entities.FindByName(null, "cube_dropper-cube_dropper_box")
    if (cb_cube == null) { cb_cube = Entities.FindByClassname(null, "prop_weighted_cube") }
    printl("CB_HOOK button=" + cb_btn_pos + " cube=" + (cb_cube != null ? cb_cube.GetOrigin() : "none"))
}
function BridgeInfo()
{
    local w = Entities.FindByClassname(null, "projected_wall_entity")
    if (w == null) return "none!"
    local ctr = w.GetOrigin() + (w.GetBoundingMins() + w.GetBoundingMaxs()) * 0.5
    ::cb_deck_z <- w.GetOrigin().z + w.GetBoundingMaxs().z
    return "origin=" + w.GetOrigin() + "|ctr=" + ctr + "|deckz=" + cb_deck_z + "|maxs=" + w.GetBoundingMaxs()
}
function PlaceOnBridge()
{
    if (cb_cube == null) { printl("CB_PLACE no cube"); return }
    local w = Entities.FindByClassname(null, "projected_wall_entity")
    if (w == null) { printl("CB_PLACE no bridge"); return }
    local ctr = w.GetOrigin() + (w.GetBoundingMins() + w.GetBoundingMaxs()) * 0.5
    local deckz = w.GetOrigin().z + w.GetBoundingMaxs().z
    ::cb_deck_z <- deckz
    ::cb_start <- Vector(ctr.x, ctr.y, deckz + 48)
    cb_cube.SetOrigin(Vector(ctr.x, ctr.y, deckz + 48))
    cb_cube.SetAngles(0, 0, 0)
    cb_cube.SetVelocity(Vector(0, 0, 0))
    EntFireByHandle(cb_cube, "Wake", "", 0.1, null, null)
    printl("CB_PLACE deckz=" + deckz + " cube=" + cb_cube.GetOrigin())
}
function Track()
{
    if (cb_cube != null) {
        local o = null
        try { o = cb_cube.GetOrigin() } catch (e) { o = null }
        if (o != null) {
        if (o.z > cb_cube_peak_z) cb_cube_peak_z = o.z
        if (cb_deck_z > 0.0 && abs(o.z - (cb_deck_z + 32.0)) < 48.0) cb_on_deck++
        local db = (o - cb_btn_pos).Length()
        if (db < cb_minbtn) cb_minbtn = db
        if (cb_start != null) {
            local tr = (o - cb_start).Length()
            if (tr > cb_max_travel) cb_max_travel = tr
        }
        }
    }
    EntFire("worldspawn", "RunScriptCode", "Track()", 0.15)
}
function PressedN() { return cb_pressed }
function ExitN() { return cb_exit_open }
function FullyN() { return cb_exit_fully }
function OnDeckN() { return cb_on_deck }
function MinBtnN() { return cb_minbtn }
function TravelN() { return cb_max_travel }
function B7LiftOff()
{
    if (cb_toggle_done == 0) {
        ::cb_toggle_done <- 1
        local o0 = null
        try { o0 = cb_cube.GetOrigin() } catch (e) { o0 = null }
        if (o0 != null) {
            ::cb_min_before_toggle <- (o0 - cb_btn_pos).Length()
            ::cb_pressed_before_toggle <- cb_pressed
        }
        printl("CB_SNAPSHOT min_before_toggle=" + cb_min_before_toggle + " pressed_before_toggle=" + cb_pressed_before_toggle)
    }
    if (cb_cube == null) return
    local o = null
    try { o = cb_cube.GetOrigin() } catch (e) { o = null }
    if (o == null) return
    cb_cube.SetOrigin(Vector(o.x, o.y, o.z + 400.0))
    cb_cube.SetVelocity(Vector(0, 0, 0))
    printl("CB_LIFT " + cb_cube.GetOrigin())
}
function B7Replace()
{
    if (cb_cube == null) return
    local o = null
    try { o = cb_cube.GetOrigin() } catch (e) { o = null }
    if (o == null) return
    cb_cube.SetOrigin(Vector(cb_btn_pos.x, cb_btn_pos.y, cb_btn_pos.z + 80.0))
    cb_cube.SetVelocity(Vector(0, 0, 0))
    EntFireByHandle(cb_cube, "Wake", "", 0.1, null, null)
    printl("CB_REPLACE " + cb_cube.GetOrigin())
}

::cwBdone <- 0
::cwBstill <- 0
::cwBlast <- Vector(0, 0, 0)
::cwBtx <- 0.0
::cwBty <- 0.0
::cwBtag <- ""
::cwBstatus <- ""
::cwBticks <- 0
function CwBPf() { return Entities.FindByClassname(null, "player") }
function CwBThink()
{
    if (cwBdone == 1) return
    local p = CwBPf()
    if (p == null) return
    local o = p.GetOrigin()
    local dx = cwBtx - o.x
    local dy = cwBty - o.y
    if (abs(dx) < 8.0 && abs(dy) < 8.0) { SendToConsole("-forward"); ::cwBdone <- 1; ::cwBstatus <- "arrived"; printl("CWB_ARRIVED " + cwBtag + " " + o); return }
    SendToConsole("setang 0 " + (atan2(dy, dx) * 57.29577951308232) + " 0")
    SendToConsole("+forward")
    if ((o - cwBlast).Length() < 2.0) { ::cwBstill <- cwBstill + 1 } else { ::cwBstill <- 0 }
    ::cwBlast <- o
    if (cwBstill > 40) { SendToConsole("-forward"); ::cwBdone <- 1; ::cwBstatus <- "stuck"; printl("CWB_STUCK " + cwBtag + " " + o); return }
    ::cwBticks <- cwBticks + 1
    if (cwBticks > 300) { SendToConsole("-forward"); ::cwBdone <- 1; ::cwBstatus <- "timeout"; printl("CWB_TIMEOUT " + cwBtag + " " + o); return }
    EntFire("worldspawn", "RunScriptCode", "CwBThink()", 0.2)
}
function CwBTo(tx, ty, tag)
{
    ::cwBtx <- tx
    ::cwBty <- ty
    ::cwBtag <- tag
    ::cwBdone <- 0
    ::cwBstatus <- ""
    ::cwBstill <- 0
    ::cwBticks <- 0
    ::cwBlast <- Vector(0, 0, 0)
    CwBThink()
}
::cwBface_ticks <- 0
function CwBFaceNorth()
{
    SendToConsole("setang 0 90 0")
    ::cwBface_ticks <- cwBface_ticks + 1
    if (cwBface_ticks > 100) { printl("CWB_FACE_STOP ticks=" + cwBface_ticks); return }
    EntFire("worldspawn", "RunScriptCode", "CwBFaceNorth()", 0.15)
}
"""

# ---------------------------------------------------------------------------
# 4. Funnel (sp_a4_tb_catch)
# the trigger_tractorbeam spans x 512 to 1526 and carries the cube toward -x
# ---------------------------------------------------------------------------
FUNNEL_SCRIPT = r"""
::cf_pressed <- 0
::cf_unpressed <- 0
::cf_completed <- 0
::cf_exit_open <- 0
::cf_exit_fully <- 0
::cf_start <- null
::cf_max_travel <- 0.0
::cf_min_button <- 99999.0
::cf_minbtn_before_press <- 99999.0
::cf_inbeam <- 0
::cf_saw_press <- 0
::cf_toggle_done <- 0
::cf_min_before_toggle <- 99999.0
::cf_pressed_before_toggle <- 0
::cf_cube_count <- 0
::cf_button_pos <- Vector(704, 1184, 296)
::cf_beam_origin <- Vector(512, -480, 608)
::cf_beam_maxx <- 1014.0
function OnPressed()
{
    ::cf_pressed <- cf_pressed + 1
    if (cf_min_button < cf_minbtn_before_press) cf_minbtn_before_press = cf_min_button
    cf_saw_press <- 1
}
function OnUnpressed() { ::cf_unpressed <- cf_unpressed + 1 }
function OnCompleted() { ::cf_completed <- cf_completed + 1 }
function OnExitOpen() { ::cf_exit_open <- cf_exit_open + 1 }
function OnExitFully() { ::cf_exit_fully <- cf_exit_fully + 1 }
function Hook()
{
    local b = Entities.FindByClassname(null, "prop_floor_button")
    local best = b
    local bestd = 99999.0
    while (b != null) {
        local d = (b.GetOrigin() - cf_button_pos).Length()
        if (d < bestd) { bestd = d; best = b }
        b = Entities.FindByClassname(b, "prop_floor_button")
    }
    if (best != null) {
        ::cf_button_pos <- best.GetOrigin()
        best.ValidateScriptScope()
        best.ConnectOutput("OnPressed", "OnPressed")
        best.ConnectOutput("OnUnPressed", "OnUnpressed")
    }
    local r = Entities.FindByName(null, "puzzle_completed_relay")
    if (r != null) {
        r.ValidateScriptScope()
        r.ConnectOutput("OnTrigger", "OnCompleted")
    }
    local d = Entities.FindByName(null, "@exit_door-testchamber_door")
    if (d != null) {
        d.ValidateScriptScope()
        d.ConnectOutput("OnOpen", "OnExitOpen")
        d.ConnectOutput("OnFullyOpen", "OnExitFully")
    }
    local t = Entities.FindByClassname(null, "trigger_tractorbeam")
    if (t != null) {
        ::cf_beam_origin <- t.GetOrigin()
        ::cf_beam_maxx <- t.GetBoundingMaxs().x
    }
    printl("CF_HOOK button=" + cf_button_pos + " beam=" + cf_beam_origin + " maxx=" + cf_beam_maxx)
}
function CubeF() { return Entities.FindByName(null, "cube_dropper-cube_dropper_box") }
function Track()
{
    local e = CubeF()
    if (e != null) {
        local o = e.GetOrigin()
        cf_cube_count = 1
        local inbeam = (abs(o.x - cf_beam_origin.x) < cf_beam_maxx + 40 && abs(o.y - cf_beam_origin.y) < 80 && abs(o.z - cf_beam_origin.z) < 80)
        if (inbeam) cf_inbeam++
        if (cf_start == null && inbeam) cf_start = o
        if (cf_start != null) {
            local tr = (o - cf_start).Length()
            if (tr > cf_max_travel) cf_max_travel = tr
        }
        local db = (o - cf_button_pos).Length()
        if (db < cf_min_button) {
            cf_min_button = db
            if (cf_saw_press == 0) cf_minbtn_before_press = db
        }
    }
    EntFire("worldspawn", "RunScriptCode", "Track()", 0.1)
}
function BeamInfo()
{
    local t = Entities.FindByClassname(null, "trigger_tractorbeam")
    if (t == null) return "none!"
    return "origin=" + t.GetOrigin() + "|maxs=" + t.GetBoundingMaxs()
}
function DropInBeam()
{
    local e = CubeF()
    if (e == null) { printl("CF_DROP no dropper cube"); return }
    e.SetOrigin(Vector(cf_beam_origin.x + 8, cf_beam_origin.y, cf_beam_origin.z))
    e.SetAngles(0, 0, 0)
    e.SetVelocity(Vector(0, 0, 0))
    EntFireByHandle(e, "Wake", "", 0.1, null, null)
    printl("CF_DROP inbeam_start=" + e.GetOrigin() + " model=" + e.GetModelName())
}
function PressedN() { return cf_pressed }
function CompletedN() { return cf_completed }
function ExitN() { return cf_exit_open }
function FullyN() { return cf_exit_fully }
function TravelN() { return cf_max_travel }
function MinBtnBeforePressN() { return cf_minbtn_before_press }
function InBeamN() { return cf_inbeam }
function CubesN() { return cf_cube_count }
function F7LiftOff()
{
    if (cf_toggle_done == 0) {
        ::cf_toggle_done <- 1
        local e0 = CubeF()
        if (e0 != null) {
            ::cf_min_before_toggle <- (e0.GetOrigin() - cf_button_pos).Length()
            ::cf_pressed_before_toggle <- cf_pressed
        }
        printl("CF_SNAPSHOT min_before_toggle=" + cf_min_before_toggle + " pressed_before_toggle=" + cf_pressed_before_toggle)
    }
    local e = CubeF()
    if (e == null) return
    local o = e.GetOrigin()
    e.SetOrigin(Vector(o.x, o.y, o.z + 400.0))
    e.SetVelocity(Vector(0, 0, 0))
    printl("CF_LIFT " + e.GetOrigin())
}
function F7Replace()
{
    local e = CubeF()
    if (e == null) return
    e.SetOrigin(Vector(cf_button_pos.x, cf_button_pos.y, cf_button_pos.z + 80.0))
    e.SetVelocity(Vector(0, 0, 0))
    EntFireByHandle(e, "Wake", "", 0.1, null, null)
    printl("CF_REPLACE " + e.GetOrigin())
}

"""

# ---------------------------------------------------------------------------
# 5. Faith plate (sp_a2_catapult_intro)
# player_catapult at (-64,-160,-412) launches the cube north, and the button is to the south
# ---------------------------------------------------------------------------
FAITH_SCRIPT = r"""
::ct_pressed <- 0
::ct_unpressed <- 0
::ct_door_open <- 0
::ct_exit_open <- 0
::ct_exit_fully <- 0
::ct_plate_pos <- Vector(-64, -160, -412)
::ct_button_pos <- Vector(-192, -1376, -440)
::ct_peak <- 0.0
::ct_minbtn <- 99999.0
::ct_count <- 0
::ct_saw_plate <- 0
::ct_toggle_done <- 0
::ct_min_before_toggle <- 99999.0
::ct_pressed_before_toggle <- 0
function OnPressed() { ::ct_pressed <- ct_pressed + 1 }
function OnUnpressed() { ::ct_unpressed <- ct_unpressed + 1 }
function OnDoorOpen() { ::ct_door_open <- ct_door_open + 1 }
function OnExitOpen() { ::ct_exit_open <- ct_exit_open + 1 }
function OnExitFully() { ::ct_exit_fully <- ct_exit_fully + 1 }
function Hook()
{
    local b = Entities.FindByClassname(null, "prop_floor_button")
    if (b != null) {
        ::ct_button_pos <- b.GetOrigin()
        b.ValidateScriptScope()
        b.ConnectOutput("OnPressed", "OnPressed")
        b.ConnectOutput("OnUnPressed", "OnUnpressed")
    }
    local r = Entities.FindByName(null, "logic_door_open1")
    if (r != null) {
        r.ValidateScriptScope()
        r.ConnectOutput("OnTrigger", "OnDoorOpen")
    }
    local d = Entities.FindByName(null, "@exit_door-testchamber_door")
    if (d != null) {
        d.ValidateScriptScope()
        d.ConnectOutput("OnOpen", "OnExitOpen")
        d.ConnectOutput("OnFullyOpen", "OnExitFully")
    }
    local p = Entities.FindByClassname(null, "trigger_catapult")
    if (p != null) {
        ::ct_plate_pos <- p.GetOrigin()
    }
    printl("CT_HOOK button=" + ct_button_pos + " plate=" + ct_plate_pos)
}
function CubeT() { return Entities.FindByName(null, "cube_dropper-cube_dropper_box") }
function Track()
{
    local e = CubeT()
    if (e != null) {
        ct_count = 1
        local o = e.GetOrigin()
        local d = (o - ct_plate_pos).Length()
        if (d > ct_peak) ct_peak = d
        if (d < 180) ct_saw_plate = 1
        local db = (o - ct_button_pos).Length()
        if (db < ct_minbtn) ct_minbtn = db
    }
    EntFire("worldspawn", "RunScriptCode", "Track()", 0.1)
}
function PressedN() { return ct_pressed }
function DoorOpenN() { return ct_door_open }
function T7ExitN() { return ct_exit_open }
function T7FullyN() { return ct_exit_fully }
function PeakN() { return ct_peak }
function MinBtnN() { return ct_minbtn }
function SawPlateN() { return ct_saw_plate }
function T7LiftOff()
{
    if (ct_toggle_done == 0) {
        ::ct_toggle_done <- 1
        local e0 = CubeT()
        if (e0 != null) {
            ::ct_min_before_toggle <- (e0.GetOrigin() - ct_button_pos).Length()
            ::ct_pressed_before_toggle <- ct_pressed
        }
        printl("CT_SNAPSHOT min_before_toggle=" + ct_min_before_toggle + " pressed_before_toggle=" + ct_pressed_before_toggle)
    }
    local e = CubeT()
    if (e == null) return
    local o = e.GetOrigin()
    e.SetOrigin(Vector(o.x, o.y, o.z + 400.0))
    e.SetVelocity(Vector(0, 0, 0))
    printl("CT_LIFT " + e.GetOrigin())
}
function T7Replace()
{
    local e = CubeT()
    if (e == null) return
    e.SetOrigin(Vector(ct_button_pos.x, ct_button_pos.y, ct_button_pos.z + 80.0))
    e.SetVelocity(Vector(0, 0, 0))
    EntFireByHandle(e, "Wake", "", 0.1, null, null)
    printl("CT_REPLACE " + e.GetOrigin())
}

"""


SCENARIOS = [
    {
        "id": "completion_cube_button",
        "risk": "a cube holds the button down, the button comes up without it, and the button opens its door relay",
        "map": "sp_a1_intro1",
        "ready_timeout": READY,
        "script": CUBE_BUTTON_SCRIPT,
        "setup": [
            "script Hook()",
            "script Spawn()",
            "sleep 3",
            "script Place()",
            "sleep 2",
            "script Lift()",
            "sleep 2",
            "script Place()",
            "sleep 2",
        ],
        "wait": 6.0,
        "checks": [
            _check("cube_on_button", "Distance()", "<", 40.0),
            _check("button_pressed", "PressedN()", ">", 1),
            _check("button_unpressed_on_lift", "UnpressedN()", ">", 0),
            _check("door_relay_fired", "DoorN()", ">", 0),
        ],
    },
    {
        "id": "completion_laser_catcher",
        "risk": "a reflection cube turns the laser into its catcher, which raises the stairs, and stops when it is taken away",
        "map": "sp_a2_laser_stairs",
        "ready_timeout": READY,
        "script": LASER_STAIRS_SCRIPT,
        "setup": [
            "script Hook()",
            "script SpawnCube()",
            "script SendToConsole(\"noclip 0\")",
            "script SendToConsole(\"setpos -1584 -352 -60\")",
            "sleep 1",
            "setang 0 0 0",
            "+forward",
            "sleep 5",
            "-forward",
            "sleep 5",
            "script AimInBeam()",
            "sleep 3",
            "script RemoveCube()",
            "sleep 3",
            "script AimInBeam()",
            "sleep 3",
        ],
        "wait": 8.0,
        "checks": [
            _check("turnon_trigger_walked", "TurnTrigN()", ">", 0),
            _check("catcher_powered", "PoweredN()", ">", 1),
            _check("catcher_unpowered_on_remove", "UnpoweredN()", ">", 0),
            _check("stairs_raised", "StairsZ()", ">", -100.0),
        ],
    },
    {
        "id": "completion_lightbridge_carry",
        "risk": "a light bridge holds a cube and the player who carries it across, and the cube on the button opens the exit",
        "map": "sp_a2_bridge_the_gap",
        "ready_timeout": READY,
        "script": BRIDGE_SCRIPT,
        "setup": [
            "script Hook()",
            "script BridgeInfo()",
            "script PlaceOnBridge()",
            "script Track()",
            "sleep 2",
            "script SendToConsole(\"noclip 0\")",
            "script SendToConsole(\"setpos 512 -160 1385\")",
            "sleep 1",
            "script CwBFaceNorth()",
            "sleep 1",
            "+use",
            "sleep 1",
            "-use",
            "sleep 1",
            "script CwBTo(512, 300, \"NORTHEND\")",
            "sleep 8",
            "+use",
            "sleep 1",
            "-use",
            "sleep 3",
            "script B7LiftOff()",
            "sleep 3",
            "script B7Replace()",
            "sleep 3",
        ],
        "wait": 8.0,
        "checks": [
            _check("bridge_held_cube", "OnDeckN()", ">", 2),
            _check("cube_carried_across_deck", "TravelN()", ">", 250.0),
            _check("button_approached_via_toggle_replace", "MinBtnN()", "<", 400.0),
            _check("button_pressed", "PressedN()", ">", 0),
            _check("exit_door_opened", "ExitN()", ">", 0),
            _check("exit_door_fully_open", "FullyN()", ">", 0),
        ],
    },
    {
        "id": "completion_excursion_funnel",
        "risk": "a funnel carries a cube, and the cube on the button opens the exit",
        "map": "sp_a4_tb_catch",
        "ready_timeout": READY,
        "script": FUNNEL_SCRIPT,
        "setup": [
            "script Hook()",
            "script BeamInfo()",
            "script Track()",
            "script DropInBeam()",
            "sleep 8",
            "script F7LiftOff()",
            "sleep 2",
            "script F7Replace()",
            "sleep 3",
        ],
        "wait": 6.0,
        "checks": [
            _check("dropper_cube_tracked", "CubesN()", ">", 0),
            _check("in_beam_start", "InBeamN()", ">", 2),
            _check("funnel_travel", "TravelN()", ">", 512.0),
            _check("cube_reached_button_zone_via_toggle_replace", "MinBtnBeforePressN()", "<", 80.0),
            _check("button_pressed_via_toggle_replace", "PressedN()", ">", 0),
            _check("puzzle_completed", "CompletedN()", ">", 0),
            _check("exit_door_opened", "ExitN()", ">", 0),
            _check("exit_door_fully_open", "FullyN()", ">", 0),
        ],
    },
    {
        "id": "completion_faith_plate",
        "risk": "a faith plate launches a cube, and the cube on the button opens the exit",
        "map": "sp_a2_catapult_intro",
        "ready_timeout": READY,
        "script": FAITH_SCRIPT,
        "setup": [
            "script Hook()",
            "script Track()",
            "ent_fire cube_dropper-proxy OnProxyRelay1",
            "sleep 6",
            "script T7LiftOff()",
            "sleep 2",
            "script T7Replace()",
            "sleep 3",
        ],
        "wait": 6.0,
        "checks": [
            _check("cube_at_plate", "SawPlateN()", "==", 1),
            _check("cube_launched", "PeakN()", ">", 700.0),
            _check("cube_reached_button_zone_via_toggle_replace", "MinBtnN()", "<", 80.0),
            _check("button_pressed_via_toggle_replace", "PressedN()", ">", 0),
            _check("door_open_fired_via_toggle_replace", "DoorOpenN()", ">", 0),
            _check("exit_door_opened", "T7ExitN()", ">", 0),
            _check("exit_door_fully_open", "T7FullyN()", ">", 0),
        ],
    },
]
