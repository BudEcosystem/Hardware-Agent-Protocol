"""Place the complete arm at focus and check all arm/fixture solid pairs in that pose."""

from hashlib import sha256
import json
from pathlib import Path

import cadquery as cq
import numpy as np
from cad import location
from joint_mount_chd_arm import placement
from joint_mount_chd25_layout import Fitted25
from joint_mount_chd_installed_fasteners import parts, nearby, intersects

BASE = Path(__file__).resolve().parent / "generated/post-mount/chd-25"
DEST = BASE / "pickup"


def scene(mission_file=None):
    evidence = json.loads((DEST / "guided-approach.json").read_bytes())
    layout = Fitted25.read(DEST / "assembly.json")
    before = json.loads((BASE / "arm-placement.json").read_bytes())["chd25-arm"]
    stock = {key: None for _, key, _ in before}
    q = evidence["seated_joint_deg"]["focus"]
    out = DEST
    shaft_degrees = {}
    if mission_file is not None:
        trace = json.loads(mission_file.read_bytes())
        out = DEST / "four-knob-mission"
        shaft_degrees = dict.fromkeys(
            evidence["world_from_station_cad_mm"], trace["installation_index_deg"]
        )
        for motion in trace["moves"]:
            assert motion["state"] == "completed"
            if motion["label"] == "turn":
                shaft_degrees[motion["station"]] = (
                    trace["installation_index_deg"] + motion["arbor_end_deg"]
                )
            if motion["label"] == "insert-0" and motion["station"] == "focus":
                q = motion["settled_deg"]
                break
        else:
            raise ValueError("missing seated focus observation")
    after = placement(layout, q, stock)["assembled"]
    change = {}
    for (name, key, T), (label, key2, U) in zip(before, after, strict=True):
        assert (name, key) == (label, key2)
        change[name] = np.array(U) @ np.linalg.inv(T)
    home = json.loads((BASE / "cad-readback.json").read_bytes())["pose_deg"]
    flange = layout.frames(q)[1] @ np.linalg.inv(layout.frames(home)[1])
    for name in ["Terminal socket", *[f"Pickup M6x12 {i}" for i in range(1, 5)]]:
        change[name] = flange
    mounted = parts(DEST / "six-axis-with-pickup.step")
    fixture = parts(DEST / "overhead-guide-layout.step")
    for name, degrees in shaft_degrees.items():
        T = np.array(evidence["world_from_station_cad_mm"][name])
        origin = (T @ np.array([0, 0, 236, 1]))[:3]
        key = name + "-arbor"
        solid, color = fixture[key]
        fixture[key] = (
            solid.rotate(tuple(origin), tuple(origin + T[:3, 0]), degrees),
            color,
        )
    assert len(mounted) == 318 and len(fixture) == 52 and len(change) == 299
    bounds = {n: s.BoundingBox() for n, (s, _) in fixture.items()}
    scene = cq.Assembly(name="Focus seated on overhead six-axis fixture")
    checks = []
    for name, (solid, _) in mounted.items():
        moved = solid.moved(location(change[name])) if name in change else solid
        scene.add(moved, name=name)
        box = moved.BoundingBox()
        for other, (fixed, _) in fixture.items():
            if nearby(box, bounds[other]):
                overlap = intersects(moved, fixed)
                checks.append(
                    dict(
                        arm=name,
                        fixture=other,
                        overlap_mm3=overlap,
                        gap_mm=moved.distance(fixed),
                    )
                )
    for name, (solid, _) in fixture.items():
        scene.add(solid, name=name)
    assert max(c["overlap_mm3"] for c in checks) < 1e-5, checks
    step = out / "six-axis-seated-focus.step"
    scene.export(str(step))
    reopened = parts(step)
    assert len(reopened) == 370 and set(reopened) == set(mounted) | set(fixture)
    for name, (original, _) in mounted.items():
        x = np.r_[original.Center().toTuple(), 1]
        want = change.get(name, np.eye(4)) @ x
        np.testing.assert_allclose(
            reopened[name][0].Center().toTuple(), want[:3], atol=1e-6
        )
    (out / "seated-focus-placement.json").write_text(
        json.dumps(
            dict(
                joint_deg=q,
                shaft_angles_from_station_cad_deg=shaft_degrees,
                mission_sha256=sha256(mission_file.read_bytes()).hexdigest()
                if mission_file
                else None,
                delta_mm={n: T.tolist() for n, T in change.items()},
                arm_fixture_pairs=len(mounted) * len(fixture),
                exact_checks=checks,
                solids=len(reopened),
                sha256=sha256(step.read_bytes()).hexdigest(),
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mission", type=Path)
    scene(parser.parse_args().mission)
