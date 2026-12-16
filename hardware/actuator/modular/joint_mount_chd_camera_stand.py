"""Allowable camera stand height beside the flexible wrist loop over motion and stop records."""

import json
import numpy as np

from joint_mount_chd_swept_cable import (
    BASE,
    CLAMP,
    DEST,
    BLOCK,
    chain,
    envelopes,
    local_boxes,
)
from kit import Layout


def top_limit(low, high, radius, xy, reserve, xy_error=0.0):
    """Largest height sufficient for every material ball above a table-seated 12 mm post."""
    xy = np.asarray(xy)
    half = 6 + xy_error
    gap = np.maximum(
        np.maximum(xy - half - high[:, :, :2], low[:, :, :2] - (xy + half)), 0
    )
    d2 = np.sum(gap * gap, axis=-1)
    allowed = radius + reserve
    reach = allowed**2 - d2
    return np.where(reach >= 0, low[:, :, 2] - np.sqrt(np.maximum(reach, 0)), np.inf)


def run():
    q = np.load(CLAMP / "bench-motion/traces.npz")["q"]
    records = json.loads((CLAMP / "bench-motion/records.json").read_bytes())["segments"]
    unique, index = np.unique(q[:, 2], return_inverse=True)
    cloud, radii = envelopes(unique)
    layout = Layout.read(BASE / "layout.json")
    installations = {"first": [276, 500], "wrist": [-46, 538]}
    result = {}
    for mode in sorted({r["mode"] for r in records}):
        blocks = []
        for r in records:
            if r["mode"] != mode:
                continue
            ticks = np.arange(r["offset"], r["offset"] + r["samples"])
            blocks.extend(
                np.pad(ticks, (0, (-len(ticks)) % BLOCK), mode="edge").reshape(
                    -1, BLOCK
                )
            )
        blocks = np.array(blocks)
        best = {}
        for pos in range(0, len(blocks), 128):
            t = blocks[pos : pos + 128]
            ids = t.ravel()
            frames = chain(layout, q[ids])["8-fixed"]
            lo, hi, rad = local_boxes(
                cloud[index[ids]],
                radii[index[ids]],
                frames,
                np.broadcast_to(np.eye(4), frames.shape),
                BLOCK,
            )
            for name, xy in installations.items():
                for reserve, xy_error, z_error in [
                    (0, 0, 0),
                    (3, 0, 0),
                    (5, 0, 0),
                    (5, 5, 2),
                ]:
                    heights = top_limit(lo, hi, rad, xy, reserve, xy_error) - z_error
                    i, k = np.unravel_index(np.argmin(heights), heights.shape)
                    v = float(heights[i, k])
                    key = f"{name}-{reserve}mm" + ("-surveyed" if xy_error else "")
                    if np.isfinite(v) and (
                        key not in best or v < best[key]["height_mm"]
                    ):
                        best[key] = dict(
                            height_mm=v,
                            first_tick=int(t[i, 0]),
                            last_tick=int(t[i, -1]),
                            slice=int(k),
                        )
        result[mode] = best
    (DEST / "stand-heights.json").write_text(
        json.dumps(
            dict(installation_xy_mm=installations, section_mm=[12, 12], cases=result),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
