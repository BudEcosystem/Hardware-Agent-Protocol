"""Test how one unobserved encoder timing offset biases a flank measurement."""

import json
import numpy as np

from joint_mount_chd_layout import CandidateLayout, digest
from joint_mount_chd_reversal import (
    ENCODER_STEP_RAD,
    MOTOR_STEP_RAD,
    encoder_readback,
    flank_interval,
)
from joint_mount_chd_reversal_sweep import DEST
from joint_mount_chd_trial import candidate_scene
from twin import DT, Twin


def report(name, motor_deg, output_deg, sign):
    n = len(motor_deg)
    cases = []
    for offset in (-2, -1, 0, 1, 2):
        # Timestamp offset is deliberately hidden from the calibration algorithm.
        idx = np.arange(2, n - 2)
        u = (
            np.rint(np.deg2rad(motor_deg[idx + offset]) / MOTOR_STEP_RAD)
            * MOTOR_STEP_RAD
        )
        y = encoder_readback(np.deg2rad(output_deg[idx]))
        samples = np.stack([u, y], axis=1)
        bounds = flank_interval(samples)
        ((lo, hi),) = [
            (np.rad2deg(lo), np.rad2deg(hi))
            for branch, axis, lo, hi in bounds
            if axis == 0 and branch == int(sign > 0)
        ]
        truth = 0.2 if sign > 0 else 0.0
        cases.append(
            dict(
                shift_ms=1000 * offset * DT,
                inferred_bias_arcmin=[60 * lo, 60 * hi],
                consistent=bool(lo <= hi),
                contains_simulated_bias=bool(lo <= truth <= hi),
                midpoint_error_arcmin=30 * (lo + hi) - 60 * truth if lo <= hi else None,
            )
        )
    return dict(trajectory=name, samples=n, cases=cases)


def run():
    src = DEST / "calibrated"
    evidence = json.loads((src / "mechanics.json").read_bytes())
    case = evidence["reversal"]["history"][1]
    seg = next(s for s in case["segments"] if s["kind"] == "travel")
    episode = json.loads((src / "result.json").read_bytes())
    layout = CandidateLayout.read(DEST.parent / "layout.json")
    scene = candidate_scene(layout, episode["station_angles_deg"])

    class Recorder(Twin):
        def build_scene(self, layout):
            return scene

        def screen(self, d, static):
            pass

    trace = []
    Recorder(layout).move(
        seg["initial_upstream_deg"],
        seg["target_upstream_deg"],
        samples=trace,
        sensor_tracking=True,
    )
    u = np.array([t[0] for t in trace])
    assert len(u) == seg["samples"]
    # The previous take-up segment supplies the independently audited initial load pose.
    previous = case["segments"][0]["output_deg"]
    y = []
    for p in u:
        previous = np.minimum(p, np.maximum(p - 0.2, previous))
        y.append(previous)
    np.testing.assert_allclose(y[-1], seg["output_deg"], atol=1e-7, rtol=0)
    real = report("Recorded focus indexing stroke", u, np.array(y), 1)
    # On a constant-speed traverse, a timing offset is indistinguishable from angular bias.
    u = np.broadcast_to((np.arange(1500) * DT * 9.7)[:, None], (1500, 4))
    steady = report("9.7 deg/s constant-speed control", u, u - 0.2, 1)
    for x in (real, steady):
        assert x["cases"][2]["contains_simulated_bias"]
    assert all(
        not r["contains_simulated_bias"] for r in steady["cases"] if r["shift_ms"] != 0
    )
    assert all(r["consistent"] for r in steady["cases"])
    out = dict(
        source_sha256=digest(src / "mechanics.json"),
        source_operation_id=case["operation_id"],
        load_encoder_arcmin=60 * np.rad2deg(ENCODER_STEP_RAD),
        runs=[real, steady],
    )
    (DEST / "encoder-timing.json").write_text(json.dumps(out, indent=2) + "\n")
    for run in out["runs"]:
        print(
            run["trajectory"],
            [
                (r["shift_ms"], r["consistent"], r["midpoint_error_arcmin"])
                for r in run["cases"]
            ],
        )


if __name__ == "__main__":
    run()
