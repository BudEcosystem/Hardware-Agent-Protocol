"""Select the smallest root re-clocking meeting a stated sampled trajectory reserve."""

import json
import numpy as np
from joint_mount_chd_harness_loads import DEST, LAYOUT, CandidateLayout, digest
from joint_mount_chd_loop_budget import LoopBudget, LIMIT_NM
from joint_mount_chd_terminal_bus import STUDY

OUTPUT = DEST / "microscope/root-setting.json"


def choose():
    budgets = {}
    sources = {}
    for name in ("inspection", "recovery"):
        path = STUDY / name / "ticks.npz"
        q = np.load(path)["position_rad"]
        budget = LoopBudget(CandidateLayout.read(LAYOUT))
        budget.observe(dict(phase=name), np.degrees(q))
        budgets[name] = budget
        sources[name] = dict(sha256=digest(path), poses=len(q))
    rows = []
    for angle in sorted(range(-65, 66, 5), key=lambda x: (abs(x), x)):
        peak = {n: b.screened_demand(angle) for n, b in budgets.items()}
        rows.append(
            dict(
                neutral_deg=angle, peak_nm=peak, margin_nm=LIMIT_NM - max(peak.values())
            )
        )
    selected = next(row for row in rows if row["margin_nm"] >= 0.5)
    return dict(
        sources=sources,
        branch_k_nm_rad=1.2,
        selected=selected,
        required_margin_nm=0.5,
        limits_deg=[-65, 65],
        increment_deg=5,
        candidates=rows,
    )


if __name__ == "__main__":
    result = choose()
    OUTPUT.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(result["selected"])
