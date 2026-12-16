"""Read the saved assembly, including native R4 meshes, swept linear contact and gear clearance."""

from pathlib import Path
import hashlib, json, math, sys
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "magazine-travel"))
import index_check as ix


def require(ok, message):
    if not ok:
        raise ValueError(message)


def mesh(obj):
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    m = ev.to_mesh()
    m.calc_loop_triangles()
    v = np.asarray([p.co[:] for p in m.vertices])
    f = np.asarray([tuple(t.vertices) for t in m.loop_triangles])
    transform = np.array(ev.matrix_world)
    ev.to_mesh_clear()
    if not len(f):
        return None
    points = v @ transform[:3, :3].T + transform[:3, 3]
    return dict(
        n=obj.name,
        role=obj["mechanism"],
        v=points,
        f=f,
        lo=points.min(0),
        hi=points.max(0),
        tree=None,
    )


def shifted(p, vec):
    v = p["v"] + vec
    return dict(n=p["n"], v=v, f=p["f"], lo=v.min(0), hi=v.max(0), tree=None)


def as_z(p):
    v = p["v"][:, [1, 2, 0]]
    return dict(n=p["n"], v=v, f=p["f"], lo=v.min(0), hi=v.max(0), tree=None)


def section(p):
    # Triangular facets intersect y=8 in line segments in XZ, removing only duplicate zero-length segments.
    result = []
    for tri in p["v"][p["f"]]:
        if np.min(tri[:, 1]) >= 8 or np.max(tri[:, 1]) <= 8:
            continue
        pair = []
        for a, b in zip(tri, np.roll(tri, -1, axis=0)):
            if (a[1] < 8) != (b[1] < 8):
                hit = a + (b - a) * (8 - a[1]) / (b[1] - a[1])
                pair.append(hit[[0, 2]])
        if len(pair) == 2 and np.linalg.norm(pair[0] - pair[1]) > 1e-8:
            result.append(pair)
    return np.asarray(result)


def boundaries(a, b):
    def cross(a, b):
        return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]

    A, E = a[:, 0, None], a[:, 1, None] - a[:, 0, None]
    B, F = b[None, :, 0], b[None, :, 1] - b[None, :, 0]
    w = B - A
    den = cross(E, F)
    with np.errstate(divide="ignore", invalid="ignore"):
        t = cross(w, F) / den
        h = cross(w, E) / den
    if np.any((t >= 0) & (t <= 1) & (h >= 0) & (h <= 1)):
        return 0.0

    def nearest(D, edge):
        q = np.clip((D * edge).sum(-1) / (edge * edge).sum(-1), 0, 1)
        return float(np.sqrt(((D - q[..., None] * edge) ** 2).sum(-1).min()))

    return min(nearest(w, E), nearest(w + F, E), nearest(-w, F), nearest(-w + E, F))


def gear_sweep(rack, gear):
    ss = section(rack)
    gg = section(gear)
    c = np.array([174, 43.5])
    pitch = math.pi * 1.25
    # Edge distance on the entire 60 mm translation. A conservative relative
    # surface-speed bound covers positions between samples: 1 + tip-radius / pitch-radius.
    step = 0.04
    min_gap = math.inf
    loaded_gap = 0.0
    for u in np.linspace(0, 60.6, round(60.6 / step) + 1):
        angle = u / 12.5
        q = (gg - c) @ np.array(
            [[math.cos(angle), math.sin(angle)], [-math.sin(angle), math.cos(angle)]]
        ) + c
        q = q[np.min(q[:, :, 1], axis=1) < 33.5]
        r = ss + [u, 0]
        r = r[
            (np.min(r[:, :, 0], 1) < 188)
            & (np.max(r[:, :, 0], 1) > 160)
            & (np.max(r[:, :, 1], 1) > 27)
        ]
        min_gap = min(min_gap, boundaries(q, r))
        for sign in (-1, 1):
            loaded_gap = max(loaded_gap, boundaries(q, r + [sign * 0.10, 0]))
    bound = min_gap - (1 + 13.75 / 12.5) * step / 2
    require(bound > 0, ("Gear/rack contact away from flank load", min_gap, bound))
    # Contact is essential; a 0.25 mm lost-motion shift at the same angle forces a flank collision.
    q = gg[np.min(gg[:, :, 1], axis=1) < 33.5]
    for sign in (-1, 1):
        r = ss + [sign * 0.25, 0]
        r = r[
            (np.min(r[:, :, 0], 1) < 188)
            & (np.max(r[:, :, 0], 1) > 160)
            & (np.max(r[:, :, 1], 1) > 27)
        ]
        require(boundaries(q, r) == 0.0, ("Missing positive flank", sign))
    require(loaded_gap < 0.005, ("Loaded flank failed to seat", loaded_gap))
    return dict(
        loaded_flank_max_sampled_gap_mm=loaded_gap,
        section_y_mm=8,
        samples=round(60.6 / step) + 1,
        step_mm=step,
        sampled_min_flank_surface_gap_mm=min_gap,
        continuous_lower_bound_mm=bound,
        forced_flank_collision_at_offsets_mm=[-0.25, 0.25],
        pitch_mm=pitch,
    )


