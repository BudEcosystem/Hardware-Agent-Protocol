"""Export the installed arm and reconstruct the refused middle-cable transfer from native solids."""

import csv
import json
import cadquery as cq
import numpy as np

from cad import location
from joint_mount_chd_middle_cad import body_at, jacket, nearest
from joint_mount_chd_middle_cable import BASE, DEST, LEADS
from joint_mount_chd_swept_stock import stock
from joint_mount_chd_distal_cad import cable as distal
from joint_mount_chd_distal_cable import distal_frame
from kit import Layout


def build(solids, layout, pose):
    f = layout.frames(pose)[0]
    parts = list(body_at(layout, pose, solids))
    routed = {
        f"middle-{lead.lane}": jacket(lead, np.deg2rad(pose[1])).moved(location(f[4]))
        for lead in LEADS
    }
    routed["wrist"] = distal(distal_frame(), np.deg2rad(pose[2])).moved(location(f[8]))
    return parts, routed


def export(tag, parts, routed, directory=DEST):
    assembly = cq.Assembly(name="Four-axis microscope arm with routed power branches")
    for name, part in parts:
        assembly.add(part, name=name, color=cq.Color(0.48, 0.60, 0.62))
    colors = {
        "root-2": (0.27, 0.65, 0.15),
        "root-3": (0.94, 0.31, 0.037),
        "root-4": (0.04, 0.39, 0.62),
        "middle-3": (0.94, 0.31, 0.037),
        "middle-4": (0.04, 0.39, 0.62),
        "wrist": (0.04, 0.39, 0.62),
        "feed-1": (0.73, 0.18, 0.2),
        "feed-2": (0.27, 0.65, 0.15),
        "feed-3": (0.94, 0.31, 0.037),
        "feed-4": (0.04, 0.39, 0.62),
        "feedthrough": (0.35, 0.38, 0.46),
        "bend-support": (0.75, 0.56, 0.22),
        "stand": (0.38, 0.18, 0.55),
    }
    for name, part in routed.items():
        assembly.add(part, name=name, color=cq.Color(*colors[name]))
    path = directory / (tag + ".step")
    assembly.export(str(path))
    reopened = cq.importers.importStep(str(path)).val()
    assert len(reopened.Solids()) == sum(len(v.Solids()) for _, v in parts) + sum(
        len(v.Solids()) for v in routed.values()
    )
    meshes = {}
    for name, part in {
        "structure": cq.Compound.makeCompound([p for n, p in parts]),
        **routed,
    }.items():
        v, f = part.tessellate(0.12, 0.12)
        meshes[name + " vertices"] = np.array([p.toTuple() for p in v])
        meshes[name + " faces"] = np.array(f)
    np.savez_compressed(directory / (tag + "-mesh.npz"), **meshes)


def run():
    layout = Layout.read(BASE / "layout.json")
    solids = list(stock())
    focus = [62, 36, 18, 0]
    parts, routed = build(solids, layout, focus)
    export("routed-arm", parts, routed)
    rec = json.loads((DEST / "tall/installation.json").read_bytes())["mount"]
    x, y, height = rec["stand_x_mm"], rec["stand_y_mm"], rec["stand_height_mm"]

    def stand(h):
        return cq.Solid.makeBox(12, 12, h, cq.Vector(x - 6, y - 6, 0))

    high = stand(height)
    low = stand(350)
    cases = []
    for row in rec["middle_checks"][-1]["leads"]:
        window = row["window_load_deg"]
        pose = window[len(window) // 2]
        parts, routed = build(solids, layout, pose)
        wire = routed[f"middle-{row['lane']}"]
        hit = wire.intersect(high)
        cases.append(
            dict(
                lane=row["lane"],
                pose_deg=pose,
                rigid=nearest(high, parts),
                wrist_mm=routed["wrist"].distance(high),
                overlap_mm3=hit.Volume(),
                lowered_gap_mm=wire.distance(low),
                interlead_gap_mm=routed["middle-3"].distance(routed["middle-4"]),
            )
        )
        if row["lane"] == 4:
            export("stand-witness", parts, {**routed, "stand": high})
    (DEST / "assembly-check.json").write_text(
        json.dumps(
            dict(
                focus_pose_deg=focus,
                installed_solids=len(solids) + 3,
                stand_xy_mm=[x, y],
                stand_height_mm=height,
                lowered_height_mm=350,
                refusal=cases,
            ),
            indent=2,
        )
        + "\n"
    )
    with (DEST / "routing-schedule.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "branch",
                "grip_from",
                "grip_to",
                "lane",
                "free_length_mm",
                "source_clock_deg",
                "target_clock_deg",
                "bend_radius_mm",
                "source_bend_deg",
                "target_bend_deg",
                "source_yaw_deg",
                "target_yaw_deg",
            ]
        )
        for lead in LEADS:
            writer.writerow(
                [
                    f"J{lead.lane}",
                    "J2 +Z",
                    "J3 -Z",
                    lead.lane,
                    lead.length,
                    270,
                    0,
                    50.4,
                    lead.departure,
                    lead.arrival,
                    lead.source_yaw,
                    lead.target_yaw,
                ]
            )
        writer.writerow(
            ["J4", "J3 +Z", "J4 -Z", 4, 361.3805208364121, 0, 180, 50.4, 38, 76, 0, 0]
        )


if __name__ == "__main__":
    run()
