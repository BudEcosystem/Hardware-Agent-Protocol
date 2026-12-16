"""Check the saved loom against the complete case, turret, slide path and each solder joint."""

from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import ast
import re
import sys
import numpy as np
import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import layout as k  # noqa: E402 - local Blender script path


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


dry = load("loom_dry_geom", HERE.parent / "dry-workstation/verify.py")
from index_check import tree  # noqa: E402 - dry-workstation initialises this path

source = Path(bpy.data.filepath)
scene = bpy.context.scene
dev = "--development" in sys.argv
scene.frame_set(1)
parts = dry.gathered()
names = {p["name"]: p for p in parts}
harness = {
    q.name
    for q in bpy.data.collections["Objective | five detachable fork leads"].objects
}
hang = "Readhead | four faceted fork seats"
hosts = [p for p in parts if p["name"] not in harness]
circuits = [k.wire(*divmod(i, 4)) for i in range(20)]
sample = np.vstack(circuits)


def bbgap(q, lo, hi):
    return np.linalg.norm(np.maximum(0, np.maximum(lo - q, q - hi)), axis=-1)


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def static():
    hits = []
    unexpected = []
    for p in parts:
        n = p["name"]
        if n not in harness:
            continue
        for h in hosts:
            hn = h["name"]
            if np.any(p["lo"] > h["hi"] + 1e-4) or np.any(h["lo"] > p["hi"] + 1e-4):
                continue
            if not tree(p).overlap(tree(h)):
                continue
            hits.append([n, hn])
            j = re.search(r"J([1-5])", n)
            board = (
                "FR4 | depth sensor"
                if j and j[1] == "5"
                else f"FR4 | strobe {j[1]}"
                if j
                else ""
            )
            allowed = (n.startswith(("OR annulus", "OR fillet")) and hn == board) or (
                hn == hang
                and n
                in (
                    "OR restraint | readhead saddle strap",
                    "OR loom | flattened braided sleeve",
                )
            )
            if (
                n.startswith(("OR strain", "OR restraint"))
                and j
                and hn == "OR1 | acquisition base"
            ):
                allowed = True
            if (
                j
                and n.startswith("OR ferrule |")
                and hn == f"OR1 | J{j[1]} | four SPH contacts"
            ):
                allowed = True
            if not allowed:
                unexpected.append([n, hn])
    print("Unexpected static:", unexpected, flush=True)
    assert not unexpected, unexpected
    return hits


def registration():
    board_file = (
        HERE.parent / "objective-reader/endpoint/fork-board/EE-SX1320.kicad_pcb"
    )
    pads = re.findall(
        r'\(pad "([1-4])" thru_hole circle\s+\(at ([-.\d]+) ([-.\d]+)\)\s+\(size 0.78 0.78\)\s+\(drill 0.34\).*?\(net \d+ "(\w+)"\)',
        board_file.read_text(),
        re.S,
    )
    assert {int(i): (float(u), float(v), n) for i, u, v, n in pads} == {
        1: (-3.96, -1.1, "A"),
        2: (-3.96, 1.1, "K"),
        3: (3.96, 1.1, "E"),
        4: (3.96, -1.1, "C"),
    }
    miss = []
    errors = []
    for ch in range(5):
        board = names["FR4 | depth sensor" if ch == 4 else f"FR4 | strobe {ch + 1}"]
        rec = k.INTERFACE["headers"][f"J{ch + 1}"]
        for pin in range(4):
            pad, n = k.head_pad(ch, pin)
            n = k.F @ n
            # The physical bore is empty in the substrate mesh at its own axis.
            pos = k.world(pad) + 0.2 * n
            if tree(board).ray_cast(Vector(pos), Vector(-n), 1.5)[0] is not None:
                miss.append([ch + 1, pin + 1])
            w = names[f"OR wire | J{ch + 1}.{pin + 1} {k.NAMES[pin]}"]["v"].reshape(
                -1, 12, 3
            )
            tips = w.mean(1)
            errors.append(
                max(
                    np.linalg.norm(tips[0] - k.world(pad) - 0.45 * n),
                    np.linalg.norm(tips[-1] - rec["contacts"][pin]["xyz"]),
                )
            )
            assert (
                np.max(np.linalg.norm(tips - circuits[ch * 4 + pin], axis=1)) < 0.00005
            )
    assert not miss and max(errors) < 0.00005, (miss, max(errors))
    return dict(
        fork_pcb_sha256=digest(board_file),
        clear_finished_PTH_axes=20,
        seated_header_exits=20,
        max_nominal_datum_error_mm=max(errors),
    )


