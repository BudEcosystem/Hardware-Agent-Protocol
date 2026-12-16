import json
import numpy as np
import pytest

from joint_mount_chd25_focus_trial import (
    DEST,
    FOCUS,
    FocusPlant,
    Fitted25,
    solve_pose,
    target,
    transform,
)


@pytest.fixture(scope="module")
def rack():
    data = json.loads((DEST / "guided-step-fit.json").read_bytes())
    return FocusPlant(
        Fitted25.read(DEST / "assembly.json"), data["aligned_geometric_half_play_deg"]
    )


def test_focus_box_opens_only_for_registered_shaft(rack):
    seed = json.loads((DEST / "station-screen.json").read_bytes())["stations"]["focus"][
        "pose_deg"
    ]
    approach = target(FOCUS, 5)

    def state(frame):
        return rack.state(solve_pose(rack, frame, seed))

    assert rack.clearance(state(approach)) >= 0.003
    misclock = solve_pose(rack, approach, seed)
    misclock[-1] += 90
    with pytest.raises(ValueError, match="flat"):
        rack.clearance(rack.state(misclock))
    with pytest.raises(ValueError, match="guide"):
        rack.clearance(state(approach @ transform(x=0.15)))
    # Off the mouth, retain the collision with the yoke envelope.
    assert rack.clearance(state(approach @ transform(x=5))) < 0.003


def test_focus_transfer_avoids_installed_guide(rack):
    seed = json.loads((DEST / "station-screen.json").read_bytes())["stations"]["focus"][
        "pose_deg"
    ]
    near = solve_pose(rack, target(FOCUS, 25), seed)
    transfer = solve_pose(rack, target(FOCUS, 50), seed)
    assert rack.clearance(rack.state(0.8 * near)) < 0.003
    assert (
        min(rack.clearance(rack.state(t * transfer)) for t in np.linspace(0, 1, 61))
        >= 0.003
    )


def test_indexed_stations_keep_distinct_shafts_and_collision_pairs():
    from joint_mount_chd25_focus_trial import STATIONS

    fit = json.loads((DEST / "four-knob-mission/shaft-fit.json").read_bytes())
    rack = FocusPlant(
        Fitted25.read(DEST / "assembly.json"), 16.921454, index_deg=fit["index_deg"]
    )
    seeds = json.loads((DEST / "station-screen.json").read_bytes())["stations"]
    for i, (name, az) in enumerate(STATIONS.items(), 1):
        rack.select_station(name)
        assert rack.arbor_deg == 0
        q = solve_pose(rack, target(az, 5), seeds[name]["pose_deg"])
        with pytest.raises(ValueError, match="flat"):
            rack.clearance(rack.state(q))
        q[-1] += fit["index_deg"]
        assert rack.clearance(rack.state(q)) >= 0.003
        rack.arbor_deg = i
    for i, name in enumerate(STATIONS, 1):
        rack.select_station(name)
        assert rack.arbor_deg == i
