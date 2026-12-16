"""Certify dominant-feature exclusion over the accepted continuous specimen pose box."""

from functools import lru_cache
from itertools import product
import json
import math

import cv2
import numpy as np
from scipy.ndimage import map_coordinates

from bead_volume import BeadCamera, CENTER, SCALE
from joint_mount_chd_field_transfer import FOLDER
from joint_mount_chd_tilt_bench import write_json

OUT = FOLDER / "field-identity"


def knots(center, radius, phase):
    low, high = center - radius, center + radius
    return sorted(
        {
            low,
            high,
            *[
                n + phase
                for n in range(math.ceil(low - phase), math.floor(high - phase) + 1)
            ],
        }
    )


def qualify(field):
    camera = BeadCamera(field=field)
    meta = json.loads((camera.spec.folder / "source.json").read_bytes())
    ref = np.asarray(meta["reference_center_xyz"]) - camera.spec.origin
    axes = [knots(x, r, p) for x, r, p in zip(ref, [1.5, 1.5, 1.25], [0.5, 0.5, 0])]
    yy, xx = np.indices((48, 48), dtype=float) - CENTER
    volume = camera.volume.astype(float)

    @lru_cache(None)
    def native(x, y, z):
        return map_coordinates(
            volume, [np.full_like(yy, z), yy + y, xx + x], order=1, prefilter=False
        )

    def smooth(img):
        return cv2.GaussianBlur(img, (5, 5), 0.8)

    # A centroid uses only ±3 pixels about the smoothed maximum. For the
    # centroid to land within 1.5 pixels of (23.5,23.5), both coordinates
    # of that maximum must therefore be in [19,28].
    cells = []
    for bounds in product(*(list(zip(k[:-1], k[1:])) for k in axes)):
        vertices = np.stack([smooth(native(*v)) for v in product(*bounds)])
        center_max = vertices[:, 19:29, 19:29].max(axis=(1, 2))
        gaps = (vertices - center_max[:, None, None]).min(axis=0)
        gaps[19:29, 19:29] = -np.inf
        y, x = np.unravel_index(gaps.argmax(), gaps.shape)
        cells.append(
            dict(
                bounds_xyz=bounds,
                witness_xy=[int(x), int(y)],
                gap_raw=float(gaps[y, x]),
            )
        )
    minimum = min(c["gap_raw"] for c in cells)
    low_gain, high_gain = [2 ** (q / 50) / 10 for q in (-65, 65)]
    # Validate the real camera implementation, including stage interpolation
    # and quantization, against our independent continuous calculation.
    rng = np.random.default_rng(714)
    checked = []
    for _ in range(256):
        xyz = np.array([rng.uniform(axis[0], axis[-1]) for axis in axes])
        light = rng.uniform(-65, 65)
        dials = dict(
            zip(
                ("stage_x", "stage_y", "focus"),
                (xyz + camera.spec.origin - camera.spec.home) / SCALE,
            )
        )
        frame = camera.expose(dict(**dials, light=light), rng)
        predicted = native(*xyz) * 2 ** (light / 50) / 10
        err = float(np.max(abs(frame - predicted)))
        xy = camera.analyze(frame)["bead_center_px"]
        checked.append(
            dict(
                error_dn=err,
                filtered_error_dn=float(
                    np.max(abs(smooth(frame.astype(float)) - smooth(predicted)))
                ),
                centroid_radius_px=math.dist(xy, [CENTER, CENTER]),
            )
        )
    return dict(
        field=field,
        source_values_sha256=camera.spec.sha,
        reference_xyz=meta["reference_center_xyz"],
        center_pixel_box=[19, 28],
        cells=cells,
        min_source_gap=minimum,
        min_gain_gap_dn=minimum * low_gain,
        max_gain_gap_dn=minimum * high_gain,
        volume_max_dn_at_max_gain=camera.volume.max().item() * high_gain,
        noise_free_excluded=minimum > 0,
        admissible_uniform_pixel_error_dn=max(0, minimum * low_gain / 2),
        random_poses=len(checked),
        min_observed_centroid_radius_px=min(r["centroid_radius_px"] for r in checked),
        max_observed_filtered_delta_dn=max(r["filtered_error_dn"] for r in checked),
        max_observed_pixel_delta_dn=max(r["error_dn"] for r in checked),
    )


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    results = [qualify(f) for f in ("zeiss-fs100", "zeiss-fs000")]
    assert results[0]["noise_free_excluded"] and not results[1]["noise_free_excluded"]
    write_json(OUT / "source-envelope.json", results)
