"""Cut lengths, sampled cable curvature, open-terminal identity and pair-to-pair insulation clearance."""

from pathlib import Path
from itertools import combinations
import hashlib
import json
import numpy as np
from scipy.spatial import cKDTree
import route as r

P = Path(__file__).resolve().parent


def segment_pairs(a, b, c, d):
    """Minimum over endpoint projections and valid interior/interior critical points."""
    u = b - a
    v = d - c
    w = a - c

    def dot(p, q):
        return np.einsum("ij,ij->i", p, q)

    aa = dot(u, u)
    bb = dot(u, v)
    cc = dot(v, v)
    dd = dot(u, w)
    ee = dot(v, w)
    den = aa * cc - bb * bb

    def norm(p):
        return np.linalg.norm(p, axis=1)

    def to_seg(p, q, v, squared_length):
        return norm(
            p
            - q
            - np.clip(dot(p - q, v) / np.maximum(squared_length, 1.0e-20), 0, 1)[
                :, None
            ]
            * v
        )

    dist = np.minimum.reduce(
        [
            to_seg(a, c, v, cc),
            to_seg(b, c, v, cc),
            to_seg(c, a, u, aa),
            to_seg(d, a, u, aa),
        ]
    )
    fil = den > 1e-12
    s = (bb * ee - cc * dd) / np.where(fil, den, 1)
    t = (aa * ee - bb * dd) / np.where(fil, den, 1)
    ok = fil & (s >= 0) & (s <= 1) & (t >= 0) & (t <= 1)
    dist[ok] = np.minimum(dist[ok], norm((w + s[:, None] * u - t[:, None] * v)[ok]))
    return dist


def mingap(p, q):
    a = (p[:-1] + p[1:]) / 2
    b = (q[:-1] + q[1:]) / 2
    ma = np.linalg.norm(np.diff(p, axis=0), axis=1).max() / 2
    mb = np.linalg.norm(np.diff(q, axis=0), axis=1).max() / 2
    # Midpoint nearest gives an upper bound to actual segment distance.
    tree = cKDTree(b)
    upper = float(tree.query(a)[0].min())
    hits = cKDTree(a).query_ball_tree(tree, upper + ma + mb + 0.001)
    ix = np.array([(i, j) for i, row in enumerate(hits) for j in row])
    i, j = ix.T
    ds = segment_pairs(p[i], p[i + 1], q[j], q[j + 1])
    k = np.argmin(ds)
    return float(ds[k]), [p[i[k]].tolist(), q[j[k]].tolist()]


def radii(p):
    a, b = p[1:-1] - p[:-2], p[2:] - p[1:-1]
    c = p[2:] - p[:-2]
    k = np.linalg.norm(np.cross(a, b), axis=1)
    use = k > 1.0e-7
    x = (
        np.linalg.norm(a[use], axis=1)
        * np.linalg.norm(b[use], axis=1)
        * np.linalg.norm(c[use], axis=1)
        / (2 * k[use])
    )
    return float(x.min())


def main():
    paths, ends = r.network()
    gaps = {}

    def radius(key):
        return r.USB_RADIUS if key.endswith("USB") else r.LED_RADIUS

    for (n, a), (k, b) in combinations(paths.items(), 2):
        d, xyz = mingap(a, b)
        gaps[n + " / " + k] = dict(
            jacket_gap_mm=d - radius(n) - radius(k), closest_ends_mm=xyz
        )
    rows = {
        k: dict(
            length_mm=r.length(p),
            discrete_minimum_circumradius_mm=radii(p),
            start_mm=p[0].tolist(),
            end_mm=p[-1].tolist(),
        )
        for k, p in paths.items()
    }
    result = dict(
        native_sha256=hashlib.sha256(
            (P / "review/Dressed-distal-workstation.blend").read_bytes()
        ).hexdigest(),
        conductors=rows,
        exact_polyline_pair_separations=gaps,
        sleeve_centreline_mm=r.length(r.common(0, 0)),
        sleeve_inside_diameter_mm=2 * r.SLEEVE_IN,
        sleeve_outside_diameter_mm=2 * r.SLEEVE_R,
    )
    assert min(d["jacket_gap_mm"] for d in gaps.values()) > 0.2
    for k, v in rows.items():
        if k.endswith("USB"):
            assert (
                abs(v["length_mm"] - 1000) < 0.001
                and v["discrete_minimum_circumradius_mm"] >= 18.49
            )
        else:
            assert v["discrete_minimum_circumradius_mm"] > 3.1
    (P / "review/routing.json").write_text(json.dumps(result, indent=2) + "\n")
    print(
        "curves",
        [(k, round(v["discrete_minimum_circumradius_mm"], 2)) for k, v in rows.items()],
    )
    print(
        "CLOSEST",
        sorted(
            [
                (round(v["jacket_gap_mm"], 3), k, v["closest_ends_mm"])
                for k, v in gaps.items()
            ]
        )[:8],
    )


if __name__ == "__main__":
    main()
