"""Reopen the fitted workstation and independently check geometry, load stops and service tools."""

from collections import Counter
from pathlib import Path
import hashlib
import importlib.util
import json
import sys
import bpy
import numpy as np
from mathutils import Vector

HERE = Path(__file__).resolve().parent


def module(name, p):
    s = importlib.util.spec_from_file_location(name, p)
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m


patch = module("stay_patch", HERE / "apply.py")
q = module("stay_native_geometry", HERE.parent / "remote-linkage/condenser/check.py")
c = q.c
FRAMES = (350, 431, 495, 803, 1211)


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def ray(part, origin, dir):
    _, _, fi, d = c.mounts.surface(part).ray_cast(Vector(origin), Vector(dir), 40)
    assert fi is not None, (part.name, origin, dir)
    return float(d)


def handle_sector(m, x, theta, width):
    # Convex polar sector padded by a square containing an R1.10 mm ball.
    # Chord sagitta <0.05 mm, covered by 0.10 mm extra radial length.
    ts = np.radians(np.linspace(theta, theta + width, 31))
    points = np.vstack(([[0.0, 0.0]], 46 * np.stack((np.cos(ts), np.sin(ts)), axis=1)))
    base = np.concatenate(
        [points + [dx, dz] for dx in (-1.10, 1.10) for dz in (-1.10, 1.10)]
    )
    vals = sorted(set(map(tuple, base)))

    def cross(a, b, d):
        return (b[0] - a[0]) * (d[1] - a[1]) - (b[1] - a[1]) * (d[0] - a[0])

    def half(seq):
        out = []
        for pt in seq:
            while len(out) > 1 and cross(out[-2], out[-1], pt) <= 0:
                out.pop()
            out.append(pt)
        return out[:-1]

    outline = half(vals) + half(reversed(vals))
    v = np.array([[x + a, y, 24 + b] for y in (-54.5, -40.1) for a, b in outline])
    n = len(outline)
    faces = []
    for i in range(1, n - 1):
        faces.extend([(0, i + 1, i), (n, n + i, n + i + 1)])
    for i in range(n):
        j = (i + 1) % n
        faces.extend([(i, j, j + n), (i, j + n, i + n)])
    return q.mesh("bend and lever swept sector", v @ m[:3, :3].T + m[:3, 3], faces)


