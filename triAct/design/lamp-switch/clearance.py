"""Measure clearances among moving parts, verify actuator/contact/spring bounds in credible and jammed cases."""

import hashlib
import json
import math
import numpy as np
import fcl
from geometry import (
    DRIVE_R,
    P,
    PARK_TIP,
    PRELOAD_N,
    PRESS_ANGLE,
    RAW,
    SENSOR_HEIGHT,
    SENSOR_X,
    SPRING_N_MM,
    SPRING_TRAVEL,
    TILT,
    compression,
    pad_surface,
    snap_progress,
    surface,
    transform,
)


def obj(v, f):
    model = fcl.BVHModel()
    model.beginModel(len(v), len(f))
    model.addSubModel(v, np.asarray(f, np.int32))
    model.endModel()
    return fcl.CollisionObject(model)


def main():
    rows = json.loads((P / "cad/parts.json").read_text())
    with np.load(P / "cad/parts.npz") as d:
        field = {
            r["name"]: (r["group"], obj(d["v" + str(i)].astype(float), d["f" + str(i)]))
            for i, r in enumerate(rows)
        }
    frame = "Releasable two-jaw bridge with guide"
    pairs = []
    for n, (g, _) in field.items():
        if g.startswith(("I ", "O ")) and g.endswith(("barrel", "tip")):
            pairs.extend(
                (n, x)
                for x in (
                    frame,
                    "FEETECH FS90 case and ears",
                    "Dual chopped reflectance flex stiffener",
                    "Park optical carrier",
                    "Reference bezel 33 x 15",
                )
            )
        if g == "horn":
            pairs.extend(
                (n, x)
                for x in (
                    frame,
                    "Park optical carrier",
                    "Park VCNT2020",
                    "Reference rocker, OFF contour",
                )
            )
    pairs.extend(
        [
            (name, f"{i} captured slotted spring barrel")
            for i in ("I", "O")
            for name in ("Twin eccentric extension arm", f"{i} removable shoulder pin")
        ]
    )
    pairs.extend(
        [
            ("I captured slotted spring barrel", "O captured slotted spring barrel"),
            (
                "I rounded pusher and captive piston",
                "O rounded pusher and captive piston",
            ),
        ]
    )
    limits = {a + " / " + b: math.inf for a, b in pairs}
    states = set()
    for direction in (-1, 1):
        for a in np.linspace(0, PRESS_ANGLE, 48) * direction:
            for q in (-1.0, 1.0, snap_progress(a, direction)):
                states.add((float(a), float(q)))
    for q in np.linspace(-1, 1, 15):
        for a in (0, 22.0, -22.0, 32.0, -32.0):
            states.add((a, float(q)))
    for a, q in sorted(states):
        groups = {g: transform(g, a, q) for g, _ in field.values() if "spring" not in g}
        for n, (g, m) in field.items():
            if g not in groups:
                continue
            M = groups[g]
            m.setTransform(fcl.Transform(np.asarray(M[:3, :3]), np.asarray(M[:3, 3])))
        for a1, b in pairs:
            dist = fcl.distance(
                field[a1][1], field[b][1], fcl.DistanceRequest(), fcl.DistanceResult()
            )
            key = a1 + " / " + b
            limits[key] = min(limits[key], dist)
    angles = np.linspace(-1, 1, 65)
    ds = np.array(
        [
            SENSOR_HEIGHT - 0.062 - surface(q, SENSOR_X * k)
            for q in angles
            for k in (-1, 1)
        ]
    )
    cases = {}
    for direction in (-1, 1):
        s = -direction
        ang = direction * PRESS_ANGLE
        # Endpoint midstroke is a conservative bound on a hard jam throughout a stroke.
        max_c = max(compression(ang, q, s) for q in angles)
        c_d = compression(ang, direction, s)
        worst_force = PRELOAD_N + SPRING_N_MM * max_c
        torque = (worst_force * DRIVE_R + 2 * 0.4 * DRIVE_R) / 0.8
        # Actual lever/pin mechanical advantage cos(theta). Above bound conservatively omits it.
        cases[str(direction)] = dict(
            final_spring_mm=c_d,
            jam_max_compression_mm=max_c,
            overload_travel_remaining_mm=SPRING_TRAVEL - max_c,
            jam_max_force_N=worst_force,
            by_centre_available_N=PRELOAD_N + SPRING_N_MM * compression(ang, 0, s),
            motor_torque_upper_mNm=torque,
            remaining_coil_margin_mm=16.2 - max_c - 11.5 * 0.34,
            snap_angle_sample_deg=next(
                abs(float(a))
                for a in np.linspace(0, ang, 95)
                if snap_progress(a, direction) == direction
            ),
        )
    parked = min(PARK_TIP - pad_surface(q, s) for q in (-1.0, 1.0) for s in (-1, 1))
    report = dict(
        source_step_sha256=RAW["sha256"],
        step_sha256=hashlib.sha256(
            (P / "cad/Lamp-rocker-first-article.step").read_bytes()
        ).hexdigest(),
        distinct_angle_state_samples=len(states),
        clearances_mm=limits,
        negative=[k for k, v in limits.items() if v < 0.005],
        horn_range_deg=[-PRESS_ANGLE, PRESS_ANGLE],
        rocker_range_deg=[-TILT, TILT],
        stroke_mm=DRIVE_R * math.sin(math.radians(PRESS_ANGLE)),
        parked_min_tip_gap_mm=parked,
        near_far_optical_distances_mm=[min(ds), max(ds)],
        cases=cases,
    )
    print(json.dumps(report, indent=2))
    (P / "review/mechanics.json").write_text(json.dumps(report, indent=2) + "\n")
    assert not report["negative"], report["negative"]
    assert parked > 1.5 and all(
        v["overload_travel_remaining_mm"] > 1 and v["by_centre_available_N"] > 2
        for v in cases.values()
    )


if __name__ == "__main__":
    main()
