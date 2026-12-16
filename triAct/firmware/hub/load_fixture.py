"""Direction-dependent load profiles and independent witnesses for the native bench."""

from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
import re
import struct


@dataclass(frozen=True)
class DriveLoad:
    """Torque in mN·m. Each knot is (knob position in equivalent motor pulses,
    forward running torque, reverse running torque). Breakaway is additional torque.
    Backlash is total reversal travel in motor-equivalent pulses. The upstream
    share precedes the spindle encoder; the remainder lies between it and the knob.
    """

    basis: str
    period_ms: int
    motor_start_mNm: float
    motor_running_mNm: float
    gear_efficiency: float
    spindle_turns_per_knob_turn: float
    adapter_efficiency: float
    grip_at_spindle_mNm: float
    forward_breakaway_extra_mNm: float
    reverse_breakaway_extra_mNm: float
    backlash_pulses: int
    load_knots: tuple
    # Legacy profiles place all lost motion after the spindle encoder.
    upstream_backlash_pulses: int = 0

    @property
    def downstream_backlash_pulses(self):
        return self.backlash_pulses - self.upstream_backlash_pulses

    def __post_init__(self):
        def number(v):
            return type(v) in (float, int) and math.isfinite(v)

        if not isinstance(self.basis, str) or not self.basis.strip():
            raise ValueError("Describe the source or assumption for this fixture load.")
        if type(self.period_ms) is not int or not 2 <= self.period_ms <= 100:
            raise ValueError(
                "The simulated load needs the commissioned 2–100 ms STEP period."
            )
        if (
            type(self.backlash_pulses) is not int
            or type(self.upstream_backlash_pulses) is not int
            or not 0 <= self.upstream_backlash_pulses <= self.backlash_pulses <= 1500
        ):
            raise ValueError(
                "Set total backlash to 0–1500 pulses and its upstream portion to 0–total."
            )
        for v in (
            self.motor_start_mNm,
            self.motor_running_mNm,
            self.gear_efficiency,
            self.spindle_turns_per_knob_turn,
            self.adapter_efficiency,
            self.grip_at_spindle_mNm,
        ):
            if not number(v) or v <= 0:
                raise ValueError(
                    "Drive capacities, reductions and efficiencies must be positive and finite."
                )
        if max(self.gear_efficiency, self.adapter_efficiency) > 1:
            raise ValueError("Efficiencies cannot exceed one.")
        for v in (self.forward_breakaway_extra_mNm, self.reverse_breakaway_extra_mNm):
            if not number(v) or v < 0:
                raise ValueError(
                    "Breakaway increments must be finite nonnegative torques."
                )
        if (
            not isinstance(self.load_knots, (tuple, list))
            or not 1 <= len(self.load_knots) <= 100001
        ):
            raise ValueError("Supply a finite load trace with at least one knot.")
        previous = -math.inf
        for knot in self.load_knots:
            if (
                not isinstance(knot, (tuple, list))
                or len(knot) != 3
                or not all(number(v) for v in knot)
                or knot[0] <= previous
                or min(knot[1:]) < 0
            ):
                raise ValueError(
                    "Sort load knots by position and supply nonnegative directional torques."
                )
            previous = knot[0]
        object.__setattr__(self, "load_knots", tuple(tuple(k) for k in self.load_knots))

    def encode(self):
        header = (
            self.period_ms,
            self.motor_start_mNm,
            self.motor_running_mNm,
            self.gear_efficiency,
            self.spindle_turns_per_knob_turn,
            self.adapter_efficiency,
            self.grip_at_spindle_mNm,
            self.forward_breakaway_extra_mNm,
            self.reverse_breakaway_extra_mNm,
            self.upstream_backlash_pulses,
            self.downstream_backlash_pulses,
            len(self.load_knots),
        )
        return (
            "\n".join(" ".join(map(str, row)) for row in (header, *self.load_knots))
            + "\n"
        ).encode("ascii")


def load_profiles(path):
    profile = json.loads(Path(path).read_text())
    if (
        not isinstance(profile, dict)
        or not profile
        or not all(re.fullmatch("AX0[1-9]", k) for k in profile)
    ):
        raise ValueError("Map fixture load profiles to AX01 through AX09.")
    return {int(axis[2:]): DriveLoad(**data) for axis, data in profile.items()}


def profile_digest_material(profiles):
    return json.dumps(
        {k: asdict(v) for k, v in profiles.items()}, sort_keys=True
    ).encode()


def plant_snapshot(plant):
    fields = (
        "knob_pulses",
        "spindle_pulses",
        "commanded_pulses",
        "emitted_steps",
        "stalled_steps",
        "slipped_steps",
        "backlash_steps",
        "rotor_pulses",
        "upstream_backlash_steps",
        "downstream_backlash_steps",
        "engagements",
        "phase_alignment_steps",
        "blocked_phase_alignments",
    )
    data = os.pread(plant.fileno(), len(fields) * 8, 0)
    return dict(zip(fields, struct.unpack(f"<{len(fields)}q", data), strict=True))
