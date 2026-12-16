"""Reduce a same-direction focus-return bench series from external dials and native shutters."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
from statistics import median

import numpy as np

from scipy.ndimage import gaussian_filter, map_coordinates
from PIL import Image

ROLES = [f"survey-{i}" for i in range(1, 8)] + ["missed", "below", "returned"]
AXES = ("focus", "stage_x", "stage_y", "light")
COLUMNS = [
    "role",
    "shutter",
    "file",
    "sha256",
    "mark_x_px",
    "mark_y_px",
    *[key + "_" + side + "_deg" for key in AXES for side in ("before", "after")],
]


def reduce_series(path, *, angle_error_deg, signal_error_dn):
    if (
        not np.all(np.isfinite([angle_error_deg, signal_error_dn]))
        or min(angle_error_deg, signal_error_dn) < 0
    ):
        raise ValueError("supply nonnegative finite uncertainty bounds")
    with path.open(newline="") as inp:
        reader = csv.DictReader(inp)
        if reader.fieldnames != COLUMNS:
            raise ValueError("unexpected bench worksheet columns")
        rows = list(reader)
    if [(row["role"], row["shutter"]) for row in rows] != [
        (r, str(i)) for r in ROLES for i in (1, 2, 3)
    ]:
        raise ValueError(
            "require seven survey bursts, missed return, approach and final return in order"
        )
    seen = set()
    summary = []
    fixed = None
    site = None
    for i, role in enumerate(ROLES):
        raw_scores, angles = [], []
        for r in rows[3 * i : 3 * i + 3]:
            file = path.parent / r["file"]
            if (
                hashlib.sha256(file.read_bytes()).hexdigest() != r["sha256"]
                or r["sha256"] in seen
            ):
                raise ValueError("stale or changed shutter")
            seen.add(r["sha256"])
            xy = [float(r[key]) for key in ("mark_x_px", "mark_y_px")]
            if site is None:
                site = xy
            if site != xy or not all(5 <= v <= 42 for v in xy):
                raise ValueError("invalid or shifted detector mark")
            pose = np.asarray(
                [
                    [float(r[a + "_" + s + "_deg"]) for a in AXES]
                    for s in ("before", "after")
                ]
            )
            if not np.isfinite(pose).all():
                raise ValueError("invalid dial read")
            if fixed is None:
                fixed = pose[0, 1:]
            if np.max(abs(pose[:, 1:] - fixed)) > 0.1:
                raise ValueError("lateral registration or lamp setting changed")
            if np.max(abs(pose[1] - pose[0])) > 0.05:
                raise ValueError("dial moved during exposure")
            angles.extend(pose[:, 0])
            with Image.open(file) as im:
                if im.format != "PNG":
                    raise ValueError("expected native PNG shutters")
                raw = np.asarray(im, dtype=float)
            if raw.shape != (48, 48) or raw.min() < 0 or raw.max() > 4095:
                raise ValueError(
                    "expected an uncropped 48 by 48 twelve-bit detector ROI"
                )
            smooth = gaussian_filter(raw - np.median(raw), 1)
            raw_scores.append(
                float(map_coordinates(smooth, [[xy[1]], [xy[0]]], order=1)[0])
            )
        if np.ptp(angles) > 0.05:
            raise ValueError("focus moved during burst")
        summary.append(
            dict(
                role=role,
                focus_deg=float(np.mean(angles)),
                signal_dn=median(raw_scores),
            )
        )
    original = summary[:7]
    u = angle_error_deg
    peak = max(original, key=lambda v: v["signal_dn"])
    dn = peak["signal_dn"]
    if (
        peak in [original[0], original[-1]]
        or dn - min(v["signal_dn"] for v in original) - 2 * signal_error_dn < 8
        or dn - signal_error_dn < 8
    ):
        raise ValueError("peak lacks a resolved survey bracket")
    if any(
        b["focus_deg"] - a["focus_deg"] <= 2 * u for a, b in zip(original, original[1:])
    ):
        raise ValueError("survey did not establish a distinct ascending sequence")
    missed, below, returned = summary[-3:]
    if missed["signal_dn"] + signal_error_dn >= 0.94 * (dn - signal_error_dn):
        raise ValueError("missed return is unproven at stated uncertainty")
    angle_bound = abs(returned["focus_deg"] - peak["focus_deg"]) + 2 * u
    ratio = (returned["signal_dn"] - signal_error_dn) / (dn + signal_error_dn)
    gap = peak["focus_deg"] - below["focus_deg"] - 2 * u
    valid = (
        gap >= 2
        and angle_bound <= 0.1
        and ratio >= 0.94
        and returned["signal_dn"] - signal_error_dn >= 8
    )
    return dict(
        passed=valid,
        angle_error_upper_deg=angle_bound,
        signal_recovery_lower=ratio,
        approach_clearance_lower_deg=gap,
        single_read_angle_bound_deg=u,
        local_photometry_bound_dn=signal_error_dn,
        rows=summary,
        shutters=len(seen),
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("worksheet", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--angle-error-deg", type=float, required=True)
    cli.add_argument("--signal-error-dn", type=float, required=True)
    a = cli.parse_args()
    result = reduce_series(
        a.worksheet,
        angle_error_deg=a.angle_error_deg,
        signal_error_dn=a.signal_error_dn,
    )
    a.output.write_text(json.dumps(result, indent=2) + "\n")
