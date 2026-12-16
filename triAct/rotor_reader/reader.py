"""Fresh dual-Hall observations of a registered, stationary motor rotor."""

from dataclasses import asdict, dataclass
import hashlib
import json
import math
import re
import secrets
import threading
import time
from pathlib import Path

STEP = 360 / 160
LSB = 360 / 4096
TTL_NS = 350_000_000
MAX_RTT_NS = 150_000_000
HOST_BOOT = Path("/proc/sys/kernel/random/boot_id")
DIES = ("bottom", "top")


class WitnessError(ValueError):
    """No usable rotor phase was observed."""


def text_id(value, length):
    return (
        type(value) is str and re.fullmatch(rf"[0-9a-f]{{{length}}}", value) is not None
    )


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def signed(angle):
    return (angle + 180.0) % 360.0 - 180.0


@dataclass(frozen=True)
class Calibration:
    axis: str
    pod_uid: str
    reader_uid: str
    head_uid: str
    mount_id: str
    calibration_id: str
    evidence: str
    issued_utc: float
    expires_utc: float
    gauge_record_sha256: str
    bottom_zero_deg: float
    top_zero_deg: float
    bottom_sign: int
    top_sign: int
    bottom_error_deg: float
    top_error_deg: float
    shared_error_deg: float
    stationary_span_deg: float
    bottom_correction_deg: tuple = ()
    top_correction_deg: tuple = ()

    def __post_init__(self):
        for die in DIES:
            name = die + "_correction_deg"
            points = getattr(self, name)
            if not isinstance(points, (tuple, list)):
                raise WitnessError(
                    "Expected an evenly spaced periodic correction table"
                )
            object.__setattr__(self, name, tuple(points))

    def quantization(self, die):
        points = getattr(self, die + "_correction_deg")
        if not points:
            return LSB / 2
        if not 8 <= len(points) <= 720 or not all(number(p) for p in points):
            raise WitnessError("Invalid periodic Hall correction knots")
        slopes = [
            1 + (points[(i + 1) % len(points)] - p) * len(points) / 360
            for i, p in enumerate(points)
        ]
        if min(slopes) <= 0 or not math.isfinite(max(slopes)):
            raise WitnessError("Hall registration reverses direction")
        return max(slopes) * LSB / 2

    def angle(self, die, raw):
        angle = LSB * raw
        points = getattr(self, die + "_correction_deg")
        if points:
            position = raw * len(points) / 4096
            index = int(position)
            fraction = position - index
            angle += points[index] + fraction * (
                points[(index + 1) % len(points)] - points[index]
            )
        return (
            getattr(self, die + "_sign") * (angle - getattr(self, die + "_zero_deg"))
        ) % 360

    def check(self):
        if (
            not re.fullmatch(r"AX0[1-9]", str(self.axis))
            or not text_id(self.pod_uid, 24)
            or not text_id(self.reader_uid, 16)
            or self.reader_uid in ("0" * 16, "f" * 16)
            or not text_id(self.head_uid, 12)
            or self.head_uid in ("0" * 12, "f" * 12)
            or not text_id(self.gauge_record_sha256, 64)
            or self.evidence not in ("physical", "fixture")
            or not all(
                isinstance(x, str) and 1 <= len(x) <= 128
                for x in (self.mount_id, self.calibration_id)
            )
            or not all(number(v) for v in (self.issued_utc, self.expires_utc))
            or not self.issued_utc <= time.time() < self.expires_utc
        ):
            raise WitnessError("Unidentified or expired rotor registration")
        for zero, sign, error in [
            (self.bottom_zero_deg, self.bottom_sign, self.bottom_error_deg),
            (self.top_zero_deg, self.top_sign, self.top_error_deg),
        ]:
            if (
                not number(zero)
                or not 0 <= zero < 360
                or type(sign) is not int
                or sign not in (-1, 1)
                or not number(error)
                or error <= 0
                or error >= STEP / 2
            ):
                raise WitnessError("Invalid die registration or error bound")
        if (
            not number(self.shared_error_deg)
            or self.shared_error_deg <= 0
            or self.shared_error_deg
            + max(getattr(self, d + "_error_deg") + self.quantization(d) for d in DIES)
            >= STEP / 2
            or not number(self.stationary_span_deg)
            or not 0 < self.stationary_span_deg < STEP / 2
        ):
            raise WitnessError(
                "Registered shared, die and quantization margins cannot resolve a phase"
            )

    def binding(self):
        keys = (
            "axis",
            "pod_uid",
            "reader_uid",
            "head_uid",
            "mount_id",
            "calibration_id",
            "evidence",
        )
        return {
            **{key: getattr(self, key) for key in keys},
            "calibration_digest": self.digest,
        }

    @property
    def digest(self):
        data = json.dumps(
            asdict(self), sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
        return hashlib.sha256(data).hexdigest()


def sample_window(samples):
    if type(samples) is not list or len(samples) != 6:
        raise WitnessError("Exactly three alternating die pairs are required")
    ticks = []
    for i, row in enumerate(samples):
        die = DIES[i % 2]
        if (
            not isinstance(row, dict)
            or row.get("die") != die
            or type(row.get("raw")) is not int
            or not 0 <= row["raw"] <= 4095
            or type(row.get("at_us")) is not int
            or row["at_us"] < 0
            or type(row.get("status")) is not int
            or row["status"] != 0x27
            or not 0 <= row["status"] <= 255
        ):
            raise WitnessError(f"Missing or unhealthy {die} magnetic sample")
        ticks.append(row["at_us"])
    if (
        any(b <= a for a, b in zip(ticks, ticks[1:]))
        or any(b - a > 2000 for a, b in zip(ticks[::2], ticks[1::2]))
        or any(not 3000 <= ticks[i + 2] - ticks[i] <= 25000 for i in range(4))
        or ticks[-1] - ticks[0] > 60000
    ):
        raise WitnessError(
            "Hall sampling order, conversion spacing or acquisition duration is invalid"
        )
    return ticks[0], ticks[-1]


def shaft_interval(samples, cal):
    """Conservative hull of both independently registered die intervals."""
    sample_window(samples)
    observations = {
        die: [cal.angle(die, row["raw"]) for row in samples[i::2]]
        for i, die in enumerate(DIES)
    }
    origin = observations["bottom"][0]
    per_die = {}
    hull_low = math.inf
    hull_high = -math.inf
    centers = []
    independent = []
    for die in DIES:
        values = [origin + signed(a - origin) for a in observations[die]]
        lo, hi = min(values), max(values)
        if hi - lo > cal.stationary_span_deg:
            raise WitnessError(f"{die} rotor angle changed during acquisition")
        center = (hi + lo) / 2
        own = (hi - lo) / 2 + getattr(cal, die + "_error_deg") + cal.quantization(die)
        bound = own + cal.shared_error_deg
        centers.append(center)
        independent.append(own)
        hull_low = min(hull_low, center - bound)
        hull_high = max(hull_high, center + bound)
        per_die[die] = {
            "rotor_angle_deg": center % 360,
            "error_deg": bound,
            "span_deg": hi - lo,
        }
    if abs(centers[0] - centers[1]) > sum(independent):
        raise WitnessError("Independently registered Hall dies disagree")
    return dict(
        rotor_angle_deg=((hull_high + hull_low) / 2) % 360,
        error_deg=(hull_high - hull_low) / 2,
        die_bounds=per_die,
    )


def measured(samples, cal):
    result = shaft_interval(samples, cal)
    bins = set()
    for die, row in result["die_bounds"].items():
        center = row["rotor_angle_deg"]
        index = math.floor(center / STEP + 0.5)
        if abs(center - index * STEP) + row["error_deg"] >= STEP / 2:
            raise WitnessError(f"{die} angular interval crosses a phase boundary")
        bins.add(index % 160)
    if len(bins) != 1:
        raise WitnessError("Independently registered Hall dies disagree")
    index = bins.pop()
    return dict(mechanical_bin=index, phase_index=index % 32, **result)


class RotorReader:
    schema = "triact.rotor-phase/1"
    estimate = staticmethod(measured)

    @staticmethod
    def verify_physical(calibration, record):
        from .registration import verify_registration

        verify_registration(calibration, record)

    def __init__(self, transport, calibration, *, gauge_record=None):
        calibration.check()
        if calibration.evidence == "physical":
            self.verify_physical(calibration, gauge_record)
        self.transport = transport
        self.calibration = calibration
        self.service_epoch = secrets.token_hex(16)
        self.host_boot_id = HOST_BOOT.read_text().strip()
        self.boot = None
        self.sequence = 0
        self.last_us = -1
        self.lock = threading.Lock()
        self.used = set()
        self.fenced = False

    def observe(self, challenge):
        if not text_id(challenge, 32):
            raise WitnessError(
                "A fresh lowercase 128-bit hexadecimal challenge is required"
            )
        with self.lock:
            if self.fenced:
                raise WitnessError(
                    "Rotor bridge session fenced; re-establish source identity"
                )
            cal = self.calibration
            cal.check()
            if challenge in self.used:
                raise WitnessError("Rotor challenge already used in this service epoch")
            self.used.add(challenge)
            issued = time.monotonic_ns()
            try:
                raw = self.transport.query(challenge)
                received = time.monotonic_ns()
                if (
                    not isinstance(raw, dict)
                    or raw.get("schema") != "triact.rotor-raw/1"
                    or raw.get("challenge") != challenge
                    or raw.get("reader_uid") != cal.reader_uid
                    or raw.get("evidence") != cal.evidence
                    or not text_id(raw.get("boot_id"), 16)
                    or raw["boot_id"] == "0" * 16
                    or self.boot not in (None, raw["boot_id"])
                    or type(raw.get("sequence")) is not int
                    or not self.sequence < raw["sequence"] <= 0xFFFFFFFFFFFFFFFF
                    or (self.sequence and self.sequence + 1 != raw["sequence"])
                    or received - issued > MAX_RTT_NS
                ):
                    raise WitnessError(
                        "Stale response, identity mismatch, discontinuity or expired acquisition"
                    )
                self.boot = raw["boot_id"]
                self.sequence = raw["sequence"]
                if raw.get("head_uid") not in (None, cal.head_uid):
                    raise WitnessError("A different physical head was connected")
                if "error" not in raw and raw.get("head_uid") != cal.head_uid:
                    raise WitnessError("No bound head identity")
            except (OSError, ValueError, TypeError) as e:
                self.fenced = True
                raise WitnessError(str(e)) from e
            if "error" in raw:
                code = (
                    raw["error"].get("code") if isinstance(raw["error"], dict) else None
                )
                if (
                    code in ("head-changed", "head-identity", "sequence-exhausted")
                    or not code
                ):
                    self.fenced = True
                raise WitnessError(
                    "Bridge refused fresh acquisition: " + str(raw["error"])
                )
            samples = raw.get("samples")
            try:
                first, last = sample_window(samples)
            except WitnessError:
                self.fenced = True
                raise
            if (
                first <= self.last_us
                or (last - first) * 1000 > received - issued + 1_000_000
            ):
                self.fenced = True
                raise WitnessError(
                    "Device acquisition clock falls outside the fresh request"
                )
            self.last_us = last
            result = self.estimate(samples, cal)
            return dict(
                schema=self.schema,
                **cal.binding(),
                reader_boot=self.boot,
                sequence=self.sequence,
                challenge=challenge,
                service_epoch=self.service_epoch,
                host_boot_id=self.host_boot_id,
                issued_monotonic_ns=issued,
                received_monotonic_ns=received,
                valid_until_monotonic_ns=issued + TTL_NS,
                samples=samples,
                **result,
            )

    def close(self):
        with self.lock:
            self.fenced = True
            self.transport.close()


def check_envelope(
    observation,
    *,
    schema,
    challenge,
    calibration,
    service_epoch=None,
    reader_boot=None,
    after_sequence=0,
    now_ns=None,
):
    """Verify the actual samples again at use. Both expected epochs may be pinned by the caller."""
    calibration.check()
    now = time.monotonic_ns() if now_ns is None else now_ns
    o = observation
    if (
        not isinstance(o, dict)
        or o.get("schema") != schema
        or not text_id(challenge, 32)
    ):
        raise WitnessError("Malformed rotor observation")
    if any(o.get(k) != v for k, v in calibration.binding().items()):
        raise WitnessError("Rotor observation belongs to a different registered source")
    ts = [
        o.get(k)
        for k in (
            "issued_monotonic_ns",
            "received_monotonic_ns",
            "valid_until_monotonic_ns",
        )
    ]
    if (
        o.get("challenge") != challenge
        or o.get("host_boot_id") != HOST_BOOT.read_text().strip()
        or not text_id(o.get("service_epoch"), 32)
        or not text_id(o.get("reader_boot"), 16)
        or o["reader_boot"] == "0" * 16
        or (reader_boot is not None and reader_boot != o["reader_boot"])
        or (service_epoch is not None and service_epoch != o["service_epoch"])
        or type(after_sequence) is not int
        or type(o.get("sequence")) is not int
        or not 0 <= after_sequence < o["sequence"] <= 0xFFFFFFFFFFFFFFFF
        or not all(type(t) is int and t >= 0 for t in ts)
        or type(now) is not int
        or not ts[0] <= ts[1] <= now <= ts[2]
        or ts[2] - ts[0] != TTL_NS
        or ts[1] - ts[0] > MAX_RTT_NS
    ):
        raise WitnessError(
            "Rotor challenge, epoch, sequence or freshness envelope failed"
        )
    sample_window(o.get("samples"))
    if (o["samples"][-1]["at_us"] - o["samples"][0]["at_us"]) * 1000 > ts[1] - ts[
        0
    ] + 1_000_000:
        raise WitnessError("Rotor samples exceed host acquisition envelope")
    return o


def require_fresh(
    observation,
    *,
    challenge,
    calibration,
    service_epoch=None,
    reader_boot=None,
    after_sequence=0,
    now_ns=None,
):
    o = check_envelope(
        observation,
        schema=RotorReader.schema,
        challenge=challenge,
        calibration=calibration,
        service_epoch=service_epoch,
        reader_boot=reader_boot,
        after_sequence=after_sequence,
        now_ns=now_ns,
    )
    actual = measured(o["samples"], calibration)
    if (
        any(o.get(k) != v for k, v in actual.items())
        or type(o.get("phase_index")) is not int
        or type(o.get("mechanical_bin")) is not int
    ):
        raise WitnessError("Published phase disagrees with the observed die intervals")
    return o
