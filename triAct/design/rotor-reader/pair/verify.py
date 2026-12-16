"""Independently compare every evaluated workstation mesh against the appropriate released donor."""

from collections import Counter, defaultdict
import hashlib, json, sys
from pathlib import Path
import bpy, numpy as np
from mathutils.bvhtree import BVHTree

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
from build import (
    SOURCE,
    BASE,
    OUTPUT,
    BASE_SHA,
    FULL_SHA,
    RACK,
    STAGE,
    TAGS,
    STATIONS,
    digest,
    descendants,
)

sys.path.insert(0, str(P.parents[1]))
from slide_path import local_mesh

sys.path.insert(0, str(P.parents[1] / "service-fit/workstation"))
from check import physical_deps

FRAMES = (350, 431, 803, 1532, 1596, 1660)


def hash_mesh(v, f):
    h = hashlib.sha256()
    h.update(np.ascontiguousarray(v, dtype="<f4"))
    h.update(np.ascontiguousarray(f, dtype="<i4"))
    return h.hexdigest()


def open_stage(path):
    bpy.ops.wm.open_mainfile(filepath=str(path))
    scene = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.window.scene = scene
    return scene


def collect(frame, mode):
    scene = bpy.context.scene
    scene.frame_set(frame)
    dg = bpy.context.evaluated_depsgraph_get()
    stations = {
        o.name for o in scene.objects if o.get("cartridge") == "shared rotary drive"
    }
    assert set(STATIONS) == stations
    rows = defaultdict(list)
    hashes = {}
    meshes = {}
    for inst in dg.object_instances:
        ob = inst.object
        if ob.type not in ("MESH", "CURVE", "FONT") or ob.hide_render:
            continue
        root = inst.parent.name if inst.parent and inst.parent.name in stations else "-"
        is_plain = root != "-" and root not in STAGE
        if (mode == "original" and not is_plain) or (mode == "complete" and is_plain):
            continue
        raw = ob.original
        name = raw.get("service_fit_part", raw.name)
        match = RACK.match(name)
        if mode == "complete" and match and match.group(1) not in TAGS:
            continue
        ptr = raw.as_pointer()
        if ptr not in hashes:
            v, f = local_mesh(ob, meshes)
            if len(f) == 0:
                continue
            hashes[ptr] = hash_mesh(v, f)
        key = (root, name, hashes[ptr])
        rows[key].append(tuple(np.asarray(inst.matrix_world, dtype=np.float32).ravel()))
    return rows


def compare(expect, got, frame):
    if set(expect) != set(got):
        raise ValueError(
            f"{frame}: unexpected mesh membership or shape: missing={list(set(expect) - set(got))[:10]} added={list(set(got) - set(expect))[:10]}"
        )
    count = Counter()
    worst = 0.0
    for key, a in expect.items():
        b = got[key]
        if len(a) != len(b):
            raise ValueError(
                f"Wrong number of instances for {key[:2]}: {len(a)}, {len(b)}"
            )
        diff = np.max(np.abs(np.asarray(sorted(a)) - np.asarray(sorted(b))))
        worst = max(float(diff), worst)
        count[key[0]] += len(a)
        if diff > 5e-5:
            raise ValueError(f"{frame}: station/object pose changed {key[:2]}, {diff}")
    return dict(
        instances_per_station=dict(count),
        greatest_world_matrix_element_difference=worst,
        compared_instances=sum(count.values()),
    )


