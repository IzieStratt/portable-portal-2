"""Props, buttons, lasers, fizzlers and turrets: campaign scenarios for the port.

Every scenario drives a retail map through tools/tests/campaign/run.py (the
only launch path used) and carries a Squirrel `script` file that run.py writes
into that run's own game dir and executes with `script_execute`. The file hooks
the map entities' real outputs (`ConnectOutput`) and moves their physics
bodies; the checks then read what the game did: output counters, entity
origins, velocities and the entity list.

Entity names and coordinates were read from the retail maps at runtime
(`Entities.*` after a map load) and from the maps' entity lumps:

- sp_a1_intro1: floor button `button_1-button` at -624 4432 2680; its OnPressed
  fires the instance proxy -> `button_pressed_relay` -> `door_open_rl_1`, so
  that relay is the door-side output to observe. The chamber's cube comes from
  `entity_box_maker_rm1` with template `box_template_rm1` (the map's own
  dropper; a script-created `prop_weighted_cube` has no model and never
  simulates).
- sp_a2_laser_vs_turret: laser `room_6_laser` at 64 96 528 pointing down,
  catcher at -336 256 288, six map-placed `npc_portal_turret_floor`.
- sp_a2_fizzler_intro: fizzler `trigger_portal_cleanser` at 128 -432 64 with
  OnDissolve/OnDissolveBox, wall laser at 560 -928 32 pointing -X, catcher at
  96 111 32, reflective cube dropper `cube_dropper-cube_dropper_box_spawner`.

Notes on the harness (measured, not assumed):

- GameSystems (the droppers' think) start only after the local player
  connects, ~1 s after the map load, so scenarios that need a dropper's cube
  wait `ready_timeout` before spawning/placing.
- `SetOrigin` keeps the speed and spin of a physics object, and `SetVelocity`
  does not reach it. A cube moved while it falls hits the button at that speed
  and can bounce off, so let it come to rest first. By then it may be asleep,
  and hangs where it is put until it gets the `Wake` input.
- `SetAngles` takes three floats (pitch, yaw, roll); `QAngle` is not bound.
- A relay only fires its script handler when its own map input chain fires it;
  firing a button's `PressIn` input does not fire its OnPressed output, but a
  cube physically resting on the button does.
- The cube dropper's door stays closed without a player (the map opens it from
  a look trigger), so `props_dropper_cube_settles` moves the spawned cube just
  below the closed door and checks the fall and the rest on the chamber floor.

Lasers are think-driven: `env_portal_laser` fires its beam from a think
function, so a scenario only sees a beam when the server runs entity thinks.
The engine only simulates non-player entities once the local client is active
(`SV_Think`), and the client signs on a few seconds after the map command; the
runner waits for the spawned player before any scenario setup, which is what
makes the beam exist here.
"""

MAP_BUTTON = "sp_a1_intro1"
MAP_LASER = "sp_a2_laser_vs_turret"
MAP_FIZZLER = "sp_a2_fizzler_intro"
MAP_LASER_STAIRS = "sp_a2_laser_stairs"

READY = 90

