"""Rebuild the refused real-model preview in native CAD at the high and low camera stand settings."""

import json

import cadquery as cq
import numpy as np

from cad import location
from joint_mount_chd_cable_spans import BASE
from joint_mount_chd_distal_cable import distal_frame
from joint_mount_chd_distal_cad import cable
from joint_mount_chd_swept_stock import DEST, stock
from kit import Layout, transform


def run():
    spec = json.loads((DEST / "cable-strike/installation.json").read_bytes())
    trial = spec["mount"]
    last = trial["cable_checks"][-1]
    assert last["lower_mm"] < 0 and last["obstacle"] == "camera-stand"
    states = last["window_load_deg"]
    pose = states[len(states) // 2]
    layout = Layout.read(BASE / "layout.json")
    frames, tcp = layout.frames(pose)
    jacket = cable(distal_frame(), np.deg2rad(pose[2])).moved(location(frames[8]))
    x, y = trial["stand_x_mm"], trial["stand_y_mm"]
    high = trial["stand_height_mm"]
    recovery = json.loads((DEST / "cable-recovery/installation.json").read_bytes())
    settings = recovery["mount"]
    assert [settings["stand_x_mm"], settings["stand_y_mm"]] == [x, y]
    low = settings["stand_height_mm"]

    def post(height):
        return cq.Solid.makeBox(12, 12, height, cq.Vector(x - 6, y - 6, 0))

    mast = post(high)
    short = post(low)
    hit = jacket.intersect(mast)
    assert hit.Volume() > 0
    assembly = cq.Assembly(name="Camera stand clearance witness")
    nearest = 1e4
    nearest_name = None
    pieces = []
    for group, name, solid in stock():
        i, s = group.split("-")
        i = int(i)
        frame = tcp if i == len(frames) else frames[i]
        if s == "output":
            index = sum(kind == "joint" for kind, _ in layout.modules[:i])
            frame = frame @ transform(roll_z=pose[index])
        part = solid.moved(location(frame))
        assembly.add(part, name=name, color=cq.Color(0.54, 0.61, 0.64))
        pieces.append(part)
        b = part.BoundingBox()
        gap = np.linalg.norm(
            np.maximum(
                np.maximum(
                    [x - 6 - b.xmax, y - 6 - b.ymax, -b.zmax],
                    [b.xmin - x - 6, b.ymin - y - 6, b.zmin - high],
                ),
                0,
            )
        )
        if gap <= nearest:
            exact = part.distance(mast)
            if exact < nearest:
                nearest, nearest_name = exact, name
    assert nearest > 3 and jacket.distance(short) > 0
    assembly.add(jacket, name="Distal power lead", color=cq.Color(0.93, 0.27, 0.03))
    assembly.add(
        mast, name="Camera stand high position", color=cq.Color(0.30, 0.27, 0.6)
    )
    out = DEST / "camera-stand-witness.step"
    assembly.export(str(out))
    reopened = cq.importers.importStep(str(out)).val()
    assert len(reopened.Solids()) == 281
    solids = dict(
        arm=cq.Compound.makeCompound(pieces),
        jacket=jacket,
        stand=mast,
        lowered=short,
        intersection=hit,
    )
    triangles = {}
    for name, shape in solids.items():
        v, f = shape.tessellate(0.12, 0.12)
        triangles[name + " vertices"] = np.array([p.toTuple() for p in v])
        triangles[name + " faces"] = np.array(f)
    np.savez_compressed(DEST / "stand-witness-mesh.npz", **triangles)
    (DEST / "camera-stand-witness.json").write_text(
        json.dumps(
            dict(
                operation="index focus",
                q_deg=pose,
                stand_xy_mm=[x, y],
                stand_height_mm=high,
                lowered_height_mm=low,
                intersection_mm3=hit.Volume(),
                intersection_center_mm=hit.Center().toTuple(),
                rigid_clearance_mm=nearest,
                nearest_rigid_component=nearest_name,
                lowered_jacket_clearance_mm=jacket.distance(short),
                reopened_solids=len(reopened.Solids()),
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
