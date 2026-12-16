"""Reopen the derivative. Check real solids, independent connector positions and the wire paths."""

from pathlib import Path
import hashlib
import importlib.util
import json
import math
import sys
import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from layout import HUB, TRAY, U, N, Z, ORIGIN, PINS, route, WIRE_OD

spec = importlib.util.spec_from_file_location("dry_fit", HERE.parent / "dry-workstation/verify.py")
dry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dry)
OUT = HERE / "review"
MODEL = OUT / "Loader-umbilical.blend"


def intersect(a, b):
    if dry.gap((a["lo"], a["hi"]), (b["lo"], b["hi"])) > 1e-5:
        return False
    return bool(dry.tree(a).overlap(dry.tree(b)))


def stationary_mates(a, b):
    n, m = a["name"], b["name"]
    if b["original"].get("ext_test_role"):
        return False
    if n.startswith("EXT Hub ") and m == "04 | Fixed rear bulkhead":
        return any(t in n for t in ("front flange", "panel locknut"))
    if n.startswith("EXT M3 ") and m == "Service deck":
        return "socket head" in n
    if n == "EXT tray 2 mm inlet plate" and m == "Service deck":
        return True
    if n.startswith("EXT J24 breakout") and m == "Loom | EXT":
        return True
    if n.startswith("EXT tray line "):
        pin = int(n.rsplit(" ", 1)[1])
        if pin <= 2:
            return False
        return m == "carrier J1 plug"
    if n.startswith(("EXT WAGO incoming", "EXT WAGO PH branch")):
        net = "HK12" if n.endswith("1") else "HRET"
        return (
            m == "AX09 | " + net + " 221-413 body"
            or m == "AX09 | PHR-2 two-wire plug"
            and "PH branch" in n
        )
    if n.startswith("EXT WAGO to VH"):
        return (
            m == "carrier J1 plug"
            or m == "AX09 | " + ("HK12" if n.endswith("1") else "HRET") + " 221-413 body"
        )
    return False


def locate(q):
    t = q["original"]
    return next(
        (k.name.removeprefix("EXT · ") for k in t.users_collection if k.name.startswith("EXT · ")),
        None,
    )


def cylinder_box(part):
    return np.array([part["lo"], part["hi"]])


def target_position(a, t, angle=0):
    n = a["name"]
    end = a["original"].get("end")
    v = a["v"].astype(float)
    if angle:
        # Only the independent coupling collar rotates; the keyed insert stays clocked.
        axis = N[end]
        c, s = math.cos(angle), math.sin(angle)
        w = v - ORIGIN[end]
        v = ORIGIN[end] + w * c + np.cross(axis, w) * s + np.outer(w @ axis, axis) * (1 - c)
    v = v + t * N[end]
    return dict(name=n, v=v, f=a["f"], tree=None, lo=v.min(0), hi=v.max(0))


def cable_metric(obs, points, limit):
    """Vectorized AABB filter then BVH nearest point. Broad checks include the moving swept boxes."""
    best = (limit, None)
    for p in obs:
        b, moves = p["motion"]
        d = np.linalg.norm(np.maximum(np.maximum(b[0] - points, points - b[1]), 0), axis=1)
        if d.min() >= best[0]:
            continue
        if moves:
            best = min(best, (float(d.min()), p["name"]), key=lambda x: x[0])
        else:
            tr = dry.tree(p)
            for i in np.flatnonzero(d < best[0]):
                v = tr.find_nearest(points[i], best[0])
                if v[3] is not None and v[3] < best[0]:
                    best = (float(v[3]), p["name"])
    return best


def circumradius(points):
    delta = np.diff(points, axis=0)
    a, b = delta[:-1], delta[1:]
    cross = np.linalg.norm(np.cross(a, b), axis=1)
    use = cross > 1e-7
    return float(
        np.min(
            (np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1) * np.linalg.norm(a + b, axis=1))[
                use
            ]
            / (2 * cross[use])
        )
    )


