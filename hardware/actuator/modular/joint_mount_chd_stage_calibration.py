"""Fit stage-to-detector travel from recorded target images and independent dial readbacks."""

import csv
import json

import cv2
import numpy as np

from joint_mount_chd_roboflex_trial import acceptance
from joint_mount_chd_shutter_coverage import FIELDS, OUT


def observed(folder):
    live = json.loads((folder / "result.json").read_bytes())
    if not live["passed"]:
        raise ValueError("incomplete optical work order")
    poses = live["transmission"]["exposure_dials"]
    mask = np.zeros((48, 48), np.uint8)
    mask[6:-6, 6:-6] = 255
    rows = []
    for i, burst in enumerate(live["motion_bursts"]):
        knob = burst["knob"]
        if knob not in ("stage_x", "stage_y"):
            continue
        frames = [burst["observations"][j]["frame"] for j in (0, -1)]
        images, dials = [], []
        for frame in frames:
            fid = frame["frame_id"]
            path = folder / "frames" / (fid + ".png")
            if acceptance.digest(path) != frame["sha256"]:
                raise ValueError("corrupt microscope image")
            images.append(
                cv2.imread(str(path), cv2.IMREAD_UNCHANGED).astype(np.float32)
            )
            dials.append(np.array([poses[fid][k] for k in ("stage_x", "stage_y")]))
        score, transform = cv2.findTransformECC(
            *images,
            np.eye(2, 3, dtype=np.float32),
            cv2.MOTION_TRANSLATION,
            (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 80, 1e-7),
            mask,
            3,
        )
        rows.append(
            dict(
                segment=i,
                knob=knob,
                first=frames[0]["sha256"],
                last=frames[-1]["sha256"],
                dials=(dials[-1] - dials[0]).tolist(),
                image=transform[:, 2].tolist(),
                score=score,
            )
        )
    return rows


def fit(rows):
    a, b = [np.asarray([r[key] for r in rows]) for key in ("dials", "image")]
    if np.linalg.matrix_rank(a) < 2 or np.linalg.cond(a) > 10:
        raise ValueError("stage calibration needs independent X and Y travel")
    return np.linalg.lstsq(a, b, rcond=None)[0].T


def evaluate(matrix, rows, bound=0.25):
    e = [float(np.linalg.norm(matrix @ r["dials"] - r["image"])) for r in rows]
    return dict(
        passed=bool(max(e) <= bound and min(r["score"] for r in rows) >= 0.98),
        endpoint_pairs=len(e),
        max_error_px=max(e),
        rms_error_px=float(np.sqrt(np.mean(np.square(e)))),
        min_score=min(r["score"] for r in rows),
        bound_px=bound,
    )


def run(output=None):
    output = output or OUT / "stage-calibration"
    output.mkdir(parents=True, exist_ok=True)
    source = FIELDS["bright"]
    held = OUT / "worker/clean/indexed-offset-bright"
    rows = observed(source)
    calibration = []
    for axis in ("stage_x", "stage_y"):
        candidates = [
            r
            for r in rows
            if r["knob"] == axis and max(abs(v) for v in r["dials"]) >= 3
        ]
        if len(candidates) < 2:
            raise ValueError(
                "two moves of at least three degrees are required on each axis"
            )
        calibration.extend(candidates[:2])
    matrix = fit(calibration)
    holdout = [r for r in rows if r not in calibration]
    repeated = observed(held)
    acceptance.save(
        output / "calibration.json",
        dict(
            opencv_version=cv2.__version__,
            volume_sha256=json.loads((OUT / "inputs.json").read_bytes())["bright"][
                "volume_sha256"
            ],
            input_order=["stage_x_deg", "stage_y_deg"],
            output_order=["detector_x_px", "detector_y_px"],
            matrix_px_per_degree=matrix.tolist(),
            observations=dict(training=calibration, heldout=holdout, repeated=repeated),
            calibration_segments=[r["segment"] for r in calibration],
            enrolled_work_order_sha256=acceptance.digest(source / "result.json"),
            repeat_work_order_sha256=acceptance.digest(held / "result.json"),
            training=evaluate(matrix, calibration),
            heldout=evaluate(matrix, holdout),
            repeated=evaluate(matrix, repeated),
            swapped_dials=evaluate(matrix[:, ::-1], repeated),
            reversed_x=evaluate(matrix @ np.diag([-1.0, 1.0]), repeated),
        ),
    )
    with (output / "endpoints.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "set",
                "segment",
                "knob",
                "first_png_sha256",
                "last_png_sha256",
                "delta_x_deg",
                "delta_y_deg",
                "observed_dx_px",
                "observed_dy_px",
                "ecc",
                "residual_norm_px",
            ]
        )
        for group, entries in (
            ("fit", calibration),
            ("heldout", holdout),
            ("repeat", repeated),
        ):
            for r in entries:
                w.writerow(
                    [
                        group,
                        r["segment"],
                        r["knob"],
                        r["first"],
                        r["last"],
                        *r["dials"],
                        *r["image"],
                        r["score"],
                        np.linalg.norm(matrix @ r["dials"] - r["image"]),
                    ]
                )


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    run(parser.parse_args().output)
