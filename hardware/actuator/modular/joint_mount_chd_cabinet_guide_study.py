"""Supported-cable sensitivity, placement tolerances, branch lengths and locator drawing."""

import csv
import json
import numpy as np
from joint_mount_chd_cabinet import CABINET_ALLOWANCE, LANES, GRIP, PANEL, ROOT
from joint_mount_chd_cabinet_elastic import solve, STIFFNESS, MASS_PER_M, JACKET_MM
from joint_mount_chd_cabinet_guide import DEST, route


def elastic_cases(directory=DEST, mass_per_m=MASS_PER_M, jacket_mm=JACKET_MM):
    directory.mkdir(exist_ok=True)
    cases = []
    shapes = {}
    for delta in (0.0, -0.5, 0.5, -1.0, 1.0):
        for formed in (False, True):
            for ei in STIFFNESS:
                for n in (40, 80, 160) if delta == 0 else (80,):
                    try:
                        row, pts, nominal = solve(
                            n,
                            ei,
                            formed,
                            True,
                            path=route,
                            free_delta_mm=delta,
                            mass_per_m=mass_per_m,
                            jacket_mm=jacket_mm,
                        )
                    except ValueError as exc:
                        cases.append(
                            dict(
                                free_delta_mm=delta,
                                formed=formed,
                                EI_Nm2=ei,
                                n=n,
                                error=str(exc),
                            )
                        )
                        continue
                    cases.append(dict(**row, free_delta_mm=delta, n=n))
                    if n == 80:
                        shapes[f"{formed}-{ei}-{delta}"] = pts
    np.savez_compressed(directory / "guided-curves.npz", nominal=nominal, **shapes)
    (directory / "guided-elastic.json").write_text(json.dumps(cases, indent=2) + "\n")


def run():
    elastic_cases()
    parts = route(0)
    total = sum(v.length for v in parts)
    assert total < CABINET_ALLOWANCE
    with (ROOT / "power-branch-bom.csv").open() as f:
        budget = list(csv.DictReader(f))
    with (DEST / "branch-allocations.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "branch",
                "y_mm",
                "root_guide_arc_mm",
                "exposed_beyond_guide_mm",
                "panel_grip_mm",
                "panel_thickness_mm",
                "remaining_internal_cabinet_mm",
                "remaining_local_arm_mm",
                "total_one_way_mm",
            ]
        )
        for i, y in enumerate(LANES, 1):
            w.writerow(
                [
                    f"J{i}",
                    y,
                    parts[0].length,
                    total - parts[0].length - GRIP - PANEL,
                    GRIP,
                    PANEL,
                    CABINET_ALLOWANCE - total,
                    float(budget[i - 1]["remaining_cabinet_and_local_allocation_mm"])
                    - CABINET_ALLOWANCE,
                    budget[i - 1]["one_way_allocation_mm"],
                ]
            )


if __name__ == "__main__":
    run()
