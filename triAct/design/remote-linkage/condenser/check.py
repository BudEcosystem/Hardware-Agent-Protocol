"""Reopen the native model; use actual world-space meshes and continuous translation sweeps."""

from pathlib import Path
from types import SimpleNamespace
from collections import Counter
import importlib.util
import hashlib
import json
import sys
import math
import bpy
import numpy as np
from mathutils import Vector

HERE = Path(__file__).resolve().parent
DESIGN = HERE.parents[1]


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    out = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(out)
    return out


c = module("station_reference", DESIGN / "service-fit/workstation/check.py")
patch = module("condenser_patch", HERE / "apply.py")
C = "Condenser height"
F = "Focus • coarse"
SHA = "3e69ef27b3c9818fdbbb6e72e043ee4ac7dbea959a39ec32e94a562188f65a50"


def key(p):
    return (p.instance_root or "Stand") + "/" + p.name


def mesh(name, v, f):
    v = np.asarray(v)
    return SimpleNamespace(
        name=name, xyz=v, faces=np.asarray(f), low=v.min(0), high=v.max(0), tree=None
    )


def prism(p, delta, start=(0, 0, 0)):
    """Every original facet and its swept edges bound the entire translated solid."""
    v = p.xyz + start
    n = len(v)
    f = p.faces
    f2 = f + n
    e = np.vstack((f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]))
    e = np.unique(np.sort(e, axis=1), axis=0)
    a, b = e.T
    walls = np.vstack(
        (np.column_stack((a, b, b + n)), np.column_stack((a, b + n, a + n)))
    )
    return mesh("swept " + p.name, np.vstack((v, v + delta)), np.vstack((f, f2, walls)))


def radial_min(v, faces, center):
    """Min distance of origin to each projected (possibly degenerate) triangle."""
    q = v[faces][:, :, [1, 2]] - np.array(center)
    a = q
    b = np.roll(q, -1, axis=1)
    edge = b - a
    norm = np.sum(edge * edge, axis=2)
    t = np.clip(-np.sum(a * edge, axis=2) / np.maximum(norm, 1e-24), 0, 1)
    ds = np.min(np.sum((a + t[:, :, None] * edge) ** 2, axis=2), axis=1)
    cross = a[:, :, 0] * b[:, :, 1] - a[:, :, 1] * b[:, :, 0]
    interior = ((cross >= 0).all(1) | (cross <= 0).all(1)) & (
        np.abs(cross.sum(1)) > 1e-9
    )
    ds[interior] = 0.0
    return np.sqrt(ds)


def cyl(origin, axis, r, lo, hi):
    axis = np.array(axis, dtype=float)
    axis /= np.linalg.norm(axis)
    t = np.array((0.0, 0, 1)) if abs(axis[2]) < 0.6 else np.array((1.0, 0, 0))
    t -= t.dot(axis) * axis
    t /= np.linalg.norm(t)
    b = np.cross(axis, t)
    angle = np.arange(80) * math.tau / 80
    profile = (
        (np.cos(angle)[:, None] * t + np.sin(angle)[:, None] * b)
        * r
        / math.cos(math.pi / 80)
    )
    n = len(profile)
    i = np.arange(n)
    j = (i + 1) % n
    vertices = np.vstack(
        (
            origin + lo * axis + profile,
            origin + hi * axis + profile,
            [origin + lo * axis, origin + hi * axis],
        )
    )
    return mesh(
        "circumscribed tool",
        vertices,
        np.vstack(
            (
                np.column_stack((i, j, i + n)),
                np.column_stack((j, j + n, i + n)),
                np.column_stack((j, i, np.full(n, 2 * n))),
                np.column_stack((i + n, j + n, np.full(n, 2 * n + 1))),
            )
        ),
    )