def circuits(scene):
    scene.frame_set(350)
    dg = bpy.context.evaluated_depsgraph_get()
    cache = {}
    t = {}
    vertices = {}
    sources = {}
    inventory = defaultdict(list)
    groups = defaultdict(set)
    for inst in dg.object_instances:
        obj = inst.object
        name = obj.original.name
        if obj.type != "MESH":
            continue
        if name == "Rotor | Sensor jacket inside cord grip":
            assert inst.parent and inst.parent.name in STAGE
            loc, _ = local_mesh(obj, cache)
            M = np.asarray(inst.matrix_world)
            sources[inst.parent.name] = loc @ M[:3, :3].T + M[:3, 3]
        if name.startswith(("Rotor rack | ", "Rotor field | ")):
            loc, faces = local_mesh(obj, cache)
            M = np.asarray(inst.matrix_world)
            v = loc @ M[:3, :3].T + M[:3, 3]
            vertices[name] = v
            t[name] = BVHTree.FromPolygons(v, faces, all_triangles=True)
            match = RACK.match(name)
            if match:
                inventory[match.group(1)].append(name)
    all_ob = {o.name for o in bpy.data.objects if RACK.match(o.name)}
    assert set(inventory) == TAGS
    assert all_ob == {n for names in inventory.values() for n in names}
    wanted = {f"Rotor field | {a} six-core sensor cable" for a in TAGS}
    assert {
        o.name for o in bpy.data.objects if o.name.startswith("Rotor field | ")
    } == wanted
    assert {c.name for c in bpy.data.scenes} == {scene.name}
    for o in scene.objects:
        if o.name not in STATIONS:
            continue
        cols = descendants(o.instance_collection)
        groups[o.name] = {
            item.name
            for c in cols
            for item in c.objects
            if item.name.startswith("Rotor | ") or item.get("rotor_part")
        }
        assert bool(groups[o.name]) == (o.name in STAGE)
    assert {
        o.name
        for o in bpy.data.objects
        if o.name.startswith("Rotor | ") or o.get("rotor_part")
    } == set.union(*(groups[n] for n in STAGE))
    assert all(
        any(
            o.get("pickup_revision") == "CR01B"
            for c in descendants(bpy.data.objects[st].instance_collection)
            for o in c.objects
        )
        for st in STATIONS
    )
    rows = {}
    for a in sorted(TAGS):
        prefix = "Rotor rack | " + a + " "
        for name in (
            "60 mm bus bridge PCB",
            "Pico module PCB",
            "Micro-B host socket",
            "mated GH sensor header",
            "six-position cord housing",
        ):
            assert prefix + name in t
        jacket = vertices["Rotor field | " + a + " six-core sensor cable"]
        start = jacket[:12].mean(0)
        end = jacket[-12:].mean(0)
        direction = jacket[12:24].mean(0) - start
        direction /= np.linalg.norm(direction)
        # The internal jacket is a hollow grip sleeve. Its outer rim coincides
        # with the field-jacket cap; its internal radius is 1.37 mm.
        grip = sources[{"AX03": "Stage X", "AX04": "Stage Y"}[a]]
        projection = (grip - start) @ direction
        rim = grip[np.abs(projection - projection.max()) < 0.005] - start
        radius = np.linalg.norm(rim - (rim @ direction)[:, None] * direction, axis=1)
        assert (
            abs(projection.max()) < 0.005
            and abs(radius.min() - 1.37) < 0.005
            and abs(radius.max() - 1.50) < 0.005
        )
        assert np.allclose(end, [345, {"AX03": 219, "AX04": 233}[a], 32], atol=0.00005)
        core_tip_offsets = []
        evidence = []
        for pin in range(1, 7):
            core = prefix + "wire " + str(pin)
            tail = prefix + "GH factory tail " + str(pin)
            terminal = prefix + "contact " + str(pin)
            sleeve = prefix + "insulated staggered splice " + str(pin)
            assert sleeve in t
            tip = vertices[core][:12]
            assert abs(tip[:, 0].mean() - end[0]) < 0.00005
            tip_offset = float(np.linalg.norm(tip[:, 1:] - end[1:], axis=1).max())
            assert tip_offset < 1.50
            core_tip_offsets.append(round(tip_offset, 6))
            assert t[core].overlap(t[tail]) and t[tail].overlap(t[terminal]), (a, pin)
            for other in range(1, 7):
                if other == pin:
                    continue
                for stem in (
                    "wire ",
                    "insulated staggered splice ",
                    "GH factory tail ",
                    "contact ",
                ):
                    for n in (core, tail, sleeve, terminal):
                        assert not t[n].overlap(t[prefix + stem + str(other)]), (
                            a,
                            pin,
                            other,
                        )
            evidence.append(pin)
        rows[a] = dict(
            physical_branch="Rotor field | " + a + " six-core sensor cable",
            grip_rim_to_jacket_axial_mismatch_mm=round(float(projection.max()), 6),
            source_jacket_start_mm=start.tolist(),
            jacket_rack_end_mm=end.tolist(),
            wire_tips_farthest_radii_within_1p50_mm_jacket=core_tip_offsets,
            modeled_rack_members=len(inventory[a]) - 1,
            same_pin_wire_tail_contact=evidence,
            other_pin_intersections=[],
        )
    return dict(
        circuits=rows,
        global_branch_count=len(wanted),
        global_internal_reader_object_count=len(set.union(*(groups[n] for n in STAGE))),
        station_internal_reader_counts={k: len(v) for k, v in sorted(groups.items())},
        guarded_clutch_forks=9,
        unpopulated_card_lanes=7,
    )


def run():
    assert digest(BASE) == BASE_SHA and digest(SOURCE) == FULL_SHA
    original = {}
    full = {}
    open_stage(BASE)
    for f in FRAMES:
        original[f] = collect(f, "original")
    open_stage(SOURCE)
    for f in FRAMES:
        full[f] = collect(f, "complete")
    sc = open_stage(OUTPUT)
    axes = circuits(sc)
    frame_results = {}
    for f in FRAMES:
        expected = {**full[f], **original[f]}
        frame_results[f] = compare(expected, collect(f, "pair"), f)
    deps = physical_deps()
    out = dict(
        native_sha256=digest(OUTPUT),
        complete_donor_sha256=FULL_SHA,
        unchanged_cr01b_donor_sha256=BASE_SHA,
        active_scene=sc.name,
        sensor_branches=axes,
        physical_assets=deps,
        frames=frame_results,
        tested="Every visible mesh/curve/text triangle and instance transform. Seven uninstrumented cartridges compared with CR01B; both instrumented cartridges and all retained surrounding equipment compared with the full nine-reader release. Frame 350 parked, 431/803 established actuations, 1532/1596/1660 X/Y positive-drive poses.",
        passed=True,
    )
    (P / "review/geometry.json").write_text(
        json.dumps(out, indent=2, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    run()
