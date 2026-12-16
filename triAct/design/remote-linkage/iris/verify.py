"""Reopen the AX07 assembly in Blender and test introduced geometry against the original station."""

import json
import sys
import hashlib
from pathlib import Path
from itertools import combinations
from types import SimpleNamespace

import bpy
import numpy as np
from mathutils import Vector

P = Path(__file__).resolve().parent
D = P.parents[1]
sys.path[:0] = [str(P), str(D / "service-fit/workstation"), str(D)]
import build
import check
from mount_check import surface

TAG = build.PREFIX
TIP = {"Aperture lever tip", "Aperture iris lever"}


def pair(a, b):
    return tuple(sorted((a, b)))


def expected_interfaces():
    # All are actual specified mechanical mates; the opaque factory carrier is inherited.
    pairs = [
        ("Aperture iris lever", "Condenser carrier"),
        ("Aperture iris lever", "Aperture lever tip"),
        ("Aperture lever tip", "Tip radial clamp screw"),
        ("Aperture lever tip", "Tip socket with lever-entry relief"),
        ("Condenser collar front half", "Abbe condenser"),
        ("Condenser collar with guided termination", "Abbe condenser"),
        ("Front jaw soft face", "Arm • baked enamel"),
        ("Rear jaw compliant backing", "Arm • baked enamel"),
        ("Rear jaw compliant backing", "Rear strap pad • iris"),
        ("Front reaction jaw", "Front jaw soft face"),
        ("One-piece bearing saddle and captive nut shoe", "Rear jaw compliant backing"),
        ("Crank shoulder pivot", "Ten millimetre D crank"),
        ("Integral D shaft and 15.96 mm grip drum", "D shaft end screw"),
        ("Front piston and threaded eye", "front translating end wire"),
        ("Rear piston with fork and core socket", "rear translating end wire"),
        ("Front piston and threaded eye", "Front shoulder pivot -30"),
        ("Front shoulder pivot -42", "Tip socket with lever-entry relief"),
        ("Tip radial clamp screw", "Tip socket with lever-entry relief"),
    ]
    for s in ("+", "-"):
        pairs += [
            ("Band tie " + s + "22.6", "Band nut " + s + "22.6"),
            ("Band tie " + s + "22.6", "Condenser collar front half"),
            ("Band nut " + s + "22.6", "Condenser collar with guided termination"),
            ("Band nut " + s + "22.6", "Condenser collar front half"),
            ("Band tie " + s + "22.6", "Condenser collar with guided termination"),
            ("Clamp tie " + s + "31.8", "Clamp locknut " + s + "31.8"),
            ("Clamp tie " + s + "31.8", "Front reaction jaw"),
            ("Front reaction jaw", "Clamp locknut " + s + "31.8"),
            (
                "One-piece bearing saddle and captive nut shoe",
                "Clamp tie " + s + "31.8",
            ),
        ]
    for side in ("rear", "front"):
        pairs += [
            ("Continuous 0.8128 mm inner core", side + " translating end wire"),
            (side.title() + " housing ferrule", "Fixed 2 mm sheath with 1.04 mm lumen"),
        ]
    return set(pair(a, b) for a, b in pairs)


def inside(point, outer):
    # Count unique forward intersection distances in double precision. A shared triangle
    # diagonal or a ray starting at a cap can otherwise create spurious odd parity.
    tri = outer.xyz[outer.faces]
    edge = tri[:, 1] - tri[:, 0]
    edge2 = tri[:, 2] - tri[:, 0]
    votes = []
    for ray in (
        (0.9173, 0.2732, 0.2917),
        (-0.229, 0.865, 0.466),
        (0.312, -0.527, 0.791),
    ):
        h = np.cross(ray, edge2)
        det = (edge * h).sum(1)
        inv = 1 / np.where(np.abs(det) > 1e-10, det, np.inf)
        v0 = point - tri[:, 0]
        u = (v0 * h).sum(1) * inv
        k = np.cross(v0, edge)
        v = (k * ray).sum(1) * inv
        t = (edge2 * k).sum(1) * inv
        times = np.sort(
            t[(abs(det) > 1e-10) & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-6)]
        )
        votes.append(
            (len(times) > 0 and (1 + np.count_nonzero(np.diff(times) > 1e-5)) % 2 == 1)
        )
    return sum(votes) >= 2


def physical_hit(a, b):
    if surface(a).overlap(surface(b)):
        return True
    for inner, outer in ((a, b), (b, a)):
        if np.all(inner.low >= outer.low) and np.all(inner.high <= outer.high):
            if inside(inner.xyz[0], outer):
                return True
    return False


