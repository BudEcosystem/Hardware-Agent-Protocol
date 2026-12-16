"""Build the six-axis CHD assembly from native joint and passive stock at the approach pose."""

import csv
import json

import cadquery as cq
import numpy as np
from cad import clock_pin, elbow, location
from joint_mount_chd_arm import placement
from joint_mount_chd_layout import CandidateLayout, digest
from joint_mount_chd_tilt_assembly import named
from kit import EXITS, ROOT
from seam_service_cad import seated


def build():
    chd = ROOT / "generated/post-mount/chd-20"
    folder = chd / "arrangement-screen"
    l = CandidateLayout.read(folder / "six-axis.json")
    export_six(chd, folder, l, ("six-chd-arm", "six-chd-exploded"))


def export_six(chd, folder, l, views_names, *, export_mesh=False):
    pose = json.loads((chd.parent / "six-axis/readback.json").read_bytes())["pose_deg"]
    stock = {
        "joint/" + k: s.moved(loc) for k, (s, loc) in named(chd / "joint.step").items()
    }
    stock["elbow/elbow"] = elbow()
    stock["elbow/key"] = clock_pin().moved(location(EXITS["elbow"]))
    stock["seam/screw"], stock["seam/washer"] = sorted(
        seated().Solids(), key=lambda s: s.Volume(), reverse=True
    )
    if export_mesh:
        arrays = {}
        for key, solid in stock.items():
            v, f = solid.tessellate(0.06, 0.13)
            arrays[key + " vertices"] = np.asarray([p.toTuple() for p in v])
            arrays[key + " faces"] = np.asarray(f)
        np.savez_compressed(folder / "arm-mesh.npz", **arrays)
    views = placement(l, pose, stock)
    (folder / "arm-placement.json").write_text(
        json.dumps(
            dict(
                zip(
                    views_names,
                    [views["assembled"], views["exploded"]],
                    strict=True,
                )
            ),
            separators=(",", ":"),
        )
        + "\n"
    )
    assy = cq.Assembly(name="Six-axis CHD structure")
    for label, key, t in views["assembled"]:
        assy.add(stock[key], name=label, loc=location(np.array(t)))
    path = folder / "six-axis.step"
    assy.export(str(path))
    reopened = named(path)
    assert len(reopened) == len(views["assembled"])
    max_err = 0
    for label, key, t in views["assembled"]:
        solid, loc = reopened[label]
        shape = solid.moved(loc)
        expected = stock[key].moved(location(np.array(t)))
        err = np.linalg.norm(
            np.array(shape.Center().toTuple()) - expected.Center().toTuple()
        )
        max_err = max(max_err, err)
        assert (
            shape.isValid()
            and abs(shape.Volume() - expected.Volume()) < 1e-3
            and err < 1e-5
        )
    with (chd / "bom.csv").open() as f:
        joints = list(csv.DictReader(f))
    rows = [
        [r["Item"], l.axes * int(r["Per rotary joint"]), r["Specification"]]
        for r in joints
    ]
    rows.extend(
        [
            ["Right angle elbow", 5, "76 x 76 mm"],
            ["Passive clock pin", 5, "one per elbow"],
            ["Seam screw", 40, "four per seam"],
            ["Seam washer", 40, "one per screw"],
        ]
    )
    with (folder / "six-axis-bom.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Item", "Quantity", "Specification"])
        writer.writerows(rows)
    qty = sum(row[1] for row in rows)
    assert qty + l.axes == len(reopened)
    (folder / "cad-readback.json").write_text(
        json.dumps(
            dict(
                assembly=l.identity,
                pose_deg=pose,
                bom_pieces=qty,
                solids=len(reopened),
                max_center_delta_mm=max_err,
                step_sha256=digest(path),
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    build()
