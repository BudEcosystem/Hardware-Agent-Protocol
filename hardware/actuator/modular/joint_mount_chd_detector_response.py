"""Challenge the registration with analytic pixel-area integration and shot noise."""

import csv
from itertools import combinations
import numpy as np
from scipy.special import ndtr

from joint_mount_chd_fractional_trial import OUT, digest, write_json
from joint_mount_chd_subpixel_park import box, cells, identify
from joint_mount_chd_parked_native import rms

PATTERNS = {
    "target": ((20.1, 26.4, 780), (30.7, 14.2, 225), (9.7, 9.3, 105)),
    "neighbor": ((20.4, 25.9, 780), (29.2, 13.2, 225), (12.5, 11.4, 105)),
    "substitute": ((32.25, 19.5, 780), (8.2, 27.8, 225), (13.0, 10.9, 105)),
}


def expected(label, shift, width):
    # Integrate an analytic Gaussian across the full square detector pixel.
    # Amplitudes are continuous peak signal densities in DN per square pixel.
    edges = np.arange(49) - 0.5
    out = np.full((48, 48), 12.0)
    for x, y, height in PATTERNS[label]:
        u = np.diff(ndtr((edges - (x - shift[0])) / width))
        v = np.diff(ndtr((edges - (y - shift[1])) / width))
        out += 2 * np.pi * width**2 * height * np.outer(v, u)
    return out


def capture(scene, rng, electrons_per_dn):
    signal = (
        scene
        if electrons_per_dn is None
        else rng.poisson(scene * electrons_per_dn) / electrons_per_dn
    )
    return np.clip(np.rint(signal + rng.normal(0, 0.7, scene.shape)), 0, 4095)


def run():
    rng = np.random.default_rng(940025)
    # All widths see the same displacements, independent of photon/read noise.
    offsets = np.random.default_rng(4176).uniform(-0.95, 0.95, size=(12, 2))
    rows = []
    summary = []
    for width in (0.55, 0.85, 1.3, 2.0):
        for gain in (None, 16):
            banks = {}
            for label in PATTERNS:
                base = expected(label, [0, 0], width)
                shots = [capture(base, rng, gain) for _ in range(3)]
                noise = float(
                    np.median([rms(box(a - b)) for a, b in combinations(shots, 2)])
                )
                banks[label] = (list(cells(np.median(shots, axis=0))), noise)
            calibrated = all(0.1 <= n <= 1 for _, n in banks.values())
            batch = []
            for required in ("target", "neighbor"):
                for x, y in offsets:
                    scene = expected("target", (x, y), width)
                    frames = [capture(scene, rng, gain) for _ in range(3)]
                    checks = [identify(f, banks, required) for f in frames]
                    shifts = np.array([r["shift"] for r in checks])
                    med = np.median(shifts, axis=0)
                    spread = float(np.max(np.linalg.norm(shifts - med, axis=1)))
                    accepted = (
                        calibrated
                        and spread <= 0.08
                        and all(r["matches"] for r in checks)
                    )
                    batch.append(
                        dict(
                            sigma_px=width,
                            electrons_per_dn=gain,
                            required=required,
                            dx=x,
                            dy=y,
                            estimated_x=med[0],
                            estimated_y=med[1],
                            calibrated=calibrated,
                            accepted=accepted,
                            error_px=float(np.linalg.norm(med - [x, y])),
                            spread_px=spread,
                        )
                    )
            rows.extend(batch)
            valid = [r for r in batch if r["required"] == "target" and r["accepted"]]
            summary.append(
                dict(
                    sigma_px=width,
                    electrons_per_dn=gain,
                    calibrated=calibrated,
                    calibration_noise_dn={k: n for k, (_, n) in banks.items()},
                    expected=12,
                    released=len(valid),
                    within_005_px=sum(r["error_px"] <= 0.05 for r in valid),
                    max_accepted_error_px=max(
                        (r["error_px"] for r in valid), default=None
                    ),
                    incorrect_identity_releases=sum(
                        r["accepted"] for r in batch if r["required"] != "target"
                    ),
                )
            )
    p = OUT / "pixel-response.csv"
    with p.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    write_json(
        OUT / "pixel-response.json",
        dict(
            trials=len(rows),
            shutters=3 * len(rows),
            summary=summary,
            csv_sha256=digest(p),
            offset_seed=4176,
            noise_seed=940025,
        ),
    )


if __name__ == "__main__":
    run()
