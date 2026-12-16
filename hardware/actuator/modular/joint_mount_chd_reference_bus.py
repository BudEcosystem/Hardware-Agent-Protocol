"""Simulate a proposed eight-byte reference packet on a serialized Classical CAN bus."""

from dataclasses import asdict, dataclass
from hashlib import sha256

import numpy as np

from joint_mount_chd_bus import frame_bound

# Little-endian payload. The sequence identifies its reference instant in the
# segment. Ordered feedback slots are reserved on the same bus.
PACKET = np.dtype([("seq", "<u2"), ("p", "<i2"), ("v", "<i2"), ("a", "<i2")])
QUANTA = np.array([0.0025, 0.001, 0.01])  # output degrees, degrees/s, degrees/s²


@dataclass(frozen=True)
class Timing:
    mode: str = "buffered"
    rate_hz: int = 250
    bitrate: int = 500000
    host_us: int = 700
    clock_skew_us: int = 200

    def __post_init__(self):
        if (
            self.mode not in ("immediate", "buffered")
            or self.bitrate not in (500000, 1000000)
            or self.rate_hz not in (100, 250, 500)
        ):
            raise ValueError("unsupported replay timing")
        if any(type(v) is not int or v < 0 for v in (self.host_us, self.clock_skew_us)):
            raise ValueError("timing offsets must be nonnegative integer microseconds")


class ReferenceBus:
    def __init__(self, timing):
        self.timing = timing
        self.segments = []

    def references(self, start, finish, travel_s, steps, dt):
        cfg = self.timing
        n = len(start)
        period = 1000000 // cfg.rate_hz
        slot = frame_bound(29, 8)[1] * 1000000 // cfg.bitrate
        if n * 2 * slot > period:
            raise ValueError(
                "CAN command and feedback slots exceed the publication period"
            )
        ticks = np.rint(np.arange(steps) * dt * 1e6).astype(np.int64)
        lead = 2 if cfg.mode == "buffered" else 0
        knots = np.arange((ticks[-1] + cfg.clock_skew_us) // period + 3)
        if knots[-1] > 65535:
            raise ValueError("reference segment exceeds sequence space")
        release = (knots - lead) * period + cfg.host_us
        # All requests are already available to the bus at release. Slot 2j
        # is the command for axis j and slot 2j+1 is its reserved reply.
        arrival = release[:, None] + (2 * np.arange(n) + 1) * slot
        u = np.clip(knots * period / 1e6 / travel_s, 0, 1)
        delta = np.degrees(finish - start)
        profile = np.stack(
            (
                u**3 * (10 - 15 * u + 6 * u * u),
                30 * u * u * (1 - u) ** 2 / travel_s,
                60 * u * (1 - u) * (1 - 2 * u) / travel_s**2,
            ),
            axis=1,
        )
        units = profile[:, :, None] * delta
        units[:, 0, :] += np.degrees(start)
        raw = np.rint(units / QUANTA[None, :, None])
        if np.any(~np.isfinite(raw)) or np.max(raw) > 32767 or np.min(raw) < -32768:
            raise ValueError("CAN reference cannot be encoded")
        packets = np.empty((len(knots), n), dtype=PACKET)
        packets["seq"] = knots[:, None]
        for j, k in enumerate(("p", "v", "a")):
            packets[k] = raw[:, j, :]
        wire = packets.tobytes()
        decoded = np.frombuffer(wire, dtype=PACKET).reshape(-1, n)
        values = (
            np.stack([decoded[k] for k in ("p", "v", "a")], axis=1)
            * QUANTA[None, :, None]
        )
        actual = np.empty((steps, 3, n))
        max_age = 0
        min_slack = None
        for j in range(n):
            if cfg.mode == "immediate":
                sent = np.searchsorted(arrival[:, j], ticks, side="right") - 1
                actual[:, :, j] = values[np.maximum(sent, 0), :, j]
                # Before the first arrival the drive holds the measured origin.
                actual[sent < 0, :, j] = [np.degrees(start[j]), 0, 0]
                if np.any(sent >= 0):
                    max_age = max(
                        max_age,
                        int(np.max(ticks[sent >= 0] - knots[sent[sent >= 0]] * period)),
                    )
            else:
                clock = np.maximum(0, ticks + (1 if j % 2 else -1) * cfg.clock_skew_us)
                lo = clock // period
                frac = (clock % period) / period
                hi = lo + (frac > 0)
                slack = int(np.min(ticks - arrival[hi, j]))
                if slack < 0:
                    raise ValueError("time-tagged reference unavailable at execution")
                min_slack = slack if min_slack is None else min(slack, min_slack)
                actual[:, :, j] = (1 - frac[:, None]) * values[lo, :, j] + frac[
                    :, None
                ] * values[hi, :, j]
        self.segments.append(
            dict(
                steps=steps,
                axes=n,
                period_us=period,
                slot_us=slot,
                knots=len(knots),
                wire_sha256=sha256(wire).hexdigest(),
                command_payload_bytes=len(wire),
                pre_roll_us=lead * period,
                min_buffer_slack_us=min_slack,
                max_immediate_age_us=max_age if not lead else None,
            )
        )
        return np.radians(actual)

    def report(self):
        return dict(timing=asdict(self.timing), segments=self.segments)
