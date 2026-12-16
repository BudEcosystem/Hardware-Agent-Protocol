"""Reopen the harness native and bound a full revolution of each cam against J4.3.

blender -b review/Harnessed-workstation.blend --python-exit-code 1 -P cam_joint_check.py
"""
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import sys

import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import layout  # noqa: E402


def load_geometry():
    spec = importlib.util.spec_from_file_location(
        "joint_scene_geometry", HERE.parent / "dry-workstation/verify.py"
    )
    dry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dry)
    bpy.context.scene.frame_set(1)
    rotating = {}
    fillet = None
    for part in dry.gathered():
        name = part["name"]
        group = part["original"].get("objective_group", "")
        if name == "OR fillet | J4.3":
            fillet = layout.local(part["v"])[part["f"]]
        elif group.startswith("barrel") or name.startswith(
            ("4x •", "10x •", "40x •", "100x •", "Turret • split collar")
        ):
            rotating[name] = layout.local(part["v"])[part["f"]]
    assert fillet is not None and len(rotating) == 54
    return fillet, rotating


def fillet_radii(triangles):
    xy = triangles[:, :, :2]
    end = np.roll(xy, -1, axis=1)
    edge = end - xy
    t = np.clip(-np.sum(xy * edge, axis=2) / np.maximum(np.sum(edge**2, axis=2), 1e-20), 0, 1)
    nearest = np.linalg.norm(xy + t[:, :, None] * edge, axis=2).min(axis=1)
    cross = xy[:, :, 0] * end[:, :, 1] - xy[:, :, 1] * end[:, :, 0]
    assert np.all(~((np.all(cross >= 0, axis=1) | np.all(cross <= 0, axis=1)) &
                    (np.max(abs(cross), axis=1) > 1e-9)))
    return nearest


def slab_bound(fillet, rotating):
    """Reproduce the earlier 0.25 mm axial bin certificate for this one joint."""
    radial_lo = fillet_radii(fillet)
    low = fillet[:, :, 2].min(axis=1)
    high = fillet[:, :, 2].max(axis=1)
    zlow = rotating[:, :, 2].min(axis=1)
    zhigh = rotating[:, :, 2].max(axis=1)
    radii = np.linalg.norm(rotating[:, :, :2], axis=2).max(axis=1)
    best = (np.inf, None)
    for z in np.arange(-80, 50, 0.25):
        use = (zlow <= z + 0.25) & (zhigh >= z)
        if not np.any(use):
            continue
        radial = np.maximum(0, radial_lo - max(radii[use]))
        axial = np.maximum(0, np.maximum(low - z - 0.25, z - high))
        gap = np.hypot(radial, axial).min()
        if gap < best[0]:
            best = (gap, z)
    return {"gap_lower_bound_mm": float(best[0]), "axial_bin_start_mm": float(best[1])}


def cylinder_distance(points, radius, top):
    radial = np.linalg.norm(points[..., :2], axis=-1)
    return np.hypot(np.maximum(0, radial - radius), np.maximum(0, points[..., 2] - top))


def bracket(fillet, cam, radial_shift, axial_shift):
    # A half-infinite solid cylinder contains every rotated cam point.
    v = cam.reshape(-1, 3)
    radius = np.linalg.norm(v[:, :2], axis=1).max() + radial_shift
    top = v[:, 2].max() + axial_shift
    upper_face = v[v[:, 2] > top - axial_shift - 0.00001]
    vertex = upper_face[np.linalg.norm(upper_face[:, :2], axis=1).argmax()]
    rim_r = np.linalg.norm(vertex[:2]) + radial_shift
    rim_z = vertex[2] + axial_shift

    # Find candidate nearest points on every solder edge by convex scalar search.
    # Tightness affects precision only. The tested points are inside the mesh,
    # and the supporting-plane lower bound below applies to the whole triangle.
    edge = np.roll(fillet, -1, axis=1) - fillet
    lo = np.zeros(fillet.shape[:2])
    hi = np.ones(fillet.shape[:2])
    for _ in range(47):
        a, b = (2 * lo + hi) / 3, (lo + 2 * hi) / 3
        left = cylinder_distance(fillet + a[..., None] * edge, radius, top)
        right = cylinder_distance(fillet + b[..., None] * edge, radius, top)
        lo, hi = np.where(left > right, a, lo), np.where(left > right, hi, b)
    candidates = np.concatenate(
        [fillet + (lo + hi)[..., None] * 0.5 * edge,
         fillet.mean(axis=1)[:, None, :], fillet], axis=1
    )
    rho = np.linalg.norm(candidates[..., :2], axis=2)
    dr = np.maximum(0, rho - radius)
    dz = np.maximum(0, candidates[..., 2] - top)
    d = np.maximum(np.hypot(dr, dz), 1e-20)
    normals = np.stack([candidates[..., 0] * dr / (rho * d),
                        candidates[..., 1] * dr / (rho * d), dz / d], axis=2)
    support = radius * np.linalg.norm(normals[..., :2], axis=2) + top * normals[..., 2]
    # The projection of every triangle point is >= its smallest vertex projection.
    projected = (fillet[:, None, :, :] * normals[:, :, None, :]).sum(axis=3).min(axis=2)
    lower = np.maximum(0, projected - support).max(axis=1).min()
    # Align an actual cam vertex and a point on the solder in azimuth, a reachable 360° pose.
    gaps = np.hypot(rho - rim_r, candidates[..., 2] - rim_z)
    index = np.unravel_index(np.argmin(gaps), gaps.shape)
    chosen = candidates[index]
    upper = gaps[index]
    assert 0 < upper - lower < 1e-6 and lower > 0
    angle = math.degrees(math.atan2(chosen[1], chosen[0]) - math.atan2(vertex[1], vertex[0])) % 360
    return {
        "min_distance_lower_mm": float(lower - 1e-10),
        "min_distance_upper_mm": float(upper + 1e-10),
        "enclosing_radius_and_top_z_mm": [float(radius), float(top)],
        "reachable_cam_vertex_before_shift_local_xyz_mm": vertex.tolist(),
        "witness_rotation_about_local_z_deg": angle,
        "witness_fillet_local_xyz_mm": chosen.tolist(),
        "witness_radial_and_axial_gap_mm": [float(rho[index] - rim_r), float(chosen[2] - rim_z)],
    }