BUTTON_SCRIPT = r"""
::pc <- {}
::pc_pressed <- 0
::pc_unpressed <- 0
::pc_door <- 0
function OnPressed() { ::pc_pressed <- pc_pressed + 1 }
function OnUnpressed() { ::pc_unpressed <- pc_unpressed + 1 }
function OnDoor() { ::pc_door <- pc_door + 1 }
function Hook()
{
    local b = Entities.FindByName(null, "button_1-button")
    if (b == null) { printl("PROPS_HOOK missing button"); return }
    b.ValidateScriptScope()
    b.ConnectOutput("OnPressed", "OnPressed")
    b.ConnectOutput("OnUnPressed", "OnUnpressed")
    local r = Entities.FindByName(null, "door_open_rl_1")
    if (r == null) { printl("PROPS_HOOK missing door relay"); return }
    r.ValidateScriptScope()
    r.ConnectOutput("OnTrigger", "OnDoor")
    printl("PROPS_HOOK ok")
}
function Spawn()
{
    local m = Entities.FindByName(null, "entity_box_maker_rm1")
    if (m == null) { printl("PROPS_SPAWN missing maker"); return }
    m.__KeyValueFromString("EntityTemplate", "box_template_rm1")
    EntFireByHandle(m, "ForceSpawn", "", 0, null, null)
    printl("PROPS_SPAWN fired")
}
function Cube()
{
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    if (e == null) return "none!"
    local d = e.GetOrigin() - Vector(-624, 4432, 2680)
    return "at=" + e.GetOrigin() + "|v=" + e.GetVelocity().Length() + "|d=" + d.Length()
}
function Place()
{
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    if (e == null) { printl("PROPS_PLACE no cube"); return }
    e.SetOrigin(Vector(-624, 4432, 2722))
    e.SetAngles(0, 0, 0)
    EntFireByHandle(e, "Wake", "", 0, null, null)
    printl("PROPS_PLACE " + e.GetOrigin())
}
function Lift()
{
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    if (e == null) return
    e.SetOrigin(Vector(-624, 4432, 3100))
    e.SetVelocity(Vector(0, 0, 0))
}
function Fired() { return "pressed=" + pc_pressed + " unpressed=" + pc_unpressed + " door=" + pc_door }
function Distance()
{
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    if (e == null) return 9999.0
    return (e.GetOrigin() - Vector(-624, 4432, 2680)).Length()
}
function Speed()
{
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    if (e == null) return 9999.0
    return e.GetVelocity().Length()
}
"""

DROPPER_SCRIPT = r"""
::pc <- {}
::pc_spawned <- 0
function OnSpawned() { ::pc_spawned <- pc_spawned + 1 }
function Hook()
{
    local m = Entities.FindByName(null, "entity_box_maker_rm1")
    if (m == null) { printl("PROPS_HOOK missing maker"); return }
    m.ValidateScriptScope()
    m.ConnectOutput("OnEntitySpawned", "OnSpawned")
    printl("PROPS_HOOK ok")
}
function Spawn()
{
    local m = Entities.FindByName(null, "entity_box_maker_rm1")
    if (m == null) { printl("PROPS_SPAWN missing maker"); return }
    m.__KeyValueFromString("EntityTemplate", "box_template_rm1")
    EntFireByHandle(m, "ForceSpawn", "", 0, null, null)
    printl("PROPS_SPAWN fired")
}
function Cube()
{
    local out = ""
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    while (e != null) { out += e.GetOrigin() + "|v=" + e.GetVelocity().Length() + " ; "; e = Entities.FindByClassname(e, "prop_weighted_cube") }
    if (out == "") return "none!"
    return out
}
function Spawned() { return pc_spawned }
function Release()
{
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    if (e == null) { printl("PROPS_RELEASE no cube"); return }
    e.SetOrigin(Vector(-496, 4112, 2820))
    e.SetAngles(0, 0, 0)
    e.SetVelocity(Vector(0, 0, 0))
    printl("PROPS_RELEASE " + e.GetOrigin())
}
function Z()
{
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    if (e == null) return 9999.0
    return e.GetOrigin().z
}
function Speed()
{
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    if (e == null) return 9999.0
    return e.GetVelocity().Length()
}
"""

FIZZLER_SCRIPT = r"""
::pc <- {}
::pc_dissolved <- 0
::pc_box <- 0
function OnDis() { ::pc_dissolved <- pc_dissolved + 1 }
function OnBox() { ::pc_box <- pc_box + 1 }
function Hook()
{
    local f = Entities.FindByClassname(null, "trigger_portal_cleanser")
    while (f != null)
    {
        local d = f.GetOrigin() - Vector(128, -432, 64)
        if (d.Length() < 1)
        {
            f.ValidateScriptScope()
            f.ConnectOutput("OnDissolve", "OnDis")
            f.ConnectOutput("OnDissolveBox", "OnBox")
            printl("PROPS_HOOK fizzler " + f.GetOrigin())
            return
        }
        f = Entities.FindByClassname(f, "trigger_portal_cleanser")
    }
    printl("PROPS_HOOK missing fizzler")
}
function Spawn()
{
    local m = Entities.FindByName(null, "cube_dropper-cube_dropper_box_spawner")
    if (m == null) { printl("PROPS_SPAWN missing dropper"); return }
    EntFireByHandle(m, "ForceSpawn", "", 0, null, null)
    printl("PROPS_SPAWN fired")
}
function Into()
{
    local n = 0
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    while (e != null)
    {
        e.SetOrigin(Vector(128, -432, 64))
        e.SetAngles(0, 0, 0)
        e.SetVelocity(Vector(0, 0, 0))
        n++
        e = Entities.FindByClassname(e, "prop_weighted_cube")
    }
    printl("PROPS_INTO moved=" + n)
}
function NearFizzler(cls)
{
    local n = 0
    local e = Entities.FindByClassname(null, cls)
    while (e != null)
    {
        if ((e.GetOrigin() - Vector(128, -432, 64)).Length() < 120) n++
        e = Entities.FindByClassname(e, cls)
    }
    return n
}
function CubesAtFizzler() { return NearFizzler("prop_weighted_cube") }
function Count()
{
    local n = 0
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    while (e != null) { n++; e = Entities.FindByClassname(e, "prop_weighted_cube") }
    return n
}
function Dissolved() { return pc_dissolved }

function Report() { return "dissolved=" + pc_dissolved + " box=" + pc_box + " cubes=" + Count() }
"""

