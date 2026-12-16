"""Check the saved sibling's assembled solids, service motions and full label frustum."""

from pathlib import Path
import hashlib
import importlib.util
import json
import sys

import bpy
import numpy as np
from mathutils import Vector

HERE = Path(__file__).resolve().parent
DES = HERE.parent
READER = DES.parent / "loader/identity"
sys.path.insert(0, str(DES))
sys.path.insert(0, str(DES / "magazine-travel"))
from slide_path import hierarchy, local_mesh, driver_envelope
from index_check import box_intersects, check_sweep, tree
from gate_check import closed_cube

OUT = HERE / "review"
STATION = "Fixed slide identity station"
BRAKE = "Index brake • load-side cassette arrestor"
LIFT = "Magazine Z indexing carriage"
GATE = "Cassette • retaining comb"
SLIDE = "Specimen slide on stage"
X = "Slide transfer X"
DOG = "Brake | dog stroke in +X"
NATIVE = OUT / "Dry-workstation.blend"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def imported(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def gap(a, b):
    return float(np.linalg.norm(np.maximum(np.maximum(a[0] - b[1], b[0] - a[1]), 0)))


def gathered():
    result = []
    meshes, seen = {}, set()
    reader, brake = bpy.data.collections[STATION], bpy.data.collections[BRAKE]
    for inst in bpy.context.evaluated_depsgraph_get().object_instances:
        q = inst.object
        if q.type not in {"MESH", "CURVE", "FONT"} or q.hide_render:
            continue
        original = q.original
        if q.name.startswith("Studio") or q.name in {
            "Desk",
            "Ground",
            "Infinite ground",
        }:
            continue
        m = np.asarray(inst.matrix_world)
        key = (original.as_pointer(), m.tobytes())
        if key in seen:
            continue
        seen.add(key)
        v, f = local_mesh(q, meshes)
        if not len(f):
            continue
        w = v @ m[:3, :3].T + m[:3, 3]
        chain = tuple(hierarchy(original))
        part = dict(
            name=q.name,
            v=w,
            f=np.asarray(f),
            lo=w.min(0),
            hi=w.max(0),
            tree=None,
            chain=chain,
            names={o.name for o in chain},
            original=original,
            reader=reader in original.users_collection
            and q.name.startswith("Reader |"),
            brake=brake in original.users_collection,
            category=original.get("classification"),
        )
        result.append(part)
    return result


def envelope(p):
    ob, names = p["original"], p["names"]
    if p["category"] == "bias":
        # A helical brake spring compresses affinely about its fixed -12.4 mm end.
        drivers = {d.data_path: d.driver for d in ob.animation_data.drivers}
        assert drivers["scale"].expression == "1-u/17.9"
        assert drivers["location"].expression == "-12.4*u/17.9"
        assert all(d.variables[0].targets[0].id.name == DOG for d in drivers.values())
        end = p["v"].copy()
        end[:, 0] = end[:, 0] * (1 - 2.45 / 17.9) - 12.4 * 2.45 / 17.9
        bounds = (np.minimum(end.min(0), p["lo"]), np.maximum(end.max(0), p["hi"]))
    else:
        bounds = driver_envelope(ob, p["v"])
    a, b = (p["lo"].copy(), p["hi"].copy()) if bounds is None else bounds
    moving = bounds is not None
    for obj in p["chain"]:
        if not obj.animation_data or not obj.animation_data.action:
            continue
        for fc in obj.animation_data.action.fcurves:
            if fc.data_path != "location":
                raise ValueError((obj.name, fc.data_path))
            # Every Bezier segment lies inside its control polygon; linear
            # extensions use only their two endpoints.
            i = fc.array_index
            control = [k.co.y for k in fc.keyframe_points]
            for left, right in zip(fc.keyframe_points, list(fc.keyframe_points)[1:]):
                if left.interpolation == "BEZIER":
                    control.extend([left.handle_right.y, right.handle_left.y])
                else:
                    assert left.interpolation in ("LINEAR", "CONSTANT")
            assert obj.parent is None or np.allclose(
                np.asarray(obj.parent.matrix_world)[:3, :3], np.eye(3)
            ), obj.name
            a[i] += min(control) - fc.evaluate(1)
            b[i] += max(control) - fc.evaluate(1)
            moving = True
    if LIFT in names or SLIDE in names:
        a[2] -= 15
        b[2] += 22.5
        moving = True
    if GATE in names:
        b[2] += 3.75
        moving = True
    if DOG in names:
        b[0] += 2.45
        moving = True
    return np.array([a, b]), moving


def nearest(left, right):
    best = (float("inf"), "", "")
    for a, ba in left:
        for b, bb in right:
            best = min(best, (gap(ba, bb), a, b))
    return dict(
        clearance_lower_bound_mm=round(best[0], 5),
        member=best[1],
        neighbour=best[2],
        pairs=len(left) * len(right),
    )


def reordered(p):
    # The magazine swept-solid library works along Z. Express the withdrawal
    # axis X in that coordinate; a cyclic permutation preserves handedness.
    v = p["v"][:, [1, 2, 0]]
    return dict(name=p["name"], v=v, f=p["f"], lo=v.min(0), hi=v.max(0), tree=None)


def withdraw(scene):
    scene.frame_set(312)
    assert abs(bpy.data.objects[X].location.x + 12) < 0.0001
    parts = gathered()
    moving = [reordered(p) for p in parts if X in p["names"]]
    fixed = [reordered(p) for p in parts if X not in p["names"]]
    # Sliding bearings, belt clamps, lead screw and drive couplings share
    # dedicated qualification in xy_motion.py. They are already carried along
    # this very X interval by the review's original path.
    drivetrain = 0
    narrow = 0
    hits = []
    for p in moving:
        for q in fixed:
            if not box_intersects(p, q, -162, 0):
                continue
            if all(z["name"].startswith(("X •", "Y •")) for z in (p, q)):
                drivetrain += 1
                continue
            narrow += 1
            problem = check_sweep(p, q, -162, 0)
            if problem:
                hits.append([p["name"], q["name"], problem])
    return dict(
        frames=[312, 350],
        x_mm=[-12, -174],
        moving=len(moving),
        fixed=len(fixed),
        pairs=len(moving) * len(fixed),
        narrow=narrow,
        drivetrain_mate_candidates=drivetrain,
        intersections=hits,
    )


def service(scene):
    scene.frame_set(164)
    parts = gathered()
    carry = [
        p
        for p in parts
        if not p["brake"]
        and (LIFT in p["names"] or SLIDE in p["names"])
        and not p["name"].startswith(("Lift • ", "Register | "))
    ]
    stays = [p for p in parts if p["brake"] or p["reader"]]
    remove = []
    tested = 0
    for p in carry:
        for q in stays:
            if not box_intersects(p, q, 0.001, 12):
                continue
            tested += 1
            why = check_sweep(p, q, 0.001, 12)
            if why:
                remove.append([p["name"], q["name"], why])
    assert len(carry) > 20 and any(
        p["name"] == "Cassette | printable shell" for p in carry
    )
    tools = []
    for y in (-16.1, 15.2):
        center = np.array([-111.0, -144.0 + y, 0.0])
        tool = closed_cube(
            "M2 register driver",
            center + [-0.8, -0.8, 131.82],
            center + [0.8, 0.8, 184],
        )
        hits = [
            p["name"]
            for p in parts
            if box_intersects(tool, p, 0, 0) and tree(tool).overlap(tree(p))
        ]
        tools.append(
            dict(
                center_xy_mm=center[:2].tolist(),
                square_mm=1.6,
                height_mm=52.18,
                intersections=hits,
            )
        )
    # Withdraw the reader USB plug along the real camera axis, keeping its whole
    # mated housing envelope. Its own camera body is the intended starting mate.
    identity = json.loads((READER / "review/station-fit.json").read_text())
    direction = np.array(identity["front_mm"]) - np.array(identity["label_center_mm"])
    direction /= np.linalg.norm(direction)
    u = np.cross(direction, [0, 0, 1])
    u /= np.linalg.norm(u)
    transform = np.array([u, np.cross(direction, u), direction]).T

    def aligned(p):
        v = p["v"] @ transform
        return dict(name=p["name"], v=v, f=p["f"], lo=v.min(0), hi=v.max(0), tree=None)

    (plug,) = [
        aligned(p) for p in parts if p["name"] == "Reader | USB service envelope"
    ]
    others = [
        aligned(p)
        for p in parts
        if p["name"] not in (plug["name"], "Reader | C3CMOS04100KPA body")
    ]
    usb = []
    for p in others:
        if box_intersects(plug, p, 0, 14):
            why = check_sweep(plug, p, 0, 14)
            if why:
                usb.append([p["name"], why])
    return dict(
        cassette=dict(
            frame=164,
            selected_shelf=4,
            unbolt_register_screws=2,
            first_lift_mm=12,
            raise_after_separation_mm=0.001,
            carried=len(carry),
            new_obstacles=len(stays),
            pairs=len(carry) * len(stays),
            narrow=tested,
            intersections=remove,
            register_driver=tools,
        ),
        reader_usb=dict(
            axial_withdrawal_mm=14,
            axis_world=direction.tolist(),
            other_obstacles=len(others),
            intersections=usb,
        ),
    )


def facet_gap(part, bounds):
    # Each closed triangle lies within its own small box. Its separation from
    # the opposing body's box bounds the surface gap from below, including
    # bent looms where a single overall box is very loose.
    if "facet_boxes" not in part:
        triangles = part["v"][part["f"]]
        part["facet_boxes"] = (triangles.min(axis=1), triangles.max(axis=1))
    lo, hi = part["facet_boxes"]
    space = np.maximum(np.maximum(lo - bounds[1], bounds[0] - hi), 0)
    return float(np.linalg.norm(space, axis=1).min())


def local_equipment_clearance(parts, tile, tray):
    fitted = [p for p in parts if tile in p["original"].users_collection]
    foreign = [(p, *envelope(p)) for p in parts if p["original"] not in tray]
    best = (float("inf"), "", "")
    checked = 0
    for p in fitted:
        b = np.array([p["lo"], p["hi"]])
        for q, bq, moving in foreign:
            space = gap(b, bq)
            if not moving and space < 25:
                checked += 1
                space = max(space, facet_gap(p, bq), facet_gap(q, b))
            best = min(best, (space, p["name"], q["name"]))
    return dict(
        clearance_lower_bound_mm=round(best[0], 5),
        member=best[1],
        neighbour=best[2],
        pairs=len(fitted) * len(foreign),
        static_pairs_refined_with_facet_bounds=checked,
    )


def split_tile(parts, moving, reader_brake):
    source = DES.parent / "electronics/axis-power-loader"
    pcb = json.loads((source / "mechanical/board.json").read_text())
    proof = json.loads((source / "review/tray-fit.json").read_text())
    facts = json.loads(bpy.context.scene.collection["dry_workstation_source_hashes"])
    assert (
        facts["axis-power-loader.kicad_pcb"] == pcb["sha256"] == proof["board_sha256"]
    )
    assert facts["AX09-loader-fit.blend"] == proof["native_sha256"]
    assert (
        not proof["unexpected_contacts"]
        and not proof["plug_6mm_axial_withdrawal_obstructions"]
    )
    (board,) = [p for p in parts if p["name"] == "aux PCB"]
    (deck,) = [p for p in parts if p["name"] == "Service deck"]
    holes = []
    for ref in ("H1", "H2", "H3", "H4"):
        px, py = pcb["parts"][ref]["datum"]
        x, y = -300 + px, 160 - py
        for item, ring in ((board, 2.1), (deck, 3.1)):
            query = tree(item)
            assert query.ray_cast(Vector((x, y, 31)), Vector((0, 0, 1)), 16)[0] is None
            assert (
                query.ray_cast(Vector((x + ring, y, 31)), Vector((0, 0, 1)), 16)[0]
                is not None
            )
        holes.append([ref, round(x, 3), round(y, 3)])
    (p,) = [p for p in parts if p["name"] == "AX09 | PHR-2 two-wire plug"]
    jack_box = np.array([p["lo"], p["hi"] + [0, 0, 6]])
    tile = bpy.data.collections["AX09 • separately supplied pod"]
    members = [
        (p["name"], np.array([p["lo"], p["hi"]]))
        for p in parts
        if tile in p["original"].users_collection
    ]
    assert len(members) > 40
    tray = set(bpy.data.collections["Loader tray • bench assembly"].all_objects)
    outside = local_equipment_clearance(parts, tile, tray)
    jack = nearest([(p["name"], jack_box)], reader_brake)
    mov = nearest(members, moving)
    assert (
        min(
            outside["clearance_lower_bound_mm"],
            jack["clearance_lower_bound_mm"],
            mov["clearance_lower_bound_mm"],
        )
        > 0
    ), (outside, jack, mov)
    return dict(
        source_native_sha256=facts["AX09-loader-fit.blend"],
        pcb_sha256=pcb["sha256"],
        registered_board_mm=[76, 36],
        installed_mount_hole_xy_mm=holes,
        j3_pin1_world_mm=proof["J3_pin1_global_mm"],
        j3_pull_mm=6,
        j3_pull_to_reader_brake=jack,
        tile_and_new_wiring_against_other_equipment=outside,
        tile_against_swept_motion=mov,
        source_fit_sha256=digest(source / "review/tray-fit.json"),
    )


def prove():
    bpy.ops.wm.open_mainfile(filepath=str(NATIVE))
    scene = bpy.context.scene
    assert scene.name == "Dry workstation"
    scene.frame_set(1)
    assert tuple(bpy.data.objects["Service hub origin"].location) == (298, -32, 0)
    data = gathered()
    new_reader = []
    new_brake = []
    motion = []
    index_members = []
    total = []
    for p in data:
        b, moves = envelope(p)
        total.append(b)
        if p["reader"]:
            new_reader.append((p["name"], b))
        if p["brake"]:
            new_brake.append((p["name"], b))
        if LIFT in p["names"] or GATE in p["names"] or p["brake"]:
            index_members.append((p["name"], b))
        if moves:
            motion.append((p["name"], b + np.array([[-0.1] * 3, [0.1] * 3])))
    assert len(new_reader) == 25 and len(new_brake) > 50 and len(motion) > 150
    cross = nearest(new_reader, new_brake)
    travel = nearest(new_reader, motion)
    assert (
        cross["clearance_lower_bound_mm"] > 0 and travel["clearance_lower_bound_mm"] > 0
    ), (cross, travel)
    # Check axial service-plug pulls using the complete mated plug body.
    ports = json.loads((DES / "loader-tray/review/interfaces.json").read_text())[
        "ports"
    ]
    pulls = {}
    for name, port in ports.items():
        (p,) = [p for p in data if p["name"] == name]
        distance = 12 if port["axis"][2] else 8
        v = np.asarray(port["axis"]) * distance
        b = np.array([p["lo"] + np.minimum(v, 0), p["hi"] + np.maximum(v, 0)])
        pulls[name] = dict(
            travel_mm=distance, **nearest([(name, b)], new_brake + new_reader)
        )
    assert all(v["clearance_lower_bound_mm"] > 0 for v in pulls.values())
    print("MOTION", cross, travel, flush=True)
    tile = split_tile(data, motion, new_reader + new_brake)
    print("TILE", tile, flush=True)
    access = service(scene)
    print("SERVICE", access, flush=True)
    withdrawal = withdraw(scene)
    print("WITHDRAW", withdrawal, flush=True)
    scene.frame_set(350)
    assert np.allclose(bpy.data.objects[SLIDE].matrix_world.translation, (0, -32, 156))
    assert abs(bpy.data.objects[X].location.x + 174) < 0.001
    # Reuse the original reader's full convex-aperture method, this time on
    # every renderable object in the combined workstation's actual depsgraph.
    readerfit = imported("reader_station_geometry", READER / "fit.py")
    readerfit.col = bpy.data.collections[STATION]
    count, static, occluded = readerfit.measure(
        scene, bpy.data.objects["Stage UID mark"], True
    )
    # The axis-aligned superset is intentionally a little larger than the
    # tilted 3 mm square pupil and the paper. Test all six rack heights and
    # intermediate positions without relying on a single illustrative frame.
    pupil = np.asarray(readerfit.FRONT)
    center = np.asarray(readerfit.TARGET)
    half_side = 29 * readerfit.MM / 2
    vertices = [
        pupil - 1.5 * np.sqrt(2),
        pupil + 1.5 * np.sqrt(2),
        center - [half_side, half_side, 0],
        center + [half_side, half_side, 0.03],
    ]
    cone_box = np.array([np.min(vertices, axis=0), np.max(vertices, axis=0)])
    index_sight = nearest([("Enclosing label frustum", cone_box)], index_members)
    assert index_sight["clearance_lower_bound_mm"] > 0
    print("SIGHT", count, static, occluded, flush=True)
    report = dict(
        schema="triact.dry-workstation-fit/1",
        model_sha256=digest(NATIVE),
        source_sha256=json.loads(scene.collection["dry_workstation_source_hashes"]),
        installed_hub_datum_mm=[298, -32, 0],
        full_motion_equipment_bounds_mm=[
            np.min(total, axis=(0,))[0].round(5).tolist(),
            np.max(total, axis=(0,))[1].round(5).tolist(),
        ],
        frame_range=[1, 350],
        shelf_offsets_mm=[22.5, 15, 7.5, 0, -7.5, -15],
        motion_margin_mm=0.1,
        index_stroke_mm=[-15, 22.5],
        comb_stroke_mm=3.75,
        dog_stroke_mm=2.45,
        reader_against_brake=cross,
        reader_against_motion=travel,
        split_ax09_card=tile,
        plug_access=pulls,
        service_access=access,
        acquisition_withdrawal=withdrawal,
        stage_reader=dict(
            frame=350,
            host_members=count,
            clashes=static,
            occluders=occluded,
            aperture_to_index_and_brake_across_all_shelves=index_sight,
            entrance_pupil_mm=3,
            code_with_quiet_zone_mm=29 * 25.4 / 600 * 10,
        ),
    )
    assert not static and not occluded and not withdrawal["intersections"]
    assert (
        not access["cassette"]["intersections"]
        and not access["reader_usb"]["intersections"]
    )
    assert all(not t["intersections"] for t in access["cassette"]["register_driver"])

    report["pass"] = True
    (OUT / "composite-fit.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    prove()
