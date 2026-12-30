#!/usr/bin/env python3
"""e1912 detail-sprite regression for the native macOS port.

Before the LP64 fix, `map e1912` died with SIGSEGV (exit -11) about one
second after the local player spawned, inside
CDetailObjectSystem::RenderFastSprites (detailobjectsystem.cpp:2405,
`pDict->m_TexLR`).  The buildout buffer stores four 8-byte
DetailPropSpriteDict_t pointers, but the render path stepped 4 bytes per
sub-quad, so sub-indices 1 and 3 read a splice of two pointers and
dereferenced it.  The same scenario must fail on the unfixed client and
pass here.

Contract: default detail drawing (nothing disabled or suppressed); the
player spawns at the train-ride start, the process is still alive after
a 65 s wall-clock runner wait (not necessarily 65 s of game time), the
map is still e1912 and a player entity still exists.
"""

PLAYER = 'Entities.FindByClassname(null, "player")'

SCENARIOS = [{
    "id": "e1912_detail_sprites_survive_spawn",
    "map": "e1912",
    "risk": "LP64 detail-quad buildout: the sub-indexed m_pSpriteDefs read must not "
            "splice two 8-byte pointers and segfault the client on the first "
            "detail-sprite frame after spawn",
    "setup": [],
    "wait": 65.0,
    "clock": True,
    "checks": [
        {"name": "map_still_loaded", "expr": "GetMapName()", "op": "==", "value": "e1912"},
        {"name": "player_alive", "expr": PLAYER + " != null", "op": "==", "value": True},
    ],
}]