def moving():
    # Every rotating triangle stays below its largest vertex radius. Group complete
    # triangles into conservative axial bins, then take a distance to their 360°
    # annular envelopes. Radial minima aren't needed outside the turret.
    zs = np.arange(-80, 50, 0.25)
    radii = np.zeros(len(zs))
    rot = []
    for p in hosts:
        g = p["original"].get("objective_group", "")
        if not (
            g.startswith("barrel")
            or p["name"].startswith(
                ("4x •", "10x •", "40x •", "100x •", "Turret • split collar")
            )
        ):
            continue
        v = k.local(p["v"])
        z = v[p["f"], 2]
        r = np.linalg.norm(v[:, :2], axis=1)[p["f"]].max(1)
        for j in np.flatnonzero((zs <= z.max()) & (zs + 0.25 >= z.min())):
            use = (z.min(1) <= zs[j] + 0.25) & (z.max(1) >= zs[j])
            radii[j] = max(radii[j], r[use].max(initial=0))
        rot.append(p["name"])
    # A projected triangle attains its smallest radius on an edge or at the
    # origin if its XY projection contains it. Pair its radial lower bound
    # with its complete Z interval, conservatively allowing unrelated extrema.
    triangle_min = (np.inf, "")
    for p in parts:
        if p["name"] not in harness or p["lo"][0] > 85:
            continue
        tri = k.local(p["v"])[p["f"]]
        tri = tri[tri[:, :, 0].min(1) < 85]
        if not len(tri):
            continue
        xy = tri[:, :, :2]
        ends = np.roll(xy, -1, axis=1)
        edges = ends - xy
        norm2 = np.sum(edges * edges, axis=2)
        t = np.clip(-np.sum(xy * edges, axis=2) / np.maximum(norm2, 1e-20), 0.0, 1.0)
        rmin = np.linalg.norm(xy + t[:, :, None] * edges, axis=2).min(1)
        crosses = xy[:, :, 0] * ends[:, :, 1] - xy[:, :, 1] * ends[:, :, 0]
        contained = ((crosses >= 0).all(1) | (crosses <= 0).all(1)) & (
            np.max(abs(crosses), axis=1) > 1.0e-9
        )
        rmin[contained] = 0
        zlow = tri[:, :, 2].min(1)
        zhigh = tri[:, :, 2].max(1)
        bound = np.full(len(tri), np.inf)
        for j in np.flatnonzero(radii):
            dz = np.maximum(0, np.maximum(zs[j] - zhigh, zlow - zs[j] - 0.25))
            bound = np.minimum(bound, np.hypot(np.maximum(0, rmin - radii[j]), dz))
        triangle_min = min(triangle_min, (float(bound.min()), p["name"]))
    # Check the long leads by their sampled centres minus full wire radius and half of the longest
    # segment near the turret (<0.4 mm). Socket-side segments lie beyond X145.
    near = k.local(sample[sample[:, 0] < 45])
    R = np.linalg.norm(near[:, :2], axis=1)
    mins = []
    for j in np.flatnonzero(radii):
        dz = np.maximum(0, np.maximum(zs[j] - near[:, 2], near[:, 2] - zs[j] - 0.25))
        mins.append(np.hypot(np.maximum(0, R - radii[j]), dz).min())
    stepmax = max(
        np.linalg.norm(np.diff(p, axis=0), axis=1)[
            np.maximum(p[:-1, 0], p[1:, 0]) < 45
        ].max()
        for p in circuits
    )
    gap = min(mins) - k.WIRE_R - stepmax / 2
    print("Rotor triangles / wire bound", triangle_min, gap, flush=True)
    assert gap > 0 and triangle_min[0] > 0.06, triangle_min
    limits = []
    for p in hosts:
        if not (
            p["names"] & {dry.X, dry.LIFT, dry.GATE, dry.SLIDE, "Slide transfer Y"}
            or any(
                w in p["name"]
                for w in [
                    "Glass slide",
                    "Slide register •",
                    "Stage • translating",
                    "Clip servo •",
                ]
            )
        ):
            continue
        box, _ = dry.envelope(p)
        # Includes an extra +4mm in stage height; the loader's stage permit remains compulsory.
        if dry.SLIDE in p["names"]:
            # A selected slide can index in Z only while on its shelf at fixed
            # cassette XY. On the registered X/Y transfer path its shelf is
            # already at the common glass plane. Combining both independent
            # extremes puts a fictitious lifted slide above the stage.
            rack_delta = np.array(
                ast.literal_eval(
                    next(
                        n.value
                        for n in ast.parse(
                            (HERE.parent / "handling.py").read_text()
                        ).body
                        if isinstance(n, ast.Assign)
                        and any(getattr(t, "id", None) == "SLOT" for t in n.targets)
                    )
                )
            ) - np.asarray(bpy.data.objects[dry.SLIDE].matrix_world.translation)
            rack_lo = p["lo"] + rack_delta - [0, 0, 15.0]
            rack_hi = p["hi"] + rack_delta + [0, 0, 22.5]
            limits.append(
                (
                    float(bbgap(sample, rack_lo, rack_hi).min()) - 0.9,
                    p["name"] + " on indexed shelf",
                )
            )
            box[0, 2] += 15
            box[1, 2] -= 22.5
        box[1, 2] += 4
        limits.append((float(bbgap(sample, *box).min()) - k.WIRE_R - 0.5, p["name"]))
    assert limits and min(limits)[0] > 0, min(limits)
    return dict(
        rotating_parts=len(rot),
        rotor_360_wire_clearance_lower_bound_mm=gap,
        rotor_360_harness_triangle_clearance_lower_bound_mm=triangle_min,
        max_near_head_segment_mm=stepmax,
        moving_slide_or_loader_envelopes=len(limits),
        wire_to_loader_and_stage_bound_mm=min(limits),
    )


