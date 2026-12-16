"""Interpolate measured quarter-pixel calibration images for the installed optical chain."""

from itertools import product

import numpy as np
from scipy.optimize import least_squares

PHASES = list(product(range(4), repeat=2))


class DitherLibrary:
    def __init__(self, records):
        if set(records) != set(PHASES):
            raise ValueError("sixteen calibrated phases required")
        self.means = {}
        noise = []
        for phase, triple in records.items():
            raw = np.asarray(triple, dtype=float)
            if (
                raw.shape != (3, 48, 48)
                or not np.isfinite(raw).all()
                or raw.min() < 0
                or raw.max() >= 4095
            ):
                raise ValueError(
                    "three finite unsaturated Mono12 shutters per phase required"
                )
            self.means[phase] = raw.mean(axis=0)
            noise.append(np.mean(np.var(raw[:, 4:44, 4:44], axis=0, ddof=1)))
        self.noise = float(np.sqrt(np.mean(noise)))
        if not 0.2 <= self.noise <= 6:
            raise ValueError("calibration noise outside the screened range")
        self.codes = np.array(list(product(range(-4, 5), repeat=2)))
        self.slices = {
            tuple(code): self.tile(*code).ravel()
            for code in product(range(-4, 6), repeat=2)
        }
        self.grid = np.array([self.slices[tuple(code)] for code in self.codes])
        self.avg = self.grid.mean(axis=1)
        self.center = self.grid - self.avg[:, None]
        self.var = np.einsum("ij,ij->i", self.center, self.center)

    def tile(self, cx, cy):
        ix, px = divmod(cx, 4)
        iy, py = divmod(cy, 4)
        return self.means[px, py][4 + iy : 44 + iy, 4 + ix : 44 + ix]

    def compare(self, frame):
        y = np.asarray(frame, dtype=float)[4:44, 4:44].ravel()
        gain = np.clip(
            (self.center @ (y - y.mean())) / np.maximum(self.var, 1e-10), 0.9, 1.1
        )
        bias = np.clip(y.mean() - gain * self.avg, -2, 2)
        candidates = self.grid * gain[:, None] + bias[:, None] - y
        idx = np.argmin(np.einsum("ij,ij->i", candidates, candidates))

        def residual(q):
            dx, dy, g, b = q
            px, py = dx * 4, dy * 4
            i, j = int(np.floor(px)), int(np.floor(py))
            u, v = px - i, py - j
            a, bx, c, d = (
                self.slices[i + a, j + b] for a, b in ((0, 0), (1, 0), (0, 1), (1, 1))
            )
            image = (1 - v) * ((1 - u) * a + u * bx) + v * ((1 - u) * c + u * d)
            return g * image + b - y

        start = [*(self.codes[idx] / 4), gain[idx], bias[idx]]
        solution = least_squares(
            residual, start, bounds=([-1, -1, 0.9, -2], [1, 1, 1.1, 2]), max_nfev=35
        )
        delta = solution.fun.reshape(40, 40)
        return dict(
            shift=solution.x[:2].tolist(),
            rms=float(np.sqrt(np.mean(delta**2))),
            worst=max(
                np.linalg.norm(c) / 20
                for h in np.vsplit(delta, 2)
                for c in np.hsplit(h, 2)
            ),
        )


def identify(frame, banks, requested):
    fits = {k: v.compare(frame) for k, v in banks.items()}
    first, second = sorted(fits, key=lambda k: fits[k]["rms"])[:2]
    f = fits[first]
    noise = banks[first].noise
    gap = fits[second]["rms"] - f["rms"]
    return dict(
        label=first,
        shift=f["shift"],
        rms_dn=f["rms"],
        gap_dn=gap,
        matches=first == requested
        and f["rms"] < 1.8 * noise
        and f["worst"] < 2.5 * noise
        and gap > 3 * noise,
    )
