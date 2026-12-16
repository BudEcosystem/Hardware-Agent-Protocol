"""Verify the saved retrofit faces, swept clearances, two hard-trip cams and optical homing."""

import argparse
import hashlib
import json
from pathlib import Path
import sys
import bpy
import numpy as np
from mathutils import Vector

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from homing import (  # noqa: E402
    Reading,
    search,
    Inhibit,
    START_LOW,
    START_HIGH,
    RELATIVE_LIMIT,
    ABSOLUTE_LIMIT,
)

sys.path.insert(0, str(HERE.parent / "magazine-travel"))
from index_check import tree, box_intersects, check_sweep, contained  # noqa: E402
from travel import SCENE, slide_path  # noqa: E402

P = "FR | "
Z0, Z1 = -6.5, 2.5
BEAM = (44.0, -12.0, 103.5)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def capture(scene):
    scene.frame_set(1)
    graph = bpy.context.evaluated_depsgraph_get()
    cache, seen, parts = {}, set(), []
    for item in graph.object_instances:
        q = item.object
        if not item.is_instance or q.type not in ("MESH", "CURVE", "FONT") or q.hide_render:
            continue
        m = np.asarray(item.matrix_world)
        key = q.original.as_pointer(), m.tobytes()
        if key in seen:
            continue
        seen.add(key)
        v, f = slide_path.local_mesh(q, cache)
        if not len(f):
            continue
        v = v @ m[:3, :3].T + m[:3, 3]
        ancestry = [n.name for n in slide_path.hierarchy(q.original)]
        stage = "Specimen slide on stage" in ancestry or q.name.startswith(
            (
                "Stage saddle •",
                "Mechanical stage •",
                "Stage Y carriage",
                "Stage X vernier",
                "Vernier graduation",
                "Stage register",
                "Stage holder",
                "Clip servo • drive",
            )
        )
        parts.append(
            dict(
                name=q.name,
                v=v,
                f=f,
                lo=v.min(0),
                hi=v.max(0),
                tree=None,
                stage=stage,
                family=q.original.get("focus_family"),
                pin=q.original.get("trunk_pin"),
            )
        )
    return parts


def static(p, q):
    if tree(p).overlap(tree(q)):
        return "facet crossing"
    for a, b in ((p, q), (q, p)):
        for v in contained(a, np.zeros(3)):
            if (
                np.all(b["lo"] < v)
                and np.all(v < b["hi"])
                and slide_path.contains_center(tree(b), v, v)
            ):
                return "component enclosure"
    return None


def mesh_clear(parts):
    new = [p for p in parts if p["family"]]
    old = [p for p in parts if not p["family"]]
    hits = []
    broad = narrow = 0

    def test(p, q, lo, hi):
        nonlocal broad, narrow
        broad += 1
        if not box_intersects(p, q, lo, hi):
            return
        narrow += 1
        h = static(p, q) if lo == hi else check_sweep(p, q, lo, hi)
        if h:
            hits.append((p["name"], q["name"], h))

    for p in new:
        for q in old:
            move = p["family"] == "moving"
            if (
                p["name"] == P + "stage clamp and twin cams"
                and q["name"] == "Mechanical stage • monolithic plate"
            ):
                # Confirm this exact seating contact independently using a positive
                # separation and wrong-direction 0.05 mm interference control below.
                continue
            if move and not q["stage"]:
                test(p, q, Z0, Z1)
            elif not move and q["stage"]:
                test(p, q, -Z1, -Z0)
            else:
                test(p, q, 0, 0)
    for p in new:
        if p["family"] != "moving":
            continue
        for q in new:
            if q["family"] == "fixed":
                test(p, q, Z0, Z1)
    return dict(
        installed_instances=len(old),
        added_components=len(new),
        broad_pairs=broad,
        narrow_pairs=narrow,
        range_mm=[Z0, Z1],
        intrusions=hits,
    )


def shift(p, d):
    v = p["v"] + np.asarray(d)
    return dict(v=v, f=p["f"], lo=v.min(0), hi=v.max(0), tree=None)


def ray(p, xyz, d, limit):
    return tree(p).ray_cast(Vector(xyz), Vector(d), limit)[0]


