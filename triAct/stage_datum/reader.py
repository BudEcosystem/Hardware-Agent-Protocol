"""Read-only, one-camera XY service; durable original exposures and challenge consumption."""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import tempfile
import threading
import time
from zipfile import ZipFile

import numpy as np
from .vision import decode


def canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def validate(p):
    canonical(p)
    if p["schema"] != "triact.stage-datum/1" or p["source"] not in (
        "fixture",
        "hardware",
    ):
        raise ValueError("Unrecognized stage camera registration.")
    for key in ("reader_uid", "mount_id"):
        if not isinstance(p[key], str) or not p[key].strip():
            raise ValueError("Missing reader or attachment identity.")
    if len(p["fixed_mm"]) < 4 or len(p["carriage_mm"]) < 2:
        raise ValueError(
            "Stage must carry two distinct tags with four independently fixed references."
        )
    ids = [*p["fixed_mm"], *p["carriage_mm"]]
    if len(set(ids)) != len(ids) or any(
        not i.isdigit() or not 0 <= int(i) < 100 or str(int(i)) != i for i in ids
    ):
        raise ValueError("Stage/reference tag assignments overlap or are invalid.")
    if set(p["fixed_pixel_centers"]) != set(p["fixed_mm"]):
        raise ValueError("Missing camera placement registration.")
    for xy in [
        *p["fixed_mm"].values(),
        *p["carriage_mm"].values(),
        *p["fixed_pixel_centers"].values(),
    ]:
        if np.shape(xy) != (2,) or not np.isfinite(xy).all():
            raise ValueError("Invalid surveyed marker coordinates.")
    if (
        any(type(v) is not int or not 64 <= v <= 8192 for v in p["shape"])
        or len(p["shape"]) != 2
    ):
        raise ValueError("Invalid camera image shape.")
    K = np.array(p["intrinsic"])
    if (
        K.shape != (3, 3)
        or K[0, 0] <= 0
        or K[1, 1] <= 0
        or not np.allclose(K[2], [0, 0, 1])
        or len(p["distortion"]) not in (4, 5, 8)
    ):
        raise ValueError("Invalid calibrated lens.")
    if len(p["read_bounds_mm"]) != 2 or any(
        len(r) != 2 or r[0] >= r[1] for r in p["read_bounds_mm"]
    ):
        raise ValueError("Missing finite surveyed XY range.")
    for k in (
        "min_side_px",
        "side_mm",
        "max_fit_mm",
        "max_holdout_mm",
        "max_yaw_deg",
        "camera_drift_px",
        "radial_bound_mm",
        "repeat_mm",
    ):
        if type(p[k]) not in (int, float) or p[k] <= 0:
            raise ValueError("Missing optical repeatability and error qualification.")
    if p["repeat_mm"] > 2 * p["radial_bound_mm"]:
        raise ValueError("Frame-pair tolerance exceeds the registration budget.")


class Reader:
    def __init__(self, acquisition, directory):
        self.p = json.loads(canonical(acquisition.profile))
        validate(self.p)
        self.source = acquisition.source
        if self.source != self.p["source"]:
            raise ValueError("Camera backend and calibration source differ.")
        if self.source == "hardware" and (
            not re.fullmatch(
                "[0-9a-f]{64}", str(self.p.get("qualification_sha256", ""))
            )
            or self.p["qualification_sha256"]
            != getattr(acquisition, "qualification_sha256", None)
        ):
            raise ValueError(
                "Physical camera lacks a verified, pinned independent-gauge qualification."
            )
        self.acquisition = acquisition
        self.uid = self.p["reader_uid"]
        self.calibration_id = sha(canonical(self.p))
        self.epoch = secrets.token_hex(16)
        self.boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        self.root = Path(directory)
        self.samples = self.root / "samples"
        self.samples.mkdir(exist_ok=True, parents=True)
        self.sequence = 0
        self.lock = threading.Lock()
        self.db = self.root / "stage-datum.sqlite3"
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS challenges(nonce TEXT PRIMARY KEY)")
            db.execute("CREATE TABLE IF NOT EXISTS frames(digest TEXT PRIMARY KEY)")

    def claim(self, table, rows):
        try:
            with closing(sqlite3.connect(self.db)) as db, db:
                db.executemany(f"INSERT INTO {table} VALUES (?)", [(r,) for r in rows])
        except sqlite3.IntegrityError as exc:
            raise ValueError("Repeated camera exposure or stage challenge.") from exc

    def measure(self, challenge):
        if not isinstance(challenge, str) or not re.fullmatch(
            "[0-9a-f]{32}", challenge
        ):
            raise ValueError("Send a fresh 128-bit lowercase hexadecimal challenge.")
        with self.lock:
            self.claim("challenges", [challenge])
            issued = time.monotonic_ns()
            frames, transport = self.acquisition.capture(issued)
            received = time.monotonic_ns()
            if len(frames) != 2 or len(transport["buffers"]) != 2:
                raise ValueError("The observation requires two native exposures.")
            hashes = [sha(b) for b in frames]
            stamps = [r["timestamp_ns"] for r in transport["buffers"]]
            if not (issued <= stamps[0] < stamps[1] <= received) or hashes != [
                r["jpeg_sha256"] for r in transport["buffers"]
            ]:
                raise ValueError(
                    "Exposure timing or bytes disagree with the acquisition."
                )
            self.claim("frames", hashes)
            measurements = [decode(b, self.p) for b in frames]
            xy = np.array([[m["x_mm"], m["y_mm"]] for m in measurements])
            drift = float(np.linalg.norm(xy[1] - xy[0]))
            if drift > self.p["repeat_mm"]:
                raise ValueError("Two independent XY measurements disagree.")
            self.sequence += 1
            h, w = self.p["shape"]
            exposures = [
                dict(file=n, sha256=d, width=w, height=h)
                for n, d in zip(("first.jpg", "second.jpg"), hashes)
            ]
            result = dict(
                source=self.source,
                reader_uid=self.uid,
                mount_id=self.p["mount_id"],
                calibration_id=self.calibration_id,
                challenge=challenge,
                service_epoch=self.epoch,
                sequence=self.sequence,
                host_boot_id=self.boot,
                started_monotonic_ns=issued,
                finished_monotonic_ns=received,
                x_mm=float(xy[1, 0]),
                y_mm=float(xy[1, 1]),
                uncertainty_mm=self.p["radial_bound_mm"],
                exposures=exposures,
            )
            with tempfile.NamedTemporaryFile(dir=self.samples, delete=False) as t:
                path = Path(t.name)
                try:
                    with ZipFile(t, "w") as z:
                        z.writestr(
                            "measurement.json",
                            canonical(
                                {
                                    **result,
                                    "registration": self.p,
                                    "transport": transport,
                                    "measurements": measurements,
                                    "pair_separation_mm": drift,
                                }
                            ),
                        )
                        for entry, b in zip(exposures, frames):
                            z.writestr(entry["file"], b)
                    t.flush()
                    os.fsync(t.fileno())
                    t.seek(0)
                    digest = sha(t.read())
                    os.replace(path, self.samples / (digest + ".zip"))
                    fd = os.open(self.samples, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                finally:
                    path.unlink(missing_ok=True)
            return {**result, "sample_sha256": digest}
