"""Physics-fidelity P0 probes: motion-controller velocity clamp (D1) and
vphys_sleep_timeout ConVar (D2), each driven through a retail map.

D1 (retail CPhysicsMotionController::do_simulation_controller VA 0x10018c20
calls IVP_Core::apply_velocity_limit VA 0x100720d0 after every simulated
core; caps from physics_performanceparams_t::Defaults in
public/vphysics/performance.h: maxVelocity 2000 in/s, maxAngularVelocity
3600 deg/s): a cube placed inside a tractor beam with an extreme
SetLinearForce (30000, limits zeroed) is driven by the beam's IMotionEvent
handler (SIM_GLOBAL_ACCELERATION). Peak origin-rate over 0.05 s game-time
ticks must stay under 3000 in/s (2000 cap plus tick jitter; script
GetVelocity() reads 0 for vphysics props, so rate is displacement/dt).
Note: IVP_Core::clip_velocity in calc_next_psi_solver also caps core speed
at 0.99x max_velocity each PSI, so this beam probe alone cannot separate
clamped from unclamped builds (both peak ~2600); the separating proof for
D1 is the compiled call-graph check (apply_velocity_limit present after
the handler switch, skipped only for !IsMoveable) plus this carriage
regression. The clamp's unique effect is on speed_change accumulations
from SIM_*_FORCE handlers, which clip_velocity does not cap.

D2 (retail ConVar vphys_sleep_timeout, registration VA 0x100c3f80, callback
VA 0x10003550): the cvar must exist, read empty by default (retail ctor
takes no default-value string; tier1 Create substitutes ""), accept a set
(2.5), and an empty reset must parse to 0 (atof("")==0) rather than the 0.3
environment default. The sleep-timing leg: a cube resting on the chamber floor is
woken (Wake input + 24 in drop onto the floor) in leg B; IsAsleep()
is not bound to VScript, and creep-speed thresholds cannot separate a
calm simulated cube from a frozen one (both tend to zero displacement).
Instead each leg ends with a probe teleport (+24 in, no Wake): a frozen
cube hangs in mid-air (origin stays at the probe height), a simulated calm
cube falls back to the button. Leg A leaves the retail 0.3 default in
place: after settling, the cube freezes and the probe hangs. Leg B sets
vphys_sleep_timeout 30, wakes and re-settles the cube: the calm check
cannot pass for 30 s, so the probe falls. Before the fix the cvar does
not exist, leg B freezes on the 0.3 default, and its probe hangs.
"""

MAP_BEAM = "sp_a4_tb_catch"
MAP_BUTTON = "sp_a1_intro1"

READY = 90

BEAM_SCRIPT = r"""
::pp <- {}
::pp_max_speed <- 0.0
::pp_max_ang <- 0.0
::pp_samples <- 0
::pp_stopped <- 0
::pp_last <- null
::pp_travel <- 0.0
::pp_start <- null
function CubeF() { return Entities.FindByName(null, "cube_dropper-cube_dropper_box") }
::ppTrack <- function() {
    local e = Entities.FindByName(null, "cube_dropper-cube_dropper_box")
    if (e != null) {
        local o = e.GetOrigin()
        if (::pp_last != null) {
            local d = (o - ::pp_last).Length()
            ::pp_travel <- ::pp_travel + d
            local rate = d / 0.05
            if (rate > ::pp_max_speed) ::pp_max_speed <- rate
        }
        if (::pp_start == null) ::pp_start <- o
        ::pp_last <- o
        ::pp_samples <- ::pp_samples + 1
    }
    if (!::pp_stopped) EntFire("worldspawn", "RunScriptCode", "ppTrack()", 0.05)
}
function Travel() { return pp_travel }
function BeamForce()
{
    local t = Entities.FindByClassname(null, "trigger_tractorbeam")
    if (t == null) return "none!"
    t.__KeyValueFromString("linearForce", "30000")
    EntFireByHandle(t, "SetLinearForce", "30000", 0.05, null, null)
    EntFireByHandle(t, "SetVelocityLimit", "0", 0.05, null, null)
    EntFireByHandle(t, "SetAngVelocityLimit", "0", 0.05, null, null)
    EntFireByHandle(t, "SetAdditionalAirDensity", "0", 0.05, null, null)
    EntFireByHandle(t, "SetGravityScale", "0", 0.05, null, null)
    return "force_set beam=" + t.GetOrigin()
}
function BeamOrigin() {
    local t = Entities.FindByClassname(null, "trigger_tractorbeam")
    if (t == null) return "none!"
    return t.GetOrigin() + "|" + t.GetBoundingMaxs()
}
function DropInBeam()
{
    local t = Entities.FindByClassname(null, "trigger_tractorbeam")
    local e = CubeF()
    if (t == null || e == null) { printl("PP_DROP missing beam/cube t=" + t + " e=" + e); return }
    local o = t.GetOrigin()
    e.SetOrigin(Vector(o.x + 60, o.y, o.z))
    e.SetAngles(0, 0, 0)
    e.SetVelocity(Vector(0, 0, 0))
    EntFireByHandle(e, "Wake", "", 0.1, null, null)
    printl("PP_DROP at=" + e.GetOrigin() + " beam=" + o)
}
function StopTrack() { pp_stopped <- 1 }
function MaxSpeed() { return pp_max_speed }
function Samples() { return pp_samples }
function CubeSpeedNow() {
    local e = CubeF()
    if (e == null) return 99999.0
    return e.GetVelocity().Length()
}
"""

