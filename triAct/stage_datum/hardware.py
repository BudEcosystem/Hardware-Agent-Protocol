"""One enrolled hardware camera held exclusively for the lifetime of its stage-reader service."""

from contextlib import closing
import fcntl
import json
import math
import os
from pathlib import Path
import time
from zipfile import ZipFile

import numpy as np
from triAct.distal_reader.uvc import usb_identity, match_identity, helper_call
from .transport import capture_setup, parse_burst
from .reader import sha, canonical, validate
from .vision import decode


class Hardware:
    source = "hardware"

    def __init__(self, p, helper):
        validate(p)
        if p["source"] != "hardware":
            raise ValueError("A physical reader requires a physical registration.")
        self.profile = p
        self.camera = c = p["camera"]
        self.controls = capture_setup(p)
        self.helper = Path(helper).resolve(strict=True)
        self.fd = os.open(c["path"], os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            self.connected = usb_identity(self.fd)
            match_identity(self.connected, c["identity"])
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def capture(self, issued):
        if self.fd is None or self.connected != usb_identity(self.fd):
            raise ValueError("Enrolled stage camera disconnected.")
        c = self.camera
        args = [
            "capture",
            str(c["settle_ms"]),
            str(c["pipeline_ms"]),
            str(c["cadence_tolerance_us"]),
            *(f"{key}={val}" for key, val in self.controls.items()),
        ]
        data, digest = helper_call(self.helper, self.fd, args, c["helper_sha256"], 4.6)
        if self.connected != usb_identity(self.fd):
            raise ValueError("Stage camera changed during capture.")
        frames, mode, buffers = parse_burst(
            data, issued, time.monotonic_ns(), c, self.controls, "linux-v4l2"
        )
        return frames, dict(
            connection=self.connected, helper_sha256=digest, mode=mode, buffers=buffers
        )


def record(p, helper, out, point, direction, gauge):
    if direction not in (-1, 1) or not gauge or not all(map(math.isfinite, point)):
        raise ValueError("An independently gauged XY and approach are required.")
    with closing(Hardware(p, helper)) as camera:
        frames, meta = camera.capture(time.monotonic_ns())
    for b in frames:
        decode(b, p)
    with ZipFile(out, "x") as z:
        z.writestr(
            "gauge.json",
            canonical(
                dict(
                    source="hardware",
                    profile_sha256=sha(canonical(p)),
                    xy=point,
                    direction=direction,
                    gauge=gauge,
                    transport=meta,
                )
            ),
        )
        for n, b in zip(("first.jpg", "second.jpg"), frames):
            z.writestr(n, b)


def qualify(p, records):
    validate(p)
    if p["source"] != "hardware":
        raise ValueError("Physical qualification needs hardware records.")
    q = p["survey"]
    if not all(
        isinstance(q[k], str) and q[k].strip()
        for k in (
            "gauge_id",
            "survey_id",
            "conditions",
            "datum_attachment",
            "residual_budget_basis",
        )
    ):
        raise ValueError(
            "Survey needs an identified independent gauge, physical datums and conditions."
        )
    budget = [
        q[k] for k in ("gauge_error_mm", "between_points_mm", "installation_drift_mm")
    ]
    if any(
        type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in budget
    ):
        raise ValueError("Supply positive physical error allowances.")
    start = sha(canonical(p))
    rows = []
    seen = set()
    samples = []
    for path in sorted(Path(records).glob("*.zip")):
        with ZipFile(path) as z:
            r = json.loads(z.read("gauge.json"))
            if (
                r["source"] != "hardware"
                or r["gauge"] != q["gauge_id"]
                or r["profile_sha256"] != start
                or r["direction"] not in (-1, 1)
            ):
                raise ValueError(
                    "Qualification record has a different survey or instrument."
                )
            meta = r["transport"]
            match_identity(meta["connection"], p["camera"]["identity"])
            if meta["helper_sha256"] != p["camera"]["helper_sha256"]:
                raise ValueError("Capture binary differs from registration.")
            obs = []
            for i, n in enumerate(("first.jpg", "second.jpg")):
                b = z.read(n)
                digest = sha(b)
                if digest in seen or digest != meta["buffers"][i]["jpeg_sha256"]:
                    raise ValueError("Repeated or altered survey exposure.")
                seen.add(digest)
                m = decode(b, p)
                obs.append(np.array([m["x_mm"], m["y_mm"]]))
            if np.linalg.norm(obs[0] - obs[1]) > p["repeat_mm"]:
                raise ValueError("Unstable survey position.")
            err = max(float(np.linalg.norm(o - r["xy"])) for o in obs)
            if not math.isfinite(err):
                raise ValueError("Invalid physical gauge comparison.")
            rows.append(
                dict(
                    xy=r["xy"],
                    direction=r["direction"],
                    max_error_mm=err,
                    archive_sha256=sha(path.read_bytes()),
                )
            )
            samples.append((np.array(r["xy"]), r["direction"]))
    axes = [np.linspace(a, b, 5) for a, b in p["survey"]["grid_bounds_mm"]]
    tolerance = q["grid_tolerance_mm"]
    if not 0 < tolerance < min(np.diff(axes, axis=1).flatten()) / 3:
        raise ValueError("Invalid qualification grid tolerance.")
    for dim, (lo, hi) in enumerate(q["grid_bounds_mm"]):
        if (
            lo > p["read_bounds_mm"][dim][0] + p["radial_bound_mm"]
            or hi < p["read_bounds_mm"][dim][1] - p["radial_bound_mm"]
        ):
            raise ValueError("Gauged rectangle does not cover the reading domain.")
    for x in axes[0]:
        for y in axes[1]:
            for d in (-1, 1):
                if not any(
                    s == d and np.linalg.norm(a - [x, y]) <= tolerance
                    for a, s in samples
                ):
                    raise ValueError(
                        "Missing an independent grid position or opposite approach."
                    )
    worst = max(row["max_error_mm"] for row in rows)
    if worst + sum(budget) > p["radial_bound_mm"]:
        raise ValueError(
            "Measured residual and physical allowances exceed registered radial error."
        )
    return {
        "schema": "triact.stage-survey/1",
        "input_sha256": start,
        "max_residual_mm": worst,
        "radial_bound_mm": p["radial_bound_mm"],
        "rows": rows,
    }


def commissioned_camera(p, helper, records, expected_sha256):
    receipt = qualify(p, records)
    digest = sha(canonical(receipt))
    if digest != expected_sha256:
        raise ValueError(
            "Commissioning receipt differs from independently pinned digest."
        )
    camera = Hardware({**p, "qualification_sha256": digest}, helper)
    camera.qualification_sha256 = digest
    return camera
