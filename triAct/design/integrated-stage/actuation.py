"""Trace world vertices of both actual pod transmissions and check the installed slide view."""

import hashlib
import importlib.util
import json
import math
from pathlib import Path
import sys

import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
D = HERE.parent


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


label = module("merged_slide_sight", D.parent / "loader/identity/fit.py")
c = module("merged_pod_instances", D / "service-fit/workstation/check.py")
pod = module("merged_pod_motion", D / "remote-linkage/beam/pod_motion.py")
sys.path.insert(0, str(D / "stage-drive"))
from layout import Drive, PITCH


def rotated(points, center, axis, rad):
    p = points - center
    return (
        center
        + p * math.cos(rad)
        + np.cross(axis, p) * math.sin(rad)
        + np.outer(p @ axis, axis) * (1 - math.cos(rad))
    )


def tracked(p):
    if p.name in pod.MOTOR:
        return "pinion"
    if p.name in pod.OUT or p.name.startswith(
        ("Sensor • code strip", "Handwheel •", "small •")
    ):
        return "output"
    return "fixed"


scene = bpy.context.scene
station = {"AX03": "Stage X", "AX04": "Stage Y"}
scene.frame_set(350)
parts, _ = c.gather()
ref = {name: [p for p in parts if p.instance_root == name] for name in station.values()}
raw = {name: len(members) for name, members in ref.items()}
counts = {
    name: {
        group: sum(tracked(p) == group for p in members)
        for group in ("pinion", "output", "fixed")
    }
    for name, members in ref.items()
}
assert counts["Stage X"] == counts["Stage Y"]
assert counts["Stage X"]["pinion"] == 3 and counts["Stage X"]["output"] >= 51
del parts
roots = c.stationdata()
errors = {}
for frame, px, py in (
    (1500, 0, 0),
    (1532, 1, 0),
    (1564, 0, 0),
    (1596, 0, 1),
    (1628, 0, 0),
    (1660, 0.5, 0.5),
    (1692, 0, 0),
):
    scene.frame_set(frame)
    p, _ = c.gather()
    r = {}
    for (ax, name), fraction in zip(station.items(), (px, py)):
        g = Drive(ax)
        m = roots[name][1]
        axis = m[:3, 2]
        angle = -g.side * fraction * PITCH / g.r
        centers = {"output": m[:3, 3], "pinion": m[:3, 3] - 15.5 * m[:3, 0]}
        angles = {"output": angle, "pinion": -angle * 45 / 17}
        maxerr = {k: 0.0 for k in ("fixed", "pinion", "output")}
        expected_shapes = {}
        for original in ref[name]:
            group = tracked(original)
            expected = (
                original.xyz
                if group == "fixed"
                else rotated(original.xyz, centers[group], axis, angles[group])
            )
            expected_shapes.setdefault((original.name, original.local), []).append(
                expected
            )
        for item in p:
            if item.instance_root != name:
                continue
            group = tracked(item)
            candidates = expected_shapes[item.name, item.local]
            i, err = min(
                enumerate(
                    np.sqrt(np.max(np.sum((item.xyz - e) ** 2, axis=1)))
                    for e in candidates
                ),
                key=lambda v: v[1],
            )
            assert err < 0.00006, (frame, name, item.name, err)
            candidates.pop(i)
            maxerr[group] = max(maxerr[group], float(err))
        assert not any(expected_shapes.values())
        r[ax] = {
            "engaged_output_deg_local": math.degrees(angles["output"]),
            "pinion_deg_local": math.degrees(angles["pinion"]),
            "max_world_vertex_residual_mm": maxerr,
        }
    errors[frame] = r
scene.frame_set(350)
label.col = bpy.data.collections["Fixed slide identity station"]
total, clash, blocked = label.measure(scene, bpy.data.objects["Stage UID mark"], True)
assert not clash and not blocked, (clash, blocked)
report = {
    "native_sha256": hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
    "station_parts": raw,
    "mesh_instances_by_role": counts,
    "frames": errors,
    "stage_slide_UID_native_sight": {
        "registered_pose_frame": 350,
        "eligible_visible_instances": total,
        "hardware_clashes": clash,
        "full_label_cone_occluders": blocked,
    },
}
(HERE / "review/actuation.json").write_text(json.dumps(report, indent=2) + "\n")
