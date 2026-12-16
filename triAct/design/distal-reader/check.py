"""Reopen the actual derivative and check each entire calibration quiet zone against installed native meshes."""

from itertools import product
from pathlib import Path
import hashlib
import json
import sys
import math
from types import SimpleNamespace
import bpy
import numpy as np

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
import build  # noqa: E402
from geometry import SOURCES, SIDE, QUIET, uvw  # noqa: E402

sys.path.insert(0, str(P.parent / "service-fit/workstation"))
import check as native  # noqa: E402


def sha(p):
    return hashlib.file_digest(open(p, "rb"), "sha256").hexdigest()


def bounds(name, vs, idx):
    arr = np.asarray(vs)
    return SimpleNamespace(
        name=name,
        xyz=arr,
        faces=np.asarray(idx),
        low=arr.min(0),
        high=arr.max(0),
        tree=None,
    )


def frustum(eye, target):
    # Entire square incl quiet zone, near clip 0.5 mm and far clip 0.04 mm from the ink.
    vec = target - eye
    vhat = vec / np.linalg.norm(vec, axis=1)[:, None]
    xyz = np.concatenate([eye + 0.5 * vhat, target - 0.04 * vhat])
    faces = [(0, 1, 2), (2, 3, 0), (4, 6, 5), (6, 4, 7)]
    for i in range(4):
        j = (i + 1) % 4
        faces.extend([(i, i + 4, j), (j, i + 4, j + 4)])
    return bounds("visibility volume", xyz, faces)


def broad(p, lo, hi):
    return np.flatnonzero(
        np.all(lo <= p.high + 1.0e-6, axis=1) & np.all(hi >= p.low - 1.0e-6, axis=1)
    )


def trans(st, index, theta, travel, h):
    loc = SOURCES[st]
    center = np.array(loc["centres"][index], float)
    if st == "beam":
        center[0] += travel if index == 2 else 0
        return center
    center[2] += h
    if index == 2:
        x, y = center[:2] - [0, -32]
        a = math.radians(theta)
        center[:2] = [
            x * math.cos(a) - y * math.sin(a),
            -32 + x * math.sin(a) + y * math.cos(a),
        ]
    return center


def main():
    iris, beam = build.mechanisms()
    assert Path(bpy.data.filepath).resolve() == build.OUT
    cases = sorted(
        {(a, a / 40, h) for a in range(-40, 41, 10) for h in (-2, 0, 2)}
        | set(product((-40, 40), (-1, 1), (-2, 2)))
    )
    # Surface membership / containment on all visible installed solids; duplicate animation instances retained.
    pair_cache = {}
    contacts = {}
    cross = {}
    frustum_hits = []
    rows = []
    alternate = {}
    for a, q, h in cases:
        iris.height(h)
        phi = iris.pose(a)["lever_deg"]
        travel = beam.pose(q)
        all_parts, _ = native.gather()
        lo = np.array([p.low for p in all_parts])
        hi = np.array([p.high for p in all_parts])

        def label(p):
            return (p.instance_root + " / " if p.instance_root else "") + p.name

        row = dict(
            iris_input_deg=a, lever_deg=phi, selector_mm=travel, lift_mm=h, marks={}
        )
        for i, x in enumerate(all_parts):
            if not x.name.startswith(build.PRE):
                continue
            if " | Tag " in x.name:
                continue
            for j in broad(x, lo, hi):
                y = all_parts[j]
                if y.name.startswith(build.PRE) and j <= i or " | Tag " in y.name:
                    continue
                pair = tuple(sorted((label(x), label(y))))
                sig = (
                    x.local,
                    x.matrix.astype("f8").tobytes(),
                    y.local,
                    y.matrix.astype("f8").tobytes(),
                )
                if sig not in pair_cache:
                    pair_cache[sig] = native.solid_hit(x, y)
                if pair_cache[sig]:
                    d = contacts if y.name.startswith(build.PRE) else cross
                    d.setdefault(" ~ ".join(pair), []).append([a, q, h])
        for st, k in SOURCES.items():
            e, u, v, n = uvw(st)
            for idx, tag in enumerate(k["ids"]):
                o = bpy.data.objects[build.PRE + st + " | Tag " + str(tag)]
                coords = np.array([o.matrix_world @ p.co for p in o.data.vertices[:4]])
                center = coords.mean(0)
                expected = trans(st, idx, phi, travel, h)
                assert np.linalg.norm(center - expected) < 0.0001, (
                    tag,
                    center,
                    expected,
                )
                vol = frustum(e, coords)
                hits = [
                    label(all_parts[i])
                    for i in broad(vol, lo, hi)
                    if native.solid_hit(vol, all_parts[i])
                ]
                if hits:
                    frustum_hits.append([a, q, h, tag, hits])
                if st == "beam" and q in (-1, 0, 1) and h == 0:
                    for z in (245.0, 254.0, 265.0, 275.0, 285.0):
                        key = f"q{q:g} z{z:g}"
                        trial = frustum(np.array([38.0, -91.0, z]), coords)
                        alternate.setdefault(key, {})[tag] = [
                            label(all_parts[i])
                            for i in broad(trial, lo, hi)
                            if native.solid_hit(trial, all_parts[i])
                        ]

                corner = center + (coords - center) * SIDE / (SIDE + 2 * QUIET)
                vec = corner - e
                z = vec @ n
                fx = 3264 / (2 * math.tan(math.radians(65 / 2)))
                xy = np.column_stack(
                    (1632 + fx * (vec @ u) / z, 1224 + fx * (vec @ v) / z)
                )
                minside = float(
                    np.linalg.norm(xy - np.roll(xy, 1, axis=0), axis=1).min()
                )
                row["marks"][tag] = dict(
                    center_world_mm=center.tolist(),
                    optical_depth_min_mm=float(z.min()),
                    min_native_side_px=minside,
                    native_corners_px=xy.tolist(),
                )
        print(
            "pose",
            a,
            q,
            h,
            "cross=",
            list(cross),
            "occ=",
            frustum_hits[-2:],
            flush=True,
        )
        rows.append(row)
    expected = {
        "Aperture iris lever ~ DR | iris | Lever spring saddle and flag",
        "DR | iris | Reference rail and collar shoe ~ Iris drive | Condenser collar front half",
        "DR | iris | Removable collar adhesive film ~ Iris drive | Condenser collar front half",
        "DR | beam | Selector shaft spring and formed flag ~ Phototube beam selector",
        "AX08 | B07 Photo collar and terminal arm ~ DR | beam | Removable lower clamp pad",
        "AX08 | B07 Photo collar and terminal arm ~ DR | beam | Removable upper clamp pad",
        "Base • lamp housing ~ DR | iris | Pull-tab removable foot film",
    }
    assert set(cross) == expected and not frustum_hits, (
        set(cross) ^ expected,
        frustum_hits,
    )
    assert all(
        "Binocular prism carrier.001" in trial[20] for trial in alternate.values()
    )
    assert (
        min(m["min_native_side_px"] for r in rows for m in r["marks"].values()) > 100.0
    )
    assert (
        min(m["optical_depth_min_mm"] for r in rows for m in r["marks"].values()) > 50.0
    )
    receipt = dict(
        alternative_X38_Yminus91_full_quiet_zone_obstructions=alternate,
        native_sha256=sha(build.OUT),
        parent_sha256=sha(build.OLD),
        sweep=rows,
        installed_cross_contacts=cross,
        internal_contacts=contacts,
        occlusions=frustum_hits,
    )
    (P / "review/fit.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
