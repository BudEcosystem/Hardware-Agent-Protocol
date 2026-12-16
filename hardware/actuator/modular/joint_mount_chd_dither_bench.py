"""Validate an empirical detector calibration on unseen optical phases and sensor noise."""

import csv
import numpy as np
from joint_mount_chd_detector_response import PATTERNS, expected, capture
from joint_mount_chd_dither_library import PHASES, DitherLibrary, identify
from itertools import combinations
from joint_mount_chd_subpixel_park import identify as single_fit, box, cells
from joint_mount_chd_parked_native import rms
from joint_mount_chd_fractional_trial import OUT, digest, write_json


def run():
    rng = np.random.default_rng(503382)
    offsets = np.random.default_rng(501677).uniform(-0.95, 0.95, (12, 2))
    rows = []
    summary = []
    for width in (0.55, 0.85, 1.3, 2.0):
        for gain in (None, 16):
            banks = {}
            baseline = {}
            for label in PATTERNS:
                phases = {}
                for x, y in PHASES:
                    scene = expected(label, (x / 4, y / 4), width)
                    phases[x, y] = [capture(scene, rng, gain) for _ in range(3)]
                banks[label] = DitherLibrary(phases)
                parked = phases[0, 0]
                noise = float(
                    np.median([rms(box(a - b)) for a, b in combinations(parked, 2)])
                )
                baseline[label] = (list(cells(np.median(parked, axis=0))), noise)
            batch = []
            for required in ("target", "neighbor"):
                for x, y in offsets:
                    scene = expected("target", (x, y), width)
                    frames = [capture(scene, rng, gain) for _ in range(3)]
                    fits = [identify(f, banks, required) for f in frames]
                    previous = [single_fit(f, baseline, required) for f in frames]
                    old = np.asarray([f["shift"] for f in previous])
                    old_med = np.median(old, axis=0)
                    old_pass = (
                        all(0.1 <= noise <= 1 for _, noise in baseline.values())
                        and all(f["matches"] for f in previous)
                        and np.max(np.linalg.norm(old - old_med, axis=1)) <= 0.08
                    )
                    shifts = np.array([f["shift"] for f in fits])
                    pos = np.median(shifts, axis=0)
                    spread = float(np.max(np.linalg.norm(shifts - pos, axis=1)))
                    release = all(f["matches"] for f in fits) and spread <= 0.08
                    batch.append(
                        dict(
                            sigma_px=width,
                            electrons_per_dn=gain,
                            required=required,
                            dx=x,
                            dy=y,
                            estimated_x=pos[0],
                            estimated_y=pos[1],
                            released=release,
                            single_released=bool(old_pass),
                            single_error_px=float(np.linalg.norm(old_med - [x, y])),
                            error_px=float(np.linalg.norm(pos - [x, y])),
                            spread_px=spread,
                        )
                    )
            rows.extend(batch)
            hits = [r for r in batch if r["required"] == "target" and r["released"]]
            summary.append(
                dict(
                    sigma_px=width,
                    electrons_per_dn=gain,
                    expected=12,
                    released=len(hits),
                    single_correct_releases=sum(
                        r["single_released"] and r["required"] == "target"
                        for r in batch
                    ),
                    single_outside_tolerance=sum(
                        r["single_released"]
                        and r["required"] == "target"
                        and r["single_error_px"] > 0.05
                        for r in batch
                    ),
                    within_005_px=sum(r["error_px"] <= 0.05 for r in hits),
                    max_accepted_error_px=max(
                        (r["error_px"] for r in hits), default=None
                    ),
                    incorrect_identity_releases=sum(
                        r["released"] for r in batch if r["required"] != "target"
                    ),
                )
            )
    p = OUT / "empirical-dither.csv"
    with p.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    write_json(
        OUT / "empirical-dither.json",
        dict(
            trials=len(rows),
            calibration_shutters_per_field=48,
            offset_seed=501677,
            noise_seed=503382,
            summary=summary,
            csv_sha256=digest(p),
        ),
    )


if __name__ == "__main__":
    run()
