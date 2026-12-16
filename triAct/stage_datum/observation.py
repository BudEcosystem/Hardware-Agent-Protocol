"""Pinned source identities, fresh physical observations and reproducible camera archives."""

import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import time
from zipfile import BadZipFile, ZipFile

from bhms.client import Client


XY = ("AX03", "AX04")
DIGEST = re.compile(r"[a-f0-9]{64}")
JPEG = ("first.jpg", "second.jpg")
MAX_ARCHIVE = 64 * 1024 * 1024


def configuration(conf, base):
    cfg = conf["stage_metrology"]
    stage, rotors = cfg["stage"], cfg.get("rotors", {})
    if (
        not set(XY) <= set(conf["axes"])
        or not isinstance(rotors, dict)
        or set(rotors) - set(XY)
    ):
        raise ValueError(
            "Stage metrology needs both stage axes and a reader identity for each fitted rotor."
        )
    for ref in [stage, *rotors.values()]:
        for k in ("endpoint", "reader_uid", "mount_id", "calibration_id"):
            if not isinstance(ref.get(k), str) or not ref[k].strip():
                raise ValueError("Missing registered reader field " + k)
    if not DIGEST.fullmatch(stage["calibration_id"]):
        raise ValueError("Pin the complete carriage camera registration with SHA-256.")
    for axis, ref in rotors.items():
        from triAct.rotor_reader.reader import Calibration

        if not conf["axes"][axis].get("clutch_required"):
            raise ValueError(
                "A registered stage rotor requires a fitted clutch reader."
            )
        for k in ("head_uid", "reader_boot", "calibration_digest"):
            if not isinstance(ref.get(k), str) or not ref[k]:
                raise ValueError("Missing rotor reader binding " + k)
        if not DIGEST.fullmatch(ref["calibration_digest"]):
            raise ValueError("Pin the complete rotor calibration with SHA-256.")
        try:
            calibration = Calibration(**ref["calibration"])
            calibration.check()
        except (KeyError, TypeError) as exc:
            raise ValueError(
                "Register the fitted rotor's full die calibration."
            ) from exc
        if (
            calibration.digest != ref["calibration_digest"]
            or calibration.pod_uid != conf["axes"][axis]["uid"]
            or calibration.axis != axis
            or calibration.evidence
            != ("fixture" if conf.get("test_fixture") else "physical")
            or any(
                getattr(calibration, k) != ref[k]
                for k in ("reader_uid", "head_uid", "mount_id", "calibration_id")
            )
        ):
            raise ValueError(
                "The registered rotor calibration belongs to another installation."
            )
    if len({ref["endpoint"] for ref in [stage, *rotors.values()]}) != 1 + len(rotors):
        raise ValueError("Each independent sensor needs its own endpoint.")
    for part in ("reader_uid", "head_uid"):
        if len({ref[part] for ref in rotors.values()}) != len(rotors):
            raise ValueError(
                "Each mounted stage drive requires its own rotor bridge and head."
            )
    if not isinstance(stage.get("samples"), str) or not stage["samples"]:
        raise ValueError(
            "Supply the local directory containing the original stage camera archives."
        )
    return {
        **cfg,
        "stage": {**stage, "samples": str((base / stage["samples"]).resolve())},
        "rotors": rotors,
    }


def read_archive(folder, digest):
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise ValueError("Invalid stage archive digest.")
    root = Path(folder)
    path = root / (digest + ".zip")
    if path.is_symlink() or root.is_symlink():
        raise ValueError("Invalid stage archive path.")
    with path.open("rb") as source:
        if os.fstat(source.fileno()).st_size > MAX_ARCHIVE:
            raise ValueError("Oversize stage archive.")
        blob = source.read(MAX_ARCHIVE + 1)
    if len(blob) > MAX_ARCHIVE or hashlib.sha256(blob).hexdigest() != digest:
        raise ValueError("The stage image archive differs from its receipt.")
    return blob


def unpack(blob):
    try:
        with ZipFile(BytesIO(blob)) as pack:
            if sorted(pack.namelist()) != sorted(("measurement.json", *JPEG)):
                raise ValueError(
                    "Expected two original exposures and their measurement."
                )
            if (
                sum(member.file_size for member in pack.infolist()) > MAX_ARCHIVE
                or pack.getinfo("measurement.json").file_size > 2_097_152
            ):
                raise ValueError("Oversize stage acquisition.")
            measurement = json.loads(pack.read("measurement.json"))
            frames = [pack.read(name) for name in JPEG]
            return measurement, frames
    except (BadZipFile, KeyError, UnicodeError) as exc:
        raise ValueError("Unreadable archived stage measurement.") from exc


