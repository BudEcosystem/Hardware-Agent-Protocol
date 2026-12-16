"""Audit the coupled mounted transmissions against one another and the complete native installation."""

import argparse
from collections import Counter
import hashlib
import importlib.util
from itertools import product
import json
from pathlib import Path
import sys

import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
DONOR = HERE.parent / "service-fit/workstation/review/Low-play-workstation.blend"
SOURCE_SHA = "3e69ef27b3c9818fdbbb6e72e043ee4ac7dbea959a39ec32e94a562188f65a50"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


w = load("combined_native_geometry", HERE.parent / "service-fit/workstation/check.py")
iris = load("combined_iris_generator", HERE / "iris/build.py")
beam = load("combined_beam_generator", HERE / "beam/patch.py")
condenser = load("combined_condenser_generator", HERE / "condenser/apply.py")
LIFTED = {
    "Condenser carrier",
    "Abbe condenser",
    "Condenser top lens",
    "Condenser • removable carrier arm",
}
KNOB = {"Condenser height • 16 mm grip", "Condenser • pinion shaft"}
LOOMS = {"Focus • fine • loom branch", "Nosepiece index • loom branch"}


def SHA(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def physical_groups():
    families = {}
    for collection, label in (
        (iris.COL, "iris"),
        (beam.COL, "beam"),
        ("Link | condenser bridge on gearbox yoke", "condenser"),
    ):
        if collection in bpy.data.collections:
            families.update(
                {o.name: label for o in bpy.data.collections[collection].objects}
            )
    families.update(
        {name: "iris" for name in ("Aperture lever tip", "Aperture iris lever")}
    )
    families.update(
        {name: "beam" for name in ("Phototube beam selector", "Selector grip")}
    )
    families.update({name: "loom" for name in LOOMS})
    families.update({name: "lift" for name in LIFTED})
    families.update({name: "condenser" for name in KNOB})
    return families


def grouping(p, families):
    return (
        ("pod/" + p.instance_root) if p.instance_root else families.get(p.name, "host")
    )


def part_id(p):
    return (p.instance_root or "Stand") + " / " + p.name


def pair(a, b):
    return tuple(sorted((a, b)))


class Screen:
    """Cache only exact local mesh and full world-transform combinations across poses."""

    def __init__(self):
        self.cache = {}
        self.exact = 0

    def contacts(self, parts, families):
        groups = np.array([grouping(p, families) for p in parts])
        lo = np.asarray([p.low for p in parts])
        hi = np.asarray([p.high for p in parts])
        labels = [part_id(p) for p in parts]
        keys = [(p.local, p.matrix.astype("<f8").tobytes()) for p in parts]
        actual = set()
        counts = Counter()
        for i, a in enumerate(parts):
            g = groups[i]
            if g == "host":
                continue
            broad = (
                (lo <= a.high + 0.00002).all(1)
                & (hi >= a.low - 0.00002).all(1)
                & (groups != g)
            )
            for j in np.flatnonzero(broad):
                h = groups[j]
                if j < i and h != "host":
                    continue
                counts[" / ".join(sorted((str(g), str(h))))] += 1
                cache_key = pair(keys[i], keys[j])
                if cache_key not in self.cache:
                    self.cache[cache_key] = w.solid_hit(a, parts[j])
                    self.exact += 1
                if self.cache[cache_key]:
                    actual.add(pair(labels[i], labels[j]))
        return actual, dict(sorted(counts.items()))


def seats():
    out = {}

    def add(a, b, label):
        out[pair(a, b)] = label

    def ext(a, b, label):
        add("Stand / " + a, "Stand / " + b, label)

    for name in (
        "Condenser collar front half",
        "Condenser collar with guided termination",
    ):
        ext(
            "Iris drive | " + name,
            "Abbe condenser",
            "Split iris clamp carried on the moving condenser body",
        )
    for name in ("Front jaw soft face", "Rear jaw compliant backing"):
        ext(
            "Iris drive | " + name,
            "Arm • baked enamel",
            "Protective iris reaction jaw on stand casting",
        )
    ext(
        "Iris drive | Rear jaw compliant backing",
        "Rear strap pad • iris",
        "Retained backing pad at iris rear jaw",
    )
    ext(
        "Aperture iris lever",
        "Condenser carrier",
        "Native iris lever entering factory diaphragm carrier",
    )
    ext(
        "Phototube beam selector",
        "Trinocular prism chamber",
        "Factory selector shaft in its opened port",
    )
    for suffix in ("Front", "Rear"):
        ext(
            "AX08 | Photo sleeve " + suffix,
            "Photo port",
            "Protective split sleeve seated on factory photo port",
        )
    for side in (-1, 1):
        ext(
            "AX08 | Stand pad " + str(side),
            "Arm • baked enamel",
            "Selector reaction pad seated on stand casting",
        )
    for name in (condenser.BRIDGE, condenser.KEEPER):
        ext(
            name,
            "FR | gearbox left jaw",
            "Top and bottom of reversible clamp on gearbox yoke",
        )
    add(
        "Condenser height / Stay • compliant shoe",
        "Stand / " + condenser.BRIDGE,
        "Existing compliant M4 shoe on the new tapped bridge",
    )
    add(
        "Aperture iris / Stay • compliant shoe",
        "Stand / Iris drive | One-piece bearing saddle and captive nut shoe",
        "Iris stay shoe to new captive nut receiver",
    )
    add(
        "Aperture iris / small • ribbed cuff",
        "Stand / Iris drive | Integral D shaft and 15.96 mm grip drum",
        "Iris drive cuff to crank input",
    )
    add(
        "Optical path selector / small • ribbed cuff",
        "Stand / AX08 | B02 Keyed shaft and grip drum",
        "Optical selector drive cuff to crank input",
    )
    for loom in LOOMS:
        st = loom.removesuffix(" • loom branch")
        for end in ("tail relief", "fan-in relief"):
            ext(loom, st + " • " + end, "Electrical pigtail retained at " + end)
    return out


def rotation_bounds(vertices, pivot, axis, degrees):
    """Coordinate extrema of each vertex over the complete rigid rotation interval."""
    from math import pi

    pivot = np.asarray(pivot)
    v = vertices - pivot
    axial = np.zeros_like(v)
    axial[:, axis] = v[:, axis]
    a = v - axial
    unit = np.eye(3)[axis]
    b = np.cross(unit, a)
    lower, upper = np.radians(degrees)
    p0 = a * np.cos(lower) + b * np.sin(lower)
    p1 = a * np.cos(upper) + b * np.sin(upper)
    amplitude = np.hypot(a, b)
    phase = np.arctan2(b, a)
    opposite = (phase + 2 * pi) % (2 * pi) - pi
    # atan2 gives angle of the maximum; the wrapped phase + pi gives minimum.
    lo = np.where(
        (opposite >= lower) & (opposite <= upper), -amplitude, np.minimum(p0, p1)
    )
    hi = np.where((phase >= lower) & (phase <= upper), amplitude, np.maximum(p0, p1))
    return lo + axial + pivot, hi + axial + pivot


def triangle_enclosure(p, family):
    """Continuous neutral-relative vertex bounds; each full facet stays inside its three bounds."""
    v = p.xyz
    lo = v.copy()
    hi = v.copy()
    obj = bpy.data.objects.get(p.name)
    if family == "iris":
        motion = obj.get("link_motion", "fixed")
        if p.name in ("Aperture lever tip", "Aperture iris lever"):
            motion = "lever"
        if motion == "crank":
            lo, hi = rotation_bounds(v, iris.ANCHOR["crank"], 1, (-40, 40))
        elif motion == "lever":
            # lever_angle_deg bisects exclusively within these bounds.
            lo, hi = rotation_bounds(v, iris.ANCHOR["lever"], 2, (-30, 30))
        elif motion == "rlink":
            # The 10 mm crank translates the pivot by X -2.340..0, Z +/-6.428.
            # Its link turns through asin(2.340/14) < 9.63 degrees.
            lo, hi = rotation_bounds(v, iris.ANCHOR["rlink"], 1, (-9.64, 0))
            lo += np.array([-2.341, 0, -6.429])
            hi += np.array([0, 0, 6.429])
        elif motion == "flink":
            # Front tip X offset at |lever|<=30 is bounded by
            # 29*(1-cos30)+10*sin30 < 8.89; asin(8.89/12)<48°.
            lo, hi = rotation_bounds(v, iris.ANCHOR["flink"], 2, (-48, 48))
            lo[:, 1] -= 6.64
            hi[:, 1] += 6.64
        elif motion in ("rslider", "fslider") or "translating end wire" in p.name:
            # sqrt(14²-2.341²)>13.802, so |rear_z-136|<6.627 mm.
            i = 2 if motion == "rslider" or "rear translating" in p.name else 1
            lo[:, i] -= 6.64
            hi[:, i] += 6.64
        else:
            assert motion == "fixed", motion
    elif family == "beam":
        movement = obj.get("beam_motion", "fixed")
        if p.name in ("Selector grip", "Phototube beam selector"):
            movement = "slide"
        travel = beam.g.selector_travel_mm(18)
        if movement == "rotor":
            lo, hi = rotation_bounds(v, (53, 0, 224), 1, (-18, 18))
        elif movement in ("lower", "upper", "slide"):
            axis = {
                "lower": np.abs(beam.W),
                "upper": np.array([0, 0, 1]),
                "slide": np.array([1, 0, 0]),
            }[movement]
            lo -= travel * axis
            hi += travel * axis
        elif p.name == beam.PRE + "Continuous NiTi core":
            n = obj["end_ring_vertices"]
            lo[:n] -= travel * np.abs(beam.W)
            hi[:n] += travel * np.abs(beam.W)
            lo[-n:, 2] -= travel
            hi[-n:, 2] += travel
        else:
            assert movement == "fixed", movement
    if family == "iris":
        parent = obj.parent
        while parent:
            if parent.name == iris.PREFIX + "condenser Z":
                lo[:, 2] -= 2.0
                hi[:, 2] += 2.0
                break
            parent = parent.parent
        if obj.data.shape_keys:
            # Each signed height takes a convex linear interpolation of neutral
            # and a measured shape key. Bound every actual vertex of both extremes.
            for label in ("Condenser -2.0 mm", "Condenser +2.0 mm"):
                keydata = obj.data.shape_keys.key_blocks[label].data
                local = np.empty(len(keydata) * 3, dtype=np.float32)
                keydata.foreach_get("co", local)
                extreme = local.reshape(-1, 3) @ p.matrix[:3, :3].T + p.matrix[:3, 3]
                lo = np.minimum(lo, extreme)
                hi = np.maximum(hi, extreme)
    if family == "condenser" and p.name in KNOB:
        lo, hi = rotation_bounds(v, (-42.0, -15.0, 99.0), 0, (-170.0, 170.0))
    return lo[p.faces].min(1) - 0.0001, hi[p.faces].max(1) + 0.0001


class TriangleBoxes:
    """AABB hierarchy of continuous per-triangle enclosures."""

    def __init__(self, lo, hi, owners):
        self.low = lo.min(0)
        self.high = hi.max(0)
        self.children = []
        if len(lo) <= 32:
            self.facets = (lo, hi, owners)
        else:
            centers = lo + hi
            axis = np.ptp(centers, axis=0).argmax()
            mid = len(lo) // 2
            order = np.argpartition(centers[:, axis], mid)
            for ids in (order[:mid], order[mid:]):
                self.children.append(TriangleBoxes(lo[ids], hi[ids], owners[ids]))

    @staticmethod
    def gap(a, b):
        return float(
            np.linalg.norm(np.maximum(0, np.maximum(a.low - b.high, b.low - a.high)))
        )


def tree_distance(left, right):
    from heapq import heappop, heappush
    from itertools import count

    timer = count()
    todo = [(TriangleBoxes.gap(left, right), next(timer), left, right)]
    best = float("inf")
    witness = None
    while todo:
        lower, _, a, b = heappop(todo)
        if lower >= best:
            break
        if not a.children and not b.children:
            al, ah, an = a.facets
            bl, bh, bn = b.facets
            delta = np.maximum(0, np.maximum(al[:, None] - bh, bl - ah[:, None]))
            sq = np.sum(delta * delta, axis=2)
            i, j = np.unravel_index(sq.argmin(), sq.shape)
            distance = float(np.sqrt(sq[i, j]))
            if distance < best:
                best = distance
                witness = [str(an[i]), str(bn[j])]
        else:
            if a.children and (
                not b.children or np.max(a.high - a.low) >= np.max(b.high - b.low)
            ):
                nxt = [(c, b) for c in a.children]
            else:
                nxt = [(a, c) for c in b.children]
            for x, y in nxt:
                d = TriangleBoxes.gap(x, y)
                if d < best:
                    heappush(todo, (d, next(timer), x, y))
    return {"continuous_lower_bound_mm": best, "limiting_enclosure_parts": witness}


def cross_mechanisms(parts, families):
    from itertools import combinations

    boxes = {k: [[], [], []] for k in ("iris", "beam", "condenser")}
    for p in parts:
        kind = grouping(p, families)
        if p.instance_root == "Condenser height" and (
            p.name.startswith("Condenser |") or p.name in condenser.SHIFTED
        ):
            kind = "condenser"
        if kind not in boxes:
            continue
        lo, hi = triangle_enclosure(p, kind)
        rows = boxes[kind]
        rows[0].append(lo)
        rows[1].append(hi)
        rows[2].append(np.full(len(lo), p.name, dtype=object))
    trees = {
        k: TriangleBoxes(*(np.concatenate(col) for col in rows))
        for k, rows in boxes.items()
    }
    checks = {
        a + " / " + b: tree_distance(trees[a], trees[b])
        for a, b in combinations(trees, 2)
    }
    return checks


def main(scene, out):
    native_sha = SHA(scene)
    assert SHA(DONOR) == SOURCE_SHA
    screen = Screen()
    bpy.ops.wm.open_mainfile(filepath=str(DONOR))
    bpy.context.scene.frame_set(350)
    parts, _ = w.gather()
    reference_lens = next(p for p in parts if p.name == "Condenser top lens")
    neutral_lens_z = float(reference_lens.xyz[:, 2].mean())
    neutral_tip_z = next(p for p in parts if p.name == "Aperture lever tip").matrix[
        2, 3
    ]
    baseline, _ = screen.contacts(parts, physical_groups())
    del parts
    expected = seats()
    bpy.ops.wm.open_mainfile(filepath=str(scene))
    families = physical_groups()
    assert bpy.data.objects["Condenser height"].get(
        "local_link_drive"
    ) and bpy.data.objects.get("Condenser | native height knob rotation")
    assert {iris.COL, beam.COL, "Link | condenser bridge on gearbox yoke"} <= set(
        bpy.data.collections.keys()
    )
    unexpected = {}
    seen = {}
    summaries = []
    baseline_retained = set()
    all_contacts = set()
    poses = [(350, 0.0, 0.0, 0.0)]
    poses.extend(
        (350, ia, ba, h)
        for ia, ba, h in product((-40.0, 40.0), (-18.0, 18.0), (-2.0, 2.0))
    )
    poses.extend(
        (350, ia, ba, 0.0)
        for ia, ba in product((-40.0, 0.0, 40.0), (-18.0, 0.0, 18.0))
        if ia or ba
    )
    poses.extend((frame, 0.0, 0.0, 0.0) for frame in (1, 55, 90, 130, 138, 295))
    for frame, ia, ba, h in poses:
        bpy.context.scene.frame_set(frame)
        iris.height(h)
        iris.pose(ia)
        beam.pose(ba / 18)
        condenser.pose(85 * h)
        parts, _ = w.gather()
        # Independent readback from the installed terminal object transforms.
        tip = next(p for p in parts if p.name == "Aperture lever tip")
        grip = next(p for p in parts if p.name == "Selector grip")
        tip_xy = iris.geom.front_positions(iris.geom.lever_angle_deg(ia))[0]
        grip_x = bpy.data.objects["Selector grip"][
            "AX08_pushed_x"
        ] + beam.g.selector_travel_mm(ba)
        assert (
            np.linalg.norm(tip.matrix[:2, 3] - tip_xy) < 0.0002
            and abs(grip.matrix[0, 3] - grip_x) < 0.0002
        )
        if (frame, ia, ba, h) == (350, 0.0, 0.0, 0.0):
            continuous = cross_mechanisms(parts, families)
            print("CONTINUOUS", continuous, flush=True)
        actual, count = screen.contacts(parts, families)
        all_contacts |= actual
        station_counts = Counter(p.instance_root for p in parts if p.instance_root)
        assert len(station_counts) == 9 and min(station_counts.values()) >= 258
        lens = next(p for p in parts if p.name == "Condenser top lens")
        glass = next(p for p in parts if p.name == "Glass slide")
        observed_lift = float(lens.xyz[:, 2].mean() - neutral_lens_z)
        assert (
            abs(observed_lift - h) < 0.0002
            and abs(tip.matrix[2, 3] - neutral_tip_z - h) < 0.0002
        ), (observed_lift, h, tip.matrix[2, 3])
        coord = [frame, ia, ba, h]
        for k in actual:
            if k in baseline:
                baseline_retained.add(k)
            elif k in expected:
                seen.setdefault(k, coord)
            else:
                unexpected.setdefault(k, coord)
        summaries.append(
            {
                "loader_frame": frame,
                "glass_bounds_midpoint_mm": ((glass.low + glass.high) / 2).tolist(),
                "lens_observed_dz_mm": observed_lift,
                "condenser_output_deg": 85 * h,
                "iris_input_deg": ia,
                "selector_input_deg": ba,
                "iris_tip_xy_mm": tip.matrix[:2, 3].tolist(),
                "selector_grip_x_mm": float(grip.matrix[0, 3]),
                "mounted_members": dict(sorted(station_counts.items())),
                "all_visible_evaluated_bodies": len(parts),
                "pairs_after_world_box_screen": sum(count.values()),
                "actual_external_pairs": len(actual),
            }
        )
        print(
            "screen",
            coord,
            len(actual),
            "unclassified",
            list(unexpected.items())[:8],
            flush=True,
        )
    reopened_baseline = pair(
        "Condenser height / Stay • clamp washer",
        "Focus • coarse / coarse • integral keyed cup",
    )
    iris_baseline = pair(
        "Focus • coarse / coarse • integral keyed cup", "Stand / iris • saddle"
    )
    assert reopened_baseline in baseline and iris_baseline in baseline
    assert reopened_baseline not in all_contacts and iris_baseline not in all_contacts
    assert SHA(scene) == native_sha, (
        "Native file changed while the verification was running"
    )
    result = dict(
        native_sha256=native_sha,
        donor_sha256=SHA(DONOR),
        scope="Full native triangles, mesh/containment with broad-phase bounds. Every installed pod versus all exterior meshes, three complete retrofit transmissions and two revised loom branches versus every outside mesh; same-transmission internals and unchanged host-to-host contacts belong to component audits. Discrete coupled extremes and neutral positions, plus six inherited loader poses. Interpolation and arbitrary simultaneous manual service movements are outside the sampled external-contact result.",
        method="Cache keys combine triangle digest and complete world-space transform. A closed donor clearance probe must detect both removed coarse-cup conflicts. Physical membership uses native collection links to distinguish the selector from the AX08 controller PCB.",
        independently_moving_external_transmission_pairs=continuous,
        continuous_method="Tight per-vertex trigonometric coordinate extrema or conservative bounded link rotation and translation enclose every swept native triangle. Hierarchical pairwise distances between their outer boxes are global lower bounds for independent iris and selector commands. The iris rear crank, front lever and selector crank include the entire mechanical ranges, beyond the evidence tour. Condenser group includes the modified stay, fixings, full simulated ±170° stand grip/pinion, and new fixed yoke clamp. Front iris parts add the full ±2 mm host lift. The two flexing iris line meshes are bounded vertex-by-vertex by their shape keys. The purposely clamped original condenser body and four lifted factory parts are screened separately as host interfaces.",
        cases=summaries,
        unique_world_mesh_pairs_narrow_phase=screen.exact,
        inherited_contacts_retained=[list(k) for k in sorted(baseline_retained)],
        eliminated_contact_pairs=[list(k) for k in sorted(baseline - all_contacts)],
        new_named_interfaces=[
            {"parts": list(k), "purpose": expected[k], "first_pose": v}
            for k, v in sorted(seen.items())
        ],
        unclassified_contacts=[
            {"parts": list(k), "first_pose": v} for k, v in sorted(unexpected.items())
        ],
    )
    out.write_text(json.dumps(result, indent=2) + "\n")
    assert not unexpected, unexpected
    assert min(c["continuous_lower_bound_mm"] for c in continuous.values()) > 0, (
        continuous
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    main(Path(bpy.data.filepath).resolve(), args.out)
