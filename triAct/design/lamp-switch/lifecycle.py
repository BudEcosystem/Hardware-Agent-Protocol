"""Optional external rocker operation against a leased adapter. All thresholds are commissioned."""

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import math
import json
from pathlib import Path
import secrets
import sqlite3

import numpy as np
from PIL import Image


@dataclass(frozen=True)
class Profile:
    mount: str
    controller: str
    camera: str
    optics: str
    evidence: str
    sample_age_s: float = 0.45
    settle_s: float = 1.25
    near_counts: tuple = (650, 3200)
    far_counts: tuple = (12, 370)
    park_counts: tuple = (650, 3400)
    on_p50: tuple = (0.21, 0.73)
    on_qrange: tuple = (0.06, 0.60)
    off_p95_max: float = 0.04
    off_p50_min: float = 0.001
    off_noise_min_dn: float = 2.0
    width: int = 192
    height: int = 128
    bit_depth: int = 12
    exposure_us: int = 4000
    gain: float = 1.0


def validate_profile(p):
    if not all(
        isinstance(x, str) and x.strip()
        for x in (p.mount, p.controller, p.camera, p.optics, p.evidence)
    ):
        raise ValueError("missing commissioned identity")
    if not (
        0 < p.sample_age_s <= 2
        and 0 < p.settle_s <= 60
        and 0 < p.off_p50_min < p.off_p95_max < p.on_p50[0] < p.on_p50[1] < 1
        and p.off_noise_min_dn > 0
        and 0 < p.on_qrange[0] < p.on_qrange[1] <= 1
    ):
        raise ValueError("invalid optical or timing bounds")
    if not (
        0
        <= p.far_counts[0]
        < p.far_counts[1]
        < p.near_counts[0]
        < p.near_counts[1]
        < 4095
        and 0 < p.park_counts[0] < p.park_counts[1] < 4095
        and p.bit_depth in (10, 12, 14, 16)
        and p.width >= 32
        and p.height >= 32
        and p.exposure_us > 0
        and np.isfinite(p.gain)
        and p.gain > 0
    ):
        raise ValueError("invalid acquisition or rocker thresholds")


class Journal:
    """At-most-one actuator intent per user key, even across process loss."""

    def __init__(self, path):
        self.path = Path(path)
        with closing(sqlite3.connect(self.path)) as d:
            d.execute(
                "CREATE TABLE IF NOT EXISTS intent (k TEXT PRIMARY KEY, desired TEXT, phase TEXT)"
            )
            d.commit()

    def reserve(self, key, desired):
        with closing(sqlite3.connect(self.path)) as d:
            d.execute("BEGIN IMMEDIATE")
            result = d.execute(
                "SELECT desired,phase FROM intent WHERE k=?", (key,)
            ).fetchone()
            if result and result[0] != desired:
                raise ValueError("key belongs to the opposite desired state")
            if not result:
                d.execute(
                    "INSERT INTO intent VALUES(?,?,?)", (key, desired, "observing")
                )
            d.commit()
            return result[1] if result else None

    def phase(self, key, phase):
        with closing(sqlite3.connect(self.path)) as d:
            d.execute("UPDATE intent SET phase=? WHERE k=?", (phase, key))
            d.commit()


def classify(frame, raw, p):
    if not (
        isinstance(frame, bytes) and sha256(frame).hexdigest() == raw["frame_sha256"]
    ):
        raise ValueError("camera byte digest mismatch")
    with Image.open(BytesIO(frame)) as im:
        if (
            im.format != "PNG"
            or im.mode not in ("I;16", "I;16L", "I")
            or im.size != (p.width, p.height)
        ):
            raise ValueError("unrecognized raw sensor format")
        arr = np.array(im)
    maximum = 2**p.bit_depth - 1
    if arr.ndim != 2 or arr.min() < 0 or arr.max() > maximum:
        raise ValueError("invalid native range")
    q10, q50, q90, q95 = np.quantile(arr / maximum, [0.1, 0.5, 0.9, 0.95])
    contrast = float(q90 - q10)
    if (
        q95 <= p.off_p95_max
        and q50 >= p.off_p50_min
        and contrast * maximum >= p.off_noise_min_dn
    ):
        emission = "dark"
    elif (
        p.on_p50[0] <= q50 <= p.on_p50[1]
        and p.on_qrange[0] <= contrast <= p.on_qrange[1]
        and np.mean(arr >= maximum) < 0.01
    ):
        emission = "lit"
    else:
        emission = "indeterminate"
    return emission, dict(median=float(q50), p95=float(q95), q90_q10=contrast)


