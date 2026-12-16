"""Capture original MJPEG data on an enrolled Linux USB camera connection."""

import io
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sqlite3
import time
import threading
from contextlib import closing

from PIL import Image


def usb_identity(fd):
    opened = os.fstat(fd)
    if not stat.S_ISCHR(opened.st_mode):
        raise ValueError("Expected an opened USB Video Class character device.")
    root = Path(f"/sys/dev/char/{os.major(opened.st_rdev)}:{os.minor(opened.st_rdev)}")
    device = root.resolve(strict=True)
    if (device / "subsystem").resolve().name != "video4linux":
        raise ValueError("This file descriptor is not a V4L2 video node.")
    for directory in device.parents:
        if (directory / "idVendor").is_file() and (directory / "idProduct").is_file():
            serial_path = directory / "serial"
            return {
                "vid": (directory / "idVendor").read_text().strip(),
                "pid": (directory / "idProduct").read_text().strip(),
                "port": directory.name,
                "serial": serial_path.read_text().strip()
                if serial_path.exists()
                else "",
                "interface_index": int((device / "index").read_text()),
                "host_boot_id": Path("/proc/sys/kernel/random/boot_id")
                .read_text()
                .strip(),
                "device_number": int((directory / "devnum").read_text()),
                "connection_ctime_ns": directory.stat().st_ctime_ns,
            }
    raise ValueError("The V4L2 node has no physical USB parent.")


def match_identity(identity, registered):
    keys = ("vid", "pid", "serial", "port", "interface_index")
    if any(identity[k] != registered.get(k) for k in keys):
        raise ValueError("Enrolled physical camera or USB connection changed.")
    if registered.get("unique_serial") is True and identity["serial"]:
        return
    if any(
        identity[k] != registered.get(k)
        for k in ("host_boot_id", "device_number", "connection_ctime_ns")
    ):
        raise ValueError(
            "The non-unique USB camera connection needs a fresh registration."
        )


