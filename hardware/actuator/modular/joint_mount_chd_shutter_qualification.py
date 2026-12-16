"""Check optical sensitivity against actual shutter times before accepting a capture schedule."""

from collections import Counter
import csv
import json
from pathlib import Path

import cv2
import numpy as np

from joint_mount_chd_field_motion import combined_state
from joint_mount_chd_shutter_coverage import (
    EVENT_MS,
    OUT,
    Excursion,
    Scene,
    frame_state,
    sensor_counts,
)
from joint_mount_chd_roboflex_trial import acceptance


def local_integral(scene, start, end, event):
    """Integrate the same 1 ms linear flux interpolant directly over a partial window."""
    ticks = np.arange(np.floor(start), np.ceil(end) + 1)
    shifts = event.shift(ticks) if event else np.zeros_like(ticks)
    flux = np.array([scene.rate(t, dx) for t, dx in zip(ticks, shifts, strict=True)])
    lower = np.maximum(ticks[:-1], start) - ticks[:-1]
    upper = np.minimum(ticks[1:], end) - ticks[:-1]
    weight = (upper - lower)[:, None, None]
    moment = (0.5 * (upper**2 - lower**2))[:, None, None]
    return (weight * flux[:-1] + moment * np.diff(flux, axis=0)).sum(axis=0)


def evaluate(folder, scene):
    receipt = json.loads((folder / "capture.json").read_bytes())
    frames = receipt["frames"]
    epoch = receipt["epoch_us"]
    timing = [
        ((f["open_us"] - epoch) / 1000, (f["close_us"] - epoch) / 1000) for f in frames
    ]
    images = [
        cv2.imread(str(folder / f"{f['slot']}.png"), cv2.IMREAD_UNCHANGED)
        for f in frames
    ]
    baseline = ["reference"] + [
        frame_state(images[0], a, b) for a, b in zip(images, images[1:])
    ]
    rows = []
    for width in (8, 20, 40):
        for phase in range(100):
            event = Excursion(EVENT_MS + phase, width)
            changed = {}
            overlap = 0.0
            for i, (a, b) in enumerate(timing):
                if event.intersects(a, b):
                    overlap += min(b, event.start_ms + width) - max(a, event.start_ms)
                    seed = frames[i]["seed"]
                    changed[i] = (
                        sensor_counts(
                            scene.camera, local_integral(scene, a, b, event), seed
                        )
                        if receipt.get("precomputed")
                        else scene.exposure(a, b, event, seed)
                    )
            states = baseline.copy()
            for i in sorted(changed.keys() | {k + 1 for k in changed}):
                if 0 < i < len(frames):
                    states[i] = frame_state(
                        images[0],
                        changed.get(i - 1, images[i - 1]),
                        changed.get(i, images[i]),
                    )
            rows.append(
                dict(
                    event_ms=width,
                    phase_ms=phase,
                    overlap_ms=overlap,
                    state=combined_state(states),
                )
            )
        scene.rates.clear()
    return combined_state(baseline), rows


def run(root=OUT):
    prof = []
    phases = []
    for mode in ("native", "native-fast", "native-buffered"):
        folder = root / mode
        verified = json.loads((folder / "verified.json").read_bytes())
        for case in verified:
            if case["fixture"] != "clean":
                continue
            period, duration = case["period_ms"], case["integration_ms"]
            if mode != "native-buffered" and (period, duration) not in (
                (100, 20),
                (12.5, 8),
            ):
                continue
            field = case["field"]
            parent = folder / f"{period:g}-{duration}" / field
            for check in verified:
                if (check["field"], check["period_ms"], check["integration_ms"]) == (
                    field,
                    period,
                    duration,
                ):
                    assert check["capture_sha256"] == acceptance.digest(
                        parent / check["fixture"] / "capture.json"
                    )
            clean, rows = evaluate(parent / "clean", Scene(field))
            assert clean == case["decision"]
            key = dict(
                mode=mode, field=field, period_ms=period, integration_ms=duration
            )
            phases.extend(dict(**key, **r) for r in rows)
            counts = {
                str(w): dict(Counter(r["state"] for r in rows if r["event_ms"] == w))
                for w in (8, 20, 40)
            }
            peers = [
                r
                for r in verified
                if (r["field"], r["period_ms"], r["integration_ms"])
                == (field, period, duration)
            ]
            observed = {r["fixture"]: r["decision"] for r in peers}
            missed = sum(r["slots_missed"] for r in peers)
            passes = (
                clean == "within window"
                and missed == 0
                and counts["20"].get("displaced", 0) == 100
                and observed["between"] == "displaced"
                and observed["long"] == "displaced"
            )
            prof.append(
                dict(
                    **key,
                    clean=clean,
                    phase_counts=counts,
                    observed=observed,
                    missed_slots=missed,
                    longest_blind_interval_ms=max(r["max_blind_gap_ms"] for r in peers),
                    meets_20ms_screen=passes,
                )
            )
    with (root / "measured-phases.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=phases[0])
        w.writeheader()
        w.writerows(phases)
    acceptance.save(root / "qualification.json", prof)


if __name__ == "__main__":
    run()
