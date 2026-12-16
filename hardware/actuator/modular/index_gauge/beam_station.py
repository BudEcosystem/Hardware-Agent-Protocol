"""Model two through-beam pairs by intersecting a finite beam with the exported flag mesh."""

from pathlib import Path
import numpy as np

STATIONS = {"A": -15.0, "B": 30.0}
RADIUS = {"web": 164.0, "hole": 150.0}


class Station:
    def __init__(self, mesh=None):
        path = mesh or Path(__file__).parent / "cad/flag-mesh.npz"
        with np.load(path) as data:
            faces = data["vertices"][data["triangles"]]
        a, b, c = faces[:, 0], faces[:, 1], faces[:, 2]
        ab, ac = b - a, c - a
        denom = ab[:, 0] * ac[:, 1] - ab[:, 1] * ac[:, 0]
        ok = np.abs(denom) > 1e-12
        self.a, self.ab, self.ac, self.denom = a[ok], ab[ok], ac[ok], denom[ok]

    def blocked(self, xy):
        p = xy - self.a[:, :2]
        u = (p[:, 0] * self.ac[:, 1] - p[:, 1] * self.ac[:, 0]) / self.denom
        v = (self.ab[:, 0] * p[:, 1] - self.ab[:, 1] * p[:, 0]) / self.denom
        z = self.a[:, 2] + u * self.ab[:, 2] + v * self.ac[:, 2]
        return bool(
            np.any(
                (u >= -1e-10)
                & (v >= -1e-10)
                & (u + v <= 1 + 1e-10)
                & (z >= 5)
                & (z <= 24)
            )
        )

    def read(self, shaft_deg, installation_deg=0, *, beam_radius_mm=0.4, radii=None):
        # Centers and eight samples on each 0.8 mm diameter footprint.
        phi = np.arange(8) * np.pi / 4
        disk = np.vstack(
            ([0, 0], beam_radius_mm * np.stack([np.cos(phi), np.sin(phi)], axis=1))
        )
        alpha = np.deg2rad(shaft_deg + installation_deg)
        to_flag = np.array(
            [[np.cos(alpha), -np.sin(alpha)], [np.sin(alpha), np.cos(alpha)]]
        )
        result = {}
        for label, angle in STATIONS.items():
            unit = np.array([np.cos(np.deg2rad(angle)), np.sin(np.deg2rad(angle))])
            signals = {}
            for name, r in (RADIUS if radii is None else radii).items():
                hits = sum(self.blocked(p) for p in (r * unit + disk) @ to_flag)
                signals[name] = "dark" if hits >= 5 else "light"
            result[label] = signals
        return result
