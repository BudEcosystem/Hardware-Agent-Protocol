"""Check co-survey kinematics, installation coverage and phase-consistent optical evidence."""

import json

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from assembly_scan.scan_motion.carriage_camera_trial import camera_pose
from assembly_scan.scan_motion.carriage_camera_survey import front_pose
from assembly_scan.scan_motion.carriage_gimbal import B, group_angles
from assembly_scan.scan_motion.carriage_resurvey import DEST
from assembly_scan.scan_motion.carriage_resurvey_trial import replay
from kit import transform


def read(name):
    return json.loads((DEST / name).read_bytes())


def test_group_solutions_reproduce_installed_orientation():
    rng = np.random.default_rng(1958)
    samples = list(Rotation.random(25, random_state=rng).as_matrix())
    for angle in (0, 180):
        samples.append(
            (
                B
                @ Rotation.from_euler("ZYZ", [35, angle, -12], degrees=True).as_matrix()
                @ B
            ).T
        )
    turn = transform(pitch=90)[:3, :3]
    for basis in samples:
        for a, b, c in group_angles(basis):
            z = [transform(roll_z=v)[:3, :3] for v in (a, b, c)]
            np.testing.assert_allclose(
                B @ z[0] @ turn @ z[1] @ turn @ z[2], basis.T, atol=1e-8
            )


def test_registered_pupils_have_independent_directions_and_offsets():
    goal = dict(
        xyz_mm=[100, 22, 50],
        quaternion=Rotation.from_euler("xyz", [12, -22, 31], degrees=True).as_quat(),
    )
    mats = read("camera-block-clocked/properties.json")["flange_from_pupil"]
    for n, face in mats.items():
        face = np.array(face)
        f, eye = front_pose(goal, face)
        shutter = dict(pupil_mm=eye, pupil_quat_xyzw=Rotation.from_matrix(f).as_quat())
        p, r = camera_pose(shutter, face)
        np.testing.assert_allclose(p, goal["xyz_mm"], atol=1e-9)
        np.testing.assert_allclose(
            r, Rotation.from_quat(goal["quaternion"]).as_matrix(), atol=1e-9
        )
        different = np.array(next(v for k, v in mats.items() if k != n))
        assert np.linalg.norm(camera_pose(shutter, different)[0] - goal["xyz_mm"]) > 40


def test_full_rack_release_requires_both_measurements_of_the_same_station():
    _, e = replay()
    assert e["accepted_images"] == 149 and e["complete_stations"] == 0
    assert e["executed_sites"] + len(e["missing_sites"]) == 126
    c = read("clearance.json")
    m = read("motion.json")
    assert c["ticks"] == round(m["duration_s"] / 0.002) + 1
    assert min(c["external_bound_mm"], c["arm_bound_mm"]) >= 3


def test_substituted_sensor_frame_is_refused(tmp_path):
    from assembly_scan.scan_motion.carriage_hms import inspect_acquisition

    frames = tmp_path / "frames"
    frames.mkdir()
    images = read("frames/observations.json")
    for i, row in enumerate(images):
        source = images[1] if i == 0 else row
        (frames / row["file"]).symlink_to(DEST / "frames" / source["file"])
    (frames / "observations.json").write_text(json.dumps(images))
    with pytest.raises(ValueError, match="recorded pixels"):
        inspect_acquisition(frames, DEST / "motion.json")


def test_wrong_head_cannot_issue_a_station_receipt():
    pack = "camera-block-clocked/"
    clean = read(pack + "verified-station/result.json")
    fault = read(pack + "verified-swapped/result.json")
    for r in (clean, fault):
        assert r["passed"] and r["receipt_challenges"][0]["state"] == "failed"
        assert r["receipt_challenges"][0]["effect"] == "none"
        assert all(c["lease"] for c in r["calls"])
    assert (
        clean["status"]["receipt_issued"]
        and len({e["actual_head"] for e in clean["events"]}) >= 2
    )
    assert not fault["status"]["receipt_issued"] and fault["decisions"][-1] == "hold"
    e = fault["events"][-1]
    assert e["actual_head"] != e["commanded_head"] and e["optical_refusal"]
    assert e["end_s"] > e["start_s"]


def test_both_washer_phases_require_a_shared_angular_coverage():
    from assembly_scan.washer_edge import angular_coverage

    path = "camera-block-clocked/verified-station/result.json"
    images = read(path)["images"]
    for i in (0, 1):
        pair = [images[r][i]["edge"] for r in ("side-1", "side-2")]
        assert angular_coverage(pair) <= 165
        with pytest.raises(ValueError, match="circumferential"):
            angular_coverage([pair[0], pair[0]])
    assert "socket" in images["socket"][0]


