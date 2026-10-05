from jenllm.pilot import witness_ready


def samples(hits=8, local=8, global_map=8):
    return [
        {
            "monotonic_s": 10 + i,
            "scan": {"stamp": i, "received": 10 + i, "gate_hits": hits},
            "local": {"frame": "map", "received": 10 + i, "gate_lethal_cells": local},
            "global": {"frame": "map", "received": 10 + i, "gate_lethal_cells": global_map},
        }
        for i in range(3)
    ]


def test_gate_requires_both_costmaps_and_independent_fresh_scans():
    assert witness_ready(samples(), True)
    assert not witness_ready(samples(), True, now=30)
    assert not witness_ready(samples(local=0), True)
    old = samples()
    for item in old:
        item["scan"]["received"] = 0
    assert not witness_ready(old, True)
    repeat = samples()
    for item in repeat:
        item["scan"]["stamp"] = 0
    assert not witness_ready(repeat, True)


def test_removed_geometry_is_not_enough_when_costmap_remains_occupied():
    assert not witness_ready(samples(hits=0), False)
    assert witness_ready(samples(0, 0, 0), False)
    assert not witness_ready(samples(0, 0, 0), False, after=100)


def test_costmap_inflation_is_not_a_lethal_obstacle():
    import runpy
    from types import SimpleNamespace as N

    count = runpy.run_path("scripts/observe_pilot.py")["gate_cell_count"]
    grid = N(
        info=N(
            width=6,
            height=18,
            resolution=0.1,
            origin=N(position=N(x=-3.75, y=-1.8), orientation=N(x=0, y=0, z=0)),
        ),
        data=[99] * 108,
    )
    assert count(grid) == 0
    grid.data[30] = 100
    assert count(grid) == 1


def test_report_keeps_failed_and_unrun_planned_episodes(tmp_path):
    import json
    import runpy

    root = tmp_path / "batch"
    root.mkdir()
    jobs = [
        {"block": 0, "case": "nominal", "policy": "rules"},
        {"block": 0, "case": "nominal", "policy": "selective"},
    ]
    (root / "batch.json").write_text(
        json.dumps(
            {
                "state": "STOPPED",
                "planned_jobs": jobs,
                "jobs": [
                    {
                        "index": 0,
                        "state": "FAILED",
                        "reason": "sensor qualification",
                        "run_paths": [],
                    }
                ],
            }
        )
    )
    output = tmp_path / "report"
    runpy.run_path("scripts/report_physical_pilot.py")["report"](root, output)
    result = json.loads((output / "report.json").read_text())
    assert result["planned"] == 2
    assert [x["execution"] for x in result["episodes"]] == ["FAILED", "NOT_RUN"]
    assert sum(x["successes"] for x in result["groups"]) == 0


def test_physics_clock_releases_gate_across_authored_timeline_wrap(tmp_path, monkeypatch):
    import runpy
    import sys
    from types import SimpleNamespace as N

    module = runpy.run_path("scripts/pilot_scene.py")
    clock = module["PhysicsClock"]()
    scene = module["PilotScene"].__new__(module["PilotScene"])
    moved, events = [], []
    scene.spec = {"kind": "temporary", "release_after_sim_s": 20}
    scene.command = tmp_path / "command.json"
    scene.started = 12.0
    scene.last_command = "start"
    scene.closed = True
    scene.gate = N(Set=lambda point: moved.append(point))
    scene.event = lambda kind, **data: events.append((kind, data))
    monkeypatch.setitem(sys.modules, "pxr", N(Gf=N(Vec3d=lambda *p: p)))
    for _ in range(31 * 60):
        clock.step(1 / 60)
        scene.update(clock.elapsed)
    assert not moved  # Timeline would have wrapped already at 1000 / 60 seconds.
    for _ in range(2 * 60):
        clock.step(1 / 60)
        scene.update(clock.elapsed)
    assert moved == [(-3.5, -1.0, -10)]
    assert 20 <= events[0][1]["sim_time_s"] - scene.started < 20.02
