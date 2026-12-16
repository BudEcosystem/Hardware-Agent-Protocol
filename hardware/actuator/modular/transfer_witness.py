"""Count-based brake transfer measurement for the restrained simulator fixture."""

import math
from dataclasses import dataclass

# Engineering targets for the two independently calibrated torque channels and local encoder.
# Uncertainty bounds apply at the capture instant, after in-situ calibration.
TORQUE_STEP_NM = 0.0001
CHANNEL_ERROR_NM = 0.0035
RANGE_NM = 10.0
COUNTS_PER_REV = 2**26
INCREMENT_ERROR_DEG = 0.000002
MAX_ACCEL_DEG_S2 = 60.0
REQUIRED_INTERVALS = 3
MAX_OPEN_SAMPLE_GAP_S = 0.00201
MAX_PACKET_AGE_S = 0.0002
MAX_RESIDUAL_SLEW_NM_S = 10.0


@dataclass(frozen=True)
class TransferSample:
    capture_s: float
    applied_count: int
    reaction_count: int
    angle_count: int
    valid: bool = True
    raw_counts: tuple[int, int] | None = None

    def usable(self, now):
        counts = (self.applied_count, self.reaction_count, self.angle_count)
        return (
            self.valid is True
            and math.isfinite(now)
            and 0 <= now - self.capture_s <= MAX_PACKET_AGE_S + 1e-12
            and all(type(x) is int for x in counts)
            and max(abs(self.applied_count), abs(self.reaction_count)) * TORQUE_STEP_NM
            < RANGE_NM
        )


class TransferGate:
    def __init__(self):
        self.previous = None
        self.streak = 0
        self.open_samples = []

    def prove_open(self, now, sample):
        if (
            not sample.usable(now)
            or abs(sample.applied_count) * TORQUE_STEP_NM < 0.20
            or abs(sample.reaction_count) * TORQUE_STEP_NM > 0.010
        ):
            self.open_samples.clear()
            return
        if self.open_samples and (
            sample.capture_s <= self.open_samples[-1].capture_s
            or sample.capture_s - self.open_samples[-1].capture_s
            > MAX_OPEN_SAMPLE_GAP_S
        ):
            self.open_samples.clear()
        self.open_samples.append(sample)
        self.open_samples = self.open_samples[-REQUIRED_INTERVALS:]

    def close_challenge(self, command_time):
        if self.open_samples and not (
            0 < command_time - self.open_samples[-1].capture_s <= MAX_OPEN_SAMPLE_GAP_S
        ):
            self.open_samples.clear()

    def observe(self, now, sample):
        """Grade one simultaneous packet. A successful return expires at this sample."""
        prior = self.previous
        self.previous = None
        if not sample.usable(now) or (
            prior is not None and sample.capture_s <= prior.capture_s
        ):
            self.streak = 0
            return False, None
        self.previous = sample
        if prior is None:
            self.streak = 0
            return False, None
        dt = sample.capture_s - prior.capture_s
        difference_nm = (sample.applied_count - sample.reaction_count) * TORQUE_STEP_NM
        age = now - sample.capture_s
        torque_bound = (
            abs(difference_nm)
            + 2 * CHANNEL_ERROR_NM
            + TORQUE_STEP_NM
            + age * MAX_RESIDUAL_SLEW_NM_S
        )
        angle_per_count = 360 / COUNTS_PER_REV
        # The simulated encoder reports unwrapped signed position over this joint's limited travel.
        travel = abs(sample.angle_count - prior.angle_count) * angle_per_count
        speed_bound = (
            travel + angle_per_count + INCREMENT_ERROR_DEG
        ) / dt + MAX_ACCEL_DEG_S2 * (dt / 2 + age)
        good = (
            len(self.open_samples) == REQUIRED_INTERVALS
            and abs(sample.applied_count) * TORQUE_STEP_NM >= 0.20
            and torque_bound <= 0.012
            and speed_bound <= 0.05
        )
        self.streak = self.streak + 1 if good else 0
        return self.streak >= REQUIRED_INTERVALS, dict(
            difference_nm=difference_nm,
            torque_upper_nm=torque_bound,
            speed_upper_deg_s=speed_bound,
            consecutive=self.streak,
        )


