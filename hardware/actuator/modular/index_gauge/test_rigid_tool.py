from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path

import numpy as np
import pytest

from kit import Layout, ROOT
from rigid_tool import RigidTool
from twin import Twin
from index_gauge.beam_station import Station
from index_gauge.trial import observed_in_order

HERE = Path(__file__).parent


def read(path):
    return json.loads(path.read_text())


def test_round_trip_existing_manifests_and_retain_calibration(tmp_path):
    dest = tmp_path / "selected.json"
    for path in (ROOT / "layouts").rglob("*.json"):
        layout = Layout.read(path)
        dest.write_text(json.dumps(layout.to_spec()))
        assert Layout.read(dest).identity == layout.identity
    from kit import JointInertia

    base = Layout.read(HERE / "spindle.json")
    bound = replace(
        base, joint_inertias=(JointInertia("bench", 1.0, 0.9, 1.1, "1" * 64),)
    )
    dest.write_text(json.dumps(bound.to_spec()))
    assert Layout.read(dest).identity == bound.identity != base.identity

    # The selection result is a loadable installation, including per-serial inertia.
    from select_layout import choose
    from kit import JointInertia

    six = Layout.read(HERE / "six-axis.json")
    six = replace(
        six,
        joint_inertias=tuple(
            JointInertia(f"joint-{n}", 1.0, 0.9, 1.1, str(n) * 64) for n in range(6)
        ),
    )
    d = Twin(six).state([0.0] * 6)
    import mujoco

    quat = np.empty(4)
    mujoco.mju_mat2Quat(quat, d.site("tcp").xmat.ravel())
    chosen = choose(
        six,
        [],
        (d.site("tcp").xpos * 1000).tolist(),
        quat.tolist(),
        [0.0] * 6,
        0.25,
        0.05,
    )
    dest.write_text(json.dumps(chosen["layout"]))
    assert Layout.read(dest).identity == chosen["assembly_digest"] == six.identity


@pytest.mark.parametrize(
    "field,bad",
    [
        ("inertia_kgm2", [1, 1, 3, 0, 0, 0]),
        ("inertia_kgm2", [1, 1, 1, 2, 0, 0]),
        ("center_mm", [0, 0, float("nan")]),
        ("center_mm", [20000, 0, 0]),
        ("work_point_mm", [1, False, 2]),
        ("clock_quarters", 4),
        ("mount_bounds_mm", [-1, -2, -2, 3, 4, 5]),
        ("body_bounds_mm", [[1, 2, 3, 1, 4, 5]]),
    ],
)
def test_declines_invalid_rigid_tool(field, bad):
    data = read(HERE / "spindle.json")["rigid_tool"]
    data[field] = bad
    with pytest.raises(ValueError):
        RigidTool.parse(data)


def test_read_refuses_conflicting_frames_and_mass(tmp_path):
    original = read(HERE / "spindle.json")
    for fields in (
        dict(payload_offset_mm=7),
        dict(tool_model="ace-cmount-A"),
        dict(payload_kg=0),
    ):
        p = tmp_path / "bad.json"
        p.write_text(json.dumps({**original, **fields}))
        with pytest.raises(ValueError):
            Layout.read(p)


def test_torque_load_distinct_from_com_and_quarter_turn_binds_identity():
    base = Layout.read(HERE / "spindle.json")
    digests = set()
    for c in range(4):
        tool = replace(base.rigid_tool, clock_quarters=c)
        layout = replace(base, rigid_tool=tool)
        digests.add(layout.identity)
        t = Twin(layout, tool_force_n=[140, 0, 0])
        d = t.state([45])
        assert t.applied_tool_torque(d)[0] == pytest.approx(
            -21 * np.sin(np.deg2rad(45 + 90 * c)), abs=1e-9
        )
        assert (
            20
            < np.linalg.norm(
                t.load_point(d) - d.xipos[t.model.body("rigid_end_tool").id]
            )
            * 1000
            < 140
        )
    assert len(digests) == 4


