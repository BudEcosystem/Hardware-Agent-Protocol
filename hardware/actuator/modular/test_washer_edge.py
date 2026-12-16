import json
import shutil

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import numpy as np
import pytest

from assembly_scan.edge_master import events
from assembly_scan.washer_edge import angular_coverage, edge_measurement
from assembly_scan.washer_range import inspect
from kit import Layout, ROOT


OUT = ROOT / "generated/washer-edge"
LAYOUT = Layout.read(ROOT / "generated/seam-service/guard-layout.json")


def inputs(p=OUT / "master-repeat/master-intact"):
    w = json.loads((p / "installation.json").read_bytes())["driver_witness"]
    src = p / "refitted"
    tracker = json.loads((src / "range.json").read_bytes())["tracker_sha256"]
    rows = json.loads((src / "driver.json").read_bytes())["stations"]
    return (
        src,
        w["washer_range"],
        rows,
        tracker,
        [bytes.fromhex(c["public_key"]) for c in (w, w["position_tracker"])],
    )


@pytest.mark.parametrize(
    "fault",
    [
        "missing_opposed",
        "old_phase",
        "repeat_view",
        "duplicated_pulse",
        "depth_order",
        "encoder_order",
        "master_raw",
        "master_move",
        "downgrade",
        "master_blocked",
    ],
)
def test_calibrated_profile_requires_registered_views_and_ordered_master(
    tmp_path, fault
):
    src, cfg, rows, tracker, others = inputs()
    for p in src.iterdir():
        if p.suffix == ".range" or p.name.startswith("range"):
            shutil.copy(p, tmp_path)
    event = next(events(tracker, "before"))[-1]
    if fault == "missing_opposed":
        del rows[0]["opposed_trigger"]
    elif fault == "duplicated_pulse":
        rows[0]["opposed_trigger"] = rows[0]["withdrawal_trigger"]
    elif fault == "master_raw":
        (tmp_path / (event + ".range")).write_bytes(bytes(2754))
    elif fault == "master_move":
        cfg["master_to_world"][0][3] += 5
    elif fault == "downgrade":
        from assembly_scan.washer_edge import PROFILE

        cfg["profile"] = PROFILE
    else:
        pose = fault in ("encoder_order", "repeat_view")
        name = "range-encoders" if pose else "range"
        doc = json.loads((tmp_path / (name + ".json")).read_bytes())
        if fault.endswith("order"):
            doc["sequence"][0], doc["sequence"][1] = (
                doc["sequence"][1],
                doc["sequence"][0],
            )
        elif fault == "old_phase":
            doc["tracker_sha256"] = "a" * 64
        elif fault == "repeat_view":
            doc["captures"][rows[0]["opposed_trigger"]] = doc["captures"][
                rows[0]["withdrawal_trigger"]
            ]
        else:
            from assembly_scan.reader import digest

            back = list(events(tracker, "after"))[-1][-1]
            raw = bytes(2754)
            (tmp_path / (back + ".range")).write_bytes(raw)
            doc["captures"][back] = digest(raw)
        key = Ed25519PrivateKey.generate()
        cfg["encoder_key" if pose else "range_key"] = (
            key.public_key().public_bytes_raw().hex()
        )
        data = json.dumps(doc).encode()
        (tmp_path / (name + ".json")).write_bytes(data)
        (tmp_path / (name + ".sig")).write_bytes(key.sign(data))
    with pytest.raises((ValueError, KeyError)):
        inspect(tmp_path, cfg, LAYOUT, tracker, rows, others)


def test_nominal_master_dimensions_and_opposed_views():
    src, cfg, rows, tracker, others = inputs()
    evidence = inspect(src, cfg, LAYOUT, tracker, rows, others)
    for phase in ("before", "after"):
        checks = evidence["master"][phase]
        assert len(checks) == 6 and checks[-1]["neck_verified"]
        for v in checks[:-1]:
            h = 1.3 if v["plug"] == "thin" else 1.6
            assert all(abs(t["thickness_mm"] - h) < 0.065 for t in v["traces"])
    station = evidence["stations"][0]
    with pytest.raises(ValueError, match="circumferential"):
        angular_coverage([station["views"][0]] * 2)
    tr = rows[0]["withdrawal_trigger"]
    pose = json.loads((src / "range-encoders.json").read_bytes())["captures"][tr]
    raw = (
        np.frombuffer((src / (tr + ".range")).read_bytes(), "<u2")
        .reshape(81, 17)
        .copy()
    )
    raw[40, 8] = 0
    with pytest.raises(ValueError, match="interrupted"):
        edge_measurement(raw.tobytes(), pose, LAYOUT.frames([0, 0])[0][1], 1)


@pytest.mark.parametrize(
    "fault",
    [
        "cached_depth",
        "cached_pose",
        "wrong_order",
        "blank_reference",
        "missing_trigger",
    ],
)
def test_head_reference_and_pitched_view_share_the_registered_exposure(tmp_path, fault):
    src, cfg, rows, tracker, others = inputs(
        ROOT / "generated/washer-height/combined-arm/combined-intact"
    )
    for p in src.iterdir():
        if p.suffix == ".range" or p.name.startswith("range"):
            shutil.copy(p, tmp_path)
    primary = rows[0]["withdrawal_trigger"]
    trigger = rows[0]["withdrawal_pitch_trigger"]
    pose = fault == "cached_pose"
    name = "range-encoders" if pose else "range"
    data = json.loads((tmp_path / (name + ".json")).read_bytes())
    if fault == "missing_trigger":
        del rows[0]["withdrawal_pitch_trigger"]
    elif fault == "wrong_order":
        seq = data["sequence"]
        i = seq.index(primary)
        seq[i], seq[i + 1] = seq[i + 1], seq[i]
    elif pose:
        data["captures"][trigger] = data["captures"][primary]
    else:
        from assembly_scan.reader import digest

        raw = (
            tmp_path / ((primary if fault == "cached_depth" else trigger) + ".range")
        ).read_bytes()
        if fault == "blank_reference":
            frame = np.frombuffer(raw, "<u2").reshape(81, 17).copy()
            frame[:, :2] = 0
            raw = frame.tobytes()
        (tmp_path / (trigger + ".range")).write_bytes(raw)
        data["captures"][trigger] = digest(raw)
    key = Ed25519PrivateKey.generate()
    cfg["encoder_key" if pose else "range_key"] = (
        key.public_key().public_bytes_raw().hex()
    )
    payload = json.dumps(data).encode()
    (tmp_path / (name + ".json")).write_bytes(payload)
    (tmp_path / (name + ".sig")).write_bytes(key.sign(payload))
    with pytest.raises(ValueError):
        inspect(tmp_path, cfg, LAYOUT, tracker, rows, others)