LASER_SCRIPT = r"""
::pc <- {}
::pc_powered <- 0
::pc_unpowered <- 0
function OnPowered() { ::pc_powered <- pc_powered + 1 }
function OnUnpowered() { ::pc_unpowered <- pc_unpowered + 1 }
function Hook()
{
    local c = Entities.FindByClassname(null, "prop_laser_catcher")
    if (c == null) { printl("PROPS_HOOK missing catcher"); return }
    c.ValidateScriptScope()
    c.ConnectOutput("OnPowered", "OnPowered")
    c.ConnectOutput("OnUnpowered", "OnUnpowered")
    printl("PROPS_HOOK catcher " + c.GetOrigin())
}
function Lasers()
{
    local n = 0
    local e = Entities.FindByClassname(null, "env_portal_laser")
    while (e != null) { n++; e = Entities.FindByClassname(e, "env_portal_laser") }
    return n
}
function Spawn()
{
    local m = Entities.FindByName(null, "cube_dropper-cube_dropper_box_spawner")
    if (m == null) { printl("PROPS_SPAWN missing dropper"); return }
    EntFireByHandle(m, "ForceSpawn", "", 0, null, null)
    printl("PROPS_SPAWN fired")
}
function Aim(x, y, z, yaw, pitch)
{
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    if (e == null) { printl("PROPS_AIM no cube"); return }
    e.SetOrigin(Vector(x, y, z))
    e.SetAngles(pitch, yaw, 0)
    e.SetVelocity(Vector(0, 0, 0))
    printl("PROPS_AIM " + e.GetOrigin() + "|" + e.GetAngles() + "|" + e.GetModelName())
}
function Cycle()
{
    local l = Entities.FindByClassname(null, "env_portal_laser")
    if (l == null) return
    EntFireByHandle(l, "TurnOff", "", 0, null, null)
    EntFireByHandle(l, "TurnOn", "", 0.2, null, null)
    printl("PROPS_CYCLE")
}
function Catcher()
{
    local c = Entities.FindByClassname(null, "prop_laser_catcher")
    if (c == null) return "none!"
    return "at=" + c.GetOrigin()
}
function Cube()
{
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    if (e == null) return "none!"
    return "at=" + e.GetOrigin() + "|a=" + e.GetAngles() + "|v=" + e.GetVelocity().Length()
}
function Fired() { return "powered=" + pc_powered + " unpowered=" + pc_unpowered + " lasers=" + Lasers() }
function Distance()
{
    local e = Entities.FindByClassname(null, "prop_weighted_cube")
    if (e == null) return 9999.0
    return (e.GetOrigin() - Vector(300, -928, 20)).Length()
}
"""

