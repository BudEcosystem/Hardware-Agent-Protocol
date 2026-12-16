"""Transfer the measured 100 Hz camera timing to every knob segment of an installed work order."""

from collections import Counter
import csv
from functools import lru_cache
from hashlib import sha256
from itertools import product
import json
from pathlib import Path

import numpy as np

from bead_volume import SCALE
from integration_camera import IntegrationCamera
from joint_mount_chd_dial_registration import residual
from joint_mount_chd_field_motion import combined_state, register
from joint_mount_chd_roboflex_trial import acceptance
from joint_mount_chd_shutter_coverage import (
    AXES,
    Excursion,
    FIELDS,
    OUT,
    Scene,
    sensor_counts,
)
from joint_mount_chd_shutter_qualification import local_integral


class Segment:
    def __init__(self, camera, observations, dials):
        self.camera = camera
        self.times = np.array([s["frame"]["sim_s"] for s in observations])
        self.times = (self.times - self.times[0]) * 1000
        np.testing.assert_allclose(self.times, np.arange(8) * 100, atol=1e-6)
        self.poses = np.array(
            [[dials[s["frame"]["frame_id"]][key] for key in AXES] for s in observations]
        )
        self.axis = 0
        self.rate = lru_cache(maxsize=512)(self.flux)

    def flux(self, time_ms, shift):
        pose = np.array([np.interp(time_ms, self.times, col) for col in self.poses.T])
        pose[self.axis] -= shift / SCALE[self.axis]
        return self.camera.image_rate(pose)

    def exposure(self, a, b, event, seed):
        return sensor_counts(self.camera, local_integral(self, a, b, event), seed)


def pairs(
    images,
    knob,
    changed=None,
    baseline=None,
    positions=None,
    *,
    spatial_confirmation=False,
):
    changed = {} if changed is None else changed
    states = baseline.copy() if baseline is not None else ["reference"] * len(images)
    indices = (
        changed.keys() | {i + 1 for i in changed} if changed else range(1, len(images))
    )
    for i in indices:
        if 0 < i < len(images):
            current = changed.get(i, images[i])
            previous = changed.get(i - 1, images[i - 1])
            if positions is None:
                states[i] = combined_state(
                    [
                        register(images[0], current, knob)["state"],
                        register(previous, current, knob)["state"],
                    ]
                )
            else:
                states[i] = combined_state(
                    [
                        residual(
                            images[0],
                            current,
                            positions[i] - positions[0],
                            spatial_confirmation=spatial_confirmation,
                        ),
                        residual(
                            previous,
                            current,
                            positions[i] - positions[i - 1],
                            spatial_confirmation=spatial_confirmation,
                        ),
                    ]
                )
    return states


