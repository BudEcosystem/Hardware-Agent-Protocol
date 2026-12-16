"""Exercise scanner admission with genuinely signed but inconsistent sensor records."""

import json

import numpy as np
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from assembly_scan.reader import digest
from assembly_scan.scan_motion.controller import shutter_enabled
from assembly_scan.scan_motion.reader import DIRECTORY, verify


def read(path):
    return json.loads(path.read_bytes())


@pytest.mark.parametrize(
    "case",
    [
        "intact",
        "wrong_epoch",
        "wrong_route",
        "deviation",
        "early_shutter",
        "missing_park",
        "shared_key",
        "signature",
    ],
)
def test_complete_record(tmp_path, case):
    base = DIRECTORY / "arm/pickup-collar-seat-stock-socket-clock-coordinated-intact"
    inspect_record(tmp_path, base, case)


@pytest.mark.parametrize(
    "case",
    [
        "interlock",
        "wrong_brake",
        "wrong_trip_step",
        "missing_image",
        "motion_after_stop",
    ],
)
def test_interrupted_record(tmp_path, case):
    base = DIRECTORY / "interlocked-arm/pickup-collar-seat-stock-socket-clock-early"
    inspect_record(tmp_path, base, case)


def inspect_record(out, base, case):
    folder = base / "refitted"
    enrollment = read(base / "installation.json")
    cfg = enrollment["driver_witness"]["washer_range"]
    d = read(folder / "range.json")
    poses = read(folder / "range-encoders.json")["captures"]
    manifest = read(folder / "scanner.json")
    trace = np.fromfile(folder / "scanner.enc", dtype="<i8").reshape(-1, 10)
    signer = Ed25519PrivateKey.generate()
    pub = signer.public_key().public_bytes_raw()
    cfg["motion_key"] = pub.hex()
    others = []
    if case == "wrong_epoch":
        manifest["tracker_sha256"] = "0" * 64
    elif case == "wrong_route":
        cfg["motion_program"] = "1" * 64
    elif case == "deviation":
        trace[len(trace) // 2, 3] += 1000
    elif case == "early_shutter":
        d["captures"][d["sequence"][0]]["shutter_us"][0] -= 1000
    elif case == "missing_park":
        trace = trace[trace[:, 1] < trace[-1, 1]]
    elif case == "shared_key":
        others.append(pub)
    elif case == "wrong_brake":
        trace[np.flatnonzero(trace[:, 1] == -2)[2], 2] += 15
    elif case == "wrong_trip_step":
        manifest["interlock"]["step"] -= 1
    elif case == "missing_image":
        manifest["frames"].pop()
    elif case == "motion_after_stop":
        trace[-2, 2] += 50

    payload = trace.tobytes()
    manifest["encoder_sha256"] = digest(payload)
    raw = json.dumps(manifest).encode()
    (out / "scanner.enc").write_bytes(payload)
    (out / "scanner.json").write_bytes(raw)
    (out / "scanner.sig").write_bytes(
        signer.sign(raw if case != "signature" else b"other")
    )
    args = (
        out,
        cfg,
        enrollment["assembly"],
        d["tracker_sha256"],
        d["sequence"],
        d["captures"],
        poses,
        others,
    )
    if case == "intact":
        checked = verify(*args)
        assert checked["exposures"] == len(d["sequence"])
        assert checked["park_us"] == trace[-1, 0]
    else:
        with pytest.raises(ValueError) as err:
            verify(*args)
        assert ("interlock at" in str(err.value)) == (case == "interlock")


def test_shutter_requires_capture_and_stationary_dwell():
    assert not shutter_enabled("approach", 50000)
    assert not shutter_enabled("capture", 29999)
    assert shutter_enabled("capture", 30000)
