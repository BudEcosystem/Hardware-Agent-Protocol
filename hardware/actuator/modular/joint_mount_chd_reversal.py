"""Direction-dependent residual joint error between reported angle and the driven load."""

import numpy as np
import mujoco

from rack_autofocus import CameraFirst
from twin import DT


class JointPlay:
    """Centered play operator, with the output datum registered once at home."""

    def __init__(self, width_arcmin, home_flank):
        width, home = np.broadcast_arrays(width_arcmin, home_flank)
        if width.shape != (4,) or not np.all(np.isfinite([width, home])):
            raise ValueError(
                "four finite joint widths and home flank positions required"
            )
        if np.any(width < 0) or np.any(abs(home) > 1):
            raise ValueError("negative play or home position outside the play interval")
        self.half = np.deg2rad(width / 120)
        self.datum = self.half * home  # latent offset removed by zero registration
        self.output = np.zeros(4)

    def follow(self, measured, previous):
        center = measured - self.datum
        return np.clip(previous, center - self.half, center + self.half)


ENCODER_STEP_RAD = 2 * np.pi / 65536


def encoder_readback(q):
    return np.rint(q / ENCODER_STEP_RAD) * ENCODER_STEP_RAD


MOTOR_STEP_RAD = ENCODER_STEP_RAD / 100  # unwrapped motor-side 16-bit encoder at 100:1


def flank_interval(readings):
    """Intervals for motor minus load angle on observed monotone engaged branches."""
    pairs = np.asarray(readings)
    u, y = pairs[:, 0], pairs[:, 1]
    out = []
    index = np.arange(len(y))
    epsilon = (ENCODER_STEP_RAD + MOTOR_STEP_RAD) / 2 + 1e-12
    for j in range(y.shape[1]):
        for sign in (-1, 1):
            # A change in measured motor direction starts a fresh take-up window.
            restart = np.r_[True, sign * np.diff(u[:, j]) < 0]
            anchor = np.maximum.accumulate(np.where(restart, index, 0))
            engaged = sign * (y[:, j] - y[anchor, j]) >= 2.5 * ENCODER_STEP_RAD
            if engaged.any():
                offsets = (u[:, j] - y[:, j])[engaged]
                out.append(
                    (
                        int(sign > 0),
                        j,
                        float(max(offsets) - epsilon),
                        float(min(offsets) + epsilon),
                    )
                )
    return out


