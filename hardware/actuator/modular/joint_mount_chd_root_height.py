"""Screen surveyed stand heights and an installation tolerance envelope at every archived J1 angle."""

import csv
import numpy as np

from joint_mount_chd_root_cable import CLAMP, DEST, LEADS, geometry
from joint_mount_chd_middle_pair import chord_tubes
from joint_mount_chd_root_fixture import segment_box_distance


def run():
    q = np.unique(np.load(CLAMP / "bench-motion/traces.npz")["q"][:, 0])
    bins = np.floor(np.rad2deg(q) / 0.08)
    cuts = np.r_[0, np.flatnonzero(np.diff(bins)) + 1, len(q)]
    heights = (
        210,
        270,
        274,
        275,
        276,
        277,
        278,
        279,
        280,
        281,
        282,
        283,
        284,
        285,
        286,
        305,
    )
    result = {}
    for lead in LEADS:
        g = geometry(q, lead)
        for i, j in zip(cuts[:-1], cuts[1:]):
            a, b, r = chord_tubes(lead, g, slice(i, j), 32)
            for xy, dh in ((0, 0), (2, 1)):
                for height in heights:
                    h = (height + dh) / 2
                    center = np.array([-105, 38, h])
                    half = np.array([6 + xy, 6 + xy, h])
                    key = (height, xy, dh)
                    coarse = (
                        np.linalg.norm(
                            np.maximum(
                                np.maximum(
                                    np.minimum(a, b) - center - half,
                                    center - half - np.maximum(a, b),
                                ),
                                0,
                            ),
                            axis=1,
                        )
                        - r
                    )
                    current = result.get(key, (np.inf,))[0]
                    active = coarse < current
                    if not active.any():
                        continue
                    gap = (
                        segment_box_distance(
                            a[active] - center, b[active] - center, half
                        )
                        - r[active]
                    ).min()
                    if gap < current:
                        result[key] = (gap, lead.lane, *np.rad2deg(q[[i, j - 1]]))
    with (DEST / "stand-height-envelope.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "stand_height_mm",
                "xy_each_side_tolerance_mm",
                "upward_height_tolerance_mm",
                "minimum_guaranteed_gap_mm",
                "limiting_lane",
                "J1_bin_min_deg",
                "J1_bin_max_deg",
            ]
        )
        for key, row in sorted(result.items()):
            writer.writerow([*key, *row])


if __name__ == "__main__":
    run()
