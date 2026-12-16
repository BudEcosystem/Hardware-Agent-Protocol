"""Ray-scan actual cut-vane triangles and spring depth from the saved assembly."""

import bpy, hashlib, json, math, sys
from pathlib import Path
from mathutils import Vector, Matrix
from mathutils.bvhtree import BVHTree
from bpy_extras.object_utils import world_to_camera_view

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
from layout import *

s = bpy.context.scene
A = Vector((0, -0.42, 0.9075)).normalized()
T = Vector((1, 0, 0))
D = A.cross(T)
C = Vector((0, -14, 218))
B = Matrix((T, D, A)).transposed().to_4x4()
B.translation = C
inv = B.inverted()


def tree(o):
    m = o.data
    return BVHTree.FromPolygons(
        [inv @ o.matrix_world @ v.co for v in m.vertices],
        [list(f.vertices) for f in m.polygons],
    )


vanes = {n: tree(bpy.data.objects[n + " | encoded 0.8mm steel vane"]) for n in OPEN}
cams = {n: tree(bpy.data.objects[n + " | registered lower cam"]) for n in OPEN}
dog = tree(bpy.data.objects["Follower | depth aperture flag"])


def rotate(x, y, ang):
    c = math.cos(ang)
    s = math.sin(ang)
    return (c * x - s * y, s * x + c * y)


# All channels read under the actual one-at-a-time emitter challenge.
# Include the angular bundle admitted by both physical emitter and detector stops.
# Mid-sheet footprint is the weighted mean of the opposing aperture projections.
# (Specification: 1.4×1.4 emitter, 0.3×1 detector, gap 2mm).
# The outer angular bundle is reported separately. The decision aperture below
# corresponds to the explicitly added 0.30 × 1.0 mm field stops at both slot faces.
pts = [(u, v) for u in (-0.15, 0, 0.15) for v in (-0.50, -0.25, 0, 0.25, 0.50)]
rays = [[(x, y) for u, v in pts for x, y in [offset(phi, u, RAD + v)]] for phi in BEAMS]


def signal(angle, absent=None, stepoffset=0.0, test_rays=None, depth_pts=None):
    # Nose ray uses physical exterior of one of the actual stamped sides.
    a = math.radians(-angle)
    near = min(PHASE, key=lambda n: abs((angle + PHASE[n] + 180) % 360 - 180))
    active = vanes.get(near) if near != absent else None
    depth = FREE
    if active:
        dx, dy = rotate(0, 1, a)
        # The 1.44-wide tapered nose has 0.85 radial setback at each shoulder.
        # Solve the enabling contact over the width, including the central point.
        for j in range(-8, 9):
            u = 0.72 * j / 8
            x, y = rotate(u, -45, a)
            hit = cams[near].ray_cast((x, y, -22.8), (dx, dy, 0), 9.0)
            if hit[0] is not None:
                depth = max(depth, 45 - hit[3] - abs(j / 8) * 0.85)
    depth += stepoffset
    bits = []
    for beam in test_rays or rays:
        light = 0
        for px, py in beam:
            x, y = rotate(px, py, a)
            light += all(
                tr.ray_cast((x, y, PLANE + 1), (0, 0, -1), 2.0)[0] is None
                for nn, tr in vanes.items()
                if nn != absent
            )
        bits.append(1 if light == len(beam) else (0 if light == 0 else -1))
    # Depth flag is moving radially outwards with the actual steel slide.
    dd = depth - SEATED
    light = 0
    for u, v in depth_pts or pts:
        light += (
            dog.ray_cast((-1.0, -54.0 + u + dd, -18.8 + v), (1, 0, 0), 2.0)[0] is None
        )
    bits.append(1 if light == len(depth_pts or pts) else (0 if light == 0 else -1))
    valid = bits[3:] == [1, 1] and bits[:3].count(1) == 1 and -1 not in bits
    return (("4x", "10x", "40x")[bits[:3].index(1)] if valid else None), bits, depth


