"""Continuous A-triangle + XY rectangle vs B-triangle SAT, including coplanar faces."""

import numpy as np


def contact(first, others, dx, dy):
    a = first
    ea = np.roll(a, -1, axis=0) - a
    eb = np.roll(others, -1, axis=1) - others
    na = np.cross(ea[0], ea[1])
    nb = np.cross(eb[:, 0], eb[:, 1])
    span = np.vstack((ea, [1, 0, 0], [0, 1, 0]))
    const = np.vstack(
        (
            na,
            [0, 0, 1],
            np.cross(ea, [1, 0, 0]),
            np.cross(ea, [0, 1, 0]),
            np.cross(na, ea),
        )
    )
    axes = np.concatenate(
        (
            np.broadcast_to(const, (len(others), *const.shape)),
            nb[:, None, :],
            np.cross(span[None, :, None, :], eb[:, None, :, :]).reshape(
                len(others), -1, 3
            ),
            np.cross(nb[:, None, :], eb),
        ),
        axis=1,
    )
    length = np.linalg.norm(axes, axis=2)
    ap = np.einsum("bkd,td->bkt", axes, a)
    bp = np.einsum("bkd,btd->bkt", axes, others)
    pad = np.abs(axes[:, :, 0]) * dx + np.abs(axes[:, :, 1]) * dy + 1e-6 * length
    separates = (ap.min(2) > bp.max(2) + pad) | (bp.min(2) > ap.max(2) + pad)
    return np.flatnonzero(~separates.any(1))


def collide(a, b, dx, dy):
    d = np.array([dx, dy, 0.0])
    if np.any(a.lo - d > b.hi + 1e-6) or np.any(a.hi + d < b.lo - 1e-6):
        return None
    at = a.v[a.f]
    bt = b.v[b.f]
    al, ah = at.min(1) - d - 1e-6, at.max(1) + d + 1e-6
    bl, bh = bt.min(1), bt.max(1)
    ai = np.flatnonzero(((al <= b.hi) & (ah >= b.lo)).all(1))
    for i in ai:
        bi = np.flatnonzero(((bl <= ah[i]) & (bh >= al[i])).all(1))
        if len(bi):
            j = contact(at[i], bt[bi], dx, dy)
            if len(j):
                return [int(i), int(bi[j[0]])]
    return None