def follower():
    # Enclose the sprung probe through its complete radial displacement.
    q = k.local(sample[sample[:, 0] < 45])
    worst = (1e4, "")
    for p in hosts:
        if p["original"].get("objective_group") not in ("follower", "spring"):
            continue
        v = k.local(p["v"])
        lo = v.min(0) - [0, 1.65, 0]
        hi = v.max(0) + [0, 1.45, 0]
        val = bbgap(q, lo, hi).min() - 0.4 - 0.35
        if val < 0.5:
            # The whole moving part's rectangular box can be excessive near the
            # LED exits. Refine using the union of complete triangle boxes.
            tri = v[p["f"]]
            lo = tri.min(1) - [0, 1.65, 0]
            hi = tri.max(1) + [0, 1.45, 0]
            select = bbgap(q, v.min(0) - [0, 1.65, 0], v.max(0) + [0, 1.45, 0]) < 4
            val = 4.0
            for point in q[select]:
                val = min(val, bbgap(point, lo, hi).min())
            val -= 0.4 + 0.35
        worst = min(worst, (float(val), p["name"]))
    print("Follower", worst, flush=True)
    assert worst[0] > 0
    return worst


def extracted():
    candidates = [
        p
        for p in parts
        if p["hi"][0] > 144
        and p["lo"][0] < 227
        and p["hi"][2] > 183.5
        and p["lo"][2] < 215
        and p["hi"][1] > -21
        and p["lo"][1] < 38
    ]
    nearest = (999.0, "")
    count = 0
    for ch in range(5):
        plug = f"J{ch + 1}"
        moving = [
            p
            for p in candidates
            if p["original"].get("or1_part") == plug + " removable"
        ]
        if dev and not moving:
            continue
        assert len(moving) == 2
        for lift in np.linspace(0.5, 8, 16):
            for pin in range(4):
                p = k.path_join(
                    k.breakout(ch, pin, lift), k.connector_wire(ch, pin, lift)
                )
                dense = []
                for a, b in zip(p, p[1:]):
                    n = max(1, int(np.ceil(np.linalg.norm(b - a) / 0.30)))
                    dense.extend(a + np.arange(n)[:, None] * (b - a) / n)
                dense = np.array([*dense, p[-1]])
                for obj in candidates:
                    name = obj["name"]
                    group = obj["original"].get("or1_part", "")
                    if (
                        group in ("lid", "lid fix", "lid marks", plug + " removable")
                        or name == "OR1 | acquisition lid"
                    ):
                        continue
                    # Its clip, strap and open insert lift off before service.
                    if name in harness and (
                        name.startswith("OR wire")
                        or re.search(rf"J{ch + 1}(?:\.| )", name)
                    ):
                        continue
                    active = bbgap(dense, obj["lo"], obj["hi"]) < 4.0
                    if not active.any():
                        continue
                    bv = tree(obj)
                    hit = min(bv.find_nearest(Vector(q))[3] for q in dense[active])
                    low = min(hit, 4.0) - 0.4 - 0.15
                    nearest = min(nearest, (float(low), name))
                    assert low > 0, (plug, pin + 1, lift, name, low)
                count += 1
    return dict(
        checked_moving_wire_poses=count,
        service_stroke_mm=8,
        increment_mm=0.5,
        conservative_sample_to_fixed_metals_gap_mm=(
            nearest if nearest[0] != 999 else [">=3.45", "all fixed solids"]
        ),
        method="0.30 mm maximum axial subdivision, minus 0.15 mm and full jacket radius. Mated housing moves with its wire. Cut/release one strap and remove lid, lid screws and that loose saddle.",
    )


