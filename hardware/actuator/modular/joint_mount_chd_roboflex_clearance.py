"""Sweep against the fitted cabinet tray and resolve contacts using the full native assembly."""

import json
import numpy as np
import cadquery as cq
from joint_mount_chd_roboflex import DEST, OD
from joint_mount_chd_cabinet_guided_sweep import run as sweep


def run():
    assembly = cq.Assembly.load(str(DEST / "installed-arm.step"))
    parts = {n.split("/")[-1]: s.moved(loc) for s, n, loc, _ in assembly}
    tray = cq.Compound.makeCompound(
        [p for n, p in parts.items() if n.startswith("tray-")]
    )
    box = tray.BoundingBox()
    sweep(
        DEST,
        OD,
        (
            np.array([box.xmin, box.ymin, box.zmin]),
            np.array([box.xmax, box.ymax, box.zmax]),
        ),
    )
    report = json.loads((DEST / "guided-sweep.json").read_text())
    near = []
    for row in report["rigid"]:
        for k in (
            "first_arc_mm",
            "free_mm",
            "guide_mm",
            "panel_mm",
            "terminal_tray_mm",
        ):
            if row[k] <= 0.000001:
                assert row["group"] == "0-fixed" and k in ("guide_mm", "first_arc_mm")
                obs = (
                    [parts["bend-support"]]
                    if k == "guide_mm"
                    else [parts[f"feed-{i}"] for i in range(1, 5)]
                )
                s = parts[row["name"]]
                gap = min(s.distance(o) for o in obs)
                volume = sum(
                    s.intersect(o).Volume() for o in obs if s.distance(o) < 1e-7
                )
                assert volume < 1e-6
                if gap < 1e-7:
                    assert k == "guide_mm" and row["name"] in (
                        "clamp-0-bridge",
                        "clamp-0-jacket-cap",
                    )
                near.append(
                    dict(part=row["name"], comparison=k, gap_mm=gap, overlap_mm3=volume)
                )
                row[k] = gap
    fields = ("first_arc_mm", "free_mm", "guide_mm", "panel_mm", "terminal_tray_mm")
    result = dict(
        states=report["samples"],
        curve_cases=report["shape_cases"],
        rigid_count=len(report["rigid"]),
        rigid_min_mm={k: min(r[k] for r in report["rigid"]) for k in fields},
        moving_min_mm={
            k: min(r[k] for r in report["moving"].values())
            for k in report["moving"]["J1 lane 2"]
        },
        refined=near,
    )
    assert (
        min(result["moving_min_mm"].values()) > 0
        and result["rigid_min_mm"]["terminal_tray_mm"] > 0
    )
    (DEST / "clearance.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    run()