def test_public_hms_paths_and_geometry_evidence():
    r = read(HERE / "results/transfer.json")
    assert len({v["digest"] for v in r["transfers"]}) == 16
    assert all(
        v["returned"]
        and max(v["gravity_torque_error_nm"], v["external_torque_error_nm"]) < 1e-8
        for v in r["transfers"]
    )
    bad = r["loaded_move"]["eccentric"]
    assert (
        bad["operation"]["leaseId"]
        and bad["operation"]["effect"] == "none"
        and bad["before"] == bad["after"]
    )
    assert r["loaded_move"]["axial_control"]["operation"]["state"] == "completed"
    assert (
        r["cartesian"]["operation"]["state"] == "completed"
        and r["cartesian"]["error_mm"] < 0.25
    )
    shifted = r["shifted_candidate"]
    assert (
        shifted["before"] == shifted["after"]
        and shifted["operation"]["effect"] == "none"
    )
    assert read(HERE / "cad/six-axis-step.json")["tool_parts"] == 9


@pytest.mark.parametrize(
    "folder,offset,count",
    [
        ("claude", 0, 2),
        ("claude-shift", 90, 1),
        ("claude-edge", 4.7, 1),
        ("claude-wire", 0, 0),
    ],
)
def test_live_model_conclusions_match_independent_mesh_replay(folder, offset, count):
    t = read(HERE / "results" / folder / "trial.json")
    eyes = Station()
    assert t["passed"] and t["inference"] and len(t["operations"]) == count
    assert all(o["leaseId"] and o["state"] == "completed" for o in t["operations"])
    assert t["parked_challenge"]
    assert t["answer"]["passed"] is (not offset and not t["dark_wire"])
    angles = [0, -15, 30][: count + 1]
    assert observed_in_order(t["calls"], angles, t["physical_observations"])
    stale = deepcopy(t["calls"])
    reads = [c for c in stale if c["arguments"].get("property") == "beam_states"]
    reads[-1]["arguments"]["fresh"] = False
    assert not observed_in_order(stale, angles, t["physical_observations"])
    if count:
        reads[-1]["arguments"]["fresh"] = True
        reads[-1]["result"]["observation"]["sequence"] = reads[-2]["result"][
            "observation"
        ]["sequence"]
        assert not observed_in_order(stale, angles, t["physical_observations"])
        reordered = list(t["calls"])
        first_move = next(
            i for i, c in enumerate(reordered) if c["name"] == "bhms_invoke"
        )
        preceding_read = max(
            i
            for i, c in enumerate(reordered[:first_move])
            if c["arguments"].get("property") == "beam_states"
        )
        reordered[preceding_read], reordered[first_move] = (
            reordered[first_move],
            reordered[preceding_read],
        )
        assert not observed_in_order(reordered, angles, t["physical_observations"])
    for row in t["physical_observations"]:
        replay = eyes.read(
            row["encoder_deg"], offset, beam_radius_mm=t["beam_radius_mm"]
        )
        if t["dark_wire"]:
            replay["A"]["web"] = "dark"
        assert replay == row["states"]


def test_narrow_beam_false_registration_is_reproduced_and_corrected():
    earlier = Station(HERE / "results/first-flag/mesh.npz")
    old = earlier.read(
        -15, 4.7, beam_radius_mm=0.2, radii={"web": 142.0, "hole": 150.0}
    )
    new = Station().read(-15, 4.7, beam_radius_mm=0.2)
    assert old["A"] == {"web": "dark", "hole": "light"} and new["A"]["web"] != "dark"
    r = read(HERE / "results/beam-sweep.json")
    assert r["first_false_island_cases"] > 0 and r["revised_false_island_cases"] == 0


def test_threshold_extremes_do_not_restore_false_registration():
    r = read(HERE / "results/beam-sweep.json")
    assert all(len(x["digital_deg"]) > 1 for x in r["first"])
    assert all(
        len(x["possible_binary_deg"]) == 1
        and x["possible_binary_deg"][0][0] > -1.5
        and x["possible_binary_deg"][0][1] < 1.5
        for x in r["revised"]
    )
    transfer = read(HERE / "results/transfer.json")
    assert (
        max(t["joint_space_inertia_error_kgm2"] for t in transfer["transfers"]) < 1e-8
    )
    cad = read(HERE / "cad/blender-readback.json")
    assert (
        np.linalg.norm(
            np.array(cad["transfer_mm"])
            - read(HERE / "cad/six-axis-step.json")["point_mm"]
        )
        < 0.001
    )
