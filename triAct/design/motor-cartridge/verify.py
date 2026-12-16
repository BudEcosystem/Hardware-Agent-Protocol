"""Verify the saved cartridge with per-triangle continuous rotation/travel envelopes and mesh controls."""

import argparse
import hashlib
import importlib.util
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build as model  # noqa: E402  (Blender scripts are launched outside this directory)

# Load baseline checking functions in their own module namespace.
saved = sys.modules["build"]
sys.modules["build"] = model.base
s = importlib.util.spec_from_file_location("vendor_reference_checks", model.BASE / "verify.py")
ref = importlib.util.module_from_spec(s)
s.loader.exec_module(ref)
sys.modules["build"] = saved

STROKE = 2.35


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def check(value, message):
    if not value:
        raise ValueError(message)


def tris(o):
    v, f, _ = model.base.geometry(o)
    return v[np.asarray(f)]


def radial_ranges(tri):
    p = tri[:, :, :2]
    q = np.roll(p, -1, axis=1)
    d = q - p
    t = np.clip(-np.sum(p * d, axis=2) / np.maximum((d * d).sum(2), 1e-24), 0, 1)
    low = np.linalg.norm(p + t[:, :, None] * d, axis=2).min(1)
    cross = p[:, :, 0] * q[:, :, 1] - p[:, :, 1] * q[:, :, 0]
    low[(cross.min(1) > 1e-9) | (cross.max(1) < -1e-9)] = 0
    return low, np.linalg.norm(p, axis=2).max(1)


def annuli(tri):
    ri, ro = radial_ranges(tri)
    return np.column_stack((ri, ro, tri[:, :, 2].min(1), tri[:, :, 2].max(1)))


def cylinder_gap(moving, static, dr=0, dz=0, stroke=STROKE, hollow=False):
    # Enclose each moving triangle by its own entire solid of revolution, then
    # sweep its complete axial interval. Enclose the stationary triangles by
    # their (r,z) rectangles. Their distance is a lower bound in three-space.
    # Group identical outer radii/Z bands only. The working parts are exterior
    # to the clutch axis, so filling each triangle's radial extent to zero is conservative.
    shells = moving.copy()
    if not hollow:
        shells[:, 0] = 0
    shells = np.unique(np.round(shells, 5), axis=0)
    best = float("inf")
    for inner, radius, low, high in shells:
        rx = np.maximum(0, np.maximum(static[:, 0] - radius, inner - static[:, 1]) - dr - 0.00001)
        zx = np.maximum(
            0,
            np.maximum(
                static[:, 2] - (high + stroke + dz + 0.00001), low - dz - 0.00001 - static[:, 3]
            ),
        )
        best = min(best, float(np.hypot(rx, zx).min()))
    return best


def tree(tri, matrix=None):
    v = tri.reshape(-1, 3)
    if matrix is not None:
        v = v @ matrix[:3, :3].T + matrix[:3, 3]
    return BVHTree.FromPolygons(
        v.tolist(), np.arange(len(v)).reshape(-1, 3).tolist(), all_triangles=True
    )


def pose(angle=0, lift=0):
    mat = np.array(Matrix.Rotation(math.radians(angle), 4, "Z"))
    mat[2, 3] = lift
    return mat


