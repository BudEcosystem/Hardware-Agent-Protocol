"""Reopen the assembled lower-load cam and repeat native optical and solder-joint tests."""

import csv
import hashlib
import math
import importlib.util
import json
from pathlib import Path
import sys
import tempfile

import bpy

HERE = Path(__file__).resolve().parent
READER = HERE.parent / "objective-reader"
HARNESS = HERE.parent / "objective-harness"
OUT = HERE / "review"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    sha = hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest()
    built = json.loads((OUT / "cam-build.json").read_text())
    assert built["native_sha256"] == sha
    with tempfile.TemporaryDirectory() as tmp:
        sys.argv = [sys.argv[0], "--", tmp]
        probe = load("reopened_reader_optics", READER / "optics.py")
        optics = json.loads((Path(tmp) / "optical-sweep.json").read_text())
    # Exact work of the linear spring between two observed mesh positions.
    # Row i describes the interval centered on angle i*0.05+0.025, with wraparound.
    depth = [probe.signal(i * 0.05)[2] for i in range(7200)]
    force = [0.049 * (15.875 - (69.85 - (56.35 + h - probe.SEATED))) for h in depth]
    torque = [
        0.5
        * (force[i] + force[(i + 1) % 7200])
        * (depth[(i + 1) % 7200] - depth[i])
        / math.radians(0.05)
        for i in range(7200)
    ]
    with (OUT / "cam-torque.csv").open("w", newline="") as f:
        rows = csv.writer(f)
        rows.writerow(("angle_deg", "spring_mNm"))
        rows.writerows(
            (f"{i * 0.05 + 0.025:.3f}", f"{v:.8f}") for i, v in enumerate(torque)
        )
    pulse_angle = (360 / (160 * 45 / 17)) * (10.6 / 32.4)
    with (OUT / "ax05-spring-load.csv").open("w", newline="") as f:
        rows = csv.writer(f)
        rows.writerow(
            (
                "motor_pulse",
                "turret_angle_deg",
                "forward_resisting_mNm",
                "reverse_resisting_mNm",
            )
        )
        for p in range(-324, 325):
            theta = -p * pulse_angle
            # Include every 0.05° cell overlapping ±1 pulse around this knot, so
            # linear interpolation cannot miss a sampled intervening peak.
            imin = math.floor((theta - pulse_angle) / 0.05)
            imax = math.floor((theta + pulse_angle) / 0.05)
            values = [torque[i % 7200] for i in range(imin, imax + 1)]
            rows.writerow(
                (
                    p,
                    f"{theta:.6f}",
                    f"{max(0, -min(values)):.8f}",
                    f"{max(0, max(values)):.8f}",
                )
            )
    assert abs(sum(torque) * math.radians(0.05)) < 1e-9
    original = json.loads((READER / "review/optical-sweep.json").read_text())
    same = (
        "poses",
        "accepted_window_deg",
        "wide_bound_deg",
        "wide_unknown_bit_false_station",
        "rejected",
        "false_identity_count",
        "missing_accepted_count",
        "depth_offset_faults",
        "pass",
    )
    assert all(optics[k] == original[k] for k in same)
    virtual = json.loads((OUT / "cam-relief.json").read_text())["candidate"]
    assert (
        abs(
            optics["spring"]["peak_ideal_cam_torque_N_mm"]
            - virtual["peak_ideal_cam_torque_N_mm"]
        )
        < 0.001
    )
    # The two donor scripts use unrelated modules named layout.
    sys.modules.pop("layout", None)
    clearance = load("reopened_wire_joint", HARNESS / "cam_joint_check.py")
    fillet, moving = clearance.load_geometry()
    cases = {}
    for label, dr, dz in (
        ("nominal", 0, 0),
        ("axial", 0, 0.20),
        ("axial_and_radial", 0.14, 0.20),
    ):
        cases[label] = {
            name: clearance.bracket(fillet, mesh, dr, dz)["min_distance_lower_mm"]
            for name, mesh in moving.items()
            if name.endswith(" | registered lower cam")
        }
    assert (
        min(cases["axial_and_radial"].values()) > 0.075
        and min(cases["nominal"].values()) > 0.304
    )
    report = {
        "native_sha256": sha,
        "optical_source_sha256": hashlib.sha256(
            (READER / "optics.py").read_bytes()
        ).hexdigest(),
        "full_turn_optics": {k: optics[k] for k in same},
        "spring": optics["spring"],
        "minimum_full_turn_J4_3_solder_distance_mm": cases,
        "joint_test_displacements_mm": {
            "axial": [0, 0.20],
            "axial_and_radial": [0.14, 0.20],
        },
        "trace_csv_sha256": {
            f: hashlib.sha256((OUT / f).read_bytes()).hexdigest()
            for f in ("cam-torque.csv", "ax05-spring-load.csv")
        },
        "peak_signed_interval_mean_mNm": [min(torque), max(torque)],
        "scope": "Three metal cams only. Modeled full-turn envelopes, ray bundle, static spring geometry and tolerance trials.",
    }
    (OUT / "cam-assembled.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
