"""Bound apparent displacement after integrating a 20 ms transient over actual shutters."""

import numpy as np


def integrated_shift(t):
    # Antiderivative of a three-pixel excursion with 5 ms raised-cosine edges
    # and a 10 ms plateau. Constant outside the event.
    rise = np.clip(t, 0, 5)
    fall = np.clip(t - 15, 0, 5)
    return 3 * (
        0.5 * (rise - 5 / np.pi * np.sin(np.pi * rise / 5))
        + np.clip(t - 5, 0, 10)
        + 0.5 * (fall + 5 / np.pi * np.sin(np.pi * fall / 5))
    )


def coverage(frames, epoch_us):
    starts = np.array([(s["open_us"] - epoch_us) / 1000 for s in frames])
    ends = np.array([(s["close_us"] - epoch_us) / 1000 for s in frames])
    widths = ends - starts
    if not len(widths) or np.min(widths) <= 0:
        raise ValueError("coverage requires ordered positive shutter widths")
    onset = np.linspace(0, 780, 7801)
    response = (
        integrated_shift(ends - onset[:, None])
        - integrated_shift(starts - onset[:, None])
    ) / widths
    best = response.max(axis=1)
    i = int(np.argmin(best))
    # Moving an exposure average by dt changes it by at most 3*dt/width
    # because the instantaneous displacement is bounded in [0,3]. The same
    # bound holds for the maximum over shutters. Nearest grid point <=0.05 ms.
    lower = float(best[i] - 3 * 0.05 / min(widths))
    complete = [r["slot"] for r in frames] == list(range(80))
    if any("sensor_due_us" in r for r in frames):
        complete = complete and all(
            r["sensor_slot"] == r["slot"]
            and r["sensor_due_us"] == epoch_us + r["slot"] * 10000
            and r["sensor_due_us"] <= r["open_us"] < r["sensor_due_us"] + 10000
            for r in frames
        )
    return dict(
        worst_sampled_onset_ms=float(onset[i]),
        worst_sampled_peak_px=float(best[i]),
        guaranteed_peak_px=lower,
        complete_slots=complete,
        accepted=bool(complete and lower >= 2),
    )