def engagement(by, end):
    contacts = []
    for pin in range(1, 7):
        a = by[f"EXT {end} pin {pin:02d}"]["v"] - ORIGIN[end]
        b = by[f"EXT {end} socket {pin:02d}"]["v"] - ORIGIN[end]
        ax = a @ N[end]
        bx = b @ N[end]
        u, v = PINS[end][pin - 1]
        ra = np.hypot(a @ U[end] - u, a @ Z - v)
        rb = np.hypot(b @ U[end] - u, b @ Z - v)
        depth = min(ax.max(), bx.max()) - max(ax.min(), bx.min())
        gap = min(rb) - max(ra)
        assert depth > 3.9 and 0.031 < gap < 0.039
        contacts.append(
            dict(
                pin=pin, overlap_mm=round(float(depth), 3), radial_allowance_mm=round(float(gap), 3)
            )
        )
    key = by["EXT " + end + " key"]
    insert = by["EXT " + end + " socket insert"]
    assert intersect(target_position(key, 0, math.pi), insert)
    assert not intersect(key, insert)
    return dict(pins=contacts, wrong_clock_half_turn_blocked=True)


def run():
    scene = bpy.context.scene
    scene.frame_set(1)
    actual = Path(bpy.data.filepath)
    custom = "--output" in sys.argv
    report_path = Path(sys.argv[sys.argv.index("--output") + 1]) if custom else OUT / "fit.json"
    assert (
        actual == MODEL or scene.collection.get("field_merge_sources") and custom
    ) and scene.collection[
        "field_lead_baseline"
    ] == "8516115e488be376bc8aa5d54e44b4d8d89bb9b866f492d20586c56b55689ace"
    allparts = dry.gathered()
    for p in allparts:
        p["group"] = locate(p)
        p["motion"] = dry.envelope(p)
    ours = [p for p in allparts if p["group"]]
    host = [p for p in allparts if not p["group"]]
    by = {p["name"]: p for p in ours}
    print("SOLIDS", len(ours), len(host))
    assert len(ours) > 100 and len(host) > 500
    clashes = []
    mates = []
    moving_min = (1e9, "", "")
    for a in ours:
        if a["group"] == "Field cable":
            continue
        for b in host:
            bb, moves = b["motion"]
            if moves:
                moving_min = min(moving_min, (dry.gap(cylinder_box(a), bb), a["name"], b["name"]))
            elif intersect(a, b):
                item = [a["name"], b["name"]]
                (mates if stationary_mates(a, b) else clashes).append(item)
    # Cross groups in the new assembly, including every wire versus every other wire.
    for i, a in enumerate(ours):
        for b in ours[i + 1 :]:
            group = {a["group"], b["group"]}
            if (
                a["group"] == b["group"] and a["group"] != "Terminations"
            ) or "Field cable" in group:
                continue
            if not intersect(a, b):
                continue
            names = " ".join([a["name"], b["name"]])
            samepin = False
            if "Terminations" in group:
                wire = a if a["group"] == "Terminations" else b
                other = b if a is wire else a
                # Only the matching numbered conductor may enter this terminal's solder cup.
                if "solder cup" in other["name"] and int(wire["name"].split()[-1]) == int(
                    other["name"].split()[-1]
                ):
                    samepin = True
            if (
                group == {"Terminations"}
                and "Tray strip" in names
                and "tray line" in names
                and a["name"].split()[-1] == b["name"].split()[-1]
            ):
                samepin = True
            if (
                group == {"Terminations"}
                and "WAGO incoming" in names
                and "tray line" in names
                and a["name"].split()[-1] == b["name"].split()[-1]
            ):
                samepin = True
            if samepin or (
                group == {"Tray inlet", "Tray mounting kit"}
                and ("front flange" in names or "panel locknut" in names)
            ):
                mates.append([a["name"], b["name"]])
            else:
                clashes.append([a["name"], b["name"]])
    # Rigid withdrawal sweeps versus whole existing stand. AABB includes all angular
    # positions for the knurled sleeve. Refine the low deck and plug-body cases.
    withdraw = {}
    for end, group in [("Hub", "Hub male plug"), ("Tray", "Tray female plug")]:
        members = [a for a in ours if a["group"] == group]
        bodies = [a for a in ours if a["group"] == ("Hub socket" if end == "Hub" else "Tray inlet")]
        pairs = []
        floor = 1000
        for a in members:
            vol = np.array(
                [
                    np.minimum(a["lo"], a["lo"] + 16 * N[end]),
                    np.maximum(a["hi"], a["hi"] + 16 * N[end]),
                ]
            )
            floor = min(floor, vol[0, 2])
            for b in host + [q for q in ours if q["group"] == "Tray mounting kit"]:
                if dry.gap(vol, b["motion"][0]) == 0:
                    # Only rear bulkhead and hollow cover can surround the hub interface.
                    if b["motion"][1]:
                        pairs.append((a["name"], b["name"], "moving envelope"))
                        continue
                    for t in np.arange(0, 16.001, 1.0):
                        if intersect(target_position(a, t), b):
                            pairs.append((a["name"], b["name"], float(t)))
                            break
        # Numeric screw checks plus continuous axial interface argument (see README).
        for t in np.arange(0, 10.51, 0.375):
            for a in members:
                rotate = "M16 thread" in a["name"] or "captive M16" in a["name"]
                moved = target_position(a, t, math.tau * t / 0.75 if rotate else 0.0)
                for b in bodies:
                    if intersect(moved, b):
                        pairs.append((a["name"], b["name"], float(t)))
        withdraw[end] = dict(
            release_stroke_mm=16, table_clearance_mm=round(float(floor), 4), contacts=pairs
        )
    # Cable service is fixed-length; changing either gland may bow the long slack
    # section behind the bench. Keep representative coordinates for sibling routing.
    radial = WIRE_OD / 2
    hostobs = host + [
        p
        for p in ours
        if p["group"] in ("Tray mounting kit", "Tray inlet", "Hub socket", "Terminations")
    ]
    lengths = []
    radii = []
    jacket = (1e5, None)
    min_table = 1000
    for h, t in [
        (0, 0),
        (0, 4),
        (0, 8),
        (0, 12),
        (0, 16),
        (4, 0),
        (8, 0),
        (12, 0),
        (16, 0),
        (16, 16),
    ]:
        p = route(h, t, step=0.8)
        steps = np.diff(p, axis=0)
        ds = np.linalg.norm(steps, axis=1)
        dirs = steps / ds[:, None]
        angle = np.arctan2(
            np.linalg.norm(np.cross(dirs[:-1], dirs[1:]), axis=1),
            np.einsum("ij,ij->i", dirs[:-1], dirs[1:]),
        )
        use = angle > 1e-6
        radii.append(float(np.min((ds[:-1] + ds[1:])[use] / (2 * angle[use]))))
        lengths.append(float(ds.sum()))
        min_table = min(min_table, float(p[:, 2].min() - radial))
        near, what = cable_metric(hostobs, p, 70)
        jacket = min(jacket, (near - radial - ds.max() / 2, what), key=lambda val: val[0])
    p = route(step=1.0)
    native = bpy.data.objects["EXT LAPP 0031322 · jacket"]
    coords = np.array([q.co[:3] for q in native.data.splines[0].points])
    assert np.max(abs(coords - p)) < 0.001
    report = dict(
        schema="triact.loader-umbilical.fit/1",
        source_sha256=scene.collection["field_lead_baseline"],
        native_sha256=hashlib.sha256(actual.read_bytes()).hexdigest(),
        host_meshes=len(host),
        checked_new_solids=len(ours),
        moving_envelope_clearance_mm=moving_min,
        unplanned_static_intersections=clashes,
        declared_interfaces=mates,
        withdrawal=withdraw,
        jacket_clearance_at_service_stations_mm=jacket,
        jacket_minimum_swept_sampled_bend_mm=min(radii),
        jacket_centerline_lengths_mm=[min(lengths), max(lengths)],
        jacket_minimum_table_mm=min_table,
        outer_jacket_bounds_mm=[
            (coords.min(0) - radial).tolist(),
            (coords.max(0) + radial).tolist(),
        ],
    )
    # Every intermediate service configuration is bounded as well. At like fractions
    # of each corresponding straight or circular arc, planar position and prefix
    # length each vary by at most the 16 mm removal stroke. The two vertical easing
    # functions have disjoint support and slope <= 1.875 * height / easing length.
    slope = 1.875 * max((HUB[2] - 3.85) / 470, (TRAY[2] - 3.85) / 156)
    shift = math.hypot(16, 16 * slope)
    vertical_acceleration = (10 / math.sqrt(3)) * max(
        (HUB[2] - 3.85) / 470**2, (TRAY[2] - 3.85) / 156**2
    )
    radius_bound = 1 / math.hypot(1 / 132, vertical_acceleration)
    # Increasing each rear straight by half the sum of withdrawal distances keeps
    # total planar length fixed. Z depends only on material station.
    service = report["continuous_service_envelopes"] = dict(
        each_end_travel_mm=[0, 16],
        jacket_displacement_upper_bound_mm=shift,
        static_and_full_moving_jacket_clearance_lower_bound_mm=jacket[0] - shift,
        curvature_radius_lower_bound_mm=radius_bound,
        inside_radius_lower_bound_mm=radius_bound - radial,
    )
    lo = np.array([101.0, 80.0, 18.0])
    hi = np.array([300.0, 141.0, 131.0])
    distance = np.linalg.norm(np.maximum(np.maximum(lo - p, p - hi), 0), axis=1)
    service["HD44_sibling_declared_AABB_mm"] = [lo.tolist(), hi.tolist()]
    service["HD44_conservative_jacket_gap_mm"] = float(min(distance) - radial - 0.51 - shift)
    # These four jacket sections are CAD curves with both circular fillets and
    # straight entries. Use double-precision construction values for radius;
    # compare every point to the actual saved, single-precision Blender curve.
    from layout import tray_line

    inside = {}
    for pin in range(1, 7):
        o = bpy.data.objects[f"EXT tray line {pin}"]
        saved = np.array([q.co[:3] for q in o.data.splines[0].points])
        intended = tray_line(pin)
        assert np.max(abs(intended - saved)) < 0.001
        radius = circumradius(intended)
        req = 5 * (0.045 if pin <= 2 else 0.098) * 25.4
        inside[o.name] = dict(
            length_mm=float(np.linalg.norm(np.diff(intended, axis=0), axis=1).sum()),
            minimum_bend_mm=radius,
            required_mm=req,
        )
        if pin <= 2:
            old = bpy.data.objects[f"EXT WAGO incoming {pin}"]
            tie = old.data.splines[0].points[-1].co.to_3d()
            assert np.linalg.norm(saved[-1] - np.asarray(tie)) < 0.001
        else:
            assert np.linalg.norm(saved[-1] - [-322 + (pin - 1) * 3.96, 12, 60.25]) < 0.001
    for pin in (1, 2):
        o = bpy.data.objects[f"EXT WAGO to VH {pin}"]
        saved = np.array([q.co[:3] for q in o.data.splines[0].points])
        inside[o.name] = dict(
            length_mm=float(np.linalg.norm(np.diff(saved, axis=0), axis=1).sum()),
            minimum_bend_mm=circumradius(saved),
            required_mm=5 * 0.098 * 25.4,
        )
    for pin in (1, 2):
        for title in ("WAGO incoming", "WAGO PH branch"):
            o = bpy.data.objects[f"EXT {title} {pin}"]
            saved = np.array([q.co[:3] for q in o.data.splines[0].points])
            inside[o.name] = dict(
                length_mm=float(np.linalg.norm(np.diff(saved, axis=0), axis=1).sum()),
                minimum_bend_mm=circumradius(saved),
                required_mm=5 * 0.045 * 25.4,
            )
    for name, entry in inside.items():
        entry["inside_radius_mm"] = (
            entry["minimum_bend_mm"] - bpy.data.objects[name].data.bevel_depth
        )
    report["tray_internal_wires"] = inside
    report["engagement"] = {e: engagement(by, e) for e in ("Hub", "Tray")}
    if not custom:
        np.savetxt(
            OUT / "field-centerline.csv",
            np.vstack([p[::4], p[-1]]),
            delimiter=",",
            header="x_mm,y_mm,z_mm",
            comments="",
            fmt="%.4f",
        )
    print("STATIC", len(clashes), clashes[:45])
    print("PULL", [(k, len(v["contacts"]), v["contacts"][:6]) for k, v in withdraw.items()])
    print("JACKET", jacket, "MOVING", moving_min)
    print(
        "WIRE BENDS",
        [
            (k, round(v["minimum_bend_mm"], 2), round(v["required_mm"], 2))
            for k, v in inside.items()
        ],
    )
    success = (
        not clashes
        and all(not v["contacts"] for v in withdraw.values())
        and moving_min[0] > 0
        and jacket[0] > shift
        and radius_bound - radial > 15 * WIRE_OD
        and min(radii) > 15 * WIRE_OD
        and max(lengths) - min(lengths) < 0.01
        and min_table > 0.10
        and service["HD44_conservative_jacket_gap_mm"] > 0
        and all(v["inside_radius_mm"] >= v["required_mm"] for v in inside.values())
    )
    report["passed"] = bool(success)
    (report_path if success else Path("/tmp/ext-fit-failure.json")).write_text(
        json.dumps(report, indent=2) + "\n"
    )
    assert success, "See saved fit report and measurements"


if __name__ == "__main__":
    run()
