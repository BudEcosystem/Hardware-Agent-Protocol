"""Propagate nominal TA90-A seating clearances to an assembled camera sensor."""

from functools import lru_cache
from itertools import product
import json
import math

import numpy as np
from kit import EXITS, KEY_R, Layout, ROOT, transform

COUPONS = ROOT / "generated/flange-coupons/reseating.json"
RESULT = ROOT / "generated/flange-coupons/assembly-excursions.json"
POSES = ROOT / "generated/loaded-dock/calibration.json"


@lru_cache(maxsize=3)
def seat(direction):
    if direction not in (-1, 0, 1):
        raise ValueError("expected a negative, neutral or positive seat")
    if not direction:
        return np.eye(4)
    data = json.loads(COUPONS.read_bytes())
    theta = direction * data["one_sided_free_clock_deg"]
    angle = math.radians(theta)
    chord = np.array([math.cos(angle) - 1, math.sin(angle)])
    offset = -data["pilot_radial_gap_mm"] * chord / np.linalg.norm(chord)
    return transform(*offset, roll_z=theta)


def displaced_tip(layout, joints, seam, direction):
    """The seam index counts upstream modules, with seam 1 after the first output."""
    if not 1 <= seam < len(layout.modules):
        raise ValueError("expected an intermodule seam")
    frames, tip = layout.frames(joints)
    parent = frames[seam] @ transform(roll_z=-90 * layout.modules[seam][1])
    return parent @ seat(direction) @ np.linalg.inv(parent) @ tip


def compound_tip(layout, joints, seats):
    """Apply nominal-world interface perturbations from proximal to distal."""
    frames, tip = layout.frames(joints)
    delta = np.eye(4)
    for seam, direction in sorted(seats.items()):
        if not 1 <= seam < len(layout.modules):
            raise ValueError("expected an intermodule seam")
        parent = frames[seam] @ transform(roll_z=-90 * layout.modules[seam][1])
        delta = delta @ parent @ seat(direction) @ np.linalg.inv(parent)
    return delta @ tip


def serial_tips(layout, joints, directions):
    """Compose one or more independent assemblies directly from the parts list."""
    dirs = np.asarray(directions)
    if (
        dirs.ndim != 2
        or dirs.shape[1] != len(layout.modules) - 1
        or not np.isin(dirs, [-1, 0, 1]).all()
    ):
        raise ValueError("each internal interface needs one seating direction")
    degrees = iter(joints)
    states = np.repeat(np.eye(4)[None], len(dirs), axis=0)
    seats = np.stack([seat(k) for k in (-1, 0, 1)])
    for i, (kind, quarter) in enumerate(layout.modules):
        if i:
            states = states @ seats[dirs[:, i - 1] + 1]
        states = states @ transform(roll_z=90 * quarter) @ EXITS[kind]
        if kind == "joint":
            states = states @ transform(roll_z=next(degrees))
    return states


def clearance_bound(layout, joints):
    """Bound any two correctly indexed, fully face-seated nominal rigid assemblies."""
    data = json.loads(COUPONS.read_bytes())
    pilot = data["pilot_radial_gap_mm"]
    # At both tangential extremities the relieved pin retains its full diameter.
    max_angle = math.asin((pilot + data["pin_tangential_gap_mm"]) / KEY_R)
    frames, tip = layout.frames(joints)
    sensor = tip @ [0, 0, layout.head["sensor_z_mm"], 1]
    one_side = []
    for frame in frames[1:]:
        radial = np.linalg.norm((np.linalg.inv(frame) @ sensor)[:2])
        one_side.append(pilot + 2 * radial * math.sin(max_angle / 2))
    return dict(
        max_opposed_3d_um=2000 * sum(one_side),
        one_seam_bounds_um=(2000 * np.array(one_side)).tolist(),
        max_opposed_rotation_deg=2 * len(one_side) * math.degrees(max_angle),
    )


def analyze(layout, joints):
    local = np.array([0, 0, layout.head["sensor_z_mm"], 1])
    _, tip = layout.frames(joints)
    seams = len(layout.modules) - 1
    dirs = np.array(list(product((-1, 1), repeat=seams)))
    tips = serial_tips(layout, joints, dirs)

    def offset(t):
        return ((t @ local)[..., :3] - (tip @ local)[:3]) @ tip[:3, :3] * 1000

    offsets = offset(tips)
    # Lexicographic reversal flips the approach at every seam.
    excursion = offsets - offsets[::-1]
    mag = np.linalg.norm(excursion[:, :2], axis=1)
    worst = int(np.argmax(mag))
    rows = []
    for i in range(1, seams + 1):
        tests = np.zeros((2, seams), dtype=int)
        tests[:, i - 1] = [-1, 1]
        t = serial_tips(layout, joints, tests)
        for j, direction in enumerate((-1, 1)):
            np.testing.assert_allclose(
                t[j], displaced_tip(layout, joints, i, direction), atol=5e-10, rtol=0
            )
        delta = offset(t[1]) - offset(t[0])
        rows.append(
            dict(
                seam=i,
                upstream=layout.modules[i - 1][0],
                downstream=layout.modules[i][0],
                opposed_sensor_xyz_um=delta.tolist(),
                lateral_um=float(np.linalg.norm(delta[:2])),
            )
        )
    bound = clearance_bound(layout, joints)
    assert (
        np.max(np.linalg.norm(excursion, axis=1)) <= bound["max_opposed_3d_um"] + 1e-6
    )
    return dict(
        continuous_clearance_bound=bound,
        joints_deg=joints,
        assembly=layout.identity,
        internal_seams=seams,
        extreme_configurations=len(dirs),
        seams=rows,
        max_tested_opposed_lateral_um=float(mag[worst]),
        extreme_directions=dirs[worst].tolist(),
        extreme_sensor_delta_um=excursion[worst].tolist(),
    )


if __name__ == "__main__":
    dock = json.loads(POSES.read_bytes())
    results = {}
    for name in (
        "six-axis-360-ace-rack-f-coupon-sim",
        "six-axis-180-2link-ace-rack-f-coupon-sim",
    ):
        layout = Layout.read(ROOT / "layouts/guided-camera" / (name + ".json"))
        results[name] = {
            key: analyze(layout, dock[key]) for key in ("baseline_deg", "target_deg")
        }
    RESULT.write_text(json.dumps(results, indent=2) + "\n")
    for name, poses in results.items():
        for key, r in poses.items():
            print(
                name,
                key,
                r["extreme_configurations"],
                round(r["max_tested_opposed_lateral_um"], 2),
                r["seams"][-1],
            )
