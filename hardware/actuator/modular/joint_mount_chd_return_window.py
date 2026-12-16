"""Predict and check the optical tolerance around a survey plane on the two failed returns."""

import numpy as np
from scipy.ndimage import gaussian_filter, map_coordinates

from bead_volume import BeadCamera, CENTER, SCALE
from joint_mount_chd_return_trial import DEST, PAIRS
from joint_mount_chd_strip_audit import ROOT, read
from joint_mount_chd_tilt_bench import write_json


def image_score(frame, xy):
    s = gaussian_filter(frame - np.median(frame), 1)
    return float(map_coordinates(s, [[xy[1]], [xy[0]]], order=1, prefilter=False)[0])


def simulate(name):
    baseline = ROOT / PAIRS[name]
    live = read(baseline / "result.json")
    shots = read(baseline / "site-shutters.json")["bursts"]
    survey = [r for r in shots if r["stage"] == "survey"]
    assert len(survey) == 8
    best = max(survey[:7], key=lambda r: r["local_dn"])
    cam = BeadCamera(field=live["transmission"]["field"])
    p = best["dials"]
    stage = (
        cam.spec.home
        - cam.spec.origin
        + SCALE * np.array([p["stage_x"], p["stage_y"], p["focus"]])
    )
    yy, xx = np.indices((48, 48), dtype=float)
    coords = [
        np.full_like(xx, stage[2]),
        yy + stage[1] - CENTER,
        xx + stage[0] - CENTER,
    ]
    gain = 2 ** (p["light"] / 50) / 10
    volume = cam.volume.astype(float)

    def scores(deg):
        coords[0].fill(stage[2] + (deg - p["focus"]) * SCALE[2])
        frame = np.clip(
            map_coordinates(volume, coords, order=1, prefilter=False) * gain, 0, 4095
        )
        return [
            image_score(frame, [best["xy"][0] + dx, best["xy"][1] + dy])
            for dx, dy in offsets
        ]

    offsets = [(0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)]
    # Verify the noise-free interpolation against the original native captures first.
    measured = [r["local_dn"] for r in survey]
    predicted = [scores(r["dials"]["focus"])[0] for r in survey]
    residual = max(abs(a - b) for a, b in zip(measured, predicted, strict=True))
    assert residual < 2
    bias = np.arange(-800, 801) * 0.01
    curves = np.array([scores(p["focus"] + delta) for delta in bias])
    relative = curves / curves[800]
    bounds = []
    for k in range(len(offsets)):
        failures = np.flatnonzero(relative[:, k] < 0.94)
        left = failures[failures < 800]
        right = failures[failures > 800]
        bounds.append(
            dict(
                offset_px=offsets[k],
                left_deg=float(bias[left[-1] + 1]) if left.size else None,
                right_deg=float(bias[right[0] - 1]) if right.size else None,
            )
        )
    return dict(
        case=name,
        survey_deg=p["focus"],
        direct_return_deg=survey[-1]["dials"]["focus"],
        source_z_um_per_dial_deg=float(cam.spacing_um[2] * SCALE[2]),
        step_deg=0.01,
        original_dn=measured,
        predicted_dn=predicted,
        max_error_dn=residual,
        window=bounds,
        bias_deg=bias[::5].tolist(),
        normalized_center_signal=relative[::5, 0].tolist(),
    )


if __name__ == "__main__":
    write_json(
        DEST / "return-window.json",
        [simulate(n) for n in ("return-lls7", "return-ac155")],
    )