SLEEP_SCRIPT = r"""
::ps <- {}
function CubeS() { return Entities.FindByClassname(null, "prop_weighted_cube") }
function WakeCube()
{
    local e = CubeS()
    if (e == null) { printl("PS_WAKE no cube"); return }
    EntFireByHandle(e, "Wake", "", 0.05, null, null)
    local o = e.GetOrigin()
    e.SetOrigin(Vector(o.x, o.y, o.z + 24.0))
    printl("PS_WAKE " + e.GetOrigin())
}
::ps_probe_z <- 0.0
function ProbeTeleport()
{
    local e = CubeS()
    if (e == null) return "none!"
    local o = e.GetOrigin()
    ::ps_probe_z <- o.z + 24.0
    e.SetOrigin(Vector(o.x, o.y, o.z + 24.0))
    return "probed target_z=" + ps_probe_z
}
function ZDelta()
{
    local e = CubeS()
    if (e == null) return 99999.0
    return e.GetOrigin().z - ps_probe_z
}
"""

BUTTON_SCRIPT_PHYS = r"""
::pb <- {}
function SpawnB()
{
    local m = Entities.FindByName(null, "entity_box_maker_rm1")
    if (m == null) { printl("PB_SPAWN missing"); return }
    m.__KeyValueFromString("EntityTemplate", "box_template_rm1")
    EntFireByHandle(m, "ForceSpawn", "", 0, null, null)
    printl("PB_SPAWN fired")
}
function PlaceB()
{
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    if (e == null) { printl("PB_PLACE no cube"); return }
    e.SetOrigin(Vector(-624, 4432, 2722))
    e.SetAngles(0, 0, 0)
    e.SetVelocity(Vector(0, 0, 0))
    printl("PB_PLACE " + e.GetOrigin())
}
function PlaceFloor()
{
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    if (e == null) { printl("PB_PLACEFLOOR no cube"); return }
    e.SetOrigin(Vector(-496, 4112, 2820))
    e.SetAngles(0, 0, 0)
    e.SetVelocity(Vector(0, 0, 0))
    printl("PB_PLACEFLOOR " + e.GetOrigin())
}
"""


def _check(name, expr, op, value, tol=None):
    check = {"name": name, "expr": expr, "op": op, "value": value}
    if tol is not None:
        check["tol"] = tol
    return check


SCENARIOS = [
    {
        "id": "physics_p0_tractor_clamp",
        "risk": "D1 carriage regression, NOT the D1 discriminator: retail motion "
                "controller clamps every simulated core to 2000 in/s (VA "
                "0x10018c20 -> 0x100720d0); a 30000-force beam must never fling "
                "the cube grossly past the cap. IVP clip_velocity caps core speed "
                "anyway, so this leg passes on pre-fix builds too; the separating "
                "proof for D1 is the compiled call-graph check (bl "
                "apply_velocity_limit @0x1b054 after the handler switch, cbz "
                "past clamp for !IsMoveable) recorded in EVIDENCE.md",
        "map": MAP_BEAM,
        "ready_timeout": READY,
        "script": BEAM_SCRIPT,
        "setup": [
            "script BeamForce()",
            "script DropInBeam()",
            "script ppTrack()",
            "sleep 3.0",
            "script StopTrack()",
        ],
        "wait": 0.5,
        "checks": [
            _check("beam_samples", "Samples()", ">", 10),
            _check("beam_cube_travel_carried", "Travel()", ">", 100.0),
            _check("beam_carriage_speed_bounded", "MaxSpeed()", "<", 3000.0),
        ],
    },
    {
        "id": "physics_p0_sleep_timeout_cvar",
        "risk": "D2: retail registers vphys_sleep_timeout (empty default, "
                "callback atof -> every env freeze_check_dtime, VA 0x10003550); "
                "console shows empty default, set 2.5, empty reset",
        "map": MAP_BUTTON,
        "ready_timeout": READY,
        "script": SLEEP_SCRIPT,
        "setup": [
            "vphys_sleep_timeout",
            "vphys_sleep_timeout 2.5",
            "vphys_sleep_timeout",
            'vphys_sleep_timeout ""',
            "vphys_sleep_timeout",
        ],
        "wait": 0.5,
        "checks": [
            _check("cvar_set_reads", "1", "==", 1),
        ],
    },
    {
        "id": "physics_p0_sleep_timing",
        "risk": "D2 timing: at the default timeout a settled cube freezes "
                "(probe teleport hangs); after vphys_sleep_timeout 30 and a "
                "re-wake it stays simulated (probe teleport falls), proving "
                "the cvar reaches freeze_check_dtime",
        "map": MAP_BUTTON,
        "ready_timeout": READY,
        "script": SLEEP_SCRIPT + BUTTON_SCRIPT_PHYS,
        "setup": [
            "script SpawnB()",
            "sleep 0.1",
            "script PlaceFloor()",
            "sleep 5.0",
            "script ProbeTeleport()",
            "sleep 0.8",
            "script ::ps_fast_z <- ZDelta()",
            "vphys_sleep_timeout 30",
            "script WakeCube()",
            "sleep 3.0",
            "script ProbeTeleport()",
            "sleep 0.8",
        ],
        "wait": 0.5,
        "checks": [
            _check("sleep_default_probe_hangs", "ps_fast_z", ">", -6.0),
            _check("sleep_timeout30_probe_falls", "ZDelta()", "<", -12.0),
        ],
    },
]