def reversal_rack(
    base,
    model,
    history,
    calibration=None,
    *,
    encoder_feedback=False,
    paired_feedback=False,
):
    class ReversalRack(base):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.observed = mujoco.MjData(self.model)
            self.preview = None
            self.upstream = np.zeros(4)
            if calibration is not None:
                self.flank_bias = np.array(
                    [
                        calibration.datum - calibration.half,
                        calibration.datum + calibration.half,
                    ]
                )
            self.bounds = np.broadcast_to([-np.inf, np.inf], (2, 4, 2)).copy()
            self.evaluating = False
            self.needs_reconciliation = False

        def driven_station(self, initial, target):
            if calibration is not None:
                return self.coupled_station
            return super().driven_station(initial, target)

        def move(self, initial, target, *args, **kw):
            if self.needs_reconciliation:
                raise ValueError(
                    "load position requires reconciliation after uncertain motion"
                )
            if self.preview is not None:
                raise ValueError("previous movement has no terminal HMS receipt")
            self.physical = model.output.copy()
            self.shaft = []
            self.max_offset = np.zeros(4)
            self.start_output = self.physical.copy()
            self.segments = []
            self.load_trace = (
                []
                if kw.get("samples") is not None and calibration is not None
                else None
            )
            self.evaluating = True
            try:
                if calibration is None:
                    result = super().move(initial, target, *args, **kw)
                else:
                    result = self.calibrated_move(initial, target, *args, **kw)
            except (ValueError, InterruptedError) as exc:
                history.append(self.observation(False, str(exc)))
                raise
            finally:
                self.evaluating = False
            self.preview = self.physical.copy()
            self.preview_upstream = result.qpos.copy()
            self.wrist = self.shaft
            if calibration is not None:
                return self.held_state(np.rad2deg(encoder_readback(self.preview)))
            return result

        def calibrated_move(self, initial, target, *args, samples=None, **kw):
            measured = encoder_readback(model.output)
            if not np.allclose(np.deg2rad(initial), measured, rtol=0, atol=1e-9):
                raise ValueError("load encoder and admitted origin differ")
            # The keyed socket remains engaged throughout one admitted pure-roll
            # command, including an internal trim. The persisted shaft angle still
            # belongs to the previous operation until this one is transmitted.
            self.coupled_station = super().driven_station(initial, target)
            target_rad = np.deg2rad(target)
            self.next_bias = self.flank_bias.copy()
            self.next_bounds = self.bounds.copy()
            start = self.upstream.copy()
            for attempt in range(2 if encoder_feedback else 1):
                delta = target_rad - measured
                moving = abs(delta) > ENCODER_STEP_RAD / 2
                positive = delta > 0
                bias = self.next_bias[positive.astype(int), np.arange(4)]
                preload = np.where(moving, measured + bias, start)
                destination = np.where(moving, target_rad + bias, start)
                for name, end in (("take up", preload), ("travel", destination)):
                    if (
                        name == "take up"
                        and max(abs(end - start)) <= ENCODER_STEP_RAD / 2
                    ):
                        continue
                    result = self.drive_segment(name, start, end, *args, **kw)
                    start = result.qpos.copy()
                before = measured
                measured = encoder_readback(self.physical)
                if encoder_feedback and not paired_feedback:
                    moved = abs(measured - before) >= 4 * ENCODER_STEP_RAD
                    axes = np.flatnonzero(
                        moved & (np.sign(measured - before) == np.sign(delta))
                    )
                    self.next_bias[positive[axes].astype(int), axes] = (
                        encoder_readback(start)[axes] - measured[axes]
                    )
                if max(abs(target_rad - measured)) <= ENCODER_STEP_RAD:
                    break
            tolerance = ENCODER_STEP_RAD if encoder_feedback else np.deg2rad(0.02)
            if max(abs(measured - target_rad)) > tolerance:
                raise ValueError(
                    "independent load encoder missed the requested joint target"
                )
            if samples is not None:
                samples.extend(self.load_trace)
            return result

        def drive_segment(self, name, start, end, *args, **kwargs):
            first = len(self.shaft)
            self.pairs = [] if paired_feedback else None
            row = dict(
                kind=name,
                initial_upstream_deg=np.rad2deg(start).tolist(),
                target_upstream_deg=np.rad2deg(end).tolist(),
                first=first,
            )
            self.segments.append(row)
            try:
                result = super().move(
                    np.rad2deg(start), np.rad2deg(end), *args, **kwargs
                )
                if paired_feedback:
                    measured = flank_interval(self.pairs)
                    for branch, axis, lo, hi in measured:
                        left, right = self.next_bounds[branch, axis]
                        lo, hi = max(lo, left), min(hi, right)
                        if lo > hi:
                            raise ValueError(
                                "paired encoders contradict the fitted flank interval"
                            )
                        self.next_bounds[branch, axis] = [lo, hi]
                        self.next_bias[branch, axis] = (lo + hi) / 2
                    row["observed_flanks_deg"] = [
                        dict(
                            branch=b,
                            axis=j,
                            interval_deg=np.rad2deg(self.next_bounds[b, j]).tolist(),
                        )
                        for b, j, _, _ in measured
                    ]
                return result
            finally:
                row.update(
                    samples=len(self.shaft) - first,
                    output_deg=np.rad2deg(self.physical).tolist(),
                )

        def observation(self, accepted, reason=None):
            return dict(
                accepted=accepted,
                reason=reason,
                samples=len(self.shaft),
                segments=self.segments,
                initial_output_deg=np.rad2deg(self.start_output).tolist(),
                last_screened_output_deg=np.rad2deg(self.physical).tolist(),
                max_abs_residual_arcmin=(np.rad2deg(self.max_offset) * 60).tolist(),
            )

        def finish_preview(self, operation):
            if self.preview is not None:
                completed = operation is not None and operation["state"] == "completed"
                if not completed and (
                    operation is None or operation.get("effect") != "none"
                ):
                    self.needs_reconciliation = True
                if completed:
                    model.output = self.preview
                    self.upstream = self.preview_upstream
                    if encoder_feedback:
                        self.flank_bias = self.next_bias
                        self.bounds = self.next_bounds
                row = self.observation(completed)
                history.append(row)
                self.preview = None
            elif not history or history[-1].get("operation_id") is not None:
                return
            if operation is not None:
                history[-1]["operation_id"] = operation["operation_id"]

        def screen(self, d, static):
            previous = self.physical if self.evaluating else model.output
            nxt = model.follow(d.qpos, previous)
            v = (nxt - previous) / DT
            if self.evaluating:
                self.physical = nxt
                if paired_feedback:
                    self.pairs.append(
                        (
                            np.rint(d.qpos / MOTOR_STEP_RAD) * MOTOR_STEP_RAD,
                            encoder_readback(nxt),
                        )
                    )
                self.max_offset = np.maximum(self.max_offset, abs(nxt - d.qpos))
                if self.load_trace is not None:
                    self.load_trace.append((np.rad2deg(nxt).tolist(), np.rad2deg(v)))
                self.shaft.append(
                    (float(np.rad2deg(nxt[-1])), float(np.rad2deg(v[-1])))
                )
            # A separate MjData keeps the commanded motor trajectory intact.
            # Recompute all inspection geometry from the load-side angles.
            actual = self.observed
            actual.qpos[:], actual.qvel[:], actual.ctrl[:] = nxt, v, d.ctrl
            mujoco.mj_forward(self.model, actual)
            super().screen(actual, static)

    return ReversalRack


class ReversalOperator(CameraFirst):
    async def move(self, phase, q, **kwargs):
        from joint_mount_chd_seat_target import ENABLED, register_seat

        if ENABLED.get() and phase.startswith(("insert ", "turn ", "center socket ")):
            q = register_seat(self.twin.layout, q)
        prior = len(self.moves)
        try:
            return await super().move(phase, q, **kwargs)
        finally:
            op = self.moves[-1] if len(self.moves) > prior else None
            self.twin.finish_preview(op)