TURRET_SCRIPT = r"""
::pc <- {}
::pc_turret <- null
::pc_tipped <- 0.0
function Turrets()
{
    local out = ""
    local e = Entities.FindByClassname(null, "npc_portal_turret_floor")
    while (e != null) { out += e.GetOrigin() + "|" + e.GetAngles() + " ; "; e = Entities.FindByClassname(e, "npc_portal_turret_floor") }
    printl("PROPS_TURRETS " + out)
}
function Pick()
{
    local e = Entities.FindByClassname(null, "npc_portal_turret_floor")
    local best = e
    local bestD = 100000.0
    while (e != null)
    {
        local d = (e.GetOrigin() - Vector(287.2, -47.5, 256.85)).Length()
        if (d < bestD) { best = e; bestD = d }
        e = Entities.FindByClassname(e, "npc_portal_turret_floor")
    }
    if (best == null) { printl("PROPS_TURRET none"); return }
    ::pc_turret <- best
    printl("PROPS_TURRET " + best.GetOrigin() + "|" + best.GetAngles())
}
function Tip()
{
    local t = pc_turret
    if (t == null) return
    t.SetAngles(35, t.GetAngles().y, 0)
    ::pc_tipped <- t.GetAngles().x
    printl("PROPS_TIP " + t.GetAngles())
    // a turret at rest hangs in the air as the script left it, until something pushes it
    local push = Entities.CreateByClassname("env_physexplosion")
    push.__KeyValueFromString("magnitude", "5")
    push.__KeyValueFromString("radius", "200")
    push.__KeyValueFromInt("spawnflags", 1)
    push.SetOrigin(t.GetOrigin() + Vector(0, 0, 120))
    EntFireByHandle(push, "Explode", "", 0, null, null)
}
function Upright()
{
    local t = pc_turret
    if (t == null) return -1.0
    return t.GetUpVector().z
}
function Health()
{
    local t = pc_turret
    if (t == null) return -1
    return t.GetHealth()
}
function Tipped() { return pc_tipped }
"""


LASER_STAIRS_DROPPER_SCRIPT = r"""
::ld <- {}
function LDCube()
{
    return Entities.FindByName(null, "cube_dropper_01-cube_dropper_box")
}
function LDZ()
{
    local e = LDCube()
    if (e == null) return 9999.0
    return e.GetOrigin().z
}
function LDPress()
{
    local b = null
    local e = Entities.FindByClassname(null, "prop_button")
    while (e != null)
    {
        local d = e.GetOrigin() - Vector(-384, 304, -88)
        if (d.Length() < 1) { b = e; break }
        e = Entities.FindByClassname(e, "prop_button")
    }
    if (b == null) { printl("LASER_STAIRS_NO_BUTTON"); return }
    EntFireByHandle(b, "Press", "", 0, null, null)
    printl("LASER_STAIRS_PRESSED")
}
function LDReport()
{
    local e = LDCube()
    if (e == null) return "cube=none"
    return "cube=" + e.GetOrigin() + "|v=" + e.GetVelocity().Length()
}
"""


def _check(name, expr, op, value, tol=None):
    check = {"name": name, "expr": expr, "op": op, "value": value}
    if tol is not None:
        check["tol"] = tol
    return check


