"""Check a four-pad floor survey on candidate arm trajectories before HMS publishes the move."""

import argparse
import asyncio
import csv
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from joint_mount_chd_clamped_microscope import (
    CASE,
    GEOMETRY,
    INSTALLATION,
    PROVENANCE,
    ClampedMount,
    SteppedInspection,
    acceptance,
    model_digest,
)
from joint_mount_chd_clamp_floor import HALF, ROOT
from joint_mount_chd_clamp_motion import (
    DEST,
    InstalledDynamics,
    candidate_scene,
    delayed_stop,
    floor_rotation,
    triggers,
    velocities,
)
from joint_mount_chd_floor_support import ANGLE_COUNT, floor_maps, shifted

FEET, PAD_MAPS = floor_maps(HALF)
MU = 0.20


def survey(path):
    with path.open(newline="") as f:
        rows = list(csv.DictReader(f))
    if len(rows) != 4:
        raise ValueError("floor survey requires four distinct pad readings")
    points = [(float(r["x_m"]), float(r["y_m"])) for r in rows]
    if len(set(points)) != 4 or set(points) != set(map(tuple, FEET)):
        raise ValueError("pad coordinates differ from the installed footprint")
    f = {
        p: (float(r["measured_bench_only_n"]), float(r["absolute_error_n"]))
        for p, r in zip(points, rows)
    }
    values, errors = np.array([f[tuple(p)] for p in FEET]).T
    if (
        not np.isfinite([values, errors]).all()
        or np.any(errors < 0)
        or np.any(values <= errors)
    ):
        raise ValueError(
            "expected positive pad readings with finite absolute uncertainty"
        )
    return values - errors


class Projection:
    def __init__(self, lower):
        self.lower = np.asarray(lower)
        angles = 2 * np.pi * np.arange(ANGLE_COUNT) / ANGLE_COUNT
        directions = np.stack([np.cos(angles), np.sin(angles)], axis=1) / np.cos(
            np.pi / ANGLE_COUNT
        )
        self.rows = np.concatenate([directions @ b[:2] / MU - b[2] for b in PAD_MAPS])
        f, c = self.rows[:, :3], self.rows[:, 3:]
        self.f2 = (f * f).sum(1)
        self.c2 = (c * c).sum(1)
        self.cross = np.cross(f, c)
        self.c = c

    def limits(self, q, flange, axis):
        return 30.0, 0.504

    def demand(self, body, flange, axis, v, a, *, q=None):
        w = shifted(body, ROOT)
        n = len(w)
        radius = np.zeros((n, len(self.rows)))
        for depth in (0.025, 0.05):
            p = flange + ROOT + depth * axis
            # Squared norm of f + c cross p is affine/quadratic in p.
            norm2 = (
                self.f2
                + np.sum(p * p, axis=1)[:, None] * self.c2
                - (p @ self.c.T) ** 2
                + 2 * (p @ self.cross.T)
            )
            np.maximum(radius, np.sqrt(np.maximum(0.0, norm2)), out=radius)
        speed = abs(v)
        rotor = 0.002 * np.sum(abs(a) + speed * (speed.cumsum(1) - speed), axis=1)
        force, couple = self.limits(q, flange, axis)
        envelope = (
            w @ self.rows.T
            + force * radius
            + (couple + rotor[:, None]) * np.sqrt(self.c2)
        )
        return envelope.reshape(n, 4, ANGLE_COUNT).max(axis=2)


