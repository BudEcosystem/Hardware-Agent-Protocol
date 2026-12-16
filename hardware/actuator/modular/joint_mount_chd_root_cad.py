"""Place all six exposed power spans and check native cable solids at recorded poses."""

from itertools import combinations
import json
import numpy as np

from cad import location
from joint_mount_chd_middle_assembly import build, export
from joint_mount_chd_middle_cad import jacket, nearest
from joint_mount_chd_root_cable import BASE, CLAMP, DEST, LEADS, geometry
from joint_mount_chd_swept_stock import stock
from kit import Layout, transform


def assemble(solids, layout, pose):
    parts, cables = build(solids, layout, pose)
    f = layout.frames(pose)[0][0]
    turn = location(f @ transform(roll_z=90 * LEADS[0].source_clock) @ np.linalg.inv(f))
    parts = [
        (name, part.moved(turn) if name.startswith("clamp-0-") else part)
        for name, part in parts
    ]
    for lead in LEADS:
        cables[f"root-{lead.lane}"] = jacket(lead, np.deg2rad(pose[0]), geometry).moved(
            location(f)
        )
    return parts, cables


def run():
    DEST.mkdir(exist_ok=True)
    layout = Layout.read(BASE / "layout.json")
    solids = list(stock())
    q = np.load(CLAMP / "bench-motion/traces.npz")["q"]
    poses = {"focus drawing": [62, 36, 18, 0], "home": [0.0, 0.0, 0.0, 0.0]}
    for i, axis in enumerate(["J1", "J2", "J3", "J4"]):
        for label, tick in (("min", q[:, i].argmin()), ("max", q[:, i].argmax())):
            poses[f"{axis} {label} tick {tick}"] = np.rad2deg(q[tick]).tolist()
    results = []
    for name, pose in poses.items():
        parts, cables = assemble(solids, layout, pose)
        checks = {}
        for lead in LEADS:
            key = f"root-{lead.lane}"
            wire = cables[key]
            grip, hardware = [], []
            for item in parts:
                (
                    grip if item[0].startswith(("clamp-0-", "clamp-4-")) else hardware
                ).append(item)
            checks[key] = dict(
                grips=nearest(wire, grip), hardware=nearest(wire, hardware)
            )
        gaps = {}
        for (i, wire), (j, other) in combinations(cables.items(), 2):
            if "root" in i or "root" in j:
                gap = wire.distance(other)
                gaps[i + "/" + j] = dict(
                    gap_mm=gap,
                    overlap_mm3=wire.intersect(other).Volume() if gap < 1e-6 else 0.0,
                )
        results.append(dict(name=name, pose_deg=pose, checks=checks, pair_gaps=gaps))
        (DEST / "native-poses.json").write_text(json.dumps(results, indent=2) + "\n")
        if name == "focus drawing":
            export("routed-arm", parts, cables, directory=DEST)
        print(
            name,
            min(r["hardware"]["gap_mm"] for r in checks.values()),
            min(r["gap_mm"] for r in gaps.values()),
            flush=True,
        )
    assert all(
        r[k]["gap_mm"] > 0
        for row in results
        for r in row["checks"].values()
        for k in ("grips", "hardware")
    )
    assert all(r["gap_mm"] > 0 for row in results for r in row["pair_gaps"].values())


if __name__ == "__main__":
    run()