def _between(x, bounds):
    return bounds[0] <= x <= bounds[1]


def witness(io, p, continuity, after):
    challenge = secrets.token_hex(16)
    sent = io.clock()
    a, frame = io.observe(challenge)
    end = io.clock()
    expected = dict(
        nonce=challenge,
        mount=p.mount,
        controller=p.controller,
        camera=p.camera,
        optics=p.optics,
        evidence=p.evidence,
        exposure_us=p.exposure_us,
        gain=p.gain,
        bit_depth=p.bit_depth,
    )
    if (
        any(a.get(k) != v for k, v in expected.items())
        or not a.get("path_registered")
        or not a.get("brightness_registered")
    ):
        raise ValueError("observation identity or commissioned acquisition changed")
    for field in ("sensor_t", "frame_t"):
        t = a[field]
        if (
            not math.isfinite(t)
            or not max(sent, after) <= t <= end
            or end - t > p.sample_age_s
        ):
            raise ValueError("observation predates request or has expired")
    if end - sent > p.sample_age_s:
        raise ValueError("slow acquisition")
    ids = (a.get("sensor_boot"), a.get("camera_boot"), a.get("host_boot"))
    seq = (a.get("sensor_seq"), a.get("frame_seq"))
    if not all(isinstance(i, str) and i for i in ids) or not all(
        isinstance(i, int) and i >= 0 for i in seq
    ):
        raise ValueError("missing source epoch or counter")
    if continuity and (
        continuity["ids"] != ids or any(b <= c for c, b in zip(continuity["seq"], seq))
    ):
        raise ValueError("source reboot or repeated sample")
    continuity.update(ids=ids, seq=seq)
    channels = []
    for k in ("left", "right", "park"):
        off, on, emitter_ok = a[k]
        if not emitter_ok or not (0 <= off <= 1500 and off < on < 4050):
            raise ValueError("reader continuity or saturation")
        channels.append(on - off)
    left, right, park = channels
    rocker = "indeterminate"
    if _between(left, p.near_counts) and _between(right, p.far_counts):
        rocker = "off"
    if _between(right, p.near_counts) and _between(left, p.far_counts):
        rocker = "on"
    light, pixels = classify(frame, a, p)
    if not isinstance(a.get("rail_mv"), int) or a["rail_mv"] < 0:
        raise ValueError("invalid rail reading")
    return dict(
        rocker_state=rocker,
        emission_state=light,
        parked=_between(park, p.park_counts),
        motor_power="off" if a["rail_mv"] < 300 else "energized",
        rail_mv=a["rail_mv"],
        raw_deltas=channels,
        nonce=challenge,
        source_epoch=list(ids),
        sequence=list(seq),
        frame_sha256=a["frame_sha256"],
        relative_frame=a.get("relative_frame"),
        acquired_s=[a["sensor_t"], a["frame_t"]],
        pixels=pixels,
        evidence=p.evidence,
    )


