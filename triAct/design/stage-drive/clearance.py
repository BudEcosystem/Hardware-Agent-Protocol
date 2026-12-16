"""Exact triangle distance on conservative belt, pulley and idler service envelopes."""

import hashlib
import json
import math
import sys
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layout import AXES, Drive

P = Path(__file__).resolve().parent


def mesh(v, f):
    import fcl

    m = fcl.BVHModel()
    m.beginModel(len(v), len(f))
    m.addSubModel(np.asarray(v, float), np.asarray(f, np.int32))
    m.endModel()
    return fcl.CollisionObject(m)


def tube(v, zlo, zhi, holes=False):
    n = len(v)
    v = np.array(v)
    if holes:
        # Inner and outer perimeter use the same stations.
        a, b = v[:, 0], v[:, 1]
        pts = np.vstack(
            [
                np.column_stack((xy, np.full(n, z)))
                for xy, z in ((a, zlo), (a, zhi), (b, zhi), (b, zlo))
            ]
        )
        fs = []
        for i in range(4):
            j = (i + 1) % 4
            for h in range(n):
                k = (h + 1) % n
                fs.extend(
                    [
                        [i * n + h, i * n + k, j * n + k],
                        [i * n + h, j * n + k, j * n + h],
                    ]
                )
    else:
        pts = np.vstack([np.column_stack((v, np.full(n, z))) for z in (zlo, zhi)])
        fs = []
        for j in range(n):
            k = (j + 1) % n
            fs.extend([[j, k, n + k], [j, n + k, n + j]])
        fs += [[0, j + 1, j] for j in range(1, n - 1)] + [
            [n, n + j, n + j + 1] for j in range(1, n - 1)
        ]
    return pts, np.asarray(fs)


def query(tmp):
    import fcl

    with np.load(tmp, allow_pickle=False) as allm:
        ms = [
            (name, np.array(allm[f"v{i}"]), np.array(allm[f"f{i}"]))
            for i, name in enumerate(allm["names"].tolist())
        ]
    boxes = [(v.min(0), v.max(0)) for _, v, _ in ms]
    cache = {}

    def nearest(env, ignore):
        v, f = env
        lo = v.min(0)
        hi = v.max(0)
        obj = mesh(v, f)
        gaps = sorted(
            (np.linalg.norm(np.maximum(np.maximum(lo - h, hlo - hi), 0)), i)
            for i, (hlo, h) in enumerate(boxes)
        )
        best = 100.0
        subject = ""
        for lb, i in gaps:
            if lb > best + 0.0001:
                break
            name, verts, faces = ms[i]
            if ignore(name):
                continue
            if i not in cache:
                cache[i] = mesh(verts, faces)
            gap = fcl.distance(
                obj, cache[i], fcl.DistanceRequest(), fcl.DistanceResult()
            )
            if gap < best:
                best = gap
                subject = name
        return dict(lower_mm=float(best), neighbour=subject)

    rows = {}
    for a in AXES:
        g = Drive(a)
        z = g.z
        pre = "Stage trial | " + a + " "
        # Conservative physical all-phase ring: tooth tips, tracking offset and curve sag added.
        s = np.unique(
            np.r_[np.linspace(0, g.L, int(g.L / 0.25), endpoint=False), g.stations[:-1]]
        )
        ext = g.world(g.sample(s, g.back + 0.008))
        inn = g.world(g.sample(s, g.land - 0.708))
        env = tube(np.stack([ext, inn], axis=1), z - 2.20, z + 2.20, True)

        def skip(name):
            return name in [
                pre + str(k)
                for k in [
                    "4 mm toothed belt",
                    "slit piloted knob pulley",
                    "integral cup arbor and pulley",
                    "backside 626-2Z shielded outer race",
                ]
            ]

        rows[a + " all moving teeth to all other parts"] = nearest(env, skip)

        def intact(name):
            return (
                name.startswith(pre + "idler ")
                or name.startswith(pre + "backside 626-2Z")
                or name
                in (
                    pre + "4 mm toothed belt",
                    pre + "reaction jaw and slotted bearing bridge",
                )
            )

        # Fully translates outer bearing, head, washer and nut; upper/remote neighbouring parts included.
        positions = [g.world([g.C / 2, v]) for v in (g.y - 2.0, g.r + g.ri + 0.65)]
        u = positions[1] - positions[0]
        u = u / np.linalg.norm(u)
        v = np.array([-u[1], u[0]])
        cells = []
        seat = 8.9 if a == "AX04" else 11.8
        for radius, z1, z2 in [
            (9.50, -3, 3),
            (4.45, -4.7, -3),
            (4.35, 3, 4.90),
            (4.4, seat, seat + 4.2),
        ]:
            # Circumscribe each semicircle, preserve the two straight sides.
            r = (radius + 0.001) / math.cos(math.pi / 96)
            aa = np.linspace(-math.pi / 2, math.pi / 2, 49)
            outline = np.vstack(
                (
                    positions[1]
                    + r * (np.cos(aa)[:, None] * u + np.sin(aa)[:, None] * v),
                    positions[0]
                    + r * (-np.cos(aa)[:, None] * u - np.sin(aa)[:, None] * v),
                )
            )
            cells.append(nearest(tube(outline, z + z1, z + z2), intact))
        rows[a + " idler throughout take-up slot"] = min(
            cells, key=lambda x: x["lower_mm"]
        )
    rows["independent X and Y take-up towers, any pair of offsets"] = dict(
        lower_mm=(131 - 4.7) - (111 + 8.9 + 4.2),
        neighbour="vertical separation across entire service slots",
    )
    files = [
        P / "cad/Stage-drive-first-article.step",
        P / "review/Stage-drive-study.blend",
    ]
    hashes = [hashlib.sha256(x.read_bytes()).hexdigest() for x in files]
    result = dict(
        step_sha256=hashes[0],
        native_sha256=hashes[1],
        regions=rows,
        pass_all=all(r["lower_mm"] > 0 for r in rows.values()),
    )
    (P / "review/running-clearances.json").write_text(
        json.dumps(result, indent=2) + "\n"
    )
    print(rows, flush=True)
    assert result["pass_all"], rows


if __name__ == "__main__":
    if "--export" in sys.argv:
        import fit
        import tempfile
        import subprocess

        ps, _ = fit.native.gather()
        needed = []
        data = {}
        for q in ps:
            if np.any(q.low > [145, 38, 173]) or np.any(q.high < [25, -116, 83]):
                continue
            name = (q.instance_root + " / " if q.instance_root else "") + q.name
            k = len(needed)
            needed.append(name)
            data[f"v{k}"] = q.xyz
            data[f"f{k}"] = q.faces
        with tempfile.TemporaryDirectory() as t:
            file = Path(t) / "native.npz"
            np.savez(file, names=needed, **data)
            subprocess.run(
                [
                    "uv",
                    "run",
                    "--offline",
                    "--no-project",
                    "--python",
                    "3.12",
                    "--with",
                    "python-fcl",
                    "python",
                    __file__,
                    str(file),
                ],
                check=True,
            )
    else:
        query(sys.argv[1])