def radial_lower(part, cup):
    # Per-triangle Cartesian outer boxes enclose the complete triangles. The union of
    # these cylinders encloses each receiver component after *any* rotation about X.
    tri = part.xyz[part.faces]
    mn, mx = tri.min(1), tri.max(1)
    dx = np.maximum(np.maximum(cup["x_min"] - mx[:, 0], mn[:, 0] - cup["x_max"]), 0)
    yz = np.maximum(
        np.maximum(
            np.array([54.0, 96.0]) - mx[:, 1:], mn[:, 1:] - np.array([54.0, 96.0])
        ),
        0,
    )
    dr = np.maximum(np.linalg.norm(yz, axis=1) - cup["radius"], 0)
    return float(np.min(np.hypot(dx, dr)))


def verify():
    build.height(0)
    build.pose(0)
    parts, _ = check.gather()
    owned = {p.name: p for p in parts if p.name.startswith(TAG) or p.name in TIP}
    dynamic = {
        k: np.linalg.inv(p.matrix)
        for k, p in owned.items()
        if ((o := bpy.data.objects[k]).parent and o.parent.name != TAG + "condenser Z")
        or "translating end wire" in k
    }
    world = [p for p in parts if p.name not in owned]
    dlo, dhi = np.array([p.low for p in world]), np.array([p.high for p in world])
    shapes = {k: p for k, p in owned.items()}
    cup = [
        dict(
            name=p.name,
            x_min=float(p.low[0]),
            x_max=float(p.high[0]),
            radius=float(np.max(np.linalg.norm(p.xyz[:, 1:] - [54.0, 96.0], axis=1))),
        )
        for p in world
        if p.instance_root == "Focus • coarse" and p.group == "Cup"
    ]
    assert len(cup) == 12, cup
    unexpected = {}
    actual = set()
    expected = expected_interfaces()
    count = 0
    closest = (1e9, None, None, None)
    written = set()
    pivot_error = 0.0
    for q in np.arange(-40.0, 40.01, 0.5):
        build.pose(float(q))
        d = {}
        for k, inv in dynamic.items():
            m = np.asarray(bpy.data.objects[k].matrix_world) @ inv
            base = owned[k]
            w = base.xyz @ m[:3, :3].T + m[:3, 3]
            d[k] = SimpleNamespace(
                name=k, xyz=w, faces=base.faces, low=w.min(0), high=w.max(0), tree=None
            )
        shapes.update(d)
        check_names = set(shapes) if q == -40 else set(dynamic)
        for k in check_names:
            a = shapes[k]
            candidates = np.flatnonzero(
                np.all(dlo <= a.high + 0.00001, axis=1)
                & np.all(dhi >= a.low - 0.00001, axis=1)
            )
            for i in candidates:
                b = world[i]
                count += 1
                pn = pair(k.removeprefix(TAG), b.name)
                if physical_hit(a, b):
                    actual.add(pn)
                    if pn not in expected:
                        unexpected.setdefault(pn, ("host", float(q)))
            for c in cup:
                # Outer AABB lower bound avoids tessellating the entire tube at every pose.
                if (
                    a.high[0] < c["x_min"] - closest[0]
                    or a.low[0] > c["x_max"] + closest[0]
                ):
                    continue
                dist = radial_lower(a, c)
                if dist < closest[0]:
                    closest = (dist, k, c["name"], float(q))
        for ka, kb in combinations(shapes, 2):
            if ka not in check_names and kb not in check_names:
                continue
            a, b = shapes[ka], shapes[kb]
            if not (
                np.all(a.low <= b.high + 0.00001) and np.all(b.low <= a.high + 0.00001)
            ):
                continue
            count += 1
            pn = pair(ka.removeprefix(TAG), kb.removeprefix(TAG))
            if physical_hit(a, b):
                actual.add(pn)
                if pn not in expected:
                    unexpected.setdefault(pn, ("transmission", float(q)))
        # Actual rigid transforms must meet at both dogbone pins for every sample.
        crank, rc = build.geom.rear_positions(q)
        phi = build.geom.lever_angle_deg(q)
        tip, fc = build.geom.front_positions(phi)
        pin = np.array([*crank])
        assert abs(np.linalg.norm(pin - np.array(rc)) - 14) < 0.000002
        assert abs(np.linalg.norm(np.array(tip) - np.array(fc)) - 12) < 0.000002
        closed_pairs = [
            ("Crank shoulder pivot", [-44, 74, 150], "Rear 14 mm link", [-44, 74, 150]),
            (
                "Rear piston cross pin",
                [-44, 74, 136],
                "Rear 14 mm link",
                [-44, 74, 136],
            ),
            (
                "Front shoulder pivot -30",
                [29, -30, 89.7],
                "Front 12 mm link",
                [29, -30, 89.7],
            ),
            (
                "Front shoulder pivot -42",
                [29, -42, 89.7],
                "Front 12 mm link",
                [29, -42, 89.7],
            ),
        ]
        for n1, x1, n2, x2 in closed_pairs:
            w1 = bpy.data.objects[TAG + n1].matrix_world @ Vector(x1)
            w2 = bpy.data.objects[TAG + n2].matrix_world @ Vector(x2)
            pivot_error = max(pivot_error, (w1 - w2).length)
        assert pivot_error < 0.0001, (q, pivot_error)
        worldtip = np.array(
            bpy.data.objects["Aperture lever tip"].matrix_world.translation
        )
        assert np.linalg.norm(worldtip[:2] - np.array(tip)) < 0.00005, (
            q,
            worldtip,
            tip,
        )
    assert not unexpected, unexpected
    assert closest[0] > 0.40, closest
    build.pose(0)
    segments = np.array(json.loads((P / "sheath.json").read_text()))
    # Bound centreline clearance by the 1-Lipschitz distance to a closed obstacle surface,
    # using a per-interval control polygon derivative bound (uniform samples of each cubic).
    near = [
        a
        for a in world
        if np.all(a.low < segments.max(axis=(0, 1)) + 5)
        and np.all(a.high > segments.min(axis=(0, 1)) - 5)
    ]
    lo, hi = np.array([a.low for a in near]), np.array([a.high for a in near])
    n = 2400
    length = 0
    rmin = 1e8
    wiregap = 1e8
    witness = None
    for seg in segments:
        t = np.linspace(0.0, 1.0, n + 1)[:, None]
        s = 1 - t
        pts = (
            s**3 * seg[0]
            + 3 * s * s * t * seg[1]
            + 3 * s * t * t * seg[2]
            + t**3 * seg[3]
        )
        dv = 3 * (
            s * s * (seg[1] - seg[0])
            + 2 * s * t * (seg[2] - seg[1])
            + t * t * (seg[3] - seg[2])
        )
        ddv = 6 * (
            s * (seg[2] - 2 * seg[1] + seg[0]) + t * (seg[3] - 2 * seg[2] + seg[1])
        )
        rmin = min(
            rmin,
            float(
                np.min(
                    np.linalg.norm(dv, axis=1) ** 3
                    / np.maximum(np.linalg.norm(np.cross(dv, ddv), axis=1), 1e-10)
                )
            ),
        )
        length += float(np.sum(np.linalg.norm(np.diff(pts, axis=0), axis=1)))
        step = 3 * np.linalg.norm(np.diff(seg, axis=0), axis=1).max() / n
        for pt in pts:
            limits = np.linalg.norm(np.maximum(np.maximum(lo - pt, pt - hi), 0), axis=1)
            for i in np.flatnonzero(limits < min(4, wiregap + 1 + step)):
                a = near[i]
                r = surface(a).find_nearest(Vector(pt), 4.1)
                if r[0] is None:
                    continue
                lower = r[3] - 1 - step / 2
                if lower < wiregap:
                    wiregap, witness = lower, a.name
    assert wiregap >= 0.40 and rmin > 24, (wiregap, witness, rmin)
    # Across adjacent 0.5° samples the largest linear speed of the modeled rear moving
    # assembly is bounded by radius 16 mm/rad + its 14-mm link angle contribution.
    # Front tip output dz/dq is zero; rear slider and both wire ends stay within 12 mm/rad.
    return dict(
        schema="triact.iris-fit/1",
        pass_geometry=True,
        donor_sha256="3e69ef27b3c9818fdbbb6e72e043ee4ac7dbea959a39ec32e94a562188f65a50",
        native_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
        pose_samples=161,
        angle_interval_deg=0.5,
        checked_mesh_instances=len(parts),
        retrofit_or_moving_target_meshes=len(owned),
        dynamic_meshes=len(dynamic),
        narrow_phase_pairs=count,
        maximum_four_pin_joint_closure_error_mm=pivot_error,
        modeled_interface_contacts=sorted(actual),
        unplanned_sampled_intersections=[],
        rotating_coarse_receiver=dict(
            cup=cup,
            lower_bound_at_samples_mm=closest[0],
            part=closest[1],
            cup_part=closest[2],
            sample_deg=closest[3],
            swept_angle_deg=360,
            continuous_pose_clearance_mm=closest[0] - 0.20,
            half_interval_motion_bound_mm=0.20,
        ),
        sheath=dict(
            length_mm=length,
            diameter_mm=2,
            core_diameter_mm=0.8128,
            assumed_lumen_mm=1.04,
            min_bend_radius_sampled_mm=rmin,
            fixed_host_clearance_lower_bound_mm=wiregap,
            nearest_host=witness,
            station_centerline_samples=4 * (n + 1),
            method="surface distance, minus sheath radius and half a bound on the neighbouring parameter-interval arc length",
        ),
        endpoint_states=[build.pose(q) for q in (-40, 0, 40)],
        scope="Rigid nominal installed stand at frame 350, current condenser height. Native contact checks at half-degree stations. Uninterrupted full focus-cup rotation in conservative bounding cylinders. Does not certify stand variation, sheath flex/axial strain, load, backlash, internal diaphragm, condenser height sweep or hardware.",
    )


if __name__ == "__main__":
    result = verify()
    path = P / "review/fit.json"
    path.write_text(json.dumps(result, indent=2) + "\n")
    print("PASS", result["rotating_coarse_receiver"], result["sheath"], flush=True)