def set_lamp_power(desired, *, key, io, profile):
    """io supplies exclusive leases, observe, press_once, park_once, cut, clock, wait and journal.
    The endpoint must independently time-limit pulse and rail; reconnect/retry requires reconciliation.
    """
    if (
        desired not in ("on", "off")
        or not isinstance(key, str)
        or not 1 <= len(key) <= 128
    ):
        raise ValueError("invalid desired state or operation key")
    validate_profile(profile)
    obs = []
    continuity = {}
    last = None
    result = dict(
        requested=desired,
        key=key,
        status="refused",
        reason="",
        rocker_state="unknown",
        emission_state="unknown",
        parked=None,
        motor_power="unknown",
        capture_permitted=False,
        pressed=False,
        observations=obs,
        evidence=profile.evidence,
    )
    desired_light = "lit" if desired == "on" else "dark"

    def read(after):
        nonlocal last
        last = witness(io, profile, continuity, after)
        obs.append(last)
        for k in ("rocker_state", "emission_state", "parked", "motor_power"):
            result[k] = last[k]
        return last

    try:
        with io.lease(
            (
                "external-rocker",
                "lamp",
                "AX06",
                "AX08",
                "camera",
                "registered-reference",
            )
        ):
            journal_key = json.dumps(
                [
                    profile.mount,
                    profile.controller,
                    profile.camera,
                    profile.optics,
                    key,
                ],
                separators=(",", ":"),
            )
            prior = io.journal.reserve(journal_key, desired)
            baseline = read(io.clock())
            if (
                not baseline["parked"]
                or baseline["motor_power"] != "off"
                or baseline["rocker_state"] == "indeterminate"
            ):
                raise ValueError(
                    "initial mechanism or independent rocker reading unqualified"
                )
            need_press = baseline["rocker_state"] != desired
            if need_press:
                if prior is not None:
                    raise ValueError(
                        "prior intent exists; reconciled rocker differs; replay suppressed"
                    )
                initial_light = "lit" if baseline["rocker_state"] == "on" else "dark"
                # Turning OFF remains available even if the selected lamp is burned out.
                if desired == "on" and baseline["emission_state"] != initial_light:
                    raise ValueError("initial dark baseline is inconsistent")
                io.journal.phase(journal_key, "actuation_pending")
                result["pressed"] = True
                result.update(
                    rocker_state="unknown",
                    emission_state="unknown",
                    parked=None,
                    motor_power="unknown",
                )
                try:
                    try:
                        io.press_once(
                            47.0 if desired == "on" else -47.0, limit_ms=420, key=key
                        )
                    finally:
                        try:
                            io.park_once(limit_ms=400, key=key)
                        finally:
                            io.cut()
                except (OSError, RuntimeError, TimeoutError) as exc:
                    try:
                        read(io.clock())
                    except (ValueError, RuntimeError, OSError, KeyError, TypeError):
                        pass
                    raise RuntimeError(
                        "actuation acknowledgement failed; last independent evidence recorded: "
                        + str(exc)
                    ) from exc
            # Always re-observe. Cached success is never a power or camera permissive.
            after = io.clock()
            deadline = after + profile.settle_s
            matching = 0
            while io.clock() < deadline:
                io.wait(0.075)
                row = read(after)
                if row["motor_power"] != "off" or not row["parked"]:
                    raise ValueError("return clearance or motor cutoff not witnessed")
                if row["rocker_state"] != desired:
                    raise ValueError("released factory detent disagrees with request")
                matching = matching + 1 if row["emission_state"] == desired_light else 0
                if matching == 2:
                    result.update(
                        status="verified",
                        capture_permitted=desired == "on",
                        reason="two fresh post-release optical observations agree",
                        observed_at_s=max(row["acquired_s"]),
                        valid_until_s=min(row["acquired_s"]) + profile.sample_age_s,
                        binding=dict(
                            mount=profile.mount,
                            camera=profile.camera,
                            optics=profile.optics,
                            source_epoch=row["source_epoch"],
                        ),
                    )
                    io.journal.phase(journal_key, "verified")
                    return result
            raise ValueError(
                "source emission did not settle inside the registered window"
            )
    except (
        ValueError,
        RuntimeError,
        TimeoutError,
        OSError,
        KeyError,
        TypeError,
    ) as exc:
        result["reason"] = str(exc)
        if result["pressed"]:
            result["status"] = "unverified"
        return result