hits = static()
pads = registration()
motion = moving()
dog = follower()
service = extracted()
station = load("loom_station_sight", HERE.parents[1] / "loader/identity/fit.py")
station.col = bpy.data.collections[dry.STATION]
scene.frame_set(350)
total, clash, occluded = station.measure(
    scene, bpy.data.objects["Stage UID mark"], True
)
print("Optical camera:", total, clash, occluded, flush=True)
assert not clash and not occluded
report = dict(
    native_sha256=digest(source),
    carrier_parent_sha256=bpy.data.collections[
        "Objective | five detachable fork leads"
    ]["source_sha256"],
    native_seated_solid_instances=len(parts),
    static_intentional_host_contacts=hits,
    registration=pads,
    motion=motion,
    service=service,
    follower_wire_clearance_lower_bound_mm=dog,
    visible_seated_objects=total,
    label_camera_occluders=occluded,
)
parent = HERE.parent / "objective-carrier/review/Objective-carrier-workstation.blend"
seated = dry.gathered()


def bounds(items):
    return np.array(
        [
            np.min([q["lo"] for q in items], axis=0),
            np.max([q["hi"] for q in items], axis=0),
        ]
    )


box = bounds(seated)
if not dev or digest(parent) == report["carrier_parent_sha256"]:
    assert digest(parent) == report["carrier_parent_sha256"]
    bpy.ops.wm.open_mainfile(filepath=str(parent))
    bpy.context.scene.frame_set(350)
    donor = bounds(dry.gathered())
    assert np.max(abs(donor - box)) < 0.005, (donor, box)
    report["seated_envelope_mm"] = {
        "low_xyz": box[0].tolist(),
        "high_xyz": box[1].tolist(),
        "dimensions_xyz": (box[1] - box[0]).tolist(),
        "donor_to_loom_max_face_change_mm": float(np.max(abs(donor - box))),
    }
out = Path("/tmp/or1-loom/fit-dev.json") if dev else HERE / "review/fit.json"
out.write_text(json.dumps(report, indent=2) + "\n")
