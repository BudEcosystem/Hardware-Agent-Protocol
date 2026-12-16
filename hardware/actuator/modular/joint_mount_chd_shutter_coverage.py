"""Replay measured focus-dial positions with finite shutters and transient specimen motion."""

import csv
from hashlib import sha256
from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np

from bead_volume import SCALE
from integration_camera import IntegrationCamera
from joint_mount_chd_field_motion import combined_state, register
from joint_mount_chd_field_motion_benchmark import OUT as OPTICS
from joint_mount_chd_fractional_trial import installation
from joint_mount_chd_reference_audit import rate_enrollment
from joint_mount_chd_roboflex_trial import acceptance


OUT = OPTICS / "shutter-coverage"
FIELDS = {
    "bright": OPTICS / "dual-reference/healthy/indexed-offset-bright",
    "dim": OPTICS.parent.parent / "dim-selected-park/indexed-offset-dim",
}
SCHEDULES = (
    (100, 20),
    (50, 10),
    (25, 5),
    (50, 20),
    (25, 20),
    (20, 10),
    (12.5, 8),
    (10, 5),
)
AXES = ("stage_x", "stage_y", "focus", "light")
EVENT_MS = 200
HORIZON_MS = 800
SEED = 74113


@dataclass(frozen=True)
class Excursion:
    start_ms: float
    duration_ms: float
    amplitude_px: float = 3.0

    def shift(self, times):
        phase = (np.asarray(times) - self.start_ms) / self.duration_ms
        # Smooth rise and return with a half-duration plateau at peak displacement.
        edge = np.clip(np.minimum(phase, 1 - phase) * 4, 0, 1)
        return self.amplitude_px * (1 - np.cos(np.pi * edge)) / 2

    def intersects(self, start, end):
        return start < self.start_ms + self.duration_ms and end > self.start_ms


def dense_poses(times, poses, trace):
    axis = AXES.index(trace["axis"])
    dial = np.asarray(trace["dial_deg"], dtype=float)
    if trace["step_ms"] != 2 or dial.shape != (401,) or not np.isfinite(dial).all():
        raise ValueError("expected 401 finite mechanical samples over 800 ms")
    ticks = np.arange(len(dial)) * trace["step_ms"]
    dense = np.tile(poses[0], (len(dial), 1))
    dense[:, axis] = dial
    np.testing.assert_allclose(
        dense[np.rint(times / trace["step_ms"]).astype(int)], poses, atol=1e-8, rtol=0
    )
    return ticks, dense


class Scene:
    def __init__(
        self,
        field,
        *,
        live_frames=None,
        live_dials=None,
        active_field=None,
        slip_axis="stage_x",
        shaft_trace=None,
    ):
        if slip_axis not in ("stage_x", "stage_y"):
            raise ValueError("unknown specimen displacement axis")
        self.slip_index = AXES.index(slip_axis)
        if live_frames is None:
            path = FIELDS[field] / "result.json"
            data = json.loads(path.read_bytes())
            self.route_sha256 = acceptance.digest(path)
            burst = data["motion_bursts"][0]
            if burst["knob"] != "focus":
                raise ValueError("expected the first focus segment")
            frames = [s["frame"] for s in burst["observations"]]
            angles = data["transmission"]["exposure_dials"]
        else:
            frames = live_frames
            angles = live_dials
            inputs = [
                (f["frame_id"], f["sha256"], f["sim_s"], angles[f["frame_id"]])
                for f in frames
            ]
            self.route_sha256 = sha256(
                json.dumps(inputs, sort_keys=True, allow_nan=False).encode()
            ).hexdigest()
        self.times = np.array([f["sim_s"] - frames[0]["sim_s"] for f in frames]) * 1000
        np.testing.assert_allclose(self.times, np.arange(8) * 100, atol=1e-6)
        self.poses = np.array(
            [[angles[f["frame_id"]][k] for k in AXES] for f in frames]
        )
        if shaft_trace is not None:
            self.times, self.poses = dense_poses(self.times, self.poses, shaft_trace)
            self.route_sha256 = sha256(
                json.dumps(
                    [self.route_sha256, shaft_trace], sort_keys=True, allow_nan=False
                ).encode()
            ).hexdigest()
        name = FIELDS[field].name
        manifest, _ = rate_enrollment(name)
        task = json.loads(manifest.read_bytes())["cases"][name]
        if active_field is None:
            with installation(name, task) as installed:
                self.camera = IntegrationCamera(field=installed)
        elif active_field == "installed-" + name:
            self.camera = IntegrationCamera(field=active_field)
        else:
            raise ValueError("work order uses a different optical installation")
        self.volume_sha256 = self.camera.spec.sha
        self.rates = {}

    def rate(self, t, shift):
        # The stage coordinate offset samples a translated specimen. Dial receipts
        # remain anchored to the actual run. Memoize identical ideal quadrature nodes.
        key = (float(t), float(shift))
        if key not in self.rates:
            pose = [np.interp(t, self.times, axis) for axis in self.poses.T]
            pose[self.slip_index] -= shift / SCALE[self.slip_index]
            self.rates[key] = self.camera.image_rate(pose)
        return self.rates[key]

    def exposure(self, start, end, event, seed, step=1):
        if not np.isfinite([start, end, step]).all() or end <= start or step <= 0:
            raise ValueError("invalid shutter interval")
        points = np.linspace(start, end, max(1, int(np.ceil((end - start) / step))) + 1)
        shifts = event.shift(points) if event else np.zeros_like(points)
        flux = [self.rate(t, x) for t, x in zip(points, shifts, strict=True)]
        integral = np.trapezoid(flux, points, axis=0)
        return sensor_counts(self.camera, integral, seed)


