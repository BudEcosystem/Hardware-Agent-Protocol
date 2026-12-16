"""Replay actual TA90-A release evidence and exercise independence of the range measurements."""

import json
import shutil

import numpy as np
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from assembly_scan.reader import Commissioning
from assembly_scan.washer_range import check_surface, inspect
from kit import Layout, ROOT

CASES = ROOT / "generated/washer-inspection/two-joint"
LAYOUT = Layout.read(ROOT / "generated/seam-service/guard-layout.json")


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("range-seated", None),
        ("range-bare-at-nominal", "washer or collar"),
        ("range-blocked", "washer or collar"),
        ("range-wrong-station", "outside expected station"),
        ("range-sync", "triggers differ"),
    ],
)
def test_real_trial_evidence(case, reason):
    p = CASES / case
    g = Commissioning(
        LAYOUT, p / "refitted", p / "service-contact", p / "installation.json"
    )
    receipt = json.loads((p / "receipt.json").read_bytes())
    if reason:
        assert reason in g.error and receipt["decision"] == "hold"
        assert (
            receipt["operation"]["effect"] == "none"
            and receipt["before"]["value"] == receipt["after"]["value"]
        )
    else:
        assert g.require() and receipt["decision"] == "jog"
        assert len(g.receipt["driver_witness"]["washer_range"]["stations"]) == 4


def inputs():
    p = CASES / "range-seated"
    folder = p / "refitted"
    cfg = json.loads((p / "installation.json").read_bytes())["driver_witness"]
    rows = json.loads((folder / "driver.json").read_bytes())["stations"]
    expected = json.loads((folder / "range.json").read_bytes())["tracker_sha256"]
    other = [bytes.fromhex(v["public_key"]) for v in (cfg, cfg["position_tracker"])]
    return folder, cfg["washer_range"], rows, expected, other


@pytest.mark.parametrize(
    "fault",
    [
        "prior_epoch",
        "raw",
        "key_reuse",
        "depth_signature",
        "pose_signature",
        "duplicate",
        "not_withdrawn",
        "missing_depth",
        "missing_pose",
        "missing_file",
        "wrong_pose",
    ],
)
def test_range_trigger_and_key_independence(tmp_path, fault):
    folder, cfg, rows, expected, other = inputs()
    for p in folder.iterdir():
        if p.suffix == ".range" or p.name.startswith("range"):
            shutil.copy(p, tmp_path)
    pulse = rows[1]["withdrawal_trigger"]
    if fault == "prior_epoch":
        expected = "a" * 64
    elif fault == "raw":
        (tmp_path / (pulse + ".range")).write_bytes(bytes(200))
    elif fault == "missing_file":
        (tmp_path / (pulse + ".range")).unlink()
    elif fault == "key_reuse":
        cfg["range_key"] = other[1].hex()
    elif fault.endswith("signature"):
        name = "range.sig" if fault == "depth_signature" else "range-encoders.sig"
        (tmp_path / name).write_bytes(bytes(64))
    elif fault in ("duplicate", "not_withdrawn"):
        rows[1]["withdrawal_trigger"] = (
            rows[0]["withdrawal_trigger"]
            if fault == "duplicate"
            else rows[1]["trigger_ids"][0]
        )
    else:
        name = "range" if fault == "missing_depth" else "range-encoders"
        doc = json.loads((tmp_path / (name + ".json")).read_bytes())
        if fault == "wrong_pose":
            doc["captures"][pulse] = doc["captures"][rows[0]["withdrawal_trigger"]]
        else:
            del doc["captures"][pulse]
        key = Ed25519PrivateKey.generate()
        cfg["range_key" if name == "range" else "encoder_key"] = (
            key.public_key().public_bytes_raw().hex()
        )
        data = json.dumps(doc).encode()
        (tmp_path / (name + ".json")).write_bytes(data)
        (tmp_path / (name + ".sig")).write_bytes(key.sign(data))
    with pytest.raises((ValueError, FileNotFoundError)):
        inspect(tmp_path, cfg, LAYOUT, expected, rows, other)


def test_spot_dropout_and_head_tilt_are_not_admitted():
    folder, cfg, rows, expected, other = inputs()
    pulse = rows[0]["withdrawal_trigger"]
    raw = (folder / (pulse + ".range")).read_bytes()
    ticks = json.loads((folder / "range-encoders.json").read_bytes())["captures"][pulse]
    frame = LAYOUT.frames([0] * LAYOUT.axes)[0][1]
    assert check_surface(raw, ticks, frame, 1) < 0.2
    for row in (6, 10, 11, 12):
        for col in (1, 2, 3):
            damaged = bytearray(raw)
            offset = 2 * (5 * row + col)
            damaged[offset : offset + 2] = bytes(2)
            with pytest.raises(ValueError, match="surface"):
                check_surface(damaged, ticks, frame, 1)
    ticks[3] += 1000
    with pytest.raises(ValueError, match="expected station"):
        check_surface(raw, ticks, frame, 1)


def test_far_side_returns_at_the_correct_radius_are_refused():
    folder, _, rows, _, _ = inputs()
    pulse = rows[0]["withdrawal_trigger"]
    ticks = json.loads((folder / "range-encoders.json").read_bytes())["captures"][pulse]
    codes = (
        np.frombuffer((folder / (pulse + ".range")).read_bytes(), "<u2")
        .copy()
        .reshape(20, 5)
    )
    for row in (6, 10, 11, 12):
        codes[row, 1:4] = 24000 - codes[row, 1:4]
    with pytest.raises(ValueError, match="surface"):
        check_surface(codes.tobytes(), ticks, LAYOUT.frames([0, 0])[0][1], 1)