@dataclass
class SurveyMount(ClampedMount):
    input_file: str = ""
    evaluated_segments: list = field(default_factory=list)

    def projector(self, lower, plant, rotation):
        return Projection(lower)

    def configure(self, plant):
        super().configure(plant)
        path = Path(self.input_file)
        lower = survey(path)
        xml, _ = candidate_scene(plant.layout, plant.stations)
        root = InstalledDynamics(xml, self.gravity)
        rot = floor_rotation(self.gravity)
        proj = self.projector(lower, plant, rot)
        native_screen = plant.screen
        native_segment = plant.drive_segment
        positions = None

        def screen(d, static):
            native_screen(d, static)
            if positions is not None:
                positions.append(plant.observed.qpos.copy())

        def trace_case(q, v, a):
            w, _, flange, axis, _ = root.trace(q, v, a, check_guides=False)
            body = np.column_stack((rot.apply(w[:, :3]), rot.apply(w[:, 3:])))
            return proj.demand(body, rot.apply(flange), rot.apply(axis), v, a, q=q)

        def segment(name, start, end, *args, **kwargs):
            nonlocal positions
            positions = []
            initial = plant.physical.copy()
            try:
                result = native_segment(name, start, end, *args, **kwargs)
                q = np.array(positions)
            finally:
                positions = None
            v, a = velocities(q, initial)
            checks = [("motion", None, trace_case(q, v, a))]
            for idx in triggers(q, v):
                for delay in (0, 20, 80):
                    qp, vp, ap = delayed_stop(q[idx], v[idx], delay, 180)
                    checks.append((f"stop-{delay}", idx, trace_case(qp, vp, ap)))
            mode, trigger, demands = min(checks, key=lambda x: np.min(lower - x[2]))
            tick, pad = np.unravel_index((lower - demands).argmin(), demands.shape)
            rec = dict(
                kind=name,
                target_upstream_deg=np.degrees(end).tolist(),
                samples=len(q),
                worst_mode=mode,
                trigger=trigger,
                limiting_tick=int(tick),
                pad_xy_m=FEET[pad].tolist(),
                measured_lower_n=float(lower[pad]),
                required_n=float(demands[tick, pad]),
                reserve_n=float(lower[pad] - demands[tick, pad]),
                moving_reserve_n=float(np.min(lower - checks[0][2])),
                peak_per_pad_n=np.maximum.reduce(
                    [x[2].max(0) for x in checks]
                ).tolist(),
            )
            self.evaluated_segments.append(rec)
            if rec["reserve_n"] <= 0:
                raise ValueError(
                    f"Bench pad ({FEET[pad, 0]:+.2f}, {FEET[pad, 1]:+.2f}) m has {lower[pad]:.3f} N lower preload; {mode} requires {demands[tick, pad]:.3f} N"
                )
            return result

        plant.screen = screen
        plant.drive_segment = segment


def save_scenarios():
    # Opposite corners share a diagonal preload perturbation preserving all
    # three stationary forces/moments seen by scales summed or paired by axes.
    for name, delta in (("balanced", 0), ("diagonal", 33)):
        folder = DEST / name
        folder.mkdir(parents=True, exist_ok=True)
        if (folder / "installation.json").exists():
            continue
        with (folder / "survey.csv").open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["x_m", "y_m", "measured_bench_only_n", "absolute_error_n"])
            for x, y in FEET:
                w.writerow([x, y, 60 * 9.81 / 4 + delta * np.sign(x * y), 2.0])


async def acquire(name, *, mount_type=SurveyMount, extra_sources=(), folder=None):
    folder = DEST / name if folder is None else Path(folder)
    path = folder / "survey.csv"
    if (folder / "installation.json").exists():
        raise FileExistsError("choose a fresh work-order directory")
    survey(path)
    if model_digest() != acceptance.CHECKPOINT:
        raise ValueError("enrolled microscope checkpoint unavailable")
    mount = mount_type(
        2,
        170,
        branch_k_nm_rad=1.2,
        root_neutral_deg=15,
        paired_light=True,
        input_file=str(path.resolve()),
    )
    here = Path(__file__).parent
    record = dict(
        state="started",
        floor_load_model="uniform" if mount_type is SurveyMount else "guide-zone",
        case=CASE,
        started_at=datetime.now(timezone.utc).isoformat(),
        model_sha256=acceptance.CHECKPOINT,
        sources={
            p.name: acceptance.digest(p)
            for p in [
                *PROVENANCE,
                GEOMETRY,
                path,
                here / "joint_mount_chd_clamp_motion.py",
                here / "joint_mount_chd_clamp_floor.py",
                here / "joint_mount_chd_engaged_stop.py",
                here / "joint_mount_chd_floor_support.py",
                Path(__file__),
                *extra_sources,
            ]
        },
    )
    acceptance.save(folder / "installation.json", record)
    token = INSTALLATION.set(mount)
    try:
        record["capture"] = await acceptance.run_case(
            CASE, folder, inspection_type=SteppedInspection
        )
        record["state"] = "acquired"
    except BaseException as exc:
        record.update(state="interrupted", error_type=type(exc).__name__)
        raise
    finally:
        INSTALLATION.reset(token)
        props = asdict(mount)
        props["input_file"] = path.name
        record.update(ended_at=datetime.now(timezone.utc).isoformat(), mount=props)
        acceptance.save(folder / "installation.json", record)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["surveys", "balanced", "diagonal"])
    action = p.parse_args().action
    if action == "surveys":
        save_scenarios()
    else:
        asyncio.run(acquire(action))
