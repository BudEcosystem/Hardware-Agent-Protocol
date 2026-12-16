"""Native solids swept through board lift and tool approaches at both ends of travel."""

from pathlib import Path
import hashlib
import json
import sys
import bmesh
import numpy as np

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
import build  # noqa: E402
from geometry import SOURCES, uvw, world  # noqa: E402

sys.path.insert(0, str(P.parent / "service-fit/workstation"))
import check as w  # noqa: E402
from types import SimpleNamespace  # noqa: E402


def hull(name, coords):
    bm = bmesh.new()
    for p in np.unique(np.round(coords, 6), axis=0):
        bm.verts.new(p)
    bmesh.ops.convex_hull(bm, input=list(bm.verts), use_existing_faces=False)
    bmesh.ops.triangulate(bm, faces=list(bm.faces))
    bm.verts.index_update()
    vs = np.array([tuple(v.co) for v in bm.verts])
    fs = np.array([[v.index for v in f.verts] for f in bm.faces], dtype=int)
    bm.free()
    return SimpleNamespace(
        name=name, xyz=vs, faces=fs, low=vs.min(0), high=vs.max(0), tree=None
    )


def swept_surface(p, d):
    # The union of the swept source triangle prisms preserves internal slots of a formed flag.
    # Its start/end caps and every edge extrusion enclose each prism without filling its concavities.
    count = len(p.xyz)
    faces = np.asarray(p.faces)
    sides = set()
    for a, b, c in faces:
        sides.update(
            (tuple(sorted((a, b))), tuple(sorted((b, c))), tuple(sorted((c, a))))
        )
    wall = [
        tri for a, b in sides for tri in ((a, b, b + count), (a, b + count, a + count))
    ]
    xyz = np.vstack((p.xyz, p.xyz + d))
    return SimpleNamespace(
        name=p.name,
        xyz=xyz,
        faces=np.vstack((faces, faces[:, ::-1] + count, wall)),
        low=xyz.min(0),
        high=xyz.max(0),
        tree=None,
    )


def blockers(obj, parts, exclusions):
    return sorted(
        {
            p.name
            for p in parts
            if p.name not in exclusions
            and np.all(p.low <= obj.high)
            and np.all(p.high >= obj.low)
            and w.solid_hit(obj, p)
        }
    )


def tube_pts(origin, axis, r, travel):
    tangent = np.eye(3)[np.argmin(abs(axis))]
    a = np.cross(axis, tangent)
    a /= np.linalg.norm(a)
    b = np.cross(axis, a)
    return np.array(
        [
            origin + d * axis + r * (np.cos(t) * a + np.sin(t) * b)
            for t in np.linspace(0, 2 * np.pi, 33)[:-1]
            for d in (0.0, travel)
        ]
    )


def main():
    iris, beam = build.mechanisms()
    rows = {}
    for theta, q, h in [(-40, -1, -2), (40, 1, 2), (0, 0, 0)]:
        iris.height(h)
        iris.pose(theta)
        beam.pose(q)
        ps, _ = w.gather()
        for st in SOURCES:
            prefix = build.PRE + st + " | "
            e, u, v, n = uvw(st)

            def names(seq):
                return {prefix + k for k in seq}

            board = names(
                (
                    "UB0240 nominal slotted PCB",
                    "Autofocus lens package",
                    "Optical window",
                    "Micro harness header",
                )
            )
            hardware = names(
                (
                    "M2 board bolt 1",
                    "M2 board bolt 2",
                    "M2 board nut 1",
                    "M2 board nut 2",
                    "Cable termination boot",
                    "USB proximal cable",
                )
            )
            res = {}
            for p in ps:
                if p.name not in board:
                    continue
                env = hull(
                    "board withdrawal",
                    np.concatenate((p.xyz + 0.14 * n, p.xyz + 8.0 * n)),
                )
                res["normal lift 8.0 mm " + p.name] = blockers(
                    env, ps, board | hardware
                )
            for i, (x, y) in enumerate(((-19.6, -2.1), (30.6, -2.1))):
                tip = world(st, x, y, -3.65)
                probe = hull("socket tool", tube_pts(tip, n, 0.82, 20))
                res["M2 cap tool " + str(i + 1)] = blockers(
                    probe, ps, names(("M2 board bolt " + str(i + 1),))
                )
            flag = (
                "Lever spring saddle and flag"
                if st == "iris"
                else "Selector shaft spring and formed flag"
            )
            host = "Aperture iris lever" if st == "iris" else "Phototube beam selector"
            direction = np.array((0.0, 0.0, -1.0) if st == "iris" else (0.0, -1.0, 0.0))
            flagp = next(o for o in ps if o.name == prefix + flag)
            probe = swept_surface(flagp, 5 * direction)
            res["5 mm release from actual OEM shaft"] = blockers(
                probe,
                ps,
                {
                    host,
                    prefix + flag,
                    prefix + "Tag " + ("12" if st == "iris" else "22"),
                },
            )
            rows[st + " " + str(theta)] = res
    bad = {g: {k: v for k, v in res.items() if v} for g, res in rows.items()}
    print("BLOCKERS", bad)
    receipt = dict(
        native_sha256=hashlib.sha256(build.OUT.read_bytes()).hexdigest(),
        results=rows,
        method="Continuous convex swept envelopes, purchased board components individually, both board screws/nuts and unplugged cable removed. Bounds omit the first 0.14 mm of board lift off normal seats. Socket approach cylinder Ø1.64 ×20.0 mm; OEM witness flag spring release 5 mm via triangle-prism sweeps, maintaining its concavities. Shaft intentional contact is excluded on removal.",
    )
    (P / "review/service.json").write_text(json.dumps(receipt, indent=2) + "\n")
    expected = {key: {} for key in bad}
    expected["beam -40"] = {
        "5 mm release from actual OEM shaft": ["Binocular prism carrier.001"]
    }
    assert bad == expected, bad


if __name__ == "__main__":
    main()