def poses(parts, station, m, tools):
    own = {p.name: p for p in parts if p.instance_root == station}

    def wc(x, y, z):
        return np.array([x, y, z]) @ m[:3, :3].T + m[:3, 3]

    def cyl(x, y, z, axis, r, lo, hi):
        return q.cyl(wc(x, y, z), m[:3, axis], r, lo, hi)

    def hits(solid, exclude=()):
        return q.hits(
            solid,
            [
                p
                for p in parts
                if not (p.instance_root == station and p.name in exclude)
            ],
        )

    fork = own[patch.FORK]
    plate = own[patch.KEY]
    deck = own["Cartridge | Seat with four-way lead comb"]
    fixed = own[patch.JACKET]
    allowed = {
        patch.FORK: set(
            (*patch.SCREWS, "Stay • clamp washer", "Stay • compliant shoe")
        ),
        patch.KEY: set(),
        **{n: {patch.FORK} for n in patch.SCREWS},
    }
    solid_contacts = {}
    for n, permitted in allowed.items():
        actual = hits(own[n], (n,))
        assert set(actual) <= {station + "/" + name for name in permitted}, (
            station,
            n,
            actual,
        )
        solid_contacts[n] = actual
    if not tools:
        return {"contacts": solid_contacts}
    bolt = {}
    for x, name in zip((-6.65, 6.65), patch.SCREWS):
        walls = {
            n: ray(p, wc(x, y, 24), m[:3, 2])
            for n, p, y in (
                ("jacket", fixed, -23.88),
                ("fork", fork, -26.4),
                ("thread_envelope", plate, -22),
            )
        }
        assert all(
            abs(walls[k] - v) < 0.015
            for k, v in (("jacket", 1.12), ("fork", 1.12), ("thread_envelope", 1.02))
        ), walls
        # Starting outside the head avoids counting its occupied drive cavity.
        short = cyl(x, 0, 24, 1, 1.10, -54.5, -30.01)
        h = hits(short, (name,))
        # Test the full screw head withdrawal outside its seat, including passing
        # the front of the counterbore. The fork is checked independently below.
        head = cyl(x, 0, 24, 1, 1.905, -40.10, -28.001)
        blockers = hits(head, (name, patch.FORK))
        assert not blockers, (station, name, blockers)
        pocket = ray(fork, wc(x, -28.6, 24), m[:3, 2])
        assert pocket > 2.07
        # A clear 120° sector admits a 60° working arc at any initial hex clock.
        angle = None
        if not h:
            for theta in range(0, 360, 15):
                if not hits(handle_sector(m, x, theta, 120), (name,)):
                    angle = theta
                    break
        # T1: R4.80 ×6 body, 3.2 projecting AF1.49 tip. All clockings and
        # 4.4 mm threaded release plus 1.1 mm straight reindex/extraction.
        thumb_body = hits(cyl(x, 0, 24, 1, 5.25, -45.0, -31.7), (name,))
        thumb_bit = hits(cyl(x, 0, 24, 1, 1.10, -38.5, -30.01), (name,))
        assert not thumb_body and not thumb_bit, (station, name, thumb_body, thumb_bit)
        # Head and screw can also be serviced on an isolated bench.
        bolt[name] = {
            "bore_radii_mm": walls,
            "counterbore_radius_mm": pocket,
            "thumb_key_full_turn_plus_thread_release_contacts": thumb_body + thumb_bit,
            "screw_withdrawal_10mm_blockers": blockers,
            "complete_45x14_L_key_sweep_start_deg": angle,
            "L_key_axis_blockers": h,
            "straight_45mm_shaft_blockers": hits(
                cyl(x, 0, 24, 1, 1.1, -75.02, -30.02), (name,)
            ),
        }

    # Test the error motion against both actual walls. Each shift gives the nominal
    # clearance; larger translated probes must strike the appropriate wall/land.
    def moved_hit(shift):
        v = plate.xyz + np.array(shift) @ m[:3, :3].T
        return c.solid_hit(q.mesh("translated nutplate", v, plate.faces), deck)

    probes = {
        str(shift): moved_hit(shift)
        for shift in (
            (-0.03, 0, 0),
            (0.03, 0, 0),
            (-0.075, 0, 0),
            (0.075, 0, 0),
            (0, 0, -0.06),
            (0, 0, 0.06),
            (0, 0, -0.13),
            (0, 0, 0.13),
        )
    }
    assert list(probes.values()) == [
        False,
        False,
        True,
        True,
        False,
        False,
        True,
        True,
    ], (station, probes)
    # Unlike the hard-stop probes above, model assembly with the jacket already off.
    # Continuous -Y withdrawal on an isolated common cartridge, retained cup on stand.
    retained = [
        p
        for p in parts
        if p.instance_root == station
        and p.core
        and p.name not in patch.NEW
        and not p.name.startswith(
            ("Stay •", "Housing •", "Cable port •", "Release •", "Handwheel •")
        )
    ]
    assert len(retained) == 240, (station, len(retained))
    pk = q.prism(plate, -m[:3, 1] * 8.0)
    assert not q.hits(pk, retained), (station, q.hits(pk, retained))
    nut = next(p for p in parts if p.name == station + " • captive M4 nut")
    m4stud = own["Stay • M4 clamping stud"]

    def zr(part):
        z = ((part.xyz - m[:3, 3]) @ m[:3, :3])[:, 2]
        return float(z.min()), float(z.max())

    sn, sx = zr(m4stud)
    nn, nx = zr(nut)
    nutradius = ray(nut, wc(0, -46, -2.7), m[:3, 0])
    engaged = min(sx, nx) - max(sn, nn)
    assert abs(engaged - 3.2) < 0.01 and abs(nutradius - 2.05) < 0.015
    m4 = hits(cyl(0, -46, 0, 2, 2.0, 9.85, 34.85))
    out4 = hits(
        cyl(0, -46, 0, 2, 3.805, 6.81, 23.70),
        ("Stay • M4 clamping stud", "Stay • flush M4 cap"),
    )
    short_back = hits(
        cyl(0, -46, 0, 2, 3.805, 6.81, 15.25),
        ("Stay • M4 clamping stud", "Stay • flush M4 cap"),
    )
    return {
        "contacts": solid_contacts,
        "M2_service": bolt,
        "M4_receiving_nut": nut.name,
        "M4_contact_length_mm": engaged,
        "M4_thread_envelope_radius_mm": nutradius,
        "M4_head_5_55mm_backout_blockers": short_back,
        "M4_driver_25mm_blockers": m4,
        "M4_head_withdrawal_blockers": out4,
        "translated_key_vs_deck_positive_controls": probes,
        "open_bench_nutplate_withdrawal_mm": 8,
        "open_bench_retained_geometry_count": len(retained),
        "open_bench_withdrawal_contacts": [],
    }


def signature(parts, which):
    return Counter(
        (p.instance_root, p.name, p.local, p.matrix.astype("<f4").tobytes())
        for p in parts
        if p.instance_root == "Condenser height"
        or p.instance_root is None
        or p.name not in which
    )


def main():
    native = Path(bpy.data.filepath)
    dest = HERE / "review/native-fit.json"
    if "--" in sys.argv:
        dest = Path(sys.argv[sys.argv.index("--") + 1])
    bpy.ops.wm.open_mainfile(filepath=str(patch.BASE))
    assert (
        sha(patch.BASE)
        == "f5d0e00405acfcd0c060b7051d38ee4b2b0b18c9d02db6f566a042ef27917b9b"
    )
    orig = {}
    for frame in FRAMES:
        bpy.context.scene.frame_set(frame)
        parts, _ = c.gather()
        orig[frame] = signature(parts, patch.OLD)
    station_transforms = c.stationdata()
    del parts
    bpy.ops.wm.open_mainfile(filepath=str(native))
    c.physical_deps()
    proof = {}
    for frame in FRAMES:
        bpy.context.scene.frame_set(frame)
        parts, _ = c.gather()
        st = c.stationdata()
        assert len(st) == 9 and all(
            np.array_equal(st[n][1], v[1]) for n, v in station_transforms.items()
        )
        assert orig[frame] == signature(parts, patch.NEW), frame
        states = {}
        for n, (_, m) in st.items():
            if n != "Condenser height":
                states[n] = poses(parts, n, m, frame == 350)
        proof[frame] = dict(
            unchanged_visible_instances=sum(orig[frame].values()), active=states
        )
        print("FRAME", frame, flush=True)
    dest.write_text(
        json.dumps(
            dict(donor_sha256=sha(patch.BASE), native_sha256=sha(native), frames=proof),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
