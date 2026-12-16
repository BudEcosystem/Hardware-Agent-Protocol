"""Apply the selected internal motor clocks to the four-joint STEP and check the fits."""

import json
from hashlib import sha256
from pathlib import Path

import cadquery as cq
import numpy as np

from cad import location
from check_fit import overlap
from kit import transform
from seam_service_cad import bbox, nearby

ROOT = Path(__file__).resolve().parent / "generated/post-mount/chd-20"
OUT = ROOT / "bearing-loads/tilt-bench"
MOTOR = ("CHD-housing-envelope", "CHD-rotor-envelope")


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def named(path):
    return {
        group.split("/")[-1]: (shape, loc)
        for shape, group, loc, _ in cq.Assembly.load(str(path))
    }


def run():
    clock = json.loads((OUT / "clock-screen.json").read_text())
    key = clock["selected_best"]
    # Check against the original neutral-rotor manufacturing model. The carrier,
    # adapter and screw locations stay fixed during the internal motor reindex.
    parts = {n: s.moved(loc) for n, (s, loc) in named(ROOT / "joint.step").items()}
    fixed = {n: s for n, s in parts.items() if n not in MOTOR}
    bounds = {n: bbox(s) for n, s in fixed.items()}
    checks = []
    for angle in (0, 90, 11.25):
        volumes = {}
        for name in MOTOR:
            turned = parts[name].rotate((0, 0, 0), (0, 0, 1), angle)
            box = bbox(turned)
            for other, s in fixed.items():
                if nearby(box, bounds[other], 0.001):
                    volumes[name + "/" + other] = overlap(turned, s)
        screws = [v for n, v in volumes.items() if "-screw-" in n]
        assert max(volumes.values()) < 1e-4 if angle in (0, 90) else max(screws) > 1
        checks.append(
            dict(
                clock_deg=angle,
                intersections_checked=len(volumes),
                maximum_overlap_mm3=max(volumes.values()),
                screw_max_mm3=max(screws),
            )
        )
    placements = json.loads((ROOT / "arm-placement.json").read_text())["chd-arm"]
    housings = [(n, np.array(t)) for n, k, t in placements if k == "joint/" + MOTOR[0]]
    assert len(housings) == len(key) == 4
    orientations = []
    transforms = {}
    for i, ((name, T), bit) in enumerate(zip(housings, key, strict=True), 1):
        angle = int(bit) * 90
        delta = T @ transform(roll_z=angle) @ np.linalg.inv(T)
        prefix = name.split("CHD-housing")[0]
        for body in MOTOR:
            transforms[prefix + body] = delta
        orientations.append(
            dict(
                joint=i,
                module_prefix=prefix,
                internal_clock_change_deg=angle,
                housing_frame_mm=T.tolist(),
                encoder_zero_measured_deg=None,
            )
        )
    arm = named(ROOT / "arm.step")
    assert len(arm) == 231 and set(transforms) <= arm.keys()
    result = cq.Assembly()
    for n, (s, loc) in arm.items():
        result.add(
            s, name=n, loc=location(transforms[n]) * loc if n in transforms else loc
        )
    path = OUT / "selected-arm.step"
    result.save(str(path))
    restored = named(path)
    assert set(restored) == set(arm)
    for n, (s, loc) in restored.items():
        before, initial = arm[n]
        expected = before.moved(initial)
        if n in transforms:
            expected = expected.moved(location(transforms[n]))
        measured = s.moved(loc)
        np.testing.assert_allclose(
            measured.Center().toTuple(), expected.Center().toTuple(), atol=1e-5, rtol=0
        )
        assert abs(measured.Volume() - expected.Volume()) < 1e-4
    plan = dict(
        selection=key,
        selection_source_sha256=digest(OUT / "clock-screen.json"),
        source_step_sha256=digest(ROOT / "arm.step"),
        selected_step_sha256=digest(path),
        joints=orientations,
        motor_world_changes_mm={k: v.tolist() for k, v in transforms.items()},
        step_solids=len(arm),
        interface_checks=checks,
        configuration_bom_sha256=digest(ROOT / "configured-arm-bom.csv"),
        physically_validated=False,
    )
    (OUT / "selected-arrangement.json").write_text(json.dumps(plan, indent=2) + "\n")
    print(key, checks, flush=True)


if __name__ == "__main__":
    run()
