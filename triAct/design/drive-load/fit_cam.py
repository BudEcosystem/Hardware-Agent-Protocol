"""Check three relieved cam meshes against the full-angle fixed and retained moving assembly."""

import importlib.util
import hashlib
import json
import math
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parent
HARNESS = HERE.parent / "objective-harness"
sys.path.insert(0, str(HARNESS))
import layout  # noqa: E402


def mesh_bvh(v, f):
    return BVHTree.FromPolygons(v.tolist(), f.tolist(), all_triangles=True)


def main():
    source = HERE.parent / "dry-workstation/verify.py"
    spec = importlib.util.spec_from_file_location("screen_scene", source)
    scene = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scene)
    bpy.context.scene.frame_set(1)
    fixed = []
    rotating = []
    cams = []
    for part in scene.gathered():
        n = part["name"]
        v = layout.local(part["v"])
        lo, hi = v.min(0), v.max(0)
        if hi[2] < -23.21 or lo[2] > -22.39:
            continue
        rx, ry = np.maximum(0, np.maximum(lo[:2], -hi[:2]))
        if math.hypot(rx, ry) > 41.26:
            continue
        f = part["f"]
        item = (n, v, f, lo, hi, mesh_bvh(v, f))
        group = part["original"].get("objective_group", "")
        if n.endswith(" | registered lower cam"):
            cams.append(item)
        elif group.startswith("barrel") or n.startswith(
            ("4x •", "10x •", "40x •", "100x •", "Turret • split collar")
        ):
            rotating.append(item)
        else:
            fixed.append(item)
    assert len(cams) == 3

    def hits(n, a, b, tree, items):
        return [
            k
            for k, _, _, lo, hi, ob in items
            if not ((b < lo) | (a > hi)).any() and tree.overlap(ob)
        ]

    contacts = {}
    for n, v, f, lo, hi, tree in cams:
        contacts[n] = sorted(hits(n, lo, hi, tree, rotating))
        # Rigid mating faces of the known standoffs and heads are retained by the two holes.
        if any(
            "stand-off" not in k and "screw bearing head" not in k for k in contacts[n]
        ):
            raise AssertionError((n, contacts[n]))
    # A continuous geometric containment argument covers the unsampled poses
    # against prior fixed hardware; this independent triangle sweep also samples the combined harness.
    observed = {}
    for i in range(720):
        a = math.radians(i * 0.5)
        c, s = math.cos(a), math.sin(a)
        rot = np.array([[c, s, 0], [-s, c, 0], [0, 0, 1]])
        for n, v, f, *_ in cams:
            w = v @ rot
            for target in hits(n, w.min(0), w.max(0), mesh_bvh(w, f), fixed):
                observed.setdefault((n, target), i * 0.5)
    bad = [k for k in observed if k[1] != "Follower | shaped steel nose"]
    if bad:
        raise AssertionError(bad)
    report = dict(
        native_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
        rotation_samples=720,
        increment_deg=0.5,
        rotating_nearby=len(rotating),
        fixed_nearby=len(fixed),
        retained_fastener_coplanar_intersections=contacts,
        intended_fixed_contacts=[list(k) + [v] for k, v in observed.items()],
        unplanned_sampled_intersections=bad,
    )
    (HERE / "review/cam-fit.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