def sensor_counts(camera, integral, seed):
    mean = integral / camera.reference_ms
    rng = np.random.default_rng(seed)
    gain = camera.electrons_per_dn
    counts = rng.poisson(mean * gain) / gain + rng.normal(
        0, camera.read_noise_dn, mean.shape
    )
    return np.clip(np.rint(counts), 0, 4095).astype(np.uint16)


class ShutterTable:
    """Integrate a precomputed 1 ms optical flux trace on camera-provided boundaries."""

    def __init__(self, scene, event):
        self.camera = scene.camera
        self.times = np.arange(-10, HORIZON_MS + 201, dtype=float)
        shifts = event.shift(self.times) if event else np.zeros_like(self.times)
        self.flux = np.array(
            [scene.rate(t, dx) for t, dx in zip(self.times, shifts, strict=True)]
        )
        self.sums = np.zeros_like(self.flux)
        np.cumsum(0.5 * (self.flux[1:] + self.flux[:-1]), axis=0, out=self.sums[1:])
        scene.rates.clear()

    def primitive(self, t):
        if not self.times[0] <= t < self.times[-1]:
            raise ValueError("native shutter exceeded optical trace")
        index = int(np.floor(t - self.times[0]))
        fraction = t - self.times[index]
        return self.sums[index] + fraction * (
            self.flux[index]
            + 0.5 * fraction * (self.flux[index + 1] - self.flux[index])
        )

    def exposure(self, start, end, seed):
        if end <= start:
            raise ValueError("nonpositive shutter")
        return sensor_counts(
            self.camera, self.primitive(end) - self.primitive(start), seed
        )


def frame_state(reference, previous, frame):
    return combined_state(
        (
            register(reference, frame, "focus")["state"],
            register(previous, frame, "focus")["state"],
        )
    )


def phase_sweep(scene, period, integration, durations=(8, 20, 40)):
    starts = np.arange(0, HORIZON_MS, period)
    clean = [
        scene.exposure(t, t + integration, None, SEED + i) for i, t in enumerate(starts)
    ]
    baseline = ["reference"] + [
        frame_state(clean[0], p, f) for p, f in zip(clean, clean[1:])
    ]
    rows = []
    for duration in durations:
        for phase in range(100):
            event = Excursion(EVENT_MS + phase, duration)
            frames = list(clean)
            affected = set()
            overlap = 0.0
            for i, t in enumerate(starts):
                if event.intersects(t, t + integration):
                    overlap += min(t + integration, event.start_ms + duration) - max(
                        t, event.start_ms
                    )
                    frames[i] = scene.exposure(t, t + integration, event, SEED + i)
                    affected.add(i)
            states = baseline.copy()
            for i in sorted(affected | {i + 1 for i in affected}):
                if 0 < i < len(frames):
                    states[i] = frame_state(frames[0], frames[i - 1], frames[i])
            rows.append(
                dict(
                    period_ms=period,
                    exposure_ms=integration,
                    event_ms=duration,
                    phase_ms=phase,
                    open_during_event_ms=overlap,
                    clean_decision=combined_state(baseline),
                    decision=combined_state(states),
                )
            )
    return rows


def run():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    meta = {}
    for field in FIELDS:
        scene = Scene(field)
        meta[field] = dict(
            route_sha256=scene.route_sha256,
            volume_sha256=scene.volume_sha256,
            times_ms=scene.times.tolist(),
            poses_deg=scene.poses.tolist(),
        )
        for period, duration in SCHEDULES:
            rows.extend(
                dict(field=field, **r) for r in phase_sweep(scene, period, duration)
            )
            scene.rates.clear()
    with (OUT / "phase-sweep.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    acceptance.save(OUT / "inputs.json", meta)


if __name__ == "__main__":
    run()