def joint_dimensions(fillet):
    pad, axis = layout.head_pad(3, 2)
    p = np.unique(fillet.reshape(-1, 3), axis=0) - pad
    height = p @ axis
    radial = np.linalg.norm(p - height[:, None] * axis, axis=1)
    rings = []
    for station, nominal_r in [(-1.29, 0.145), (-1.12, 0.190), (-0.999, 0.330)]:
        mask = abs(height - station) < 0.00005
        inner = radial[mask].min()
        outer = radial[mask].max()
        assert abs(outer - nominal_r) < 0.00005 and abs(inner - 0.13) < 0.00005
        rings.append({"normal_station_from_component_face_mm": station,
                      "measured_inner_radius_mm": float(inner), "measured_outer_radius_mm": float(outer)})
    return {"fillet_triangles": len(fillet), "board_thickness_mm": 1.0,
            "finished_bore_diameter_mm": 0.34, "pad_diameter_mm": 0.78, "bare_wire_diameter_mm": 0.28,
            "fillet_outer_diameter_at_pad_mm": 0.66, "protrusion_behind_board_mm": 0.29,
            "normal_points_towards_component_face": axis.tolist(), "rings": rings}


def main():
    native = Path(bpy.data.filepath)
    digest = hashlib.sha256(native.read_bytes()).hexdigest()
    source_receipt = json.loads((HERE / "review/fit.json").read_text())
    assert digest == source_receipt["native_sha256"]
    joint, moving = load_geometry()
    cams = sorted(n for n in moving if n.endswith(" | registered lower cam"))
    assert len(cams) == 3
    slabs = {n: slab_bound(joint, t) for n, t in moving.items()}
    winner = min(slabs, key=lambda n: slabs[n]["gap_lower_bound_mm"])
    assert winner in cams and abs(slabs[winner]["gap_lower_bound_mm"] - 0.12433772) < 2e-6
    next_member = min(set(moving) - set(cams), key=lambda n: slabs[n]["gap_lower_bound_mm"])
    assert slabs[next_member]["gap_lower_bound_mm"] > 2.36
    cases = [
        ("nominal", 0, 0, "Saved mesh surfaces at full revolution."),
        ("axial", 0, 0.20, "Raise the cam 0.20 mm along the turret axis toward the fixed joint."),
        ("axial_and_radial", 0.14, 0.20, "Raise the cam 0.20 mm and move the crest 0.14 mm outward at closest passage."),
    ]
    results = {}
    for case, radial, axial, definition in cases:
        results[case] = {"definition": definition, "cam_radial_shift_mm": radial, "cam_axial_shift_mm": axial,
                         "cams": {name: bracket(joint, moving[name], radial, axial) for name in cams}}
    report = {
        "passed": True, "native": native.name, "native_sha256": digest, "blender": bpy.app.version_string,
        "joint": "OR fillet | J4.3, phase fork phototransistor emitter return",
        "datum": "Turret-local millimetres. z follows the rotary axis. Positive radial means away from that axis.",
        "joint_geometry": joint_dimensions(joint),
        "full_turn_slab_screen": {"member_count": len(slabs), "bin_width_mm": 0.25,
                                 "three_controlling_members": {n: slabs[n] for n in cams},
                                 "nearest_other_member": {next_member: slabs[next_member]}},
        "method": "Every rotated cam triangle lies inside its enclosing capped cylinder. Per-triangle support planes bound the solder distance below, and a real rotated rim vertex and solder point bound it above. The bounds cover every rotation angle.",
        "sensitivity_scope": "The 0.20 mm per-side allocation belongs to the fork/vane slot. The optical stress sweep widens the radial ray half-width from 0.50 to 0.64 mm. Their transfer to this cam is an illustrative error case. The 0.15 mm optical tangential setup figure is not a cam-axis shift. No as-built solder, loaded bracket displacement, bearing play or runout measurement is available.",
        "cases": results,
    }
    (HERE / "review/cam-joint-clearance.json").write_text(json.dumps(report, indent=2) + "\n")
    print("Cam-to-fillet native check", digest, flush=True)


if __name__ == "__main__":
    main()
