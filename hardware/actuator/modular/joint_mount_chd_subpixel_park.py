"""Match parked images across fractional translations of the calibrated bilinear detector."""

from itertools import product

import numpy as np

from joint_mount_chd_parked_native import crop, rms
from joint_mount_chd_edge_probe import decoded
from joint_mount_chd_strip_audit import ROOT, digest

GRID = np.arange(-32, 33) / 32


def box(a):
    """Filter the fresh exposure with the two-tap enrollment sampling phase on each axis."""
    return (
        sum(
            a[4 + dy : 44 + dy, 4 + dx : 44 + dx]
            for dx, dy in product((0, 1), repeat=2)
        )
        / 4
    )


def cells(reference):
    shifts = [(dx, dy) for dx, dy in product(GRID, repeat=2)]
    by_cell = {}
    for dx, dy in shifts:
        ix, iy = np.floor([0.5 + dx, 0.5 + dy]).astype(int)
        ax, ay = 0.5 + dx - ix, 0.5 + dy - iy
        by_cell.setdefault((ix, iy), []).append(
            ([dx, dy], [(1 - ax) * (1 - ay), ax * (1 - ay), (1 - ax) * ay, ax * ay])
        )
    for (ix, iy), group in by_cell.items():
        corners = np.array(
            [
                crop(reference, ix + x, iy + y).ravel()
                for x, y in ((0, 0), (1, 0), (0, 1), (1, 1))
            ]
        )
        means = corners.mean(axis=1)
        centered = corners - means[:, None]
        shifts, weights = map(np.array, zip(*group))
        gram = centered @ centered.T / centered.shape[1]
        variance = np.einsum("ij,ij->i", weights @ gram, weights)
        yield corners, centered, shifts, weights, weights @ means, variance


def calibration(gallery):
    output = {}
    for label, entry in gallery.items():
        shots = []
        for f, h in entry["files"].items():
            p = ROOT / entry["run"] / "frames" / (f + ".png")
            if digest(p) != h:
                raise ValueError("parked enrollment mismatch")
            shots.append(decoded(p.read_bytes()))
        if len(shots) != 3:
            raise ValueError("three enrollment shutters required")
        noise = np.median(
            [rms(box(shots[i] - shots[j])) for i, j in ((0, 1), (0, 2), (1, 2))]
        )
        if not 0.1 <= noise <= 1:
            raise ValueError("filtered parked read noise outside calibration interval")
        output[label] = (list(cells(np.median(shots, axis=0))), float(noise))
    return output


def fit(actual, library):
    y = actual.ravel()
    avg = y.mean()
    yc = y - avg
    variance_y = yc @ yc / y.size
    best = None
    for corners, centered, shifts, weights, means, variance in library:
        cross = weights @ (centered @ yc / y.size)
        scale = np.clip(cross / np.maximum(variance, 1e-12), 0.9, 1.1)
        offset = np.clip(avg - scale * means, -2, 2)
        square = (
            variance_y
            + scale**2 * variance
            - 2 * scale * cross
            + (avg - scale * means - offset) ** 2
        )
        k = int(np.argmin(square))
        if best is None or square[k] < best[0]:
            best = (square[k], corners, weights[k], shifts[k], scale[k], offset[k])
    # Refine around the best lattice point, including adjacent interpolation
    # cells when the inferred detector phase crosses a source pixel boundary.
    center = best[3]
    neighborhood = np.unique(
        np.clip(
            center + np.asarray(list(product(np.arange(-4, 5) / 128, repeat=2))), -1, 1
        ),
        axis=0,
    )
    floors = np.floor(neighborhood + 0.5).astype(int)
    for corners, centered, shifts, _, _, _ in library:
        base = np.floor(shifts[0] + 0.5)
        local = neighborhood[(floors == base).all(axis=1)]
        if not len(local):
            continue
        u, v = (local + 0.5 - base).T
        weights = np.column_stack(((1 - u) * (1 - v), u * (1 - v), (1 - u) * v, u * v))
        gram = centered @ centered.T / y.size
        variance = np.einsum("ij,ij->i", weights @ gram, weights)
        means = weights @ corners.mean(axis=1)
        cross = weights @ (centered @ yc / y.size)
        scale = np.clip(cross / np.maximum(variance, 1e-12), 0.9, 1.1)
        offset = np.clip(avg - scale * means, -2, 2)
        square = (
            variance_y
            + scale**2 * variance
            - 2 * scale * cross
            + (avg - scale * means - offset) ** 2
        )
        k = int(np.argmin(square))
        if square[k] < best[0]:
            best = (square[k], corners, weights[k], local[k], scale[k], offset[k])
    _, corners, w, shift, scale, offset = best
    prediction = (w @ corners).reshape(40, 40)
    residual = actual - (scale * prediction + offset)
    coarse = actual.reshape(10, 4, 10, 4).mean(axis=(1, 3)).ravel()
    ref = prediction.reshape(10, 4, 10, 4).mean(axis=(1, 3)).ravel()
    correlation = (
        float(np.corrcoef(coarse, ref)[0, 1])
        if np.ptp(coarse) >= 8 and np.ptp(ref) >= 8
        else 0.0
    )
    return dict(
        shift=shift.tolist(),
        coarse_correlation=correlation,
        gain=float(scale),
        offset_dn=float(offset),
        rms_dn=rms(residual),
        worst_quadrant_dn=max(
            rms(tile) for half in np.vsplit(residual, 2) for tile in np.hsplit(half, 2)
        ),
    )


def identify(frame, library, required):
    a = box(np.asarray(frame, dtype=float))
    fits = {label: fit(a, banks) for label, (banks, _) in library.items()}
    first, second = sorted(fits, key=lambda k: fits[k]["rms_dn"])[:2]
    noise = library[first][1]
    result = fits[first]
    gap = fits[second]["rms_dn"] - result["rms_dn"]
    return dict(
        best=first,
        second=second,
        matches=first == required
        and result["rms_dn"] < 2 * noise
        and result["coarse_correlation"] >= 0.92
        and result["worst_quadrant_dn"] < 3 * noise
        and gap > 4 * noise,
        rms_dn=result["rms_dn"],
        gap_dn=gap,
        shift=result["shift"],
        noise_dn=noise,
    )
