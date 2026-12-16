"""Read the saved fit variant, check swept mechanisms and optionally slice its two STLs."""

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
import tempfile
from pathlib import Path
import bpy
import numpy as np
from mathutils import Vector
from mathutils.geometry import intersect_ray_tri

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build import (
    MOTOR,
    SEAT,
    PINION,
    FRONT,
    GEAR_HIGH,
    DX,
    xy,
    rect,
    cyl,
    check_objects,
    geometry,
)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def triangle_witness(av, af, bv, bf, pairs):
    for x, y in pairs:
        aa = [Vector(v) for v in av[af[x]]]
        bb = [Vector(v) for v in bv[bf[y]]]
        for src, dst in ((aa, bb), (bb, aa)):
            for k in range(3):
                start = src[k]
                edge = src[(k + 1) % 3] - start
                if edge.length < 1e-6:
                    continue
                hit = intersect_ray_tri(*dst, edge.normalized(), start, True)
                if hit is not None and (hit - start).length <= edge.length + 0.0001:
                    return [round(float(v), 3) for v in hit]
    raise ValueError("No cross-triangle witness located")


def circle_distance(triangles):
    # Smallest radial distance on the XY projection of triangles. A Z subset
    # may overestimate the swept part's reach, so keep every triangle that
    # touches the entire axial interval instead of clipping its edge geometry.
    starts = triangles[:, :, :2]
    ends = np.roll(starts, -1, axis=1)
    delta = ends - starts
    t = np.clip(
        -np.sum(starts * delta, axis=2) / np.maximum(np.sum(delta**2, axis=2), 1e-18),
        0,
        1,
    )
    # Origin inside a projected triangle is also an extremum.
    cross = starts[:, :, 0] * ends[:, :, 1] - starts[:, :, 1] * ends[:, :, 0]
    if np.any((cross.min(1) > 1e-10) | (cross.max(1) < -1e-10)):
        return 0.0
    return float(np.linalg.norm(starts + t[:, :, None] * delta, axis=2).min())


def pivot_profile(o, cx):
    # R4 spur() emits ordered innermost/outermost paired perimeter rings.
    # Preserve its radial edges where two successive vertices share polar angle.
    v = np.array([o.matrix_world @ pt.co for pt in o.data.vertices])
    n = len(v) // 4
    p = v[n : 2 * n, :2] - np.array([cx, 0])
    check(
        np.min(np.linalg.norm(p, axis=1)) > 3.50 and len(v) == n * 4,
        "Unrecognized gear mesh topology",
    )
    keep = np.linalg.norm(np.roll(p, 1, axis=0) - p, axis=1) > 1e-7
    return p[keep]


def rotate(p, a):
    return p @ np.array([[math.cos(a), math.sin(a)], [-math.sin(a), math.cos(a)]])


def nearest(p, q):
    # Distance between vertex and edge for each pair of closed XY outlines.
    d = np.roll(q, -1, axis=0) - q
    v = p[:, None, :] - q[None, :, :]
    t = np.clip(np.sum(v * d, axis=2) / np.sum(d**2, axis=1), 0, 1)
    return float(np.linalg.norm(v - t[:, :, None] * d, axis=2).min())


def clear_mesh_cycle(pin, wheel):
    p = pivot_profile(pin, DX)
    w = pivot_profile(wheel, 0)
    vals = []
    intervals = 96
    for a in np.linspace(0, math.tau / 17, intervals + 1):
        pp = rotate(p, a) + [DX, 0]
        ww = rotate(w, -a * 17 / 45)
        vals.append(min(nearest(pp, ww), nearest(ww, pp)))
        # Crossing control using CCW segment orientation tests, as closest
        # vertex-to-edge distance alone would miss crossing edges.
        # Restrict candidates to the overlapping X range for both outlines.
        p2 = np.roll(pp, -1, axis=0)
        w2 = np.roll(ww, -1, axis=0)
        ip = np.maximum(pp[:, 0], p2[:, 0]) >= ww[:, 0].min()
        iw = np.minimum(ww[:, 0], w2[:, 0]) <= pp[:, 0].max()
        A = pp[ip, None, :]
        B = p2[ip, None, :]
        C = ww[None, iw, :]
        D = w2[None, iw, :]

        def side(a, b, c):
            u = b - a
            v = c - a
            return u[:, :, 0] * v[:, :, 1] - u[:, :, 1] * v[:, :, 0]

        check(
            not np.any(
                (side(A, B, C) * side(A, B, D) < 0)
                & (side(C, D, A) * side(C, D, B) < 0)
            ),
            f"gear edges cross at {math.degrees(a):.3f} degrees",
        )
    return dict(
        sampled_phases=intervals + 1,
        minimum_sampled_xy_flank_gap_mm=round(min(vals), 5),
        maximum_sampled_nearest_xy_flank_gap_mm=round(max(vals), 5),
        positive_axial_overlap_mm=round(GEAR_HIGH - 26, 5),
        face_width_mm=2.8,
    )


