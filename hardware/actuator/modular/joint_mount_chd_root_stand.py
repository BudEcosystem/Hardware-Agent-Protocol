"""Native interference and clearance at the J1 cable guard's closest recorded pose."""

import argparse
import json

import cadquery as cq
from joint_mount_chd_root_cad import assemble
from joint_mount_chd_root_cable import BASE, DEST
from joint_mount_chd_middle_assembly import export
from joint_mount_chd_middle_cad import nearest
from joint_mount_chd_swept_stock import stock
from kit import Layout


def run(name):
    rec = json.loads((DEST / name / "installation.json").read_bytes())["mount"]
    selected = min(rec["root_checks"][-1]["leads"], key=lambda row: row["mm"])
    parts, cables = assemble(
        list(stock()), Layout.read(BASE / "layout.json"), selected["pose_deg"]
    )
    x, y = rec["stand_x_mm"], rec["stand_y_mm"]
    cases = []
    for height in [rec["stand_height_mm"], 210]:
        mast = cq.Solid.makeBox(12, 12, height, cq.Vector(x - 6, y - 6, 0))
        gaps = {}
        for key, wire in cables.items():
            d = wire.distance(mast)
            gaps[key] = dict(
                distance_mm=d,
                intersection_mm3=wire.intersect(mast).Volume() if d < 1e-6 else 0.0,
            )
        cases.append(dict(height_mm=height, rigid=nearest(mast, parts), leads=gaps))
        if height == rec["stand_height_mm"]:
            export(
                "stand-pose", parts, {**cables, "stand": mast}, directory=DEST / name
            )
    report = dict(
        pose_deg=selected["pose_deg"],
        live_bound_mm=selected["mm"],
        stand_xy_mm=[x, y],
        cases=cases,
    )
    (DEST / name / "stand-cad.json").write_text(json.dumps(report, indent=2) + "\n")
    print(report)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("name")
    run(p.parse_args().name)