def finger(parts, start, end, radius, skip):
    # Half-step deduction gives a conservative bound for the entire probe path.
    delta = np.array(end) - start
    count = math.ceil(np.linalg.norm(delta) / 0.5)
    centers = np.asarray(start) + np.linspace(0, 1, count + 1)[:, None] * delta
    least = 1e5
    near = None
    for p in parts:
        if skip(p):
            continue
        lo = np.maximum.reduce(
            [p["lo"] - centers.max(0), centers.min(0) - p["hi"], np.zeros(3)]
        )
        if np.linalg.norm(lo) >= least:
            continue
        if cylinder := p.get("spinning_cylinder"):
            cx, cz, radius_envelope, y0, y1 = cylinder
            radial = np.maximum(
                0, np.hypot(centers[:, 0] - cx, centers[:, 2] - cz) - radius_envelope
            )
            axial = np.maximum.reduce(
                (centers[:, 1] - y1, y0 - centers[:, 1], np.zeros(len(centers)))
            )
            candidate = float(np.hypot(radial, axial).min())
        else:
            candidate = min(ix.tree(p).find_nearest(Vector(c))[3] for c in centers)
        if candidate < least:
            least, near = candidate, p["n"]
    result = least - radius - np.linalg.norm(delta) / count / 2
    require(result > 0, ("Finger/tool approach blocked", near, result))
    return dict(
        start_mm=list(start),
        end_mm=list(end),
        probe_radius_mm=radius,
        lower_bound_mm=result,
        nearest_other_surface=near,
    )


