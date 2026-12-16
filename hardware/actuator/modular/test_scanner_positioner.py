"""Regressions for a fitted scanner and a wrist obstructed at the very first pose."""

import json
import shutil

import numpy as np
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from assembly_scan.scan_motion.reader import SUPPORT, verify


def read(path):
    return json.loads(path.read_bytes())


@pytest.mark.parametrize(
    "variant",
    ("correct", "missing_check", "wrong_mount", "bad_step", "moved_after_hold"),
)
def test_park_interlock(tmp_path, variant):
    base = SUPPORT / "wrist/installation"
    source = base / "refitted"
    en = read(base / "installation.json")
    cfg = en["driver_witness"]["washer_range"]
    m = read(source / "scanner.json")
    ranges = read(source / "range.json")
    key = Ed25519PrivateKey.generate()
    cfg["motion_key"] = key.public_key().public_bytes_raw().hex()
    payload = (source / "scanner.enc").read_bytes()
    if variant == "missing_check":
        del m["fitting"]
    elif variant == "wrong_mount":
        cfg["scanner_wrist"] = False
    elif variant == "bad_step":
        m["interlock"]["step"] = "first"
    elif variant == "moved_after_hold":
        from assembly_scan.reader import digest

        mat = np.frombuffer(payload, "<i8").reshape(-1, 10).copy()
        mat[-1, 3] += 100
        payload = mat.tobytes()
        m["encoder_sha256"] = digest(payload)
    (tmp_path / "scanner.enc").write_bytes(payload)
    raw = json.dumps(m).encode()
    (tmp_path / "scanner.json").write_bytes(raw)
    (tmp_path / "scanner.sig").write_bytes(key.sign(raw))
    with pytest.raises(ValueError) as err:
        verify(tmp_path, cfg, en["assembly"], ranges["tracker_sha256"], [], {}, {}, [])
    assert ("interlock at master/nominal/90" in str(err.value)) == (
        variant == "correct"
    )


def test_completed_sweep_requires_each_moving_step(tmp_path):
    base = SUPPORT / "validation/installation"
    src = base / "refitted"
    e = read(base / "installation.json")
    cfg = e["driver_witness"]["washer_range"]
    manifest = read(src / "scanner.json")
    manifest["fitting"]["cleared_steps"].pop()
    k = Ed25519PrivateKey.generate()
    cfg["motion_key"] = k.public_key().public_bytes_raw().hex()
    raw = json.dumps(manifest).encode()
    (tmp_path / "scanner.json").write_bytes(raw)
    (tmp_path / "scanner.sig").write_bytes(k.sign(raw))
    shutil.copy2(src / "scanner.enc", tmp_path / "scanner.enc")
    ranges = read(src / "range.json")
    with pytest.raises(ValueError, match="support evidence"):
        verify(
            tmp_path,
            cfg,
            e["assembly"],
            ranges["tracker_sha256"],
            ranges["sequence"],
            ranges["captures"],
            read(src / "range-encoders.json")["captures"],
            [],
        )
