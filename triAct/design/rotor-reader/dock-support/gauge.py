"""Machinable, removable transfer-dock survey tooling. Local origin at FD10 journal mid-plane."""

from pathlib import Path
import hashlib
import json
import math

import cadquery as cq
import numpy as np

P = Path(__file__).resolve().parent
V = cq.Vector


def block(x, y, z, length, width, height):
    return cq.Solid.makeBox(length, width, height, V(x, y, z))


def cylinder(x, y, z, r, h, direction=(0, 0, 1)):
    return cq.Solid.makeCylinder(r, h, V(x, y, z), V(*direction))


def union(*parts):
    obj = parts[0]
    for p in parts[1:]:
        obj = obj.fuse(p)
    return obj.clean()


def tooling():
    # Both reamed ears straddle the actual straight part of FD10 symmetrically.
    ears = []
    for z in (-6.6, 3.6):
        ears.append(
            union(block(-21, -4.8, z, 21, 9.6, 3.0), cylinder(0, 0, z, 4.8, 3.0))
        )
    y = union(*ears, block(-21, -4.8, -6.6, 9, 9.6, 13.2))
    y = y.cut(cylinder(0, 0, -7, 2.0175, 14))
    # #10-32 female in the rear web. The STEP carries the tap-drill convention.
    y = y.cut(cylinder(-22, 0, 0, 2.05, 12, (1, 0, 0))).clean()
    pin = union(cylinder(0, 0, -6.75, 1.996, 13.35), cylinder(0, 0, 6.6, 3.25, 1.6))
    pin = pin.cut(cylinder(0, 0, -6.85, 0.80, 4.60)).clean()
    washer = cylinder(0, 0, -7.25, 2.75, 0.5).cut(cylinder(0, 0, -7.5, 1.10, 1.0))
    screw = union(cylinder(0, 0, -9.25, 1.90, 2), cylinder(0, 0, -7.25, 0.99, 4.0))
    screw = screw.cut(
        cq.Workplane("XY", origin=(0, 0, -9.35))
        .polygon(6, 1.50 * 2 / math.sqrt(3))
        .extrude(1.15)
        .val()
    )
    # Ground/certified master has FD10's working face geometry and bolts to a bench fixture.
    # Tongue is open on three sides so the same fork can be checked at both orthogonal positions.
    master = union(
        block(10, -16, -2.5, 22, 32, 5),
        block(0, -5.75, -1.875, 14, 11.5, 4.95),
        cylinder(0, 0, -1.875, 5.75, 4.95),
    )
    master = master.cut(
        cylinder(0, 0, -3, 2.015, 8),
        cq.Solid.makeCone(2.015, 3.02, 1.2, V(0, 0, 1.875)),
    )
    for sy in (-10, 10):
        master = master.cut(cylinder(22, sy, -3, 2.25, 6))
    return {
        "SG01-fork": y,
        "SG02-ground-pin": pin,
        "M2-washer": washer,
        "M2x4-screw": screw,
        "SG03-bench-master": master.clean(),
    }


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


if __name__ == "__main__":
    d = P / "cad"
    d.mkdir(exist_ok=True)
    parts = tooling()
    record = {}
    arr = {}
    for n, obj in parts.items():
        assert obj.isValid() and len(obj.Solids()) == 1, n
        v, f = obj.tessellate(0.018, 0.055)
        arr[n + "v"] = np.asarray([i.toTuple() for i in v])
        arr[n + "f"] = np.asarray(f, dtype=np.int32)
        record[n] = {
            "bounds_mm": [arr[n + "v"].min(0).tolist(), arr[n + "v"].max(0).tolist()]
        }
        if n.startswith("SG"):
            dest = d / (n + ".step")
            cq.exporters.export(obj, str(dest))
            reopened = cq.importers.importStep(str(dest)).val()
            assert (
                reopened.isValid()
                and len(reopened.Solids()) == 1
                and abs(reopened.Volume() - obj.Volume()) < 0.001
            )
            record[n]["step_sha256"] = sha(dest)
    for rotation in (0, 45, -45, 90, -90, 180):
        sweeps = []
        for n in ("SG01-fork", "SG02-ground-pin", "M2-washer", "M2x4-screw"):
            part = parts[n].rotate((0, 0, 0), (0, 0, 1), rotation)
            sweeps.append(part.intersect(parts["SG03-bench-master"]).Volume())
        record.setdefault("bench_master_pose_common_mm3", {})[rotation] = sweeps
    assert (
        max(
            max(record["bench_master_pose_common_mm3"][i])
            for i in (0, 45, -45, -90, 90)
        )
        < 1e-5
    )
    assert (
        max(record["bench_master_pose_common_mm3"][180]) > 0
    )  # positive closed-back collision control
    for n in ("SG01-fork", "M2-washer", "M2x4-screw"):
        if n == "M2x4-screw":
            continue  # nominal fastener minor/major thread envelopes intersect at SG02
        assert parts[n].intersect(parts["SG02-ground-pin"]).Volume() < 1e-5
    np.savez_compressed(d / "tool.npz", **arr)
    (P / "review/solids.json").write_text(json.dumps(record, indent=2) + "\n")