def main():
    scene = bpy.context.scene
    scene.frame_set(1)
    # Read the mechanical mid-clearance datum independently of loaded reversal offsets.
    scene.objects["Drive · pinion axis"].rotation_euler.y = 0
    scene.objects["Native motor axis"].rotation_euler.y = 0
    scene.objects["Selector · captured rod"].location.x = 0
    bpy.context.view_layer.update()
    parts = [
        p
        for obj in scene.objects
        if obj.type in {"MESH", "FONT", "CURVE"}
        and obj.get("mechanism")
        and (p := mesh(obj))
    ]
    names = {p["n"]: p for p in parts}
    base = HERE.parent / "review/TriAct.blend"
    require(
        scene["reference_sha256"] == hashlib.sha256(base.read_bytes()).hexdigest(),
        "Base R4 source changed",
    )
    with bpy.data.libraries.load(str(base), link=True) as (_, lib):
        lib.collections = ["Installed • shared drive core", "Cup.Small"]
    parent_matrix = np.array(
        ((0, -1, 0, 174), (0, 0, 1, 33), (-1, 0, 0, 43.5), (0, 0, 0, 1))
    )
    reference = {o.name: o for col in lib.collections for o in col.all_objects}
    copies = [o for o in scene.objects if o.get("original_part")]
    require(len(copies) == len(reference), "Incomplete R4 drive core and small cup")
    for obj in copies:
        original = reference[obj["original_part"]]
        require(
            np.allclose(
                np.array(obj.matrix_world),
                parent_matrix @ np.array(original.matrix_basis),
                atol=3e-5,
            ),
            ("Native pod placement", obj.name),
        )
        if obj.type == "MESH":
            va = np.array([v.co[:] for v in obj.data.vertices])
            vb = np.array([v.co[:] for v in original.data.vertices])
            require(
                np.array_equal(va, vb)
                and len(obj.data.polygons) == len(original.data.polygons),
                ("Changed pod mesh", obj.name),
            )
    slide = [p for p in parts if p["role"] in ("selector", "slider")]
    fixed = [p for p in parts if p["role"] not in ("selector", "slider", "rotor")]
    checks = 0
    hits = []
    permitted = []
    for p in slide:
        q1 = as_z(p)
        # Sliding jaw and captured rod may also be set along the +/-3.5 mm fork slot.
        adjustable = p["role"] == "selector" or p["n"] in (
            "Lift-off selector fork",
            "Captive cross-bolt",
            "M2 cross-bolt nut",
        )
        start, end = (-3.5, 64.1) if adjustable else (0, 60.6)
        for q in fixed:
            q2 = as_z(q)
            if not ix.box_intersects(q1, q2, start, end):
                continue
            if p["n"].startswith("Selector shank") and q["n"].startswith(
                "Tube housing"
            ):
                permitted.append([p["n"], q["n"]])
                continue
            checks += 1
            if ix.check_sweep(q1, q2, start, end):
                hits.append((p["n"], q["n"]))
    require(not hits, ("Continuous translating assembly contacts", hits))
    fork = names["Lift-off selector fork"]
    knob = names["Selector knob · 8.6 x 10 fixture"]
    require(not ix.tree(fork).overlap(ix.tree(knob)), "Nominal knob clashes with fork")
    for u in (-0.4, 0.4):
        shifted_knob = shifted(knob, [u, 0, 0])
        require(
            ix.tree(fork).overlap(ix.tree(shifted_knob)),
            ("Missing push or pull face", u),
        )
    # Check both bore edge and end capture against every length/diameter/lateral
    # extreme. Source meshes come from the saved assembly; only the gauge is resized.
    retain = names["Captive cross-bolt"]
    shank = names["Selector shank · external projection fixture"]
    checked = 0
    for length in (9.8, 10.2):
        for diameter in (8.0, 8.8):
            for lateral in (-0.15, 0.15):
                for vertical in (-0.15, 0.15):
                    pts = (knob["v"] - [103, -18, 25.5]) * [
                        length / 10,
                        diameter / 8.6,
                        diameter / 8.6,
                    ] + [103, -18 + lateral, 25.5 + vertical]
                    q = dict(
                        n="corner knob",
                        v=pts,
                        f=knob["f"],
                        lo=pts.min(0),
                        hi=pts.max(0),
                        tree=None,
                    )
                    for obst in (fork, retain):
                        require(
                            not ix.tree(obst).overlap(ix.tree(q)),
                            (
                                "Knob fit corner",
                                length,
                                diameter,
                                lateral,
                                vertical,
                                obst["n"],
                            ),
                        )
                    for sign in (-1, 1):
                        require(
                            ix.tree(fork).overlap(
                                ix.tree(
                                    shifted(
                                        q, [sign * ((10.6 - length) / 2 + 0.025), 0, 0]
                                    )
                                )
                            ),
                            "Absent bidirectional capture",
                        )
                    sp = (shank["v"] - [0, -18, 25.5]) * [1, 6 / 5.8, 6 / 5.8] + [
                        0,
                        -18 + lateral,
                        25.5 + vertical,
                    ]
                    sp[:, 0] += (10 - length) / 2
                    shaft_gauge = dict(
                        n="shaft gauge",
                        v=sp,
                        f=shank["f"],
                        lo=sp.min(0),
                        hi=sp.max(0),
                        tree=None,
                    )
                    require(
                        not ix.tree(fork).overlap(ix.tree(shaft_gauge)),
                        "Rod rubs on pull fork",
                    )
                    checked += 1
    for shift in (-3.5, 0, 3.5):
        for x in (99.2, 106.8):
            for angle in np.linspace(0, 2 * np.pi, 33):
                origin = Vector(
                    (
                        x + 0.98 * np.cos(angle) - shift,
                        -8.7 + 0.98 * np.sin(angle),
                        27.7,
                    )
                )
                require(
                    ix.tree(fork).ray_cast(origin, Vector((0, 0, 1)), 4.8)[2] is None,
                    "Fixing cannot pass through slot",
                )
    tooth_backing = names["Replaceable acetal rack support"]
    pad_top = tooth_backing["hi"][2]
    rr = names["Rack carriage and guide bushings"]
    top_hit = ix.tree(rr).ray_cast(Vector((174, 8, 24)), Vector((0, 0, 1)), 5)[0]
    require(
        top_hit is not None and 0.14 < top_hit.z - pad_top < 0.18,
        "Improper local rack support",
    )
    # The tube is held against the right pads. Smaller tube widths advance the two
    # left captive screw-and-pad pairs into the same clamp, with a threaded purchase.
    fixture_fit = {}
    for w in (170.0, 175.0):
        advance = 175.0 - w
        for y in (9, 34):
            insert = names["Jaw threaded insert " + str(y)]
            screw = names["Jaw clamp screw " + str(y)]
            pad = names["Left swivel shoe " + str(y)]
            require(
                abs(pad["hi"][0] + advance - (87.5 - w)) < 1e-5,
                "Pressure shoe misses narrower tube",
            )
            engagement = min(insert["hi"][0], screw["hi"][0] + advance) - max(
                insert["lo"][0], screw["lo"][0] + advance
            )
            require(engagement >= 10.4, "Insufficient clamp engagement")
            require(
                -100.5 - (-109.5 + advance) >= 3.9, "Clamp screw head bottoms first"
            )
        fixture_fit[str(w)] = dict(
            advance_mm=advance, thread_overlap_mm=round(float(engagement), 3)
        )
    gear = names["20T module 1.25 pinion"]
    rack = names["Rack carriage and guide bushings"]
    flanks = gear_sweep(rack, gear)
    angles = {}
    movements = [
        (1, 0, -0.1, 0.3),
        (2, 0, 0.1, 0.3),
        (3, 0.6, 0.7, 0.3),
        (35, 30.6, 30.7, 30.3),
        (46, 30.6, 30.7, 30.3),
        (79, 60.6, 60.7, 60.3),
        (90, 60.6, 60.7, 60.3),
        (91, 60.6, 60.5, 60.3),
        (92, 60, 59.9, 60.3),
        (156, 0, -0.1, 0.3),
    ]
    for f, x, rolling, rod in movements:
        scene.frame_set(f)
        rack_obj = scene.objects["Linear drive · travel datum"]
        pin = scene.objects["Drive · pinion axis"]
        require(
            abs(rack_obj.location.x - x) < 1e-4
            and abs(pin.rotation_euler.y + rolling / 12.5) < 1e-4,
            "Bad keyed drive pose",
        )
        require(
            abs(scene.objects["Selector · captured rod"].location.x - rod) < 1e-4,
            "Wrong axial take-up or selector pose",
        )
        require(
            abs(
                scene.objects["Native motor axis"].rotation_euler.y
                - rolling / 12.5 * 45 / 17
            )
            < 1e-4,
            "Motor reduction",
        )
        angles[str(f)] = dict(
            rack_mm=x,
            selector_mm=rod - 0.3,
            output_deg=math.degrees(pin.rotation_euler.y),
        )
    scene.frame_set(1)
    # All native static/new hardware surfaces are included except the specified contact targets.
    # Moving selector and rack get a swept axis-aligned enclosure so access holds at EVERY detent.
    handparts = [p for p in parts if p["role"] not in ("slider", "selector")]
    for i, p in enumerate(handparts):
        if p["role"] in ("rotor", "shared_output", "shared_motor"):
            cx, cz = (174.0, 59.0) if p["role"] == "shared_motor" else (174.0, 43.5)
            radius = np.hypot(p["v"][:, 0] - cx, p["v"][:, 2] - cz).max()
            handparts[i] = dict(
                p,
                lo=np.array([cx - radius, p["lo"][1], cz - radius]),
                hi=np.array([cx + radius, p["hi"][1], cz + radius]),
                spinning_cylinder=(cx, cz, radius, p["lo"][1], p["hi"][1]),
            )
    for p in slide:
        # Hand probe paths are away from every moving part; prove via axis-aligned box gap.
        # Use the circumscribed solid box, including the intervening motion.
        lo = p["lo"] + [-3.5, 0, 0]
        hi = p["hi"] + [64.1, 0, 0]
        v = np.array(
            [
                [x, y, z]
                for x in (lo[0], hi[0])
                for y in (lo[1], hi[1])
                for z in (lo[2], hi[2])
            ]
        )
        fs = np.array(
            [
                [0, 1, 3],
                [0, 3, 2],
                [4, 6, 7],
                [4, 7, 5],
                [0, 4, 5],
                [0, 5, 1],
                [2, 3, 7],
                [2, 7, 6],
                [0, 2, 6],
                [0, 6, 4],
                [1, 5, 7],
                [1, 7, 3],
            ]
        )
        handparts.append(
            dict(n=p["n"] + " swept enclosure", v=v, f=fs, lo=lo, hi=hi, tree=None)
        )
    fingers = {
        "wheel": finger(
            handparts,
            (174, 128, 61.5),
            (174, 93, 61.5),
            7.5,
            lambda p: "Handwheel" in p["n"],
        ),
        "clutch": finger(
            handparts,
            (174, 64.3, -24),
            (174, 64.3, 8.25),
            7.5,
            lambda p: "clutch selector" in p["n"] or "tactile ridge" in p["n"],
        ),
    }
    fingers["oculars"] = finger(
        handparts,
        (38, -170, 98),
        (38, -130, 88),
        15,
        lambda p: p["role"] == "host" if "role" in p else False,
    )
    for key, targets in (
        ("wheel", ["Handwheel"]),
        ("clutch", ["tactile ridge", "clutch selector"]),
    ):
        pos = Vector(fingers[key]["end_mm"])
        gap = min(
            ix.tree(p).find_nearest(pos)[3]
            for p in parts
            if any(t in p["n"] for t in targets)
        )
        require(
            gap <= fingers[key]["probe_radius_mm"] + 0.03,
            ("Probe missed target", key, gap),
        )
        fingers[key]["target_surface_distance_at_end_mm"] = gap
    # With the R4 stay in the real attachment position, audit original mounting interface.
    stud = names["R4 | Stay • M4 clamping stud"]
    require(
        np.allclose((stud["lo"] + stud["hi"]) / 2, [220, 34, 43.5], atol=0.02),
        "M4 stay does not enter insert",
    )
    mounted_contacts = []
    for p in parts:
        if p["role"] not in ("fixed", "rotor"):
            continue
        for q in parts:
            if q["role"] not in (
                "host",
                "shared_static",
                "shared_output",
                "shared_motor",
            ):
                continue
            if np.any(p["hi"] < q["lo"] - 0.001) or np.any(p["lo"] > q["hi"] + 0.001):
                continue
            if ix.tree(p).overlap(ix.tree(q)):
                pair = p["n"], q["n"]
                clamped = q["n"].startswith("Tube housing") and p["n"].startswith(
                    ("Right bonded", "Left swivel", "Rear register")
                )
                stay = q["n"] == "R4 | Stay • compliant shoe" and p["n"] in (
                    "Right reaction jaw and bearing frame",
                    "Stay threaded M4 insert",
                )
                require(clamped or stay, ("Unplanned fixed mounting contact", pair))
                mounted_contacts.append(pair)
    frames = names["Tube housing · drawing-datum envelope"]
    require(
        np.allclose(frames["hi"] - frames["lo"], [175, 104.1, 47.9], atol=0.001),
        "Vendor head datum",
    )
    fit = dict(
        schema="triact.push-pull/1",
        pass_all=True,
        study_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
        source_sha256=scene["reference_sha256"],
        unchanged_native_pod_parts=len(copies),
        cad_units="mm",
        poses=angles,
        translation_sweep=dict(
            moving_parts=len(slide),
            fixed_parts=len(fixed),
            candidate_mesh_pairs=checks,
            explicit_host_interface=permitted,
            other_intrusions=hits,
        ),
        flank_check=flanks,
        hand_access=fingers,
        neutral_mount_interface_contacts=mounted_contacts,
        fixed_clamp_width_gauges_mm=fixture_fit,
        rack_wear_pad_gap_mm=round(float(top_hit.z - pad_top), 4),
        knob_capture=dict(
            nominal_axial_end_play_mm=0.60,
            knob_diameter_range_mm=[8.0, 8.8],
            knob_length_range_mm=[9.8, 10.2],
            max_shank_diameter_mm=6.0,
            perpendicular_misalignment_each_axis_mm=0.15,
            corner_gauges_checked=checked,
            fork_reach_adjustment_mm=[-3.5, 3.5],
            opposing_flank_witnesses_mm=[-0.4, 0.4],
        ),
        limits="External commissioning fixture. Optical detents, friction, contact load, stiffness, real stand geometry, fit and stopping remain unmeasured.",
    )
    (HERE / "review/fit.json").write_text(json.dumps(fit, indent=2) + "\n")
    print("PASSED", flanks, fingers)


if __name__ == "__main__":
    main()
