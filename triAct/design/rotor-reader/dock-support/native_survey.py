"""Read the frozen native assembly, measure actual mesh datums, and test the temporary gauge."""

from pathlib import Path
import hashlib
import importlib.util
import json
import sys

import bpy
import numpy as np

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parent / "compact"))
spec = importlib.util.spec_from_file_location(
    "rack_geometry", P.parent / "compact/verify.py"
)
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)
source = P.parent / "compact/docked/Compact-docked-workstation.blend"
expected = "a28b8ed6c9afd7738d3928cd62032bd2aa502df5e48feca874a70ba0336ac42c"
center = np.array([-89.30, 19.57, 160.675])
parts = np.load(P / "cad/tool.npz")


def gather(scene):
    cache = {}
    records = []
    for i in bpy.context.evaluated_depsgraph_get().object_instances:
        ob = i.object
        if ob.type not in ("MESH", "FONT", "CURVE") or ob.hide_render:
            continue
        mat = np.array(i.matrix_world)
        bb = np.asarray(ob.bound_box) @ mat[:3, :3].T + mat[:3, 3]
        if (bb.min(0) > [85, 200, 250]).any() or (bb.max(0) < [-300, -170, 110]).any():
            continue
        v, f = native.local_mesh(ob, cache)
        if not len(f):
            continue
        r = native.record(ob.original.name, v @ mat[:3, :3].T + mat[:3, 3], f)
        r.group = ob.original.get("dock_group")
        records.append(r)
    return records


def transformed(n, v, f, a):
    ang = np.radians(a)
    c = np.cos(ang)
    s = np.sin(ang)
    mat = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
    return native.record(n, v @ mat.T + center, f)


def bounds(n, lo, hi, a):
    b = native.box(n, np.array(lo), np.array(hi))
    return transformed(n, b.v, b.f, a)


def hardpoints(scene):
    sc = scene
    names = (
        "Mechanical stage • monolithic plate",
        "Stage saddle • left",
        "Stage Y carriage",
        "Stage X vernier",
        "Slide register • short edge",
        "Slide register • long edge",
        "Stage holder • guide pedestal",
        "Stage register • support land",
        "Clip servo • bolted mounting foot",
        "Dock | FD09 load-spreading XY receiver clevis",
    )
    sc.frame_set(350)
    obs = {o.name: o for o in gather(sc) if o.name in names}
    assert set(obs) == set(names)
    report = {}
    poses = {}
    for f in (350, 1830, 1930):
        sc.frame_set(f)
        g = bpy.context.evaluated_depsgraph_get()
        poses[f] = {
            n: np.asarray(bpy.data.objects[n].evaluated_get(g).matrix_world)[:3, 3]
            for n in names
        }
    for n in names:
        v = obs[n]
        diff = {
            str(f): (poses[f][n] - poses[350][n]).round(5).tolist()
            for f in (1830, 1930)
        }
        report[n] = dict(
            neutral_bounds_mm=[v.lo.round(4).tolist(), v.hi.round(4).tolist()],
            delta_world_mm=diff,
        )
    assert np.allclose(
        np.subtract(poses[1930]["Stage X vernier"], poses[350]["Stage X vernier"]),
        [6.3, 0.23, 0],
    )
    assert np.allclose(
        np.subtract(poses[1930]["Stage Y carriage"], poses[350]["Stage Y carriage"]),
        [0, 0.23, 0],
    )
    rail = obs["Stage X vernier"]
    plate = obs["Mechanical stage • monolithic plate"]
    y = obs["Stage Y carriage"]
    return dict(
        candidates=report,
        vernier_to_y_member_minimum_axis_gap_y_mm=float(y.lo[1] - rail.hi[1]),
        vernier_to_fixed_plate_minimum_axis_gap_z_mm=float(rail.lo[2] - plate.hi[2]),
    )


def run():
    assert hashlib.sha256(source.read_bytes()).hexdigest() == expected
    sc = native.donor_verifier.open_stage(source)
    points = hardpoints(sc)
    sc.frame_set(350)
    obs = gather(sc)
    omitted = {"stationary", "driver", "traveler", "contact"}
    host = [r for r in obs if r.group not in omitted]
    names = ("SG01-fork", "SG02-ground-pin", "M2-washer", "M2x4-screw")
    cases = {}
    for a in (0, -45, -90, -135, 45):
        station = [transformed(n, parts[n + "v"], parts[n + "f"], a) for n in names]
        # Conservative extruded AABBs for straight placement/removal; the pin is withdrawn first.
        # Sweep fork from local -X. Slide the two ears around the same parked FD10 boss.
        insertion = []
        for z in (-6.6, 3.6):
            insertion.append(
                bounds("ear insertion", [-46, -4.8, z], [4.8, 4.8, z + 3], a)
            )
        insertion.append(
            bounds("back web insertion", [-46, -4.8, -3.6], [-12, 4.8, 3.6], a)
        )
        # Pin and thread retention remove to opposite sides without urging the receiver axially.
        # Include the real circular shank; a bounding square would hit a known-clear round bore.
        vec = parts["SG02-ground-pinv"]
        faces = parts["SG02-ground-pinf"]
        shank = vec.copy()
        shank[shank[:, 2] > 6.59, 2] += 20.0
        pin = transformed("downward pin installation", shank, faces, a)
        # Includes an extra 20mm above the widest cap; the incoming pin nose stays inside the bore.
        cap = bounds("pin cap approach", [-3.26, -3.26, 6.61], [3.26, 3.26, 28.2], a)
        # Tool and spare washer travel only below the boss.
        tool = bounds("2mm hex tool approach", [-2.8, -2.8, -33], [2.8, 2.8, -6.74], a)
        gauge = bounds(
            "extension gauge Ø5 by 65 mm surrogate",
            [-86, -2.5, -2.5],
            [-21.01, 2.5, 2.5],
            a,
        )
        sites = {}
        for label, objects in [
            ("seated", station),
            ("fork_insertion", insertion),
            ("pin_and_washer", [pin, cap, tool]),
            ("external_shaft_approach", [gauge]),
        ]:
            sites[label] = sorted(
                {(i.name, k.name) for i in objects for k in host if native.hits(i, k)}
            )
        # Intentionally perturb an inserted mandrel 0.06mm and require bush contact.
        shifted = native.record(
            "misregistered mandrel", station[1].v + [0.060, 0, 0], station[1].f
        )
        bush = next(r for r in host if r.name.startswith("Dock | FD10"))
        assert native.hits(shifted, bush)
        fixed = [r for r in obs if r.group in omitted]
        withhead = {r.name for i in [pin, cap] for r in fixed if native.hits(i, r)}
        if a in (0, -45, -90, 45):
            assert not any(sites.values()), (a, sites)
            assert withhead, "Fixed-head removal must be validated"
        else:
            assert a == -135 and any("FD09" in name for _, name in sites["seated"])
        cases[str(a)] = dict(
            service_crossings=sites,
            misregistered_pin_contact=True,
            original_head_blocks_pin_access=sorted(withhead),
        )
    doc = dict(
        donor_sha256=expected,
        service_frame=350,
        journal_midplane_world_mm=center.tolist(),
        hardpoints=points,
        gauge_orientations_degrees=cases,
        scope="Temporary diagnostic use with stationary dock head removed, immobilized empty instrument and existing field wiring. Gauge removed before optical operation, stage scan or loader transfer.",
    )
    (P / "review/host.json").write_text(json.dumps(doc, indent=2) + "\n")
    for k, v in cases.items():
        print(k, v)


if __name__ == "__main__":
    run()