def service_and_fits(data, seat, gear, clamp, fork, stock, fast, collar):
    cached = {o.name: tris(o) for o in stock + [gear, *clamp, collar, *fork]}
    host = [data["Housing • warm pearl jacket"], data["Release • recessed escutcheon"]]
    gauge = model.box("check selector rectangular travel", 23.80, 26.53, -1.54, 1.54, 31.41, 35.77)
    check(
        not model.base.check_objects([gauge], host),
        "Expanded full-stroke stem gauge strikes side slot",
    )
    bpy.data.objects.remove(gauge, do_unlink=True)
    # The exposed body is outside the escutcheon, its two guide cheeks are covered by this slot gauge.
    ext = tris(data[model.PAD]).reshape(-1, 3)
    face = ext[np.abs(ext[:, 1]) > 1.49, 0].min()
    bezel = tris(host[1])[:, :, 0].max()
    check(face - bezel > 0.19, "Thumb cap face lacks running clearance")
    for h in (0, STROKE):
        tool = model.axis_bore("selector screw driver", 34.16, 0, 32.42 + h, 0.98, (1, 0, 0), 12.6)
        check(not model.base.check_objects([tool], host), "Thumb screw driver blocked")
        bpy.data.objects.remove(tool, do_unlink=True)
    # Pinion is side-loaded below the seat before the motor is lowered through the free hub.
    stack = [gear, *clamp]
    fixed_trees = [tree(tris(o)) for o in [seat, *fast]]
    for dx, dz in [
        *((x, -1.25) for x in np.linspace(-25, 0, 101)),
        *((0, h) for h in np.linspace(-1.25, 0, 11)),
    ]:
        matrix = pose(lift=dz)
        matrix[0, 3] = dx
        for cp in stack:
            swept = tree(cached[cp.name], matrix)
            check(not any(swept.overlap(t) for t in fixed_trees), "Pinion insertion blocked")
    axial_stock = [o for o in stock if "23 mm flange" not in o.name]
    fit_trees = [tree(tris(o)) for o in stack + [seat]]
    for h in np.linspace(0, 8, 33):
        for cp in axial_stock:
            swept = tree(cached[cp.name], pose(lift=h))
            check(not any(swept.overlap(t) for t in fit_trees), "Motor insertion blocked")
    tool = model.axis_bore(
        "pinch screwdriver", model.base.DX - 12.2, 1.68, 24.32, 0.97, (1, 0, 0), 20
    )
    check(
        not model.base.check_objects([tool], [seat, *fast, *stock, gear, *clamp]),
        "Pinch screw service path blocked",
    )
    bpy.data.objects.remove(tool, do_unlink=True)
    # Verify upper and lower collar capture in the real fork, both axial states and intermediate travel.
    for h in (0, 1.175, STROKE):
        for a in np.arange(0, 121, 3):
            check(
                not tree(cached[collar.name], pose(a, h)).overlap(
                    tree(cached[model.FORK], pose(lift=h))
                ),
                "Fork and rotating sleeve rub",
            )
    return {
        "side_loading_positions": 112,
        "motor_insertion_positions": 33,
        "pinch_tool_diameter_mm": 1.94,
        "thumb_tool_diameter_mm": 1.96,
        "expanded_side_slot_gauge": {"y_half_width_mm": 1.54, "z_mm": [31.41, 35.77]},
        "cap_to_escutcheon_x_gap_mm": round(float(face - bezel), 3),
        "selector_key_radial_clearance_mm": 0.18,
        "groove_to_fork_radial_clearance_mm": 0.23,
        "machined_fit_radial_allowance_mm": 0.12,
        "fork_flange_radial_overlap_mm": 0.65,
        "released_dog_axial_gap_mm": 1.15,
        "groove_total_axial_play_mm": 0.44,
        "allowance_for_dog_and_stop_z_mm": 0.20,
        "released_gap_after_play_and_allowance_mm": 0.51,
        "minimum_shaft_projection_for_1_8_mm_clamp_engagement_mm": 5.88,
        "maximum_shaft_projection_for_0_3_mm_floor_gap_mm": 7.70,
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--slicer", required=True)
    args = p.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    data = bpy.data.objects
    objs = [o for o in data if o.type in ("MESH", "CURVE") and not o.name.startswith("Gauge |")]
    stock = [o for o in objs if o.name.startswith(model.base.MOTOR)]
    terms = [o for o in objs if o.name.startswith("Terminal ")]
    fixed = [o for o in objs if o.name.startswith("Clutch • fixed drive dog")]
    fast = [o for o in objs if o.name.startswith(("Motor mounting", "Floor mounting"))]
    fork = [data[n] for n in (model.FORK, model.PAD, model.PIN)]
    collar, seat, shaft, gear = [
        data[n] for n in (model.COLLAR, model.SEAT, model.SHAFT, model.base.PINION)
    ]
    clamp = [data[model.CLAMP], data[model.CLAMP_SCREW]]
    static = [
        o for o in objs if o not in stock + terms + fork + fast + [collar, seat, gear] + clamp
    ]
    report = {
        "baseline_sha256": bpy.context.scene["baseline_sha256"],
        "saved_blend_sha256": sha(bpy.data.filepath),
    }
    count, digest = model.exterior_hash()
    check(
        count == bpy.context.scene["baseline_exterior_mesh_count"]
        and digest == bpy.context.scene["baseline_exterior_sha256"],
        "Retained external mesh or transform changed",
    )
    report["preserved_external_meshes"] = {"count": count, "sha256": digest}
    report["reference_formed_collar_gap_mm"] = json.loads(
        (model.BASE / "review/fit-check.json").read_text()
    )["minimum_conservative_collar_sweep_gap_mm"]
    check(
        not model.base.check_objects(terms, static + fast + [seat, gear] + clamp),
        "Terminal/harness collides with stationary hardware",
    )
    for i, a in enumerate(terms):
        contacts = model.base.check_objects([a], terms[i + 1 :])
        check(
            all(a.name.split("|")[0] == n.split("|")[0] for _, n, _ in contacts),
            "Different terminal joints touch",
        )
    for i in range(1, 5):
        lead = data[f"Terminal {i} | Insulated lead"]
        pin = data[f"Terminal {i} | Stock untrimmed pin"]
        boot = data[f"Terminal {i} | Joint and insulation envelope"]
        check(
            bool(model.base.check_objects([lead], [boot]))
            and bool(model.base.check_objects([lead], [pin])),
            "Lead fails to enter its own stocked solder termination",
        )
    owned_head = [o for o in static if o.name == model.HEAD or o.name.startswith("Read head ")]
    check(
        not model.base.check_objects(stock, static),
        "Motor invades the inherited enclosure or gears",
    )
    check(
        not model.base.check_objects([seat], [o for o in static if o not in owned_head]),
        "Floor intrusion",
    )
    expected = model.base.check_objects([seat], owned_head)
    check(
        len(expected) == 3 and all(n == model.HEAD or "M1.6 screw" in n for _, n, _ in expected),
        "Head bosses, screws and board seats",
    )
    check(not model.base.check_objects([gear], stock + [seat] + static + fast), "Pinion intrusion")
    ref_contact = model.base.check_objects([seat], stock)
    check(len(ref_contact) == 1 and "flange" in ref_contact[0][1], "Unexpected motor–floor contact")
    # Compare the updated clutch sweep with stock motor and all fasteners/harness occupying its side.
    clutch = annuli(tris(collar))
    budgets = {
        "rigid": {"radial_mm": 0.30, "axial_mm": 0.38},
        "formed_wire": {"radial_mm": 0.42, "axial_mm": 0.50},
    }
    results = {}
    for o in stock + terms + fast + [seat]:
        budget = budgets["formed_wire" if "Insulated lead" in o.name else "rigid"]
        stationary = annuli(tris(o))
        n = cylinder_gap(clutch, stationary)
        residual = cylinder_gap(clutch, stationary, budget["radial_mm"], budget["axial_mm"])
        results[o.name] = dict(nominal_mm=round(n, 4), residual_mm=round(residual, 4))
    report["clearance_budget"] = budgets
    report["collar_to_motor_and_packaging"] = results
    nmin = min(results, key=lambda key: results[key]["nominal_mm"])
    rmin = min(results, key=lambda key: results[key]["residual_mm"])
    print("GAP", nmin, results[nmin], rmin, results[rmin], flush=True)
    check(results[rmin]["residual_mm"] >= 0.4, "Rotary clearance below 0.4 mm residual")
    report["limiting_nominal"] = {"part": nmin, **results[nmin]}
    report["limiting_after_allowance"] = {"part": rmin, **results[rmin]}
    report["other_full_revolutions"] = {}

    def other_rotation(label, rotors, obstacles, dx=0):
        delta = np.array((dx, 0, 0))
        mover = np.concatenate([annuli(tris(o) - delta) for o in rotors])
        rows = []
        for o in obstacles:
            env = annuli(tris(o) - delta)
            b = budgets["formed_wire" if "Insulated lead" in o.name else "rigid"]
            nominal = cylinder_gap(mover, env, stroke=0, hollow=True)
            residual = cylinder_gap(
                mover, env, b["radial_mm"], b["axial_mm"], stroke=0, hollow=True
            )
            rows.append((residual, o.name, nominal))
        gap, name, nominal = min(rows)
        print("OTHER", label, name, round(nominal, 4), round(gap, 4), flush=True)
        report["other_full_revolutions"][label] = {
            "worst_residual_mm": round(gap, 4),
            "limiting_part": name,
            "nominal_at_limiting_part_mm": round(nominal, 4),
        }
        return gap

    rotor_gap = [
        other_rotation(
            "idler teeth and three fixed dogs",
            [data["Gear • 45T driven idler"], *fixed],
            stock + terms + [seat],
        ),
        other_rotation(
            "17T pinion, split hub and pinch screw",
            [gear, *clamp],
            [o for o in stock if "variable shaft" not in o.name] + terms + [seat],
            model.base.DX,
        ),
        other_rotation(
            "shaft encoder and 24 marks",
            [
                o
                for o in objs
                if o.name.startswith(("Sensor • encoder wheel", "Sensor • code strip"))
            ],
            stock + terms + [seat] + owned_head,
        ),
        other_rotation(
            "handwheel rim and hub",
            [o for o in objs if o.name.startswith("Handwheel •")],
            stock + terms + [seat] + owned_head,
        ),
    ]
    check(min(rotor_gap) > 0, "Integration hardware reaches a rotating member at allowed extremes")
    # Fork/retainer translation uses actual occupied mesh. The nominal samples
    # detect crossings including the shell/escutcheon, encoder board and motor.
    static_for_fork = stock + terms + [seat, gear] + fast + static + clamp
    fixed_trees = {o.name: tree(tris(o)) for o in static_for_fork}
    fork_tris = {o.name: tris(o) for o in fork}
    for z in np.linspace(0, STROKE, 49):
        for name, t in fork_tris.items():
            moved = tree(t, pose(lift=z))
            for n, ob in fixed_trees.items():
                check(not moved.overlap(ob), f"{name} touches {n} at lift {z:.3f} mm")
    # No partial phase can disengage the lower pawls until axial overlap reaches zero.
    dogs = [tree(tris(o)) for o in fixed]
    ct = tris(collar)

    def dog_hit(a, h):
        c = tree(ct, pose(a, h))
        return any(c.overlap(d) for d in dogs)

    check(not dog_hit(0, 0), "Aligned engagement obstructed")
    check(dog_hit(12, 0) and dog_hit(-12, 0), "Dog flanks fail to block both relative turns")
    for a in np.arange(0, 121, 2):
        check(not dog_hit(a, STROKE), "Released collar binds while handwheel turns")
    shaft_tree = tree(tris(shaft))
    for h in [0, STROKE / 2, STROKE]:
        check(not tree(ct, pose(0, h)).overlap(shaft_tree), "Sliding collar binds shaft")
        for angle in [-15, 15]:
            check(
                tree(ct, pose(angle, h)).overlap(shaft_tree),
                "D flat fails to transmit in both directions",
            )
    report["kinematics"] = {
        "full_stroke_mm": STROKE,
        "fork_mesh_positions": 49,
        "hand_detached_phase_samples": 61,
        "engaged_bidirectional_obstruction_deg": [-12, 12],
        "shaft_bidirectional_obstruction_deg": [-15, 15],
        "phase_aligned_for_reengagement": True,
    }
    report["gear"] = ref.clear_mesh_cycle(gear, data["Gear • 45T driven idler"])
    report["assembly_and_manual_interface"] = service_and_fits(
        data, seat, gear, clamp, fork, stock, fast, collar
    )
    report["printed_parts"] = {}
    for name, slug in model.PRINTS.items():
        fine = name in (
            model.COLLAR,
            model.FORK,
            model.PAD,
            model.base.PINION,
            "Gear • 45T driven idler",
        )
        support = name in (
            model.COLLAR,
            model.FORK,
            model.PAD,
            model.SEAT,
            model.CAP_GAUGE,
            model.base.PINION,
            model.HEAD,
        )
        report["printed_parts"][slug] = ref.slice_part(
            args.slicer,
            args.out / (slug + ".stl"),
            0.10 if fine else 0.15,
            0.25 if fine else 0.4,
            support,
        )
    (args.out / "cartridge-check.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["limiting_after_allowance"]))


if __name__ == "__main__":
    main()