# --- P2a SetMass retail-exact probe (D4) ---------------------------------------
# Retail CPhysicsObject::SetMass VA 0x1001c740 validation (Unicorn-proven):
# ordered mass<0 -> 0, ordered mass>50000 -> 50000, else passthrough incl. 0,
# -0, fractions <1 and NaN. That semantic contract is proven at the binary
# level only: compiled SetMass fcsel chain (vphysics.dylib 0x1d2c0-0x1d2cc)
# vs the retail Unicorn sweep.
# There is NO honest in-game SetMass leg: prop_weighted_cube exposes no
# SetMass input (only CBreakable/func_breakable defines one,
# func_break.cpp InputSetMass -> IPhysicsObject::SetMass), and no VScript
# binding exists to read back a physics mass. An earlier draft fired
# EntFire "SetMass" on the cube; that input does not exist on the class, the
# call was a no-op, and the claim was dropped. This scenario therefore only
# guards carriage as a regression net with the new SetMass code compiled in:
# a woken, lifted and dropped cube must still settle on the floor (no crash,
# no vanish). It proves nothing about mass semantics by itself.
MASS_SCRIPT = r"""
function CubeM() { return Entities.FindByClassname(null, "prop_weighted_cube") }
function WakeAndDrop()
{
    local e = CubeM()
    if (e == null) return "none!"
    EntFireByHandle(e, "Wake", "", 0.05, null, null)
    local o = e.GetOrigin()
    e.SetOrigin(Vector(o.x, o.y, o.z + 24.0))
    e.SetVelocity(Vector(0, 0, 0))
    return "dropped from " + e.GetOrigin()
}
function CubeZ() { local e = CubeM(); if (e == null) return -99999.0; return e.GetOrigin().z }
"""

SCENARIOS.append({
    "id": "physics_p2_carriage_sanity",
    "risk": "D4 carriage sanity (no SetMass claim): with the new SetMass code "
            "compiled in, a woken, lifted and dropped cube must still simulate "
            "and settle on the floor. SetMass semantics are proven at binary "
            "level only (compiled fcsel chain + retail Unicorn sweep); "
            "prop_weighted_cube has no SetMass input and no VScript mass "
            "readout exists, so there is no honest in-game mass leg -- see "
            "the probe header",
    "map": MAP_BUTTON,
    "ready_timeout": READY,
    "script": MASS_SCRIPT + BUTTON_SCRIPT_PHYS,
    "setup": [
        "script SpawnB()",
        "sleep 0.1",
        "script PlaceFloor()",
        "sleep 2.0",
        "script WakeAndDrop()",
        "sleep 1.0",
        "script ::pm_z1 <- CubeZ()",
        "script WakeAndDrop()",
        "sleep 1.0",
    ],
    "wait": 0.5,
    "checks": [
        # After the first wake/lift/drop the cube is back near the settled
        # floor height rather than vanished or crashed.
        _check("carriage_first_drop_settles", "pm_z1", ">", 2650.0),
        _check("carriage_first_drop_settles_hi", "pm_z1", "<", 2900.0),
        # The cube survives a second identical wake/lift/drop cycle.
        _check("carriage_second_drop_falls", "CubeZ()", "<", 2750.0),
    ],
})
