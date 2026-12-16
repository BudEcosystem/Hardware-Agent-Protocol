import json
import shutil
import xml.etree.ElementTree as ET

import numpy as np
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from assembly_scan.pitch_pickup.converter import Converter
from assembly_scan.pitch_pickup.fixture import RegisterBus
from assembly_scan.washer_range import inspect
from kit import ROOT
from test_washer_edge import inputs, LAYOUT

BASE = ROOT / "generated/pitch-pickup"


@pytest.mark.parametrize(
    "fault",
    [
        "clock",
        "overlap",
        "order",
        "stale",
        "channel",
        "duplicate_key",
        "calibration",
        "exposure",
    ],
)
def test_independent_angle_stream(tmp_path, fault):
    src, cfg, rows, epoch, others = inputs(BASE / "arm/pickup-intact")
    for path in src.iterdir():
        if path.name.startswith(("range", "pitch-pickup")) or path.suffix == ".range":
            shutil.copy(path, tmp_path)
    name = "range" if fault == "exposure" else "pitch-pickup"
    signed = tmp_path / (name + ".json")
    doc = json.loads(signed.read_bytes())
    trigger = rows[0]["withdrawal_pitch_trigger"]
    cap = doc["captures"][trigger]
    if fault == "clock":
        cap["trigger_us"] += 65000
        for r in cap["samples"]:
            r[0] += 65000
            r[1] += 65000
    elif fault == "overlap":
        cap["samples"][12][0] = cap["trigger_us"] + 450
    elif fault == "order":
        order = doc["sequence"]
        i = order.index(trigger)
        order[i - 1], order[i] = order[i], order[i - 1]
    elif fault == "stale":
        earlier = doc["captures"][rows[0]["withdrawal_trigger"]]["samples"]
        for actual, old in zip(cap["samples"], earlier, strict=True):
            actual[-1] = old[-1]
    elif fault == "channel":
        cap["samples"][5][2] = 3
    elif fault == "calibration":
        cfg["pickup_calibration"][2][2] += 15
    elif fault == "exposure":
        cap["shutter_us"][0] -= 700
    key = Ed25519PrivateKey.generate()
    cfg["range_key" if fault == "exposure" else "pickup_key"] = (
        key.public_key().public_bytes_raw().hex()
    )
    if fault == "duplicate_key":
        cfg["pickup_key"] = cfg["range_key"]
    raw = json.dumps(doc).encode()
    signed.write_bytes(raw)
    (tmp_path / (name + ".sig")).write_bytes(key.sign(raw))
    with pytest.raises(ValueError):
        inspect(tmp_path, cfg, LAYOUT, epoch, rows, others)


def test_converter_ready_identity_and_signed_upper_word():
    bus = RegisterBus(lambda c: -100 - c)
    chip = Converter(bus)
    assert [chip.sample(i)[-1] for i in range(4)] == [-100, -101, -102, -103]
    bus.done = 4
    with pytest.raises(ValueError, match="unread"):
        chip.sample(0)
    bus.done = 0
    bus.conversion_us = 8000
    with pytest.raises(ValueError, match="timeout"):
        chip.sample(0)
    bus = RegisterBus(lambda c: 0)
    bus.registers[0xFF] = 0x1000
    with pytest.raises(ValueError, match="identity"):
        Converter(bus)


def test_copper_layout_and_netlist_match_sensed_axes():
    from assembly_scan.pitch_pickup.board import NETS
    from sexpr import loads, find, find_all

    root = ET.parse(BASE / "pcb/fab/netlist.xml")
    for net, pin in zip(NETS, range(1, 6), strict=True):
        nodes = next(
            e for e in root.findall(".//nets/net") if e.get("name").lstrip("/") == net
        )
        assert {(v.get("ref"), int(v.get("pin"))) for v in nodes} == {
            ("E1", pin),
            ("J1", pin),
        }
    doc = loads((BASE / "pcb/pickup.kicad_pcb").read_text())
    fp = next(e for e in find_all(doc, "footprint") if e[1] == "Pitch:Electrodes")
    cad = json.loads((BASE / "head/step-readback.json").read_bytes())
    for pad in find_all(fp, "pad")[:4]:
        x, y = map(float, find(pad, "at")[1:3])
        num = int(pad[1])
        assert list(map(float, find(pad, "size")[1:3])) == [4, 3]
        box = next(
            p["bounds_mm"]
            for p in cad["parts"]
            if p["part"] == f"CIN{num} active copper"
        )
        assert np.allclose(
            box, [-x - 2, y - 1.5, -20.285, -x + 2, y + 1.5, -20.25], atol=0.001
        )


@pytest.mark.parametrize("fault", ["missing", "swapped", "failed_reverse"])
def test_calibrated_enrollment_requires_independent_angular_datums(fault):
    src, cfg, rows, epoch, other = inputs(BASE / "arm/pickup-cal-intact")
    if fault == "missing":
        del cfg["angular_master"]
    elif fault == "swapped":
        cfg["angular_master"][:2] = cfg["angular_master"][1::-1]
    else:
        cfg["angular_master"][2] = cfg["angular_master"][0]
    with pytest.raises(ValueError, match="master"):
        inspect(src, cfg, LAYOUT, epoch, rows, other)


def test_parasitic_field_solution_and_keyed_assembly():
    study = json.loads((BASE / "field.json").read_bytes())
    for row in study:
        assert abs(row["uniform_plate_error_pf"]) < 1e-7
    for coarse, fine in zip(study[-2]["cases"], study[-1]["cases"], strict=True):
        for c, f in zip(coarse["angles"], fine["angles"], strict=True):
            assert abs(c["reconstructed_deg"] - f["reconstructed_deg"]) < 0.0005
    key = json.loads((BASE / "head/key-check.json").read_bytes())
    assert (
        key["correct_interference_mm3"] == 0 and key["reversed_interference_mm3"] > 0.2
    )
