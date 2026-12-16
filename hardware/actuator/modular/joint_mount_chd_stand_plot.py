"""Independent interval bounds along the actual, uncommitted focus preview."""

import csv
import json
import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from joint_mount_chd_swept_cable import BASE, DEST, chain, envelopes
from kit import Layout
from twin import DT


def run():
    path = DEST / "cable-strike"
    q = np.load(path / "uncommitted-poses.npz")["q"]
    rep = json.loads((DEST / "camera-stand-witness.json").read_bytes())
    uq, ix = np.unique(q[:, 2], return_inverse=True)
    # The finite arclength around each midpoint bounds the ideal jacket by balls.
    # A midpoint inside the stand is an actual intersection of the cable centerline.
    p, rad = envelopes(uq, 36)
    T = chain(Layout.read(BASE / "layout.json"), q)["8-fixed"]
    center = p[ix] @ T[:, :3, :3].transpose(0, 2, 1) + T[:, None, :3, 3]
    result = []
    for height in (rep["stand_height_mm"], rep["lowered_height_mm"]):
        off = center - np.array([*rep["stand_xy_mm"], height / 2])
        outside = abs(off) - np.array([6.0, 6.0, height / 2])
        unsigned = np.linalg.norm(np.maximum(outside, 0.0), axis=2)
        signed = unsigned + np.minimum(outside.max(axis=2), 0.0)
        bound = (unsigned - np.repeat(rad[ix], 36, axis=1)).min(1)
        result.append((signed.min(1), bound))
    high, low = result
    fault = np.flatnonzero(high[0] < 0)
    assert len(fault) and min(low[1]) > 0
    with (DEST / "focus-preview.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "preview_s",
                "J1_deg",
                "J2_deg",
                "J3_deg",
                "J4_deg",
                "high_centerline_signed_mm",
                "high_jacket_lower_mm",
                "low_centerline_signed_mm",
                "low_jacket_lower_mm",
            ]
        )
        w.writerows(
            np.column_stack((np.arange(len(q)) * DT, np.rad2deg(q), *high, *low))
        )
    fig, ax = plt.subplots(figsize=(9.5, 4.2), layout="constrained")
    x = DT * np.arange(len(q))
    start = max(0, fault[0] - 550)
    ax.plot(
        x[start:],
        low[1][start:],
        color="#087965",
        label="198 mm stand · minimum jacket clearance bound",
        lw=2,
    )
    ax.plot(
        x[start:],
        high[0][start:],
        color="#a44826",
        label="250 mm stand · signed distance of nearest centerline sample",
        lw=2,
    )
    ax.axhline(0, color="#303030", lw=0.9)
    ax.fill_between(
        x[start:],
        high[0][start:],
        0,
        where=high[0][start:] < 0,
        color="#d76032",
        alpha=0.22,
    )
    ax.set(
        xlabel="Time along the proposed focus move (s)",
        ylabel="Distance to camera stand (mm)",
        title="The raised camera stand enters the cable path during the focus transfer",
    )
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y", alpha=0.18)
    ax.legend(frameon=False, fontsize=9, loc="upper right")
    fig.savefig(DEST / "focus-preview.png", dpi=180)
    plt.close(fig)
    (DEST / "focus-preview.json").write_text(
        json.dumps(
            dict(
                samples=len(q),
                dt_s=DT,
                first_sampled_centerline_inside_s=float(x[fault[0]]),
                centerline_inside_samples=len(fault),
                minimum_centerline_signed_mm=float(high[0].min()),
                minimum_lowered_jacket_lower_mm=float(low[1].min()),
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