def retain_stage_archive(directory, folder, stage):
    from triAct.stage_datum.replay import verify_archive

    digest = stage if isinstance(stage, str) else stage["sample_sha256"]
    blob = read_archive(folder, digest)
    measurement, frames = unpack(blob)
    if isinstance(stage, str):
        stage = {**measurement, "sample_sha256": digest}
    for k in stage.keys() - {"sample_sha256", "operation_id"}:
        if measurement.get(k) != stage[k]:
            raise ValueError(
                "Archived camera measurement differs from the live receipt at " + k
            )
    if len(stage["exposures"]) != 2:
        raise ValueError("Two identified stage camera buffers are required.")
    for name, original, meta in zip(JPEG, frames, stage["exposures"], strict=True):
        if (
            name != meta["file"]
            or hashlib.sha256(original).hexdigest() != meta["sha256"]
            or not original.startswith(b"\xff\xd8")
            or not original.endswith(b"\xff\xd9")
        ):
            raise ValueError("A stage exposure differs from its original buffer.")
    dst = directory / "stage-datum"
    dst.mkdir(exist_ok=True)
    if dst.is_symlink():
        raise ValueError("Invalid run archive directory.")
    target = dst / (digest + ".zip")
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=dst, delete=False) as output:
            temp = Path(output.name)
            output.write(blob)
            output.flush()
            os.fsync(output.fileno())
        try:
            verify_archive(temp, expected=stage)
        except (KeyError, TypeError, IndexError) as exc:
            raise ValueError("Incomplete stage camera record.") from exc
        try:
            os.link(temp, target)
            fd = os.open(dst, os.O_DIRECTORY | os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except FileExistsError:
            read_archive(dst, digest)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return str(target.relative_to(directory))


class StageReaders:
    def __init__(self, cfg, fixture):
        self.cfg = cfg
        self.fixture = fixture
        self.host_boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        self.last = {}

    async def sample(self, stack, ref, device, action):
        client = await stack.enter_async_context(
            await Client.connect(ref["endpoint"], strict=True)
        )
        identity = (await client.devices_describe(device)).description.identity
        is_stage = device == "stage-datum"
        serial = ref["reader_uid"] if is_stage else ref["head_uid"]
        if not identity or identity.serial_number != serial:
            raise ValueError("Independent reader serial differs from its installation.")
        nonce = secrets.token_hex(16)
        before = time.monotonic_ns()
        op = (
            await client.actions_invoke(
                device, action, {"challenge": nonce}, operation_key=nonce, wait_ms=250
            )
        ).operation
        while not op.settled:
            op = (await client.operations_wait(op.operation_id, 250)).operation
        after = time.monotonic_ns()
        if op.state != "completed":
            raise ValueError(f"{device} observation refused: {op.error}")
        w = op.result
        evidence = w.get("source") if is_stage else w.get("evidence")
        expected = (
            "fixture" if self.fixture else ("hardware" if is_stage else "physical")
        )
        start = w.get("started_monotonic_ns" if is_stage else "issued_monotonic_ns")
        end = w.get("finished_monotonic_ns" if is_stage else "received_monotonic_ns")
        epoch, sequence = w.get("service_epoch"), w.get("sequence")
        previous = self.last.get(ref["endpoint"])
        if (
            evidence != expected
            or w.get("host_boot_id") != self.host_boot
            or w.get("challenge") != nonce
            or any(
                w.get(k) != ref[k] for k in ("reader_uid", "mount_id", "calibration_id")
            )
            or type(start) is not int
            or type(end) is not int
            or not before <= start <= end <= after
            or type(sequence) is not int
            or sequence <= 0
            or not epoch
            or (previous and (previous[0] != epoch or sequence <= previous[1]))
        ):
            raise ValueError(
                "Independent measurement identity, source, order or timing changed."
            )
        if not is_stage:
            from triAct.rotor_reader.reader import Calibration, require_fresh

            require_fresh(
                w,
                challenge=nonce,
                calibration=Calibration(**ref["calibration"]),
                reader_boot=ref["reader_boot"],
                service_epoch=previous[0] if previous else None,
                after_sequence=previous[1] if previous else 0,
                now_ns=after,
            )
        self.last[ref["endpoint"]] = (epoch, sequence)
        return {**w, "operation_id": op.operation_id}