def run(
    source,
    capture,
    output,
    *,
    compensate=False,
    transfer_field=None,
    parked_illumination=False,
    spatial_confirmation=False,
    holdout=False,
):
    output.mkdir(parents=True, exist_ok=True)
    live = json.loads((source / "result.json").read_bytes())
    if not live["passed"] or live["answer"]["outcome"] != "done":
        raise ValueError("source work order did not complete")
    camera = (
        IntegrationCamera(field=transfer_field)
        if transfer_field
        else Scene("bright").camera
    )
    timing = json.loads(capture.read_bytes())
    if transfer_field is None:
        assert timing["volume_sha256"] == camera.spec.sha
    assert (timing["period_ms"], timing["integration_ms"]) == (10, 5)
    assert [f["slot"] for f in timing["frames"]] == list(range(80))
    windows = [
        tuple((f[k] - timing["epoch_us"]) / 1000 for k in ("open_us", "close_us"))
        for f in timing["frames"]
    ]
    dials = live["transmission"]["exposure_dials"]
    if parked_illumination and not transfer_field:
        raise ValueError("illumination transfer requires a separate specimen field")
    light = live["final_dials"]["light"] if parked_illumination else None
    counts = Counter()
    totals = Counter()
    with (output / "route.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "segment",
                "knob",
                "seed",
                "axis",
                "amplitude_px",
                "onset_ms",
                "expected",
                "decision",
                "affected_frames",
            ]
        )
        for number, burst in enumerate(live["motion_bursts"]):
            knob = burst["knob"]
            if transfer_field and knob not in ("stage_x", "stage_y"):
                continue
            observations = burst["observations"]
            for obs in observations:
                frame = obs["frame"]
                path = source / "frames" / (frame["frame_id"] + ".png")
                assert sha256(path.read_bytes()).hexdigest() == frame["sha256"]
            segment = Segment(camera, observations, dials)
            if light is not None:
                segment.poses[:, 3] = light
            positions = None
            if compensate:
                middle = [0.5 * (a + b) for a, b in windows]
                positions = -SCALE[:2] * np.column_stack(
                    [
                        np.interp(middle, segment.times, axis)
                        for axis in segment.poses[:, :2].T
                    ]
                )
            for realization in range(2):
                seed = (870013 if holdout else 170061) + (
                    2 * number + realization
                ) * len(windows)
                clean = [
                    segment.exposure(a, b, None, seed + i)
                    for i, (a, b) in enumerate(windows)
                ]
                baseline = pairs(
                    clean,
                    knob,
                    positions=positions,
                    spatial_confirmation=spatial_confirmation,
                )
                decision = combined_state(baseline)
                writer.writerow(
                    [number, knob, seed, "none", 0, "", "within window", decision, 0]
                )
                counts[knob, "clean", decision] += 1
                for axis in range(2):
                    segment.axis = axis
                    segment.rate.cache_clear()
                    amplitudes = (-3, -2, 2, 3) if holdout else (-3, 3)
                    onsets = (81, 249, 376, 669) if holdout else (102, 108, 551, 557)
                    for amplitude, onset in product(amplitudes, onsets):
                        event = Excursion(onset, 20, amplitude)
                        changed = {
                            i: segment.exposure(a, b, event, seed + i)
                            for i, (a, b) in enumerate(windows)
                            if event.intersects(a, b)
                        }
                        decision = combined_state(
                            pairs(
                                clean,
                                knob,
                                changed,
                                baseline,
                                positions,
                                spatial_confirmation=spatial_confirmation,
                            )
                        )
                        expected = (
                            "displaced"
                            if compensate or AXES[axis] != knob
                            else "within window"
                        )
                        kind = (
                            "commanded axis"
                            if AXES[axis] == knob
                            else "uncommanded axis"
                        )
                        counts[knob, kind, decision] += 1
                        writer.writerow(
                            [
                                number,
                                knob,
                                seed,
                                AXES[axis],
                                amplitude,
                                onset,
                                expected,
                                decision,
                                len(changed),
                            ]
                        )
            totals[knob] += 1
    acceptance.save(
        output / "summary.json",
        dict(
            source_sha256=acceptance.digest(source / "result.json"),
            native_timing_sha256=acceptance.digest(capture),
            transferred_stage_field=transfer_field,
            light_override_deg=light,
            compensated=compensate,
            spatial_confirmation=spatial_confirmation,
            holdout=holdout,
            model=live["model"],
            volume_sha256=camera.spec.sha,
            segments=dict(totals),
            rows=sum(counts.values()),
            outcomes=[
                dict(knob=k, intervention=i, decision=d, count=n)
                for (k, i, d), n in sorted(counts.items())
            ],
            route_csv_sha256=acceptance.digest(output / "route.csv"),
        ),
    )


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, default=FIELDS["bright"])
    p.add_argument(
        "--capture",
        type=Path,
        default=OUT / "worker/clean/indexed-offset-bright/timed-focus/capture.json",
    )
    p.add_argument("--output", type=Path, default=OUT / "route-transfer")
    p.add_argument(
        "--compensate",
        action="store_true",
        help="check both axes against dial-predicted image travel",
    )
    p.add_argument(
        "--transfer-field",
        choices=("liu-row-17", "zeiss-lls7", "zeiss-ac155"),
        help="transfer the recorded stage segments and shutter timing to a separate specimen",
    )
    p.add_argument(
        "--parked-illumination",
        action="store_true",
        help="apply the final achieved lamp dial setting to the field transfer",
    )
    p.add_argument("--spatial-confirmation", action="store_true")
    p.add_argument(
        "--holdout",
        action="store_true",
        help="use fresh seeds, event times and two- and three-pixel shifts",
    )
    a = p.parse_args()
    run(
        a.source,
        a.capture,
        a.output,
        compensate=a.compensate,
        transfer_field=a.transfer_field,
        spatial_confirmation=a.spatial_confirmation,
        holdout=a.holdout,
        parked_illumination=a.parked_illumination,
    )