SCENARIOS = [
    {
        "id": "props_cube_on_button_opens_door",
        "risk": "props.md risk 3 (prop handles) + buttons: a weighted cube resting on the "
                "retail floor button must fire the button's OnPressed and the door relay it drives",
        "map": MAP_BUTTON,
        "ready_timeout": READY,
        "script": BUTTON_SCRIPT,
        "setup": ["script Hook()", "script Spawn()", "sleep 3", "script Place()"],
        "wait": 2.0,
        "checks": [
            _check("cube_on_button", "Distance()", "<", 30.0),
            _check("button_pressed", "Fired()", "contains", "pressed=1"),
            _check("door_relay", "Fired()", "contains", "door=1"),
            _check("button_held", "Fired()", "contains", "unpressed=0"),
        ],
    },
    {
        "id": "props_save_load_cube_on_button",
        "risk": "props.md risk 3 (FIELD_EHANDLE save/load): a save taken with a cube holding "
                "the button down must load with the cube still on the button and the button's "
                "pressed state (its output count and no unpress) intact",
        "map": MAP_BUTTON,
        "ready_timeout": READY,
        "script": BUTTON_SCRIPT,
        "setup": ["script Hook()", "script Spawn()", "sleep 3", "script Place()"],
        "wait": 2.0,
        "checks": [
            _check("button_pressed", "Fired()", "contains", "pressed=1"),
            _check("door_relay", "Fired()", "contains", "door=1"),
            _check("button_held", "Fired()", "contains", "unpressed=0"),
            _check("cube_on_button", "Distance()", "<", 30.0),
        ],
        "save_load": True,
        "after_load_wait": 2.0,
    },
    {
        "id": "props_dropper_cube_settles",
        "risk": "props.md risk 2 (IVP sleep/wake) + risk 1 (cube settles): the retail cube "
                "dropper's spawned cube must fall under IVP and come to rest on the floor "
                "(moved below the closed dropper door, which no player opens here)",
        "map": MAP_BUTTON,
        "ready_timeout": READY,
        "script": DROPPER_SCRIPT,
        "setup": ["script Hook()", "script Spawn()", "sleep 0.1", "script Release()"],
        "wait": 3.0,
        "checks": [
            _check("cube_spawned", "Spawned()", ">", 0),
            _check("cube_fell", "Z()", "<", 2800.0),
            _check("cube_at_rest", "Speed()", "<", 0.01),
        ],
    },
    {
        "id": "props_laser_stairs_reflection_dropper_drops",
        "risk": "props.md risk 1 (dropper cube settles) + risk 2 (IVP world contents): in "
                "sp_a2_laser_stairs the first campaign reflection cube spawns above the "
                "dropper shaft's CONTENTS_PLAYERCLIP slab. The world's extra solids must be "
                "non-colliding like retail's, or the cube never reaches the settle trigger "
                "and the button cannot open the dropper",
        "map": MAP_LASER_STAIRS,
        "ready_timeout": READY,
        "script": LASER_STAIRS_DROPPER_SCRIPT,
        "setup": ["script LDPress()"],
        "wait": 4.0,
        "checks": [
            _check("cube_spawned", "LDZ()", "<", 9999.0),
            _check("cube_past_playerclip_slab", "LDZ()", "<", 300.0),
            _check("cube_dropped_out", "LDZ()", "<", 100.0),
        ],
    },
    {
        "id": "props_laser_cube_powers_catcher",
        "risk": "props.md risk 1 (reflector cube orientation from the IVP motion controller): "
                "the retail reflective cube placed in the wall laser's beam must send the beam "
                "into the catcher and fire its OnPowered",
        "map": MAP_FIZZLER,
        "ready_timeout": READY,
        "script": LASER_SCRIPT,
        "setup": [
            "script Hook()",
            # the level starts with this floor broken, and its raised panels block the beam
            "ent_fire floor_panel_1-repair_floor Trigger",
            "sleep 4",
            # a laser freezes a sleeping cube where it is, and this one has to settle
            "ent_fire prop_weighted_cube Wake",
            "sleep 0.1",
            "script Aim(300, -928, 20, 101.3, -0.75)",
        ],
        "wait": 1.5,
        "checks": [
            _check("cube_in_beam", "Distance()", "<", 30.0),
            _check("child_laser", "Fired()", "contains", "lasers=2"),
            _check("catcher_powered", "pc_powered - pc_unpowered", "==", 1),
        ],
    },
    {
        "id": "props_fizzler_dissolves_cube",
        "risk": "props.md risk 4 (the fizzler swaps the cube for a dissolving prop): a cube "
                "moved into the fizzler volume must fire OnDissolve and stop existing",
        "map": MAP_FIZZLER,
        "ready_timeout": READY,
        "script": FIZZLER_SCRIPT,
        "setup": ["script Hook()", "script Spawn()", "sleep 0.1", "script Into()"],
        "wait": 3.0,
        "checks": [
            _check("fizzler_fired", "Dissolved()", ">", 0),
            _check("cubes_gone", "CubesAtFizzler()", "==", 0),
        ],
    },
    {
        "id": "props_turret_self_rights",
        "risk": "props.md risk 6 (turret tip controller created in Activate): a map-placed "
                "floor turret tilted by 35 degrees must be pushed upright by its tip controller. "
                "Without it many fall over, and a turret that has fallen stays down",
        "map": MAP_LASER,
        "ready_timeout": READY,
        "script": TURRET_SCRIPT,
        "setup": ["script Turrets()", "script Pick()", "script Tip()"],
        "wait": 20.0,
        "steady": 3.0,
        "checks": [
            _check("turret_found", "Tipped()", ">", 30.0),
            _check("turret_upright_again", "Upright()", ">", 0.99),
            _check("turret_alive", "Health()", "==", 10),
        ],
    },
]