def main():
    good = {n: [] for n in OPEN}
    invalid = 0
    false = []
    stroke = []
    for i in range(7200):
        phase = i * 0.05
        tag, bits, h = signal(phase)
        stroke.append(h)
        if tag:
            error = (phase + PHASE[tag] + 180) % 360 - 180
            if abs(error) > 1:
                false.append([phase, tag, bits, h])
            good[tag].append(round(error, 4))
        else:
            invalid += 1
    missing = {
        n: [i for i in range(-480, 481) if signal(-PHASE[n] + i * 0.05, n)[0]]
        for n in OPEN
    }
    samples = {}
    fault = {}
    for n, ang in PHASE.items():
        samples[n] = [
            {
                "offset_deg": e,
                "reported": v[0],
                "optical_state": v[1],
                "probe_radius_mm": round(v[2], 4),
            }
            for e in (-2, -0.5, -0.3, -0.1, 0, 0.1, 0.3, 0.5, 2)
            for v in [signal(-ang + e)]
        ]
        if n in OPEN:
            fault[n] = {
                str(e): signal(-ang, stepoffset=e)[0]
                for e in (-1.4, -0.65, -0.3, 0, 0.3, 0.65, 1.65)
            }
    s.render.resolution_x, s.render.resolution_y, s.render.resolution_percentage = (
        2688,
        1536,
        100,
    )
    cam = bpy.data.objects["Camera | Slide label"]
    camera = {}
    for n, ang in PHASE.items():
        obj = bpy.data.objects[n + " • magnification code"]
        m = obj.matrix_world
        rot = (
            Matrix.Translation(C)
            @ Matrix.Rotation(math.radians(-ang), 4, A)
            @ Matrix.Translation(-C)
        )
        uv = [world_to_camera_view(s, cam, rot @ m @ v.co) for v in obj.data.vertices]
        camera[n] = {
            "min_normalized_y": min(q.y for q in uv),
            "max_normalized_y": max(q.y for q in uv),
            "pixels_above_top_min": (min(q.y for q in uv) - 1) * 1536,
        }
    # Treat any partly lit bit as either state, and widen the optical bundle
    # by registration, mask placement and half a sweep interval. This stress
    # test is stricter than the electrical decoder which rejects gray readings.
    import itertools

    wide = [
        [
            (x, y)
            for u in (-0.30, -0.15, 0, 0.15, 0.30)
            for v in (-0.64, 0, 0.64)
            for x, y in [offset(phi, u, RAD + v)]
        ]
        for phi in BEAMS
    ]
    dwide = [(u, v) for u in (-0.26, -0.13, 0, 0.13, 0.26) for v in (-0.56, 0, 0.56)]
    worst = {n: [] for n in OPEN}
    bad = []
    for i in range(7200):
        ph = i * 0.05
        _, bits, _ = signal(ph, test_rays=wide, depth_pts=dwide)
        if bits[3] == 0 or bits[4] == 0:
            continue
        for n, jj in OPEN.items():
            if bits[jj] == 0 or any(bits[k] == 1 for k in range(3) if k != jj):
                continue
            err = (ph + PHASE[n] + 180) % 360 - 180
            worst[n].append(abs(err))
            if abs(err) > 1.5:
                bad.append([ph, n, bits])
    force = [0.049 * (15.875 - (69.85 - (56.35 + h - SEATED))) for h in stroke]
    tau = [
        abs((v - stroke[i - 1]) / math.radians(0.05)) * max(force[i], force[i - 1])
        for i, v in enumerate(stroke)
    ]
    j = {
        "spring": {
            "part": "CB0050C 09 E",
            "tip_radius_range_mm": [min(stroke), max(stroke)],
            "force_range_N": [min(force), max(force)],
            "peak_ideal_cam_torque_N_mm": max(tau),
            "peak_phase_deg": 0.05 * tau.index(max(tau)),
            "friction_and_native_torque_excluded": True,
        },
        "wide_bound_deg": {n: max(v) for n, v in worst.items()},
        "wide_unknown_bit_false_station": bad,
        "blend_sha256": hashlib.sha256(
            Path(bpy.data.filepath).read_bytes()
        ).hexdigest(),
        "rays_per_beam": len(pts),
        "sweep_deg": 0.05,
        "poses": 7200,
        "rejected": invalid,
        "accepted_window_deg": {
            n: [min(x), max(x)] if x else [] for n, x in good.items()
        },
        "false_identity": false[:12],
        "false_identity_count": len(false),
        "missing_accepted_count": {k: len(v) for k, v in missing.items()},
        "samples": samples,
        "depth_offset_faults": fault,
        "fixed_label_camera": camera,
        "pass": not bad
        and not false
        and not any(missing.values())
        and all(signal(-a)[0] == (n if n in OPEN else None) for n, a in PHASE.items()),
    }
    (
        (Path(sys.argv[sys.argv.index("--") + 1]) if "--" in sys.argv else P / "review")
        / "optical-sweep.json"
    ).write_text(json.dumps(j, indent=2) + "\n")
    print(
        "OPTICS",
        j["accepted_window_deg"],
        j["false_identity"],
        j["missing_accepted_count"],
        j["pass"],
    )
    if not j["pass"]:
        raise AssertionError(j["false_identity"])


main()
