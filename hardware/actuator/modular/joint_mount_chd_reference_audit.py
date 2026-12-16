"""Independent wire decoding and receipt checks for a simulated CHD reference stream."""

import math
import struct
from hashlib import sha256

import numpy as np
from joint_mount_chd_reference_bus import ReferenceBus, Timing
from joint_mount_chd_reference_trial import FILE, frozen
from joint_mount_chd_strip_audit import read, digest

PIN = "7dcf67e955bc53079493582832a1edd7300bba7e2732a6455f5df31e0e711706"


def enrollment():
    data = read(FILE)
    assert (
        digest(FILE) == PIN
        and {k: v for k, v in data.items() if k != "time"} == frozen()
    )
    return FILE, PIN


def rate_enrollment(name=None):
    if name and name.startswith("indexed-offset-"):
        from joint_mount_chd_fractional_grid import FILE as path, frozen as expected

        pin = "54d81350b89387dcd273f497c3d1e2c8aa9193d11c81c9ef186911d48166b558"
        assert digest(path) == pin
        assert {k:v for k,v in read(path).items() if k!="time"} == expected()
        return path, pin
    if name and name.startswith("offset-"):
        from joint_mount_chd_fractional_trial import FILE as path, frozen as expected

        pin = "234c2d69f1406342dc7b717c8a3354aaf9b51dbfc027613d155f0b8ed338bb9d"
        assert digest(path) == pin
        assert {k:v for k,v in read(path).items() if k!="time"} == expected()
        return path, pin
    if name and name.startswith("native-rate"):
        from joint_mount_chd_native_rate_trial import MANIFEST, frozen as expected

        pin = "4366ffd545fbfae87f17663acc0c33411b4aa5c22d4658331bf4c9f4c48b76f4"
        assert digest(MANIFEST) == pin
        assert {k:v for k,v in read(MANIFEST).items() if k != "time"} == expected()
        return MANIFEST, pin
    from joint_mount_chd_rate_transfer import MANIFEST, frozen as expected

    pin = "a2205c9dcfbee4ed66f677f14c7c958f3469a1e8e3ac1f06e1074eac3c29b54a"
    assert digest(MANIFEST) == pin
    assert {k: v for k, v in read(MANIFEST).items() if k != "time"} == expected()
    return MANIFEST, pin


def transport(folder):
    path, pin = rate_enrollment(folder.name) if folder.name.startswith(("rate100-", "rate250-", "native-rate", "offset-", "indexed-offset-")) else enrollment()
    report = read(folder / "reference-transport.json")
    task = folder.name
    if task.startswith("grid-seat-"):
        from joint_mount_chd_seat_trial import CASES, MANIFEST, design

        pin = "7328a3ec24226d7da6af958438bc0f53bea08babfab12cfc16268c4e66746077"
        assert digest(MANIFEST) == pin
        assert {k: v for k, v in read(MANIFEST).items() if k != "time"} == design()
        task = CASES[task]
    assert report["enrollment"] == pin and report["timing"] == read(path)["cases"][task]["timing"]
    return ReferenceBus(Timing(**report["timing"])), report["segments"]


def independent_segment(initial, target, travel, steps, dt, cfg):
    """Scalar encoder, asynchronous receipt selection and load-side reference."""
    n = len(initial)
    period = 1000000 // cfg.rate_hz
    if 2 * n * 160 * 1e6 / cfg.bitrate > period:
        raise ValueError("insufficient bus period")
    lead = 2 if cfg.mode == "buffered" else 0
    interval = round(1e6 * dt)
    count = ((steps - 1) * interval + cfg.clock_skew_us) // period + 3
    wire = bytearray()
    for seq in range(count):
        u = min(1.0, seq * period / (1e6 * travel))
        for j in range(n):
            delta = target[j] - initial[j]
            # Quintic Bernstein interpolation basis for stationary end knots.
            p = initial[j] + delta * (
                10 * (1 - u) ** 2 * u**3 + 5 * (1 - u) * u**4 + u**5
            )
            v = delta * (30 / travel) * u * u * (1 - u) ** 2
            a = delta * (60 / travel**2) * (u - 3 * u * u + 2 * u**3)
            wire.extend(
                struct.pack(
                    "<Hhhh", seq, round(p / 0.0025), round(v / 0.001), round(a / 0.01)
                )
            )

    def one(k, j):
        seq, p, v, a = struct.unpack_from("<Hhhh", wire, 8 * (n * k + j))
        assert seq == k
        return np.array([p * 0.0025, v * 0.001, a * 0.01])

    rows = []
    for i in range(steps):
        t = i * interval
        cols = []
        for j in range(n):
            serial = (2 * j + 1) * 160 * 1000000 // cfg.bitrate
            if not lead:
                k = (t - serial - cfg.host_us) // period
                value = one(k, j) if k >= 0 else [initial[j], 0, 0]
            else:
                local = max(0, t + (-1 if j % 2 == 0 else 1) * cfg.clock_skew_us)
                k, part = divmod(local, period)
                end = k + bool(part)
                if (end - lead) * period + cfg.host_us + serial > t:
                    raise ValueError("missing interpolation knot")
                value = one(k, j) + (one(end, j) - one(k, j)) * part / period
            cols.append(value)
        rows.append(np.array(cols).T)
    return np.radians(rows), sha256(wire).hexdigest()
