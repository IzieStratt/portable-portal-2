"""Runner self-test: one scenario that must pass, one that must fail as expected.

Both use sp_a1_intro1 and create their own info_target, so they do not depend on
retail entity names. If the runner cannot report the wrong value as an expected
failure, the runner (not the game) is broken.
"""

TARGET = "campaign_selftest_target"
SETUP = [
    f'script if (Entities.FindByName(null,"{TARGET}") != null) '
    f'Entities.FindByName(null,"{TARGET}").Destroy()',
    'script ::selftestTarget <- Entities.CreateByClassname("info_target")',
    f'script selftestTarget.__KeyValueFromString("targetname","{TARGET}")',
    'script selftestTarget.SetOrigin(Vector(123,456,789))',
]

SCENARIOS = [
    {
        "id": "selftest_info_target_origin",
        "risk": "runner self-test: creation, script printl and exact check pass",
        "map": "sp_a1_intro1",
        "setup": SETUP,
        "wait": 1.0,
        "checks": [
            {"name": "origin", "expr": f'Entities.FindByName(null,"{TARGET}").GetOrigin()',
             "op": "==", "value": "(vector : (123.000000, 456.000000, 789.000000))"},
            {"name": "origin_x", "expr": f'Entities.FindByName(null,"{TARGET}").GetOrigin().x',
             "op": ">", "value": 100},
            {"name": "origin_z", "expr": f'Entities.FindByName(null,"{TARGET}").GetOrigin().z',
             "op": "approx", "value": 789.0, "tol": 0.01},
            {"name": "class", "expr": f'Entities.FindByName(null,"{TARGET}").GetClassname()',
             "op": "contains", "value": "info_target"},
        ],
        "save_load": True,
        "after_load_wait": 1.0,
    },
    {
        "id": "selftest_wrong_value",
        "risk": "runner self-test: a wrong expected value must be reported as an expected failure",
        "map": "sp_a1_intro1",
        "expect_fail": True,
        "setup": SETUP,
        "wait": 1.0,
        "checks": [
            {"name": "deliberately_wrong_z",
             "expr": f'Entities.FindByName(null,"{TARGET}").GetOrigin().z',
             "op": "==", "value": 1.0},
        ],
        "save_load": False,
    },
]