def test_working_distance_is_checked_against_the_independent_enrollment():
    from assembly_scan.edge_trial import arrangement
    from assembly_scan.washer_range import registered_pose

    result = read("camera-block-clocked/standoff/result.json")
    layout, service, _ = arrangement("pickup-rack", campaign="pickup")
    frames, _ = layout.frames(service["zero_pose_deg"])
    seam, station = map(int, result["station"].split("-"))
    for view in result["views"]:
        ticks = view["shutters"][0]["ticks"]
        registered_pose(ticks, frames[seam], station, standoff_mm=view["setting"][2])
        with pytest.raises(ValueError):
            registered_pose(ticks, frames[seam], station, standoff_mm=120)
    assert len(result["views"]) == 2


def test_each_independent_mesh_registration_matches_its_own_channel():
    from assembly_scan.scan_motion.carriage_camera_registration import (
        check,
        physical_faces,
    )

    base = DEST / "camera-block-clocked"
    faces = {
        k: np.array(v)
        for k, v in read("camera-block-clocked/properties.json")[
            "flange_from_pupil"
        ].items()
    }
    actual = physical_faces(base, faces)
    for k in faces:
        assert max(check(faces[k], actual[k])) < 1e-4
    with pytest.raises(ValueError):
        check(faces["front"], actual["right"])


def test_unsigned_scanner_cannot_inherit_the_old_rack_permission(tmp_path):
    from assembly_scan.edge_trial import arrangement
    from assembly_scan.scan_motion.carriage_camera_release import ScannerCommissioning

    (tmp_path / "enrollment.json").write_text("{}")
    rack, _, _ = arrangement("pickup-rack", campaign="pickup")
    guard = ScannerCommissioning(rack, tmp_path / "world", tmp_path, "invalid-pin")
    assert guard.receipt is None
    with pytest.raises(ValueError, match="untrusted scanner enrollment"):
        guard.require()


def test_optical_pass_still_requires_uninterrupted_axial_withdrawal():
    from assembly_scan.scan_motion.carriage_camera_route import check_cycles

    early = read("camera-block-clocked/acquisition/program.json")
    with pytest.raises(ValueError, match="withdrawal is interrupted"):
        check_cycles(early)


def test_accepted_service_rack_cannot_admit_a_different_installed_fixture():
    from assembly_scan.scan_motion.carriage_camera_release import (
        HEAD,
        ScannerCommissioning,
        digest,
    )
    from assembly_scan.edge_trial import arrangement

    base = HEAD / "optimized"
    rack, _, _ = arrangement("pickup-rack", campaign="pickup")
    guard = ScannerCommissioning(
        rack,
        None,
        base,
        digest(base / "enrollment.json"),
        read("camera-block-clocked/station-angles.json"),
    )
    with pytest.raises(
        ValueError, match="does not match installed microscope stations"
    ):
        guard.require()


def test_microscope_fixture_is_bound_to_geometry_and_real_knob_directions():
    from assembly_scan.scan_motion.carriage_camera_installation import (
        describe,
        materials,
    )

    spec = read("camera-block-clocked/in-place/fixture.json")
    assert len(materials(spec)) == 23
    nominal = describe(dict(light=-30, stage_x=-10, stage_y=10, focus=30))
    assert spec["solids"] != nominal["solids"] and spec["stations"] == read(
        "camera-block-clocked/station-angles.json"
    )
    with pytest.raises(ValueError, match="differs from installed microscope geometry"):
        materials(dict(spec, solids=nominal["solids"]))


def test_installed_geometry_rejects_unrelated_shaft_route(tmp_path):
    import hashlib
    import json
    import numpy as np
    import pytest
    from assembly_scan.scan_motion.carriage_camera_installation import remote_parts

    route = tmp_path / "routing.json"
    route.write_text(json.dumps({"stations": {"focus": 80}}))
    (tmp_path / "fixture.json").write_bytes(route.read_bytes())
    np.savez(tmp_path / "installation.npz", route_sha256=hashlib.sha256(route.read_bytes()).hexdigest(),
             **{"body vertices": np.eye(3), "body faces": [[0, 1, 2]]})
    assert remote_parts(tmp_path)[0][0] == "body"
    (tmp_path / "fixture.json").write_text(json.dumps({"stations": {"focus": 30}}))
    with pytest.raises(ValueError, match="pickup stations"):
        remote_parts(tmp_path)
    route.write_text("{}")
    with pytest.raises(ValueError, match="casing route"):
        remote_parts(tmp_path)