def actual_cam_y(clamp, x, sign, delta):
    # The pin face is 2.0 x 1.2 mm. Its first contact is the outermost ramp point
    # across this rectangle. Each triangle clips exactly against its X/Z bounds.
    tri = clamp["v"][clamp["f"]]
    ranges = ((0, x - 1, x + 1), (2, 115 - 0.6 - delta, 115 + 0.6 - delta))
    a = np.ones(len(tri), bool)
    for axis, lo, hi in ranges:
        a &= (tri[:, :, axis].min(1) <= hi) & (tri[:, :, axis].max(1) >= lo)
    # Isolate the switch contact face from the nearby yoke fasteners and root.
    a &= tri[:, :, 1].max(1) > 5.0
    vals = []
    for pts in tri[a]:
        for dim, lo, hi in ranges:
            for bound, cmp in ((lo, 1), (hi, -1)):
                if not len(pts):
                    break
                new = []
                for start, end in zip(pts, np.roll(pts, -1, axis=0)):
                    s, e = cmp * (start[dim] - bound), cmp * (end[dim] - bound)
                    if s >= 0:
                        new.append(start)
                    if (s >= 0) != (e >= 0):
                        new.append(start + (end - start) * (s / (s - e)))
                pts = np.asarray(new)
        if len(pts):
            vals.append(float(pts[:, 1].max()))
    if not vals:
        raise ValueError("Cam missing from contact footprint")
    return max(vals)