def slice_part(engine, path, layer, nozzle, support):
    info = subprocess.check_output([engine, "--info", str(path)], text=True)
    m = dict(line.split(" = ", 1) for line in info.splitlines() if " = " in line)
    check(
        m["manifold"].strip() == "yes"
        and int(m["number_of_parts"]) == 1
        and float(m["volume"]) > 0,
        "STL mesh quality " + path.name,
    )
    with tempfile.TemporaryDirectory() as temp:
        gcode = Path(temp) / "slice.gcode"
        cmd = [
            engine,
            "--export-gcode",
            "--no-binary-gcode",
            "--layer-height",
            str(layer),
            "--first-layer-height",
            str(layer),
            "--nozzle-diameter",
            str(nozzle),
            "--perimeters",
            "3",
            "--skirts",
            "0",
            "--fill-pattern",
            "rectilinear",
            "--fill-density",
            "100%",
        ]
        if support:
            cmd += ["--support-material"]
        subprocess.run(
            cmd + ["--output", str(gcode), str(path)],
            stdout=subprocess.DEVNULL,
            check=True,
        )
        raw = gcode.read_text()
    layers = raw.split(";LAYER_CHANGE\n")[1:]
    check(
        layers
        and all(
            re.search(r"^G1 .*\b[XY]-?\d.*\bE[\d.]+", layer, re.M) for layer in layers
        ),
        "Empty extrusion layer",
    )
    return dict(
        mesh="one manifold",
        slicer=raw.splitlines()[0].split(" on ")[0],
        nozzle_mm=nozzle,
        layer_mm=layer,
        support=support,
        layers=len(layers),
        volume_mm3=round(float(m["volume"]), 2),
        stl_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--slicer")
    p.add_argument("--out", required=True, type=Path)
    opts = p.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    out = opts.out
    obs = list(bpy.data.collections["Pod"].all_objects)
    objs = bpy.data.objects
    fixture = objs[SEAT]
    gear = objs[PINION]
    motor = [o for o in objs if o.name.startswith(MOTOR)]
    wires = [o for o in objs if o.name.startswith("Proposed lead")]
    fast = [o for o in objs if o.name.startswith(("Motor mounting", "Floor mounting"))]
    # Fixed approved obstacles, including shell, active shaft/gear and connector,
    # plus all original body/fixture stay members. No visibility exclusions.
    check(
        not check_objects(motor + [fixture] + wires, obs),
        "Unexpected intrusion against R4 host",
    )
    checks = check_objects(wires, motor + [fixture, gear] + fast)
    check(
        len(checks) == 4
        and all(a[-1] == b[-1] and "terminal" in b for a, b, *_ in checks),
        "Lead touches outside its own terminal",
    )
    for i, w in enumerate(wires):
        check(
            not check_objects([w], wires[i + 1 :]),
            "Lead insulation crosses neighboring wire",
        )
    seat_mates = check_objects([fixture], motor + [gear])
    check(
        len(seat_mates) == 1 and "flange" in seat_mates[0][1],
        "Unexpected stock/print contact",
    )
    check(
        not check_objects([gear], list(obs) + fast + motor + [fixture]),
        "Unintended pinion contact",
    )
    fast_motor = check_objects(fast, motor)
    check(
        len(fast_motor) == 2
        and all("socket head" in a and "flange" in b for a, b, *_ in fast_motor),
        "Motor flange clamping interface",
    )
    fast_host = check_objects(fast, obs)
    check(
        len(fast_host) == 4
        and all(
            ("spacer" in a and "service bezel" in b)
            or ("shank" in a and "rear service screw" in b)
            for a, b, *_ in fast_host
        ),
        "Floor mounting contact outside two rear screws and bezel",
    )
    fast_seat = check_objects([fixture], fast)
    check(
        len(fast_seat) == 6
        and all("nut" in b or "spacer" in b for a, b, *_ in fast_seat),
        "Seat fastener contact",
    )
    # A disk of radius 6.65 encloses all rotating and lifting collar features.
    # The positive-X fork is separately bounded by sweeping actual retained
    # fork and stem occupied geometry over their 2.35 mm axial travel.
    moved = [
        o
        for o in obs
        if o.name.startswith(
            ("Clutch • sliding", "Clutch • selector groove", "Clutch • lifting")
        )
    ]
    lo = min(geometry(o)[0][:, 2].min() for o in moved)
    hi = max(geometry(o)[0][:, 2].max() for o in moved) + 2.35
    r = max(np.linalg.norm(geometry(o)[0][:, :2], axis=1).max() for o in moved)
    minrad = 100
    closest = None
    for o in motor + wires + [fixture] + fast:
        v, f, _ = geometry(o)
        tri = v[np.array(f)]
        live = tri[(tri[:, :, 2].max(1) >= lo) & (tri[:, :, 2].min(1) <= hi)]
        if len(live):
            d = circle_distance(live) - r
            if d < minrad:
                minrad, closest = d, o.name
    check(minrad > 0.02, "Collar swept cylinder invades integration envelope")
    fork = [
        o
        for o in obs
        if o.name.startswith(("Release • shifter fork", "Release • fork stem"))
    ]
    fork_samples = 25
    for h in np.linspace(0, 2.35, fork_samples):
        clones = []
        for o in fork:
            e = o.copy()
            bpy.context.scene.collection.objects.link(e)
            e.location.z += h
            clones.append(e)
        bpy.context.view_layer.update()
        check(
            not check_objects(wires + motor + [fixture] + fast, clones),
            "Moving fork intrusion",
        )
        for e in clones:
            bpy.data.objects.remove(e, do_unlink=True)
    # Positive control: full-length unmodified stock terminals strike an actual
    # lifting flange. Include mesh intersection points, not triangle centroids.
    lifting = next(o for o in moved if o.name.startswith("Clutch • lifting"))
    clone = lifting.copy()
    bpy.context.scene.collection.objects.link(clone)
    clone.location.z += 0.8
    hypothetical = [
        rect(
            f"Full-length terminal {i + 1}",
            u - 0.21,
            u + 0.21,
            7.4,
            9.5,
            FRONT + 5.25,
            FRONT + 5.67,
        )
        for i, u in enumerate((-3, -1, 1, 3))
    ]
    bpy.context.view_layer.update()
    bv, bf, bt = geometry(clone)
    bf = np.array(bf)
    witnesses = []
    for o in hypothetical:
        av, af, at = geometry(o)
        hits = at.overlap(bt)
        if hits:
            witnesses.append(
                {
                    "terminal": o.name,
                    "xyz_mm": triangle_witness(av, np.array(af), bv, bf, hits),
                }
            )
    check(witnesses, "Stock terminal clash positive control failed")
    for e in [*hypothetical, clone]:
        bpy.data.objects.remove(e, do_unlink=True)
    # Driver access is evaluated before and after enclosing the subassembly.
    gauges = [
        cyl(f"Ø3 tool {i}", *xy(u, 0), 1.5, FRONT + 2.81, 52)
        for i, u in enumerate((-10, 10))
    ]
    bpy.context.view_layer.update()
    blocks = check_objects(gauges, obs)
    check(blocks, "Closed housing driver obstruction should be visible")
    removable = (
        "Housing • warm",
        "Housing • dial",
        "Handwheel •",
        "Cradle • upper bearing spoke",
    )
    retained = [o for o in obs if not o.name.startswith(removable)]
    check(
        not check_objects(gauges, retained + motor + wires + [fixture]),
        "Cannot reach screw in open assembly",
    )
    for g in gauges:
        bpy.data.objects.remove(g, do_unlink=True)
    mesh = clear_mesh_cycle(gear, objs["Gear • 45T driven idler"])
    report = dict(
        r4_reference_sha256=bpy.context.scene["r4_sha256"],
        variant_blend_sha256=hashlib.sha256(
            Path(bpy.data.filepath).read_bytes()
        ).hexdigest(),
        fixed_retained_parts=len(obs),
        bracket_to_stock_contact="two ears and front face rest on upper seat (common mating plane)",
        stroke_mm=2.35,
        rotating_collar_and_shoulder_enclosing_radius_mm=round(float(r), 4),
        minimum_conservative_collar_sweep_gap_mm=round(minrad, 4),
        nearest_to_collar=closest,
        fork_axial_samples=fork_samples,
        unmodified_2mm_tail_clash_at_0_8mm_lift=witnesses,
        formed_terminal_max_projection_from_barrel_mm=0.85,
        wire_OD_mm=0.47,
        proposed_gear=mesh,
        tool_access_closed=sorted({b for _, b, *_ in blocks}),
        tool_access_open="clear with handwheel, shell, dial and upper bearing spider removed",
        printed_parts={},
    )
    if opts.slicer:
        for name, layer, nozzle, support in [
            ("motor-seat.stl", 0.15, 0.4, True),
            ("17T-pinion-fit-coupon.stl", 0.10, 0.25, False),
        ]:
            report["printed_parts"][name] = slice_part(
                opts.slicer, out / name, layer, nozzle, support
            )
    (out / "fit-check.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
