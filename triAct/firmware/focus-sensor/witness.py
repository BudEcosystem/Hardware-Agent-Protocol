"""Challenge-bound read-only USB observations for the independent focus reference."""

from binascii import crc_hqx
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import statistics
import struct
import threading
import time

from triAct.firmware.link import SerialPort

RESPONSE = struct.Struct("<4s8sQI16sQQ12H")
PARK_RESPONSE = struct.Struct("<4s8sQI16sQQ12H3B")
TTL_NS = 120_000_000
TRACE_NS = 25_000_000
MAX_AGE_S = 30 * 24 * 3600
FIRMWARE_PROTOCOL = "FHR1"
UID_RE = re.compile(r"[0-9a-f]{16}\Z")
NONCE_RE = re.compile(r"[0-9a-f]{32}\Z")
ADC_NAMES = ("collector", "shunt", "anode", "vsys")


class WitnessError(RuntimeError):
    pass


def canonical_hash(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def boot_id():
    # Absolute CLOCK_MONOTONIC numbers are comparable only on this boot of the acquiring Linux host.
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def utc():
    return datetime.now(timezone.utc).timestamp()


def tag(data):
    return struct.pack("<H", crc_hqx(data, 0xFFFF))


def read_channel(adc):
    """Interpret the electrical challenge before interpreting any optical contrast."""
    off, on, restore = adc
    if any(not 0 <= v <= 4095 for row in adc for v in row):
        return "adc_range"
    if any(not 1700 <= row[3] <= 2250 for row in adc):
        return "usb_supply"
    for row in (off, restore):
        if not 2420 <= row[0] <= 3100:
            return "receiver_eol_or_ambient"
        if row[1] > 65 or row[2] < 3800:
            return "emitter_off"
    if abs(off[0] - restore[0]) > 110:
        return "unstable_dark"
    mv = 3300 / 4095
    current = on[1] * mv / 27
    supply_current = (3300 - on[2] * mv) / 100
    vf = (on[2] - on[1]) * mv
    if not 9.0 <= current <= 23.0:
        return "emitter_current"
    if not 0.82 <= vf / 1000 <= 1.68:
        return "emitter_forward_voltage"
    if abs(current - supply_current) > 2.2:
        return "emitter_current_balance"
    if on[0] > (off[0] + restore[0]) * 0.5 + 110:
        return "receiver_polarity"
    return "healthy"


@dataclass(frozen=True)
class Calibration:
    uid: str
    scope_id: str
    mount_id: str
    bright_delta: float
    blocked_delta: float
    calibrated_utc: float
    expires_utc: float
    clear_record_sha256: str
    blocked_record_sha256: str

    def check(self, uid, now=None):
        now = utc() if now is None else now
        times = (
            self.calibrated_utc,
            self.expires_utc,
            self.bright_delta,
            self.blocked_delta,
        )
        if not (
            all(type(x) in (int, float) and math.isfinite(x) for x in times)
            and UID_RE.fullmatch(self.uid)
            and self.uid == uid
            and self.scope_id.strip()
            and self.mount_id.strip()
            and all(
                re.fullmatch("[0-9a-f]{64}", s)
                for s in (self.clear_record_sha256, self.blocked_record_sha256)
            )
            and self.calibrated_utc
            <= now
            <= self.expires_utc
            <= self.calibrated_utc + MAX_AGE_S
            and -100 <= self.blocked_delta <= 250
            and self.blocked_delta + 400 <= self.bright_delta <= 3200
        ):
            raise WitnessError(
                "Calibration identity, commissioned levels, or validity interval mismatch"
            )
        return self

    @property
    def revision(self):
        return canonical_hash(asdict(self))


def transport_source(fd, uid):
    """Identify the opened character device, including when the operator used a symlink."""
    try:
        if os.ttyname(fd).startswith("/dev/pts/"):
            return "fixture"
        dev = os.fstat(fd).st_rdev
        node = Path(f"/sys/dev/char/{os.major(dev)}:{os.minor(dev)}/device").resolve(
            strict=True
        )
        for path in (node, *node.parents):
            if (path / "idVendor").exists():
                values = [
                    (path / k).read_text().strip().lower()
                    for k in ("idVendor", "idProduct", "serial")
                ]
                return "hardware-usb" if values == ["2e8a", "000a", uid] else "unknown"
    except OSError:
        pass
    return "unknown"


class FocusWitness:
    """Exclusive Linux CDC session. A reset, transport failure or changed identity fences the session."""

    def __init__(self, tty, expected_uid, calibration=None, *, timeout=0.10):
        if not UID_RE.fullmatch(expected_uid):
            raise ValueError("Expected the full 16-digit lowercase board UID")
        if not 0.01 <= timeout <= 0.12:
            raise ValueError("Read timeout must be 10–120 ms")
        if calibration:
            calibration.check(expected_uid)
        self.uid = expected_uid
        self.calibration = calibration
        self.tty = tty
        self.serial = SerialPort(tty, timeout=timeout)
        self.transport_source = transport_source(self.serial.fd, expected_uid)
        self.lock = threading.RLock()
        self.host_boot = boot_id()
        self.reader_epoch = secrets.token_hex(16)
        self.device_boot = None
        self.sequence = 0
        self.end_us = 0
        self.last = None
        self.fenced = False
        self.last_health = "unobserved"

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        with self.lock:
            self.fenced = True
            self.serial.close()

    def sample(self, challenge=None, *, park=False):
        challenge = secrets.token_hex(16) if challenge is None else challenge
        if not isinstance(challenge, str) or not NONCE_RE.fullmatch(challenge):
            raise ValueError(
                "A fresh 128-bit lowercase hexadecimal challenge is required"
            )
        with self.lock:
            if self.fenced:
                raise WitnessError(
                    "Session is fenced; reopen and establish fresh ownership"
                )
            if self.calibration:
                self.calibration.check(self.uid)
            nonce = bytes.fromhex(challenge)
            body = (b"FPQ1" if park else b"FHQ1") + nonce
            layout = PARK_RESPONSE if park else RESPONSE
            issued = time.monotonic_ns()

            def match(frame):
                if bytes(frame[-2:]) != tag(frame[:-2]):
                    raise ValueError("Damaged measurement")
                fields = layout.unpack(frame[:-2])
                if fields[4] != nonce:
                    return None
                return fields

            try:
                _, uid, boot, seq, _, start, end, *adc = self.serial.frame(
                    body + tag(body),
                    b"FPR1" if park else b"FHR1",
                    layout.size + 2,
                    match,
                )
                received = time.monotonic_ns()
                if received - issued > TTL_NS:
                    raise WitnessError("Returned observation expired")
                if (
                    uid.hex() != self.uid
                    or not boot
                    or self.device_boot not in (None, boot)
                ):
                    raise WitnessError("Wrong board or sensor boot changed")
                if (
                    not self.sequence < seq <= 0xFFFFFFFF
                    or (self.sequence and seq != self.sequence + 1)
                    or start <= self.end_us
                    or not 800 <= end - start <= TRACE_NS // 1000
                ):
                    raise WitnessError("Sequence or acquisition-clock discontinuity")
                if (end - start) * 1000 > received - issued + 1_000_000:
                    raise WitnessError(
                        "Acquisition duration exceeds the request envelope"
                    )
            except (OSError, TimeoutError, WitnessError) as exc:
                self.fenced = True
                self.last = None
                self.last_health = "disconnected_or_fenced"
                self.serial.close()
                raise WitnessError(f"Sensor session lost: {exc}") from exc
            self.device_boot = boot
            self.sequence = seq
            self.end_us = end
            rows = [list(adc[i : i + 4]) for i in range(0, 12, 4)]
            health = read_channel(rows)
            delta = (rows[0][0] + rows[2][0]) / 2 - rows[1][0]
            c = self.calibration
            shadow = None
            if health == "healthy" and c:
                fraction = (c.bright_delta - delta) / (c.bright_delta - c.blocked_delta)
                if not -0.18 <= fraction <= 1.18:
                    health = "outside_commissioned_levels"
                else:
                    shadow = min(1.0, max(0.0, fraction))
            state = (
                "invalid"
                if health != "healthy"
                else (
                    "uncalibrated"
                    if shadow is None
                    else "blocked"
                    if shadow >= 0.90
                    else "clear"
                    if shadow <= 0.10
                    else "edge"
                )
            )
            obs = dict(
                uid=self.uid,
                boot=f"{boot:016x}",
                sequence=seq,
                challenge=challenge,
                reader_epoch=self.reader_epoch,
                host_boot_id=self.host_boot,
                issued_monotonic_ns=issued,
                received_monotonic_ns=received,
                valid_until_monotonic_ns=issued + TTL_NS,
                device_start_us=start,
                device_end_us=end,
                health=health,
                state=state,
                normalized_shadow=shadow,
                contrast_counts=delta,
                sample_phases=rows,
                scope_id=c.scope_id if c else "",
                mount_id=c.mount_id if c else "",
                calibration_id=c.revision if c else "",
            )
            if park:
                contacts = adc[12:]
                obs["contact_phases"] = list(contacts)
                obs["park_state"] = {(0, 1, 0): "outside", (0, 2, 0): "inside"}.get(
                    tuple(contacts), "invalid"
                )
            self.last = obs
            self.last_health = health
            return obs


def consume(
    observation,
    *,
    challenge,
    uid,
    boot,
    reader_epoch,
    calibration_id,
    after_sequence=0,
    now_ns=None,
    host_boot=None,
):
    """Check at point of use, including BHMS idempotency replays. Same-host Linux monotonic domain."""
    now_ns = time.monotonic_ns() if now_ns is None else now_ns
    host_boot = boot_id() if host_boot is None else host_boot
    o = observation
    if not (
        o["challenge"] == challenge
        and o["uid"] == uid
        and o["boot"] == boot
        and o["reader_epoch"] == reader_epoch
        and o["calibration_id"] == calibration_id
        and calibration_id
        and o["host_boot_id"] == host_boot
        and o["sequence"] > after_sequence
        and o["health"] == "healthy"
        and o["state"] in ("blocked", "clear", "edge")
        and o["normalized_shadow"] is not None
        and 0 <= o["normalized_shadow"] <= 1
        and o["issued_monotonic_ns"]
        <= o["received_monotonic_ns"]
        <= now_ns
        <= o["valid_until_monotonic_ns"]
        and o["valid_until_monotonic_ns"] - o["issued_monotonic_ns"] == TTL_NS
    ):
        raise WitnessError(
            "Observation is stale, replayed, invalid or bound to a different configuration"
        )
    return o


def record(reader, state, scope_id, mount_id):
    if (
        state not in ("clear", "blocked")
        or not scope_id.strip()
        or not mount_id.strip()
    ):
        raise ValueError(
            "Supply the witnessed state, scope identity and mount revision"
        )
    frames = [reader.sample() for _ in range(9)]
    if any(o["health"] != "healthy" for o in frames):
        raise WitnessError("Unhealthy sensor during registration")
    if (
        max(o["contrast_counts"] for o in frames)
        - min(o["contrast_counts"] for o in frames)
        > 100
    ):
        raise WitnessError("Unstable optical reference")
    return dict(
        schema="triact.focus-level/1",
        state=state,
        uid=reader.uid,
        scope_id=scope_id,
        mount_id=mount_id,
        acquired_utc=utc(),
        samples=frames,
    )


def commission(clear, dark, valid_hours=24.0):
    if not 0 < valid_hours <= 24 * 30:
        raise ValueError("Calibration validity must be in (0, 720] hours")
    now = utc()
    for r, label in [(clear, "clear"), (dark, "blocked")]:
        if (
            r.get("schema") != "triact.focus-level/1"
            or r["state"] != label
            or not 0 <= now - r["acquired_utc"] <= 900
        ):
            raise WitnessError(
                "Use fresh clear and blocked records acquired within 15 minutes"
            )
        samples = r["samples"]
        if (
            len(samples) != 9
            or len({o["reader_epoch"] for o in samples}) != 1
            or len({o["boot"] for o in samples}) != 1
        ):
            raise WitnessError("Registration is missing one acquisition session")
        seq = 0
        values = []
        for o in samples:
            rows = o["sample_phases"]
            delta = (rows[0][0] + rows[2][0]) / 2 - rows[1][0]
            if (
                o["uid"] != r["uid"]
                or o["sequence"] <= seq
                or o["health"] != "healthy"
                or read_channel(rows) != "healthy"
                or o["contrast_counts"] != delta
            ):
                raise WitnessError("Invalid registration evidence")
            seq = o["sequence"]
            values.append(delta)
        if max(values) - min(values) > 100:
            raise WitnessError("Unstable registration")
    if (
        any(clear[k] != dark[k] for k in ("uid", "scope_id", "mount_id"))
        or clear["samples"][0]["boot"] != dark["samples"][0]["boot"]
    ):
        raise WitnessError(
            "Clear and blocked captures refer to different hardware or installations"
        )

    def med(r):
        return statistics.median(o["contrast_counts"] for o in r["samples"])

    return Calibration(
        clear["uid"],
        clear["scope_id"],
        clear["mount_id"],
        med(clear),
        med(dark),
        now,
        now + valid_hours * 3600,
        canonical_hash(clear),
        canonical_hash(dark),
    ).check(clear["uid"])
