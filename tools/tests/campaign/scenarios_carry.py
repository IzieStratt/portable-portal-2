"""The carried personality core: campaign scenario for the port.

sp_a1_wakeup is the map where the campaign hands Wheatley to the player: the
map's `logic_auto` fires `@sphere ForcePickup` at spawn, and
`CNPC_PersonalityCore::InputForcePickup` creates his physics body and calls
`CBasePlayer::PickupObject`. The core is a `npc_personality_core` (entity name
`@sphere`), and `CPortal_Player::UpdateVMGrab` picks the viewmodel grab
controller for that class, so the server holds him through
`CGrabController::UpdateObjectVM` rather than the physics grab path that cubes
use in single player.

That path only stores the target position each tick (retail's
`CGrabController::SetTargetPosition`, server.dll 0x103c81c0, returns at
0x103c8248 when `IsUsingVMGrab()` is set; its `Wake()` at 0x103c82cf belongs to
the physics path only). What keeps the body simulating is the motion
controller's per-PSI `CGrabController::Simulate`, whose `SetVelocityInstantaneous`
call wakes the object: retail's `CPhysicsObject::SetVelocityInstantaneous`
(vphysics.dll 0x1001cd10) calls the full `Wake()` at 0x1001cd31, which resets
IVP's freeze check while the object is simulated, so it never goes calm. This
scenario walks the player forward ~10 m and checks that the core moved with him
and kept the hold offset; it failed while our reconstruction called `WakeNow()`
there, which only revives an object that is already NOT_SIM.

Measured on this map: the player's origin sits at 6976 496 384 at spawn, the
held core ~97 units away (72 forward, 64 up), and `+forward` walks at roughly
110 units/s in that corridor.
"""

MAP_WAKEUP = "sp_a1_wakeup"

READY = 90

# Distances in world units (1 unit ~ 1 inch); 400 units is ~10 m.
WALK_SECONDS = 4.0
MIN_PLAYER_MOVED = 400.0
MIN_CORE_MOVED = 300.0
HOLD_MIN = 30.0
HOLD_MAX = 140.0

CARRY_SCRIPT = r"""
::carry <- { start = -1.0, p0 = null, c0 = null }

function CarryPlayer() { return Entities.FindByClassname(null, "player") }
function CarryCore() { return Entities.FindByName(null, "@sphere") }

function CarryDistance() {
    local p = CarryPlayer()
    local c = CarryCore()
    if (p == null || c == null) return -1.0
    local a = p.GetOrigin()
    local b = c.GetOrigin()
    local dx = a.x - b.x
    local dy = a.y - b.y
    local dz = a.z - b.z
    return sqrt(dx * dx + dy * dy + dz * dz)
}

function CarryStart() {
    local p = CarryPlayer()
    local c = CarryCore()
    if (p == null || c == null) return
    ::carry.start <- CarryDistance()
    ::carry.p0 <- p.GetOrigin()
    ::carry.c0 <- c.GetOrigin()
}

function CarryPlayerMoved() {
    local p = CarryPlayer()
    if (p == null || ::carry.p0 == null) return -1.0
    local a = p.GetOrigin()
    local dx = a.x - ::carry.p0.x
    local dy = a.y - ::carry.p0.y
    local dz = a.z - ::carry.p0.z
    return sqrt(dx * dx + dy * dy + dz * dz)
}

function CarryCoreMoved() {
    local c = CarryCore()
    if (c == null || ::carry.c0 == null) return -1.0
    local a = c.GetOrigin()
    local dx = a.x - ::carry.c0.x
    local dy = a.y - ::carry.c0.y
    local dz = a.z - ::carry.c0.z
    return sqrt(dx * dx + dy * dy + dz * dz)
}

function CarryStartDistance() { return ::carry.start }
function CarryEndDistance() { return CarryDistance() }
"""


def _check(name, expr, op, value):
    return {"name": name, "expr": expr, "op": op, "value": value}


SCENARIOS = [
    {
        "id": "carry_core_follows_player",
        "risk": "props.md risk 2 (IVP sleep/wake): the campaign's @sphere personality core is "
                "held through the viewmodel grab path, which only stores the target; if nothing "
                "wakes the body the core freezes after 0.3 s and stops following the player",
        "map": MAP_WAKEUP,
        "ready_timeout": READY,
        "script": CARRY_SCRIPT,
        # The map hands the core to the player from logic_auto at spawn; give the
        # pickup a moment, record the hold, then walk him forward ~10 m. The
        # runner-side sleeps hold the movement key down.
        "setup": [
            "sleep 2.0",
            "script CarryStart()",
            "+forward",
            f"sleep {WALK_SECONDS}",
            "-forward",
            "sleep 0.5",
        ],
        "wait": 0.5,
        "checks": [
            _check("core_held_at_start_min", "CarryStartDistance()", ">", HOLD_MIN),
            _check("core_held_at_start_max", "CarryStartDistance()", "<", HOLD_MAX),
            _check("player_walked", "CarryPlayerMoved()", ">", MIN_PLAYER_MOVED),
            _check("core_followed", "CarryCoreMoved()", ">", MIN_CORE_MOVED),
            _check("core_kept_offset", "CarryEndDistance()", "<", HOLD_MAX),
        ],
    },
]