def hits(q, parts):
    return sorted(
        key(p) for p in parts if c.mounts.in_range(p, q) and c.solid_hit(p, q)
    )


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(out):
    native = Path(bpy.data.filepath).resolve()
    baseline = DESIGN / "service-fit/workstation/review/Low-play-workstation.blend"
    assert sha(baseline) == SHA
    bpy.ops.wm.open_mainfile(filepath=str(baseline))
    old, rows = c.gather()
    oldst = c.stationdata()

    def invariants(rows):
        return Counter(
            (st, n, h, m.astype("<f4").tobytes())
            for st, n, h, m in rows
            if st
            and (
                st != C
                or (
                    n
                    not in patch.REMOVED
                    + patch.SHIFTED
                    + ("Housing • warm pearl jacket",)
                    and not n.startswith("Condenser |")
                )
            )
        )

    before = invariants(rows)
    old_wash = next(
        p for p in old if p.name == "Stay • clamp washer" and p.instance_root == C
    )
    old_cup = next(p for p in old if p.name == "coarse • integral keyed cup")
    old_interference = c.solid_hit(old_wash, old_cup)
    assert old_interference
    del old, rows
    bpy.ops.wm.open_mainfile(filepath=str(native))
    parts, rows = c.gather()
    st = c.stationdata()
    assert len(st) == 9 and all(
        np.array_equal(m, oldst[n][1]) for n, (_, m) in st.items()
    )
    assert before == invariants(rows)
    cmap = st[C][1]
    pos = cmap[:3, 3]
    rot = cmap[:3, :3]
    own = [p for p in parts if p.instance_root == C]
    other = [p for p in parts if p.instance_root != C]
    changed = [
        p
        for p in parts
        if p.name.startswith("Condenser |")
        or (p.instance_root == C and p.name in patch.SHIFTED)
    ]
    cup = [p for p in parts if p.instance_root == F and p.group == "Cup"]
    center = st[F][1][1:3, 3]
    cloud = np.vstack([p.xyz for p in cup])
    radius = float(np.linalg.norm(cloud[:, 1:] - center, axis=1).max())
    assert len(cup) == 12 and 31.65 < radius < 31.67
    xmin, xmax = float(cloud[:, 0].min()), float(cloud[:, 0].max())

    def swept_cup_margins(group, axis_yz):
        vertices = np.vstack([a.xyz for a in group])
        r = float(np.linalg.norm(vertices[:, 1:] - axis_yz, axis=1).max())
        lo, hi = vertices[:, 0].min(), vertices[:, 0].max()
        result = {}
        for p in changed:
            facet_gap = radial_min(p.xyz, p.faces, axis_yz) - r
            facet_x = p.xyz[p.faces, 0]
            facet_axial = np.maximum(
                0, np.maximum(lo - facet_x.max(1), facet_x.min(1) - hi)
            )
            result[p.name] = {
                "radial_mm": float(facet_gap.min()),
                "axial_mm": float(facet_axial.min()),
                "separation_lower_mm": float(
                    np.hypot(np.maximum(facet_gap, 0), facet_axial).min()
                ),
            }
        return result

    margins = swept_cup_margins(cup, center)
    condenser_cup = [a for a in own if a.group == "Cup"]
    condenser_margins = swept_cup_margins(condenser_cup, pos[1:])
    assert (
        len(condenser_cup) == 12
        and min(v["separation_lower_mm"] for v in condenser_margins.values()) > 0.3
    ), condenser_margins
    assert min(v["separation_lower_mm"] for v in margins.values()) > 1.2, margins
    # For every moving stay part, this radial separation also holds at every
    # position in the axial removal stroke, independently of both cup phases.
    assert (
        min(margins[p.name]["radial_mm"] for p in changed if p.instance_root == C) > 1.2
    )
    contacts = {key(a): hits(a, [p for p in parts if a is not p]) for a in changed}
    allowed = set(
        "Condenser height/" + n
        for n in patch.SHIFTED + ("Housing • warm pearl jacket",)
    )
    allowed.update(key(a) for a in changed)
    allowed.add("Stand/FR | gearbox left jaw")
    assert all(set(s) <= allowed for s in contacts.values()), contacts

    def obj(n):
        return next(
            p
            for p in parts
            if p.name == n and (n not in patch.SHIFTED or p.instance_root == C)
        )

    def local(v):
        return (v - pos) @ rot

    def w(v):
        return np.array(v) @ rot.T + pos

    # Check each loaded screw enters real receiving stock over the specified
    # length, with the pass-through aperture and threaded-envelope radius
    # measured from reviewed triangles on two orthogonal radial directions.
    def wall(q, origin, direction, maxdist=12):
        pt, _, idx, d = c.mounts.surface(q).ray_cast(
            Vector(origin), Vector(direction), maxdist
        )
        assert idx is not None, (q.name, origin, direction)
        return float(d)

    def bore(q, pt, dirs):
        return [wall(q, pt, vec) for vec in dirs]

    bridge = obj(patch.BRIDGE)
    keeper = obj(patch.KEEPER)
    obj(patch.FORK)
    nut = obj("Condenser | internal saddle nutplate")
    bolt_checks = {}
    stud = next(a for a in own if a.name == "Stay • M4 clamping stud")
    s = local(stud.xyz)
    assert abs(s[:, 2].min() + 4.8) < 0.001
    bk = bore(bridge, w([0, -31, -2]), [rot[:, 0], rot[:, 1]])
    assert max(abs(v - 2.05) for v in bk) < 0.025, bk
    bolt_checks["M4"] = {
        "nominal_inserted_depth_mm": float(-s[:, 2].min()),
        "credited_full_thread_after_entry_and_tip_mm": 4.1,
        "nominal_bore_witnesses_mm": bk,
    }
    jacket = next(a for a in own if a.name == "Housing • warm pearl jacket")
    for sx, n in zip((-6.65, 6.65), ("left", "right")):
        p = obj("Condenser | " + n + " saddle screw M2")
        v = local(p.xyz)
        assert v[:, 1].max() > -20.01 and v[:, 1].min() < -29.99
        b = bore(nut, w([sx, -22, 24]), [rot[:, 0], rot[:, 2]])
        through = bore(
            jacket,
            w([sx, -23.9, 24]),
            [rot @ np.array([math.cos(t), 0, math.sin(t)]) for t in (0.36, 1.17)],
        )
        assert (
            max(abs(d - 1.02) for d in b) < 0.01
            and max(abs(d - 1.12) for d in through) < 0.01
        ), (b, through)
        bolt_checks["M2 " + n] = {
            "minimum_full_diameter_overlap_mm": float(
                min(v[:, 1].max(), -20.25) + math.sqrt(23.80**2 - (abs(sx) + 1.0) ** 2)
            ),
            "nutplate_bore_witnesses_mm": b,
            "jacket_bore_witnesses_mm": through,
        }
    for y, pname in zip((10.0, 22.0), patch.SCREWS):
        b = bore(keeper, [-44.9, y, 58], [(0, 1, 0), (1, 0, 0)])
        f = bore(bridge, [-44.9, y, 70], [(0, 1, 0), (1, 0, 0)])
        assert (
            max(abs(v - 1.52) for v in b) < 0.012
            and max(abs(v - 1.7) for v in f) < 0.012
        )
        screw = obj(pname)
        overlap = min(screw.high[2], 60) - max(screw.low[2], 55.5)
        assert abs(overlap - 4) < 0.002
        bolt_checks[pname] = {
            "nominal_tapped_overlap_mm": float(overlap),
            "tapped_envelope_and_through_bore_radii_mm": [b, f],
        }
    # Continuous access gauges, with the M4 head swept across its full removal.
    toolcases = {
        "M4 25 mm straight driver": cyl(w([0, -31, 0]), rot[:, 2], 2.0, 9.85, 34.85),
        "M4 14 mm cap withdrawal": cyl(w([0, -31, 0]), rot[:, 2], 3.81, 6.84, 23.7),
    }
    for sy in (10.0, 22.0):
        toolcases["M3 driver " + str(sy)] = cyl(
            np.array([-44.9, sy, 0]), [0, 0, 1], 1.8, 75.1, 95.1
        )
    for sx in (-6.65, 6.65):
        toolcases["M2 driver " + str(sx)] = cyl(
            w([sx, 0, 24]), rot[:, 1], 1.1, -45.05, -30.05
        )
    service = {}
    for n, g in toolcases.items():
        test = [
            a
            for a in parts
            if not (
                n.startswith("M4 14")
                and a.instance_root == C
                and a.name in ("Stay • flush M4 cap", "Stay • M4 clamping stud")
            )
        ]
        service[n] = hits(g, test)
    print("SERVICE", service, flush=True)
    # Circuits disconnected at the condenser housing before moving it. Include
    # the actual grip interface; only cuff/knob running contacts are expected.
    fixed = [
        a
        for a in other
        if not a.name.startswith(C + " • cable backshell")
        and not a.name.startswith(C + " • tail relief")
        and not a.name.startswith(C + " • plug contact")
        and not a.name.startswith(C + " • expansion link")
    ]
    stroke = 18.0
    dx = rot[:, 2]
    withdraw = {}
    lift_off = {}
    for a in own:
        if a.name in (
            "Stay • M4 clamping stud",
            "Stay • flush M4 cap",
            "Stay • clamp washer",
        ):
            continue
        a1 = a.low + np.minimum(dx * stroke, 0)
        a2 = a.high + np.maximum(dx * stroke, 0)
        candidates = [
            b
            for b in fixed
            if (b.low < a2 + 0.001).all() and (b.high > a1 - 0.001).all()
        ]
        if candidates:
            seated = hits(prism(a, dx * 0.035), candidates)
            if seated:
                lift_off[a.name] = seated
            g = prism(a, dx * (stroke - 0.035), dx * 0.035)
            result = hits(g, candidates)
            if result:
                withdraw[a.name] = result
    print("WITHDRAW", withdraw, flush=True)
    # Stressed focus travel includes 0.5 mm beyond the two modeled hard trips.
    stage = [
        p
        for p in parts
        if p.name.startswith(
            (
                "Mechanical stage • monolithic",
                "Stage saddle •",
                "Stage saddle bracket",
                "FR | stage clamp",
                "FR | pressure",
                "FR | opaque",
                "FR | shim",
            )
        )
    ]
    stage_hits = {}
    for a in stage:
        b = prism(a, np.array([0.0, 0.0, 9]), np.array([0.0, 0.0, -6.5]))
        overlaps = hits(b, changed)
        if overlaps:
            stage_hits[a.name] = overlaps
    print("STAGE", stage_hits, flush=True)
    condenser_motion = [
        p
        for p in parts
        if p.name
        in (
            "Condenser carrier",
            "Abbe condenser",
            "Condenser top lens",
            "Condenser • removable carrier arm",
        )
    ]
    condenser_motion_hits = {}
    for p in condenser_motion:
        swept = prism(p, np.array([0.0, 0.0, 4.0]), np.array([0.0, 0.0, -2.0]))
        obstructions = hits(swept, changed)
        if obstructions:
            condenser_motion_hits[p.name] = obstructions
    assert len(condenser_motion) == 4 and not condenser_motion_hits, (
        condenser_motion,
        condenser_motion_hits,
    )
    xy = [
        p
        for p in stage
        if p.name.startswith(("Mechanical stage • monolithic", "Stage saddle •"))
    ]
    xy_height = float(min(p.low[2] for p in xy) - 6.5 - max(p.high[2] for p in changed))
    assert xy_height > 0, xy_height
    calcs = {
        "condenser_height_proxy_mm": [-2.0, 2.0],
        "translated_condenser_parts": [p.name for p in condenser_motion],
        "condenser_height_intersections": condenser_motion_hits,
        "full_xy_combined_lowest_stage_z_separation_mm": xy_height,
        "condenser_station_full_cup_turn": condenser_margins,
    }
    report = dict(
        moving_neighbors=calcs,
        geometry_inputs={f.name: sha(f) for f in sorted((HERE / "cad").iterdir())},
        source=SHA,
        native_sha256=sha(native),
        station_transforms_preserved=9,
        common_core_and_cup_rows_preserved=sum(before.values()),
        rotating_coarse_cup_parts=len(cup),
        coarse_cup_axis_yz_mm=center.tolist(),
        coarse_cup_swept_radius_mm=radius,
        coarse_cup_axial_bounds_x_mm=[xmin, xmax],
        donor_washer_intersection=old_interference,
        coarse_cup_360_bounds=margins,
        seated_contacts=contacts,
        measured_fasteners=bolt_checks,
        service_gauges=service,
        axial_withdrawal_mm=stroke,
        withdrawal_intersections=withdraw,
        initial_lift_off_contacts=lift_off,
        stage_travel_mm=[-6.5, 2.5],
        stage_swept_objects=[a.name for a in stage],
        stage_sweep_hits=stage_hits,
    )
    assert not any(service.values()), service
    assert all(
        all(n == "Stand/Condenser height • 16 mm grip" for n in names)
        and name == "small • ribbed cuff"
        for name, names in withdraw.items()
    ), withdraw
    for name, touched in lift_off.items():
        intended = {
            "Stay • compliant shoe": {"Stand/" + patch.BRIDGE},
            "small • ribbed cuff": {"Stand/Condenser height • 16 mm grip"},
        }
        assert set(touched) <= intended.get(name, set()), (name, touched)
    assert not stage_hits, stage_hits
    out.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    run(
        Path(sys.argv[sys.argv.index("--") + 1])
        if "--" in sys.argv
        else HERE / "review/clearance.json"
    )
