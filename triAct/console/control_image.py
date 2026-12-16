"""Publish one unmodified native frame from the just-observed independent camera."""

from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import time
from zipfile import BadZipFile, ZipFile

from PIL import Image

from .installed_distal import CONTROLS, HEX, finite, sync_directory

MEASUREMENT = (
    "control",
    "unit",
    "position",
    "uncertainty",
    "reader_uid",
    "mount_id",
    "calibration_id",
    "source",
    "service_epoch",
    "sequence",
    "challenge",
    "host_boot_id",
    "started_monotonic_ns",
    "finished_monotonic_ns",
)
MEMBERS = ("measurement.json", "originals/frame-1.jpg", "originals/frame-2.jpg")
NATIVE_SIZE = (3264, 2448)
MAX_FRAME = 32_000_000


def _fresh(reader, control, w):
    last = reader.last_observation.get(control)
    if not last or any(
        w.get(k) != last.get(k) or k not in w
        for k in (*MEASUREMENT, "sample_sha256", "operation_id", "registration_sha256")
    ):
        raise ValueError(
            "Request a fresh camera observation. The operation or challenge has changed."
        )
    cfg = reader.cfg["record"]
    station = cfg["controls"][control]
    now = time.monotonic_ns()
    if (
        w["control"] != control
        or w["unit"] != CONTROLS[control][1]
        or w["registration_sha256"] != reader.cfg["digest"]
        or w["source"] != cfg["source"]
        or w["reader_uid"] != cfg["reader_uid"]
        or w["calibration_id"] != cfg["calibration_id"]
        or w["mount_id"] != station["mount_id"]
        or w["service_epoch"] != reader.epoch
        or w["host_boot_id"] != reader.boot
        or time.time() >= cfg["expires_utc"]
        or not isinstance(w["sample_sha256"], str)
        or not HEX.fullmatch(w["sample_sha256"])
        or not isinstance(w["challenge"], str)
        or not re.fullmatch(r"[0-9a-f]{32}", w["challenge"])
        or not isinstance(w["operation_id"], str)
        or not w["operation_id"].strip()
        or not finite(w["position"])
        or not finite(w["uncertainty"])
        or not 0 < w["uncertainty"] <= station["max_uncertainty"]
        or any(
            type(w[k]) is not int
            for k in ("sequence", "started_monotonic_ns", "finished_monotonic_ns")
        )
        or w["sequence"] <= 0
        or not 0 <= w["started_monotonic_ns"] <= w["finished_monotonic_ns"] <= now
        or now - w["finished_monotonic_ns"] > cfg["max_sample_age_ms"] * 1_000_000
    ):
        raise ValueError(
            "The camera receipt lacks a fresh registered identity, timing or position."
        )


def _original(reader, control, w, index):
    path = reader.cfg["samples"] / (w["sample_sha256"] + ".zip")
    try:
        with path.open("rb") as f:
            if os.fstat(f.fileno()).st_size > 2 * MAX_FRAME + 1_048_576:
                raise ValueError("Unexpected native camera archive size.")
            raw = f.read()
        if sha256(raw).hexdigest() != w["sample_sha256"]:
            raise ValueError("Native camera archive SHA-256 mismatch.")
        with ZipFile(BytesIO(raw)) as archive:
            if sorted(archive.namelist()) != sorted(MEMBERS):
                raise ValueError(
                    "This observation has no identified pair of original native JPEGs."
                )
            if archive.getinfo(MEMBERS[0]).file_size > 1_048_576:
                raise ValueError("Unexpected native camera measurement size.")
            measurement = json.loads(archive.read(MEMBERS[0]))
            if any(k not in measurement or measurement[k] != w[k] for k in MEASUREMENT):
                raise ValueError(
                    "Original measurement disagrees with the challenged camera receipt."
                )
            acquisition = measurement["acquisition"]
            buffers = acquisition["capture"]["buffers"]
            if len(buffers) != 2 or len(acquisition["frames"]) != 2:
                raise ValueError("Missing the two metrology and capture records.")
            burst = []
            for member, buffer in zip(MEMBERS[1:], buffers):
                if not 4 <= archive.getinfo(member).file_size <= MAX_FRAME:
                    raise ValueError("Invalid native JPEG size.")
                data = archive.read(member)
                if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
                    raise ValueError("Invalid native JPEG data.")
                digest = sha256(data).hexdigest()
                if (
                    "jpeg_sha256" in buffer or w["source"] == "hardware"
                ) and buffer.get("jpeg_sha256") != digest:
                    raise ValueError(
                        "Native JPEG differs from the camera buffer digest."
                    )
                with Image.open(BytesIO(data)) as view:
                    if view.format != "JPEG" or view.size != NATIVE_SIZE:
                        raise ValueError(
                            "Native camera image geometry differs from the enrolled model."
                        )
                    view.load()
                burst.append((data, digest))
            if burst[0][1] == burst[1][1]:
                raise ValueError("Acquired native images repeat the same source bytes.")
            return burst[index - 1]
    except (OSError, BadZipFile, KeyError, TypeError) as exc:
        raise ValueError(
            "Original native camera acquisition is missing or unreadable."
        ) from exc


def save_control_image(directory, reader, control, witness, index=2):
    """Resolve an in-process observation, including its optics while motion is inhibited."""
    if control not in CONTROLS or type(index) is not int or index not in (1, 2):
        raise ValueError("Select a fitted camera and native frame 1 or 2.")
    _fresh(reader, control, witness)
    data, h = _original(reader, control, witness, index)
    out = Path(directory) / "control-images"
    out.mkdir(exist_ok=True, parents=True)
    if out.is_symlink():
        raise ValueError("The run image directory is invalid.")
    dst = out / (h + ".jpg")
    with NamedTemporaryFile(dir=out, delete=False) as f:
        tmp = Path(f.name)
    try:
        with tmp.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        _fresh(reader, control, witness)
        try:
            os.link(tmp, dst)
            sync_directory(out)
        except FileExistsError:
            if (
                dst.is_symlink()
                or dst.stat().st_size != len(data)
                or dst.read_bytes() != data
            ):
                raise ValueError(
                    "Existing published camera evidence differs from the original."
                )
    finally:
        tmp.unlink(missing_ok=True)
    return dict(
        file=dst.name,
        sha256=h,
        sample_sha256=witness["sample_sha256"],
        operation_id=witness["operation_id"],
        control=control,
        frame_index=index,
        width=NATIVE_SIZE[0],
        height=NATIVE_SIZE[1],
        media_type="image/jpeg",
        position=witness["position"],
        uncertainty=witness["uncertainty"],
        unit=witness["unit"],
        source=witness["source"],
        reader_uid=witness["reader_uid"],
        mount_id=witness["mount_id"],
        calibration_id=witness["calibration_id"],
        registration_sha256=witness["registration_sha256"],
        challenge=witness["challenge"],
        status=witness.get("status"),
        sequence=witness["sequence"],
    )