def helper_call(helper, fd, arguments, expected_hash, timeout):
    # Pin the actual executable inode passed to exec, even across a package upgrade.
    with Path(helper).open("rb") as binary:
        checksum = hashlib.file_digest(binary, "sha256").hexdigest()
        if expected_hash is not None and checksum != expected_hash:
            raise ValueError("UVC helper differs from the registered executable.")
        try:
            proc = subprocess.run(
                [
                    f"/proc/self/fd/{binary.fileno()}",
                    arguments[0],
                    str(fd),
                    *arguments[1:],
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                pass_fds=(binary.fileno(), fd),
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError(
                "Camera failed to supply fresh calibrated frames in time."
            ) from exc
        if proc.returncode:
            raise ValueError(
                proc.stderr.decode(errors="replace")[-500:].strip()
                or "UVC helper failed."
            )
        return proc.stdout, checksum


def inventory(fd, helper):
    ident = usb_identity(fd)
    data, checksum = helper_call(helper, fd, ["inspect"], None, 2)
    readback = json.loads(data)
    if readback["backend"] != "linux-v4l2" or ident != usb_identity(fd):
        raise ValueError("Inventory did not identify the same physical UVC connection.")
    return {
        "identity": ident,
        "helper_sha256": checksum,
        "current_mode_and_controls": readback,
    }


def capture_setup(station):
    c = station["camera"]
    if station["shape"] != [2448, 3264] or c.get("frame_interval") != [1, 30]:
        raise ValueError("Enroll UB0240 at 3264 × 2448 progressive MJPEG, 30 frames/s.")
    for name, lo, hi in (
        ("focus", 0, 2**31 - 1),
        ("exposure_100us", 1, 333),
        ("gain", 0, 2**31 - 1),
        ("settle_ms", 0, 3000),
        ("pipeline_ms", 1, 1000),
        ("cadence_tolerance_us", 1, 16000),
    ):
        if type(c.get(name)) is not int or not lo <= c[name] <= hi:
            raise ValueError(f"Invalid measured UVC setting {name}.")
    extra = c.get("processing_controls")
    fixed = {
        "focus_auto": 0,
        "exposure_auto": 1,
        "focus": c["focus"],
        "exposure_100us": c["exposure_100us"],
        "gain": c["gain"],
    }
    if (
        not isinstance(extra, dict)
        or set(extra) & set(fixed)
        or any(
            not isinstance(k, str)
            or not re.fullmatch(r"[a-z_]+", k)
            or type(v) is not int
            or not -(2**31) <= v < 2**31
            for k, v in extra.items()
        )
        or not isinstance(c.get("helper_sha256"), str)
        or not re.fullmatch("[a-f0-9]{64}", c["helper_sha256"])
    ):
        raise ValueError(
            "Enroll the helper SHA-256 and each available fixed processing control."
        )
    return {**fixed, **extra}


def parse_burst(data, issued, received, setup, controls, backend):
    stream = io.BytesIO(data)
    line = stream.readline(8193)
    if len(line) > 8192 or not line.startswith(b"UVC2 ") or not line.endswith(b"\n"):
        raise ValueError("Missing calibrated UVC mode readback.")
    mode = json.loads(line[5:])
    if mode != {
        "backend": backend,
        "width": 3264,
        "height": 2448,
        "fourcc": "MJPG",
        "period": [1, 30],
        "controls": controls,
    }:
        raise ValueError(
            "Captured UVC mode or processing controls differ from enrollment."
        )
    frames, timing = [], []
    for _ in range(2):
        header = re.fullmatch(
            rb"FRAME (\d+) (\d+) (\d+) (\d+) (\d+) (\d+)\n", stream.readline(160)
        )
        if not header:
            raise ValueError("Truncated or invalid UVC burst header.")
        sequence, stamp, start, dequeued, flags, size = map(int, header.groups())
        if (
            not 0 <= sequence < 2**32
            or not issued <= start <= stamp <= dequeued <= received
            or stamp - start < (setup["settle_ms"] + setup["pipeline_ms"]) * 1_000_000
            or dequeued - stamp > setup["pipeline_ms"] * 1_000_000
            or flags & 0xE000 != 0x2000
            or flags & 0x70000 not in (0, 0x10000)
            or flags & 0x40
            or not 4 <= size <= 32_000_000
        ):
            raise ValueError("UVC frame lacks a qualified capture time or buffer.")
        jpg = stream.read(size)
        if (
            len(jpg) != size
            or not jpg.startswith(b"\xff\xd8")
            or not jpg.endswith(b"\xff\xd9")
        ):
            raise ValueError("Invalid native MJPEG payload.")
        try:
            with Image.open(io.BytesIO(jpg)) as image:
                if image.format != "JPEG" or image.size != (3264, 2448):
                    raise ValueError("Unexpected frame geometry")
        except (OSError, ValueError) as exc:
            raise ValueError(
                "Native JPEG cannot be decoded at the enrolled geometry."
            ) from exc
        frames.append(jpg)
        timing.append(
            dict(
                sequence=sequence,
                timestamp_ns=stamp,
                stream_start_ns=start,
                dequeued_ns=dequeued,
                flags=flags,
                jpeg_sha256=hashlib.sha256(jpg).hexdigest(),
            )
        )
    a, b = timing
    if (
        stream.read(1)
        or a["stream_start_ns"] != b["stream_start_ns"]
        or a["dequeued_ns"] > b["dequeued_ns"]
        or b["sequence"] != (a["sequence"] + 1) % 2**32
        or abs(b["timestamp_ns"] - a["timestamp_ns"] - 33_333_333)
        > setup["cadence_tolerance_us"] * 1000
        or a["jpeg_sha256"] == b["jpeg_sha256"]
    ):
        raise ValueError(
            "The camera frames do not form two distinct, fresh exposures at the enrolled cadence."
        )
    # A truncated entropy scan with an added EOI can pass a tolerant JPEG load.
    # Decode the exact original pair and require two outputs without concealment.
    try:
        strict = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-hide_banner",
                "-nostats",
                "-loglevel",
                "error",
                "-xerror",
                "-err_detect",
                "explode",
                "-threads",
                "1",
                "-protocol_whitelist",
                "pipe",
                "-f",
                "mjpeg",
                "-i",
                "pipe:0",
                "-an",
                "-progress",
                "pipe:1",
                "-f",
                "null",
                "-",
            ],
            input=b"".join(frames),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=2,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise ValueError(
            "The strict MJPEG decoder is unavailable or timed out."
        ) from exc
    reported = re.findall(rb"^frame=(\d+)$", strict.stdout, re.MULTILINE)
    if (
        strict.returncode
        or not reported
        or reported[-1] != b"2"
        or b"progress=end" not in strict.stdout
    ):
        raise ValueError(
            "Native JPEG entropy data could not be strictly decoded as two frames."
        )
    return frames, mode, timing


class Uvc:
    source = "hardware"
    backend = "linux-v4l2"

    def __init__(self, profile, helper, *, history=None):
        self.profile = profile
        self.helper = Path(helper).resolve(strict=True)
        self.controls = {k: capture_setup(v) for k, v in profile["controls"].items()}
        stations = [p["camera"] for p in profile["controls"].values()]
        if (
            len(stations) != 2
            or stations[0]["identity"]["port"] == stations[1]["identity"]["port"]
        ):
            raise ValueError("Enroll two separate downstream USB cameras.")
        self.lock = threading.Lock()
        self.last_timestamp = {}
        self.history = Path(history) if history is not None else None
        self.frame_hashes = set()
        if self.history is not None:
            self.history.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.history)) as db, db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS frames (sha256 TEXT PRIMARY KEY)"
                )

    def remember(self, control, buffers):
        if buffers[0]["timestamp_ns"] <= self.last_timestamp.get(control, -1):
            raise ValueError("UVC camera repeated a previous buffer time.")
        hashes = [b["jpeg_sha256"] for b in buffers]
        if self.history is None:
            if self.frame_hashes.intersection(hashes):
                raise ValueError("UVC camera repeated previous image bytes.")
            self.frame_hashes.update(hashes)
        else:
            try:
                with closing(sqlite3.connect(self.history)) as db, db:
                    db.executemany(
                        "INSERT INTO frames VALUES (?)", ((h,) for h in hashes)
                    )
            except sqlite3.IntegrityError as exc:
                raise ValueError("UVC camera repeated previous image bytes.") from exc
        self.last_timestamp[control] = buffers[-1]["timestamp_ns"]

    def capture(self, control, issued):
        station = self.profile["controls"][control]
        c = station["camera"]
        controls = self.controls[control]
        with self.lock:
            fd = os.open(c["path"], os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
            try:
                connected = usb_identity(fd)
                match_identity(connected, c["identity"])
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                arguments = [
                    "capture",
                    str(c["settle_ms"]),
                    str(c["pipeline_ms"]),
                    str(c["cadence_tolerance_us"]),
                    *(f"{k}={v}" for k, v in controls.items()),
                ]
                data, checksum = helper_call(
                    self.helper, fd, arguments, c["helper_sha256"], 4.6
                )
                if connected != usb_identity(fd):
                    raise ValueError("UVC connection changed during acquisition.")
            finally:
                os.close(fd)
            frames, mode, timing = parse_burst(
                data, issued, time.monotonic_ns(), c, controls, self.backend
            )
            self.remember(control, timing)
            return frames, {
                "connection": connected,
                "helper_sha256": checksum,
                "mode": mode,
                "buffers": timing,
            }
