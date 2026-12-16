"""Signed simultaneous shaft work, ideal source-floor storage and conversion assumptions."""

from math import sqrt

import numpy as np

NOMINAL_V = 48.0
CASES = {
    "lossless": (1.0, 1.0, 0.0),
    "conversion-example": (0.8, 0.65, 0.0),
    "one-watt-idle-example": (0.8, 0.65, 1.0),
}


def dc_increments(work, dt, motoring=1.0, regen=1.0, idle_per_axis=0.0):
    if (
        not all(np.isfinite(x) for x in (dt, motoring, regen, idle_per_axis))
        or not 0 < motoring <= 1
        or not 0 <= regen <= 1
        or idle_per_axis < 0
        or dt <= 0
    ):
        raise ValueError("invalid conversion assumptions")
    work = np.asarray(work, dtype=float)
    if (
        work.ndim != 2
        or not len(work)
        or not work.shape[1]
        or not np.isfinite(work).all()
    ):
        raise ValueError("finite simultaneous per-axis work required")
    return (
        np.maximum(work, 0) / motoring
        + np.minimum(work, 0) * regen
        + idle_per_axis * dt
    ).sum(axis=1)


def storage(draw):
    """Energy above the source floor, in joules, after each interval of a non-sinking bus."""
    draw = np.asarray(draw, dtype=float)
    if draw.ndim != 1 or not len(draw) or not np.isfinite(draw).all():
        raise ValueError("finite bus work required")
    net = np.r_[0.0, np.cumsum(-draw)]
    return net - np.minimum.accumulate(net)


def report(draw, dt):
    stored = storage(draw)
    end = int(stored.argmax())
    start = int(np.flatnonzero(stored[: end + 1] == 0)[-1])
    peak = float(stored[end])
    return dict(
        peak_draw_w=max(0.0, float(max(draw) / dt)),
        peak_net_return_w=max(0.0, float(-min(draw) / dt)),
        gross_net_return_j=float(-np.minimum(draw, 0).sum()),
        peak_stored_j=peak,
        peak_window_ticks=[start, end],
        window_s=(end - start) * dt,
        peak_voltage_at_2200uf_v=sqrt(NOMINAL_V**2 + 2 * peak / 0.0022),
        required_effective_capacitance_mf={
            str(v): 2000 * peak / (v**2 - NOMINAL_V**2) for v in (50, 52, 54)
        },
    )


def sink_requirement(draw, dt, capacitance_f, top_v):
    """Ideal constant sink capacity available above the floor; integrated joules per tick."""
    available = 0.5 * capacitance_f * (top_v**2 - NOMINAL_V**2)
    if not np.isfinite(available) or capacitance_f <= 0 or top_v <= NOMINAL_V:
        raise ValueError("positive energy headroom required")
    if storage(draw).max() <= available:
        return 0.0
    lo, hi = 0.0, max(0.0, -float(draw.min()) / dt)
    for _ in range(45):
        mid = (lo + hi) * 0.5
        if storage(draw + mid * dt).max() > available:
            lo = mid
        else:
            hi = mid
    return hi
