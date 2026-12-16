"""Sample the effect of unequal exposed lengths on clearance between the two jackets."""

from dataclasses import replace
from functools import lru_cache
import json

import numpy as np

from joint_mount_chd_middle_cable import DEST, LEADS, geometry
from joint_mount_chd_middle_pair import chord_tubes, segment_distance


def run():
    report = json.loads((DEST / "routes.json").read_text())
    angles = np.linspace(*report["range_deg"], 41)

    @lru_cache(maxsize=None)
    def sample(lead, angle):
        try:
            g = geometry(np.deg2rad([angle]), lead)
        except ValueError as error:
            return None, None, str(error)
        radius = min(g["a"][0][0], g["b"][0][0])
        return chord_tubes(lead, g, slice(None), 32), radius, None

    rows = []
    for offsets in (
        (0, 0),
        (-1, 1),
        (1, -1),
        (-2, 2),
        (2, -2),
        (-5, 5),
        (5, -5),
        (-2, -2),
        (2, 2),
        (-2, 0),
        (2, 0),
        (0, -2),
        (-2, -4),
        (0, -4),
        (2, -4),
    ):
        leads = [
            replace(lead, length=lead.length + delta)
            for lead, delta in zip(LEADS, offsets)
        ]
        gaps = []
        missing = []
        resolved_angles = []
        min_radius = np.inf
        for angle in angles:
            tubes = []
            for lead in leads:
                tube, radius, error = sample(lead, angle)
                if error:
                    missing.append(dict(J2_deg=angle, lane=lead.lane, reason=error))
                    break
                min_radius = min(min_radius, radius)
                tubes.append(tube)
            if len(tubes) == len(leads):
                (a, b, r), (c, d, s) = tubes
                gap = segment_distance(a[:, None], b[:, None], c, d) - r[:, None] - s
                gaps.append(float(gap.min()))
                resolved_angles.append(angle)
        if not gaps:
            rows.append(dict(exposed_length_offsets_mm=offsets, missing=missing))
            continue
        idx = int(np.argmin(gaps))
        rows.append(
            dict(
                exposed_length_offsets_mm=offsets,
                minimum_sampled_bound_mm=gaps[idx],
                J2_deg=resolved_angles[idx],
                missing=missing,
                minimum_central_radius_mm=float(min_radius),
            )
        )
    (DEST / "length-sensitivity.json").write_text(
        json.dumps(
            dict(samples_per_case=len(angles), chords_per_arc=32, cases=rows), indent=2
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
