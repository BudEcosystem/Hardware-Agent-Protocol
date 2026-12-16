"""Production formed-wire control geometry plus the final local SCL1 routing refinement."""

from pathlib import Path
import numpy as np, json
from scipy.interpolate import BSpline, CubicSpline
from scipy.spatial import cKDTree

P = Path(__file__).resolve().parent


def build():
    controls = json.loads((P / "cad/wire-controls.json").read_text())
    lines = {}
    metrics = {}
    for n, c in controls.items():
        C = np.asarray(c)
        K = len(C)
        kn = np.r_[np.zeros(3), np.linspace(0, 1, K - 2), np.ones(3)]
        sp = BSpline(kn, C, 3)
        tt = np.linspace(0, 1, 3601)
        v = sp(tt)
        s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(v, axis=0), axis=1))]
        length = s[-1]
        base = CubicSpline(s, v)
        x = np.linspace(0, length, 3001)
        v = base(x)
        vel = base(x, 1)
        acc = base(x, 2)
        # The tinned conductor rests in a small solder fillet above the copper.
        # Raise the stripped tail in a smooth taper so it never enters FR-4.
        lift = 0.060 * np.exp(-0.5 * (x / 2.5) ** 2)
        v[:, 2] += lift
        vel[:, 2] -= x / 2.5**2 * lift
        acc[:, 2] += (x**2 / 2.5**4 - 1 / 2.5**2) * lift
        if n == "SCL1":
            b = np.exp(-0.5 * ((x - 15.2) / 3.0) ** 2) * np.sin(np.pi * x / length) ** 4
            b /= b.max()
            spl = CubicSpline(x, b)
            vec = np.array([-0.11, -0.10, -0.10])
            v += b[:, None] * vec
            vel += spl(x, 1)[:, None] * vec
            acc += spl(x, 2)[:, None] * vec
        R = np.linalg.norm(vel, axis=1) ** 3 / np.maximum(
            np.linalg.norm(np.cross(vel, acc), axis=1), 1e-12
        )
        assert R.min() > 3.05, (n, R.min())
        step = float(np.linalg.norm(np.diff(v, axis=0), axis=1).max())
        clr = {
            a: float(
                cKDTree(w).query(v)[0].min()
                - 0.65
                - step / 2
                - np.linalg.norm(np.diff(w, axis=0), axis=1).max() / 2
            )
            for a, w in lines.items()
        }
        assert not clr or min(clr.values()) > 0
        lines[n] = v
        metrics[n] = {
            "centreline_length_to_R27_mm": float(
                np.linalg.norm(np.diff(v, axis=0), axis=1).sum()
            ),
            "final_straight_inside_cord_grip_extension_mm": 3.0,
            "minimum_bend_mm": float(R.min()),
            "conservative_wire_surface_separation_mm": clr,
        }
    np.savez_compressed(P / "cad/internal.npz", **lines)
    (P / "review/wire-shape.json").write_text(json.dumps(metrics, indent=2) + "\n")


if __name__ == "__main__":
    build()
