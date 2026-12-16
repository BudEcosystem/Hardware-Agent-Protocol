"""Compare original and positively seated adjacent glass at all six shelf heights."""

from pathlib import Path
from math import radians, sin
import sys, json, hashlib
import numpy as np
import bpy
from mathutils.bvhtree import BVHTree

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parents[1]))
from slide_path import local_mesh


def bodies(objects, g):
    out = {}
    for ob in objects:
        e = ob.evaluated_get(g)
        m = np.asarray(e.matrix_world)
        v, f = local_mesh(e, {})
        w = v @ m[:3, :3].T + m[:3, 3]
        out[ob.name] = (w, f)
    return out


def cache(parts, shifts):
    result = {}
    for n, (v, f) in parts.items():
        w = v + shifts.get(n, 0.0)
        result[n] = (w.min(0), w.max(0), BVHTree.FromPolygons(w, f, all_triangles=True))
    return result


def run():
    s = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.window.scene = s
    c = bpy.data.objects["Magazine Z indexing carriage"]
    stored = [o for o in c.children_recursive if o.type in ("MESH", "CURVE")]
    ref = [
        o
        for o in bpy.data.objects["Specimen slide on stage"].children_recursive
        if o.type == "MESH"
    ]
    refnames = {o.name for o in ref}
    head = [
        o
        for o in bpy.data.objects
        if o.type == "MESH"
        and (
            o.name.startswith(("Gripper •", "Jaw •"))
            or o.get("dock_group") in ("near", "far", "heel")
        )
    ]
    receipt = []
    for slot in range(1, 7):
        dz = (4 - slot) * 7.5
        for fr in (130, 138):
            s.frame_set(fr)
            c.location.z = dz
            bpy.context.view_layer.update()
            g = bpy.context.evaluated_depsgraph_get()
            targets = bodies(stored + ref, g)
            moving = cache(bodies(head, g), {})
            active_bias = 0.30 if fr == 130 else 0.40
            stock = "Glass slide" if slot == 4 else f"Stored slide {slot:02d}"
            for model, bias in [
                ("source_centered_neighbors", 0.0),
                ("positively_seated_neighbors", 0.40),
            ]:
                shift = {}
                for n, (v, _) in targets.items():
                    if n in refnames:
                        shift[n] = np.array([0 if slot == 4 else bias - active_bias, 0, dz])
                    elif n.startswith(("Stored slide", "Frosted label field", "Label • scan bars")):
                        z = (v[:, 2].max() + v[:, 2].min()) / 2
                        idx = round(4 + (z - dz - 156) / 7.5)
                        shift[n] = np.array([active_bias if idx == slot else bias, 0.0, 0.0])
                scene = cache(targets, shift)
                obstructions = []
                touches = []
                for n, (a, b, t) in moving.items():
                    for target, (l, h, other) in scene.items():
                        if target == stock and any(
                            k in n for k in ("silicone edge", "urethane end pad")
                        ):
                            continue
                        if (a > h + 1.0e-5).any() or (b < l - 1.0e-5).any():
                            continue
                        pairs = t.overlap(other)
                        if not pairs:
                            continue
                        # An axis-aligned splitting plane at X is decisive even
                        # for a rounded edge. Test a 0.001 clearance and a -0.020
                        # intrusion with the same real native triangle meshes.
                        gap = float(l[0] - b[0])
                        if (
                            n == "Gripper • cantilever"
                            and target.startswith(("Stored slide", "Glass slide"))
                            and abs(gap) < 1.0e-5
                        ):
                            raw, faces = targets[target]
                            w = raw + shift.get(target, 0.0)

                            def count(dx):
                                return len(
                                    t.overlap(
                                        BVHTree.FromPolygons(
                                            w + [dx, 0.0, 0.0], faces, all_triangles=True
                                        )
                                    )
                                )

                            witness = dict(
                                pair=[n, target],
                                x_splitting_plane_gap_mm=gap,
                                nominal=len(pairs),
                                positive_0p001=count(0.001),
                                negative_0p020=count(-0.020),
                            )
                            assert (
                                witness["positive_0p001"] == 0 and witness["negative_0p020"] > 0
                            ), witness
                            touches.append(witness)
                        else:
                            obstructions.append([n, target])
                if slot < 6:
                    adj = "Glass slide" if slot + 1 == 4 else f"Stored slide {slot + 1:02d}"
                    measured = float(scene[adj][0][0] - moving["Gripper • cantilever"][1][0])
                    assert abs(measured - bias) < 0.001, (slot, fr, model, measured)
                else:
                    measured = None
                receipt.append(
                    dict(
                        slot=slot,
                        frame=fr,
                        registration=model,
                        actual_z_offset_mm=dz,
                        head_parts=len(moving),
                        cassette_surfaces=len(scene),
                        active_slide=stock,
                        above_shelf_nose_x_gap_mm=measured,
                        nominal_coplanar_faces=touches,
                        hard_penetration=obstructions,
                    )
                )
    stack = {
        "full_glass_length_excess": 0.10,
        "glass_yaw_0p08_deg_at_12p55": 12.55 * sin(radians(0.08)),
        "loader_repeat": 0.025,
        "cassette_stop_location": 0.025,
        "allowable_unseated_distance": 0.050,
        "loaded_nose_and_fixture": 0.025,
    }
    out = dict(
        native_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
        docking=receipt,
        conditional_registered_min_mm=0.40 - sum(stack.values()),
        assumed_adverse_terms_mm=stack,
        scope="Twelve real native end poses in each of two specified neighboring-stock registration conditions, including slot-04 live slide, tag and bonded specimen surfaces at its correct height. These transforms are read-only. Inspect a completely loaded physical magazine and measure each occupied neighboring glass edge before enabling exchange.",
    )
    (P / "review/six-slots.json").write_text(json.dumps(out, indent=2) + "\n")
    failed = [
        r
        for r in receipt
        if r["hard_penetration"]
        or (r["registration"] == "positively_seated_neighbors" and r["nominal_coplanar_faces"])
    ]
    print("SLOTS", failed, flush=True)
    assert not failed


run()