def homing_trials(blade, thresholds):
    def shadow(z, offset=0):
        # Uniform-aperture geometric model. Interrogate 21 rays across the real
        # 0.50 mm detector aperture; the binary edge is not assumed at a command.
        return (
            sum(
                ray(blade, (42.46, -12, 103.5 + h - z - offset), (1, 0, 0), 3.08) is not None
                for h in np.linspace(-0.25, 0.25, 21)
            )
            / 21
        )

    traces = []

    def run(start, optical=None, interlock=None, do_cancel=None, park=True):
        xyz = [start]
        samples = [0]

        def read():
            samples[0] += 1
            d = xyz[-1]
            val = shadow(d) if optical is None else optical(d)
            return Reading(
                val,
                upper_ok=d < thresholds[1] and (interlock is None or interlock(samples[0])),
                lower_ok=d > thresholds[0],
            )

        def move(delta):
            xyz.append(round(xyz[-1] + delta, 6))

        try:
            out = search(
                read, move, park, cancel=lambda: do_cancel is not None and do_cancel(samples[0])
            )
            status = "referenced"
        except Inhibit as exc:
            out = {}
            status = str(exc)
        return dict(
            start_mm=round(start, 4),
            finish_mm=round(xyz[-1], 5),
            min_mm=min(xyz),
            max_mm=max(xyz),
            samples=samples[0],
            status=status,
            **out
        )

    for start in np.linspace(START_LOW, START_HIGH, 15):
        tr = run(round(float(start), 5))
        assert tr["status"] == "referenced", tr
        assert abs(tr["finish_mm"] + 3) < 0.022
        traces.append(tr)
    fail = [
        run(START_LOW, lambda _: 0.0),
        run(START_HIGH, lambda _: 1.0),
        run(-2.5, interlock=lambda j: j < 6),
        run(-2.5, do_cancel=lambda j: j >= 7),
        run(-2.5, park=False),
    ]
    assert all(
        t["status"] != "referenced" and t["min_mm"] > thresholds[0] and t["max_mm"] < thresholds[1]
        for t in fail
    )
    sensitivity = []
    for optical_offset in (-0.10, 0.10):
        t = run(-2.4, lambda z: shadow(z, optical_offset))
        assert t["status"] == "referenced"
        sensitivity.append(
            {"injected_edge_shift_mm": -optical_offset, "reported_stage_mm": t["finish_mm"]}
        )
    assert shadow(-4.0) == 1 and shadow(-2.0) == 0
    return dict(
        park_band_mm=[START_LOW, START_HIGH],
        relative_guard_mm=RELATIVE_LIMIT,
        total_path_guard_mm=ABSOLUTE_LIMIT,
        worst_signed_window_over_all_admitted_starts_mm=[
            round(START_LOW - RELATIVE_LIMIT, 3),
            round(START_HIGH + RELATIVE_LIMIT, 3),
        ],
        fixture_trials=traces,
        fault_trials=fail,
        threshold_sensitivity=sensitivity,
        physical_resolution_claim=False,
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    scene = bpy.data.scenes[SCENE]
    bpy.context.window.scene = scene
    p = capture(scene)
    names = {q["name"]: q for q in p}
    clamp = names[P + "stage clamp and twin cams"]
    deck = names["Mechanical stage • monolithic plate"]
    gear = names["Fixed focus gearbox"]
    blade = names[P + "opaque 0.80 blade"]
    fork = names[P + "TCST2202 fork"]
    clear = mesh_clear(p)
    # Exactly flush lower shoe. Raising it 50 µm must obstruct the slab, lowering it
    # 50 µm clears it; the separate pressure pad is on the opposite face of the deck.
    assert (
        static(clamp, deck)
        and not static(shift(clamp, [0, 0, -0.05]), deck)
        and static(shift(clamp, [0, 0, 0.05]), deck)
    )
    assert abs(names[P + "pressure pad"]["lo"][2] - deck["hi"][2]) < 0.001
    for sign in (-1, 1):
        for y in (37.0, 67.0):
            v = ray(gear, [sign * 40, y, 64], [-sign, 0, 0], 9)
            assert v is not None and abs(v.x - sign * 34.5) < 0.001
    # Check the transmitted ray is inside the real slot and that the shifted blade
    # clears it throughout the entire vertical range. Positive lateral offset catches.
    tip = shift(blade, [0, 0, -4])
    assert not static(tip, fork)
    assert static(shift(blade, [1.20, 0, -4]), fork)
    side = [ray(fork, BEAM, d, 8.0) for d in ((-1, 0, 0), (1, 0, 0))]
    assert np.allclose([s.x for s in side], [42.45, 45.55], atol=0.001)
    assert np.allclose([blade["lo"][0], blade["hi"][0]], [43.6, 44.4], atol=0.001)
    # Verify the NC circuits terminate independently. The build leaves the original
    # hard latch, switches' returns and trunk contact assignments on their real pins.
    assignments = {q["name"].removeprefix(P): q["pin"] for q in p if q["pin"]}
    assert sorted(assignments.values()) == [41, 42, 43, 44]
    hard = []
    for label, x, sign, target in (("lower", 43.0, 1, -6.0), ("upper", 54.0, -1, 2.0)):
        pin = names[P + label + " plunger"]
        case = names[P + label + " D2F-01F"]
        # Switch hole axis is Y=13 world; catalog OP=5.5 away gives Y=7.5.
        op = 7.50

        def find(z):
            return actual_cam_y(clamp, x, sign, z)

        lo, hi = target - 0.45, target + 0.45
        for _ in range(15):
            mid = (lo + hi) / 2
            if (find(mid) - op) * sign > 0:
                lo = mid
            else:
                hi = mid
        trip = (lo + hi) / 2
        assert abs(trip - target) < 0.001, (label, trip)
        end = find(Z0 if sign > 0 else Z1)
        assert 0.145 < end - op < 0.155, (label, end)
        assert abs(pin["hi"][1] - case["lo"][1]) < 0.001
        actual_face = find(0)
        assert abs(pin["lo"][1] - max(actual_face, 7.05)) < 0.0005
        hard.append(
            dict(
                limit=label,
                contact_transition_mm=round(trip, 4),
                maximum_modeled_overtravel_mm=round(end - op, 4),
                catalog_minimum_overtravel_mm=0.25,
                nominal_y_operating_mm=7.5,
                case_thickness_mm=round(float(case["hi"][0] - case["lo"][0]), 4),
            )
        )
    trials = homing_trials(blade, [v["contact_transition_mm"] for v in hard])
    assert np.allclose((names["Glass slide"]["lo"] + names["Glass slide"]["hi"]) / 2, [0, -32, 156])
    # Conservative Z plane clearance: compare the whole payload against the lowest
    # point of the represented active objective irrespective of lateral phase.
    objective = [q for q in p if q["name"].startswith("10x •")]
    lens_low = min(q["lo"][2] for q in objective)
    payload_top = max(
        q["hi"][2]
        for q in p
        if q["name"] in ("Glass slide", "Coverslip", "Calibration target")
        or q["name"].startswith("Calibration target ruling")
    )
    optical = {
        "reference_objective": "drawn 10x, neutral turret",
        "glass_top_with_cover_mm": round(float(payload_top), 4),
        "lowest_objective_mesh_mm": round(float(lens_low), 4),
        "minimum_cover_to_objective_z_gap_mm": round(float(lens_low - payload_top - Z1), 4),
    }
    assert optical["minimum_cover_to_objective_z_gap_mm"] > 0
    out = dict(
        schema="triact.focus-reference/1",
        source=Path(bpy.data.filepath).name,
        source_sha256=sha(bpy.data.filepath),
        r4_source_sha256=scene["focus_baseline_sha256"],
        passed=not clear["intrusions"],
        sweep=clear,
        geometry=dict(
            gearbox_contact_width_mm=69.0,
            receiver_slot_mm=3.1,
            blade_mm=0.8,
            nominal_side_clearance_mm=1.15,
            minimum_vendor_slot_side_clearance_mm_at_nominal_alignment=1.10,
            beam_world_mm=BEAM,
            lateral_1_20mm_witness_collides=True,
            stage_clamp_faces_mm=[144, 155],
            hard_limits=hard,
            hard_loop_pins=assignments,
            optics=optical,
        ),
        home=trials,
        scope="Relative rigid focus attachment motion while exchange is parked. Optical response uses uniform aperture; no physical timing, autofocus, actuation force or as-built registration has been measured.",
    )
    a.out.write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(clear), flush=True)
    if not out["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
