"""Select an optical challenge pose from both sides of the manufactured flag model."""

import json
from pathlib import Path

import numpy as np
from index_gauge.beam_sweep import sweep

HERE = Path(__file__).resolve().parent


def qualify():
    angles = np.round(np.arange(-7, 7.001, 0.025), 3)
    rows = sweep(
        HERE / "cad/flag-mesh.npz",
        164,
        angles=angles,
        beam_radii=(0.2, 0.3, 0.4, 0.5, 0.6),
    )
    sides = []
    for row in rows:
        neg, pos = row["shoulder_deg"]
        sides.extend([[-neg[1], -neg[0]], pos])
    low, high = max(side[0] for side in sides), min(side[1] for side in sides)
    offset = round((high + low) / 2, 1)
    return dict(
        setups=len(rows),
        step_deg=0.025,
        conservative_offset_interval_deg=[low, high],
        offset_deg=offset,
        sampled_margin_deg=round(min(offset - low, high - offset), 3),
        cases=rows,
    )


if __name__ == "__main__":
    report = qualify()
    (HERE / "results/proof-geometry.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print({k: v for k, v in report.items() if k != "cases"})