class SimulatedTransferWitness:
    def __init__(
        self,
        *,
        applied_bias_nm=0,
        reaction_bias_nm=0,
        fault=None,
        trim=False,
        reaction_sensitivity=1.0,
        sample_period_s=0.0,
        delivery_delay_s=0.0,
        bridges=None,
    ):
        if (
            not all(
                math.isfinite(b) and abs(b) <= CHANNEL_ERROR_NM
                for b in (applied_bias_nm, reaction_bias_nm)
            )
            or not math.isfinite(reaction_sensitivity)
            or reaction_sensitivity <= 0
            or not all(
                math.isfinite(x) and x >= 0 for x in (sample_period_s, delivery_delay_s)
            )
            or delivery_delay_s > 0
            and delivery_delay_s >= sample_period_s
            or type(trim) is not bool
            or fault
            not in (
                None,
                "stale",
                "invalid",
                "reversed-reaction",
                "tied-to-applied",
                "zero-reaction",
            )
        ):
            raise ValueError("invalid simulated torque witness settings")
        self.bridges = bridges
        if bridges is not None:
            for channel in ("applied", "reaction"):
                chain = bridges[channel]
                values = [
                    chain[k]
                    for k in (
                        "gain",
                        "offset_nm",
                        "raw_step_nm",
                        "nm_per_count",
                        "zero_nm",
                    )
                ]
                if (
                    not all(math.isfinite(v) for v in values)
                    or min(values[0], values[2], values[3]) <= 0
                ):
                    raise ValueError("invalid commissioned bridge calibration")
            if (
                not math.isfinite(bridges["range_nm"])
                or not 0 < bridges["range_nm"] <= RANGE_NM
            ):
                raise ValueError("invalid commissioned torque range")
        self.applied_bias_nm = applied_bias_nm
        self.reaction_bias_nm = reaction_bias_nm
        self.fault = fault
        self.gate = TransferGate()
        self.records = []
        self.audit_history = []
        self.reaction_sensitivity = reaction_sensitivity
        self.sample_period_s = sample_period_s
        self.delivery_delay_s = delivery_delay_s
        self.next_capture_s = 0.0
        self.pending = None
        self.phase = None
        self.trim = trim
        self.offset_rad = 0.0

    def packet(self, t, load, reaction, q):
        def count(torque):
            return round(torque / TORQUE_STEP_NM)

        reaction *= self.reaction_sensitivity
        if self.fault == "tied-to-applied":
            reaction = load
        if self.fault == "zero-reaction":
            reaction = 0.0
        applied = load + self.applied_bias_nm
        sensed = (
            -reaction if self.fault == "reversed-reaction" else reaction
        ) + self.reaction_bias_nm
        raw = None
        valid = self.fault != "invalid"
        if self.bridges is not None:
            raw_codes, torques = [], []
            for channel, value in (("applied", applied), ("reaction", sensed)):
                chain = self.bridges[channel]
                code = round(
                    (value * chain["gain"] + chain["offset_nm"]) / chain["raw_step_nm"]
                )
                raw_codes.append(code)
                torques.append(code * chain["nm_per_count"] + chain["zero_nm"])
            raw = tuple(raw_codes)
            applied, sensed = torques
            valid &= (
                max(abs(applied), abs(sensed)) + CHANNEL_ERROR_NM
                <= self.bridges["range_nm"]
            )
        return TransferSample(
            t - 0.004 if self.fault == "stale" else t,
            count(applied),
            count(sensed),
            round(q * COUNTS_PER_REV / (2 * math.pi)),
            bool(valid),
            raw,
        )

    def acquire(self, phase, t, load, reaction, q):
        if phase != self.phase:
            self.pending = None
            self.phase = phase
        if self.pending is None and t + 1e-12 >= self.next_capture_s:
            self.pending = (t, self.packet(t, load, reaction, q))
            self.next_capture_s = t + self.sample_period_s
        if self.pending is None or t + 1e-12 < self.pending[0] + self.delivery_delay_s:
            return None
        _, sample = self.pending
        self.pending = None
        return sample

    def measure(self, t, load, reaction, q, stiffness):
        sample = self.acquire("seated", t, load, reaction, q)
        if sample is None:
            return False
        prior = self.gate.previous
        ok, bounds = self.gate.observe(t, sample)
        if (
            self.trim
            and bounds
            and len(self.gate.open_samples) == REQUIRED_INTERVALS
            and abs(bounds["difference_nm"]) <= 0.10
        ):
            # Offset only a nearly seated shaft, within a bounded fraction of the measured backlash.
            rate = max(-0.002, min(0.002, -24 * bounds["difference_nm"] / stiffness))
            self.offset_rad = max(
                -0.0001,
                min(
                    0.0001,
                    self.offset_rad + rate * (sample.capture_s - prior.capture_s),
                ),
            )

        self.records.append(
            dict(
                time_s=t,
                packet=vars(sample),
                bounds=bounds,
                accepted=ok,
                offset_rad=self.offset_rad,
            )
        )
        return ok
