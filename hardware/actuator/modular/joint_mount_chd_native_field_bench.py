"""Test parked-field recognition against known offsets, wrong fields and image damage."""

import csv
from io import BytesIO
from itertools import product
import json
import math

import numpy as np
from PIL import Image
from bead_volume import BeadCamera
from joint_mount_chd_parked_gate import identify
from joint_mount_chd_parked_native import library, match
from joint_mount_chd_rate_transfer import DEST, read, templates
from joint_mount_chd_native_rate_trial import MANIFEST
from joint_mount_chd_strip_audit import digest
from joint_mount_chd_subpixel_park import calibration, identify as phase_fit
from joint_mount_chd_tilt_bench import write_json


def encoded(a):
    raw = BytesIO()
    Image.fromarray(a).save(raw, format="PNG")
    return raw.getvalue()




def classify(frames, needed, native, coarse, banks):
    base = identify([encoded(f) for f in frames], coarse, needed)
    fits = [match(f, native, needed) for f in frames]
    estimated = [phase_fit(f, banks, needed) for f in frames]
    return dict(
        subpixel=all(row["matches"] for row in estimated),
        measured_xy=np.median([r["shift"] for r in estimated], axis=0).tolist(),
        coarse=base["released"],
        native=all(
            z["matches"] and c["best"] == needed and c["scores"][needed] >= 0.92
            for z, c in zip(fits, base["shutters"], strict=True)
        ),
        largest_residual_dn=max(z["fits"][z["best"]]["rms_dn"] for z in fits),
        smallest_margin_dn=min(z["gap_dn"] for z in fits),
        best=",".join(sorted({z["best"] for z in fits})),
    )


def run():
    gallery = read(MANIFEST)["gallery"]
    coarse = templates(gallery)
    native = library(gallery)
    banks = calibration(gallery)
    alternate = np.random.default_rng(20161204)
    rng = np.random.default_rng(20261204)
    rows = []
    keys = list(gallery)
    for i, key in enumerate(keys):
        camera = BeadCamera(field=key)
        next_key = keys[(i + 1) % len(keys)]
        trials = [
            ("integer shift", dx, dy, gain, key)
            for dx, dy in product((-1, 0, 1), repeat=2)
            for gain in (0.95, 1.05)
        ]
        trials.extend(
            [("fractional shift", t, -t, 1, key) for t in (0.125, 0.25, 0.5, 0.75)]
        )
        trials.extend(
            [
                ("wrong requested field", 0, 0, 1, next_key),
                ("damaged quadrant", 0, 0, 1, key),
                ("outside translation", 3, -3, 1, key),
                ("missing signal", 0, 0, 1, key),
            ]
        )
        trials.extend(
            [
                ("off-grid shift", float(dx), float(dy), float(g), key)
                for (dx, dy), g in zip(
                    alternate.uniform(-0.98, 0.98, (12, 2)),
                    alternate.uniform(0.94, 1.06, 12),
                )
            ]
        )
        for condition, dx, dy, gain, required in trials:
            pose = dict(
                stage_x=4 * dx, stage_y=4 * dy, focus=0, light=50 * math.log2(gain)
            )
            frames = [
                camera.expose(pose, alternate if condition == "off-grid shift" else rng)
                for _ in range(3)
            ]
            if condition == "damaged quadrant":
                for f in frames:
                    f[4:24, 4:24] = np.clip(f[4:24, 4:24].astype(int) + 25, 0, 4095)
            if condition == "missing signal":
                frames = [np.full_like(f, 12) for f in frames]
            rows.append(
                dict(
                    field=key,
                    required=required,
                    condition=condition,
                    dx=dx,
                    dy=dy,
                    gain=gain,
                    **classify(frames, required, native, coarse, banks)
                )
            )
    for field in ("original", "zeiss-fs000", "zeiss-fs100", "zeiss-lls7"):
        assert field not in native
        cam = BeadCamera(field=field)
        frames = [
            cam.expose(dict(stage_x=0, stage_y=0, focus=0, light=0), rng)
            for _ in range(3)
        ]
        # Use the nearest enrolled native image as the request, the hardest wrong label.
        request = match(frames[0], native, keys[0])["best"]
        rows.append(
            dict(
                field=field,
                required=request,
                condition="unenrolled field",
                dx=0,
                dy=0,
                gain=1,
                **classify(frames, request, native, coarse, banks)
            )
        )
    path = DEST / "parked-challenges.csv"
    with path.open("w", newline="") as dst:
        writer = csv.DictWriter(dst, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    counts = {}
    for condition in sorted({r["condition"] for r in rows}):
        subset = [r for r in rows if r["condition"] == condition]
        counts[condition] = dict(
            attempts=len(subset),
            subpixel_released=sum(r["subpixel"] for r in subset),
            worst_shift_error_px=max(
                (
                    math.dist(r["measured_xy"], [r["dx"], r["dy"]])
                    for r in subset
                    if r["subpixel"]
                ),
                default=None,
            ),
            coarse_released=sum(r["coarse"] for r in subset),
            native_released=sum(r["native"] for r in subset),
        )
    write_json(
        DEST / "parked-challenges.json",
        dict(
            results=counts,
            csv_sha256=digest(path),
            enrollment=digest(MANIFEST),
            seed=20261204,
        ),
    )
    print(json.dumps(counts, indent=2))


if __name__ == "__main__":
    run()
