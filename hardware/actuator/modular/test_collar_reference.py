import json
import numpy as np
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from assembly_scan import collar_reference as collar, stock_gauge
from assembly_scan.stock_fixture import contacts
from kit import ROOT
from test_washer_edge import LAYOUT


BASE = ROOT / "generated/collar-reference/arm/pickup-collar-seat-stock-intact"


def read(path):
    return json.loads(path.read_bytes())


def test_wide_exposure_requires_complete_working_distance_edges():
    f = BASE / "refitted"
    row = read(f / "driver.json")["stations"][0]
    trigger = row["withdrawal_trigger"]
    ticks = read(f / "range-encoders.json")["captures"][trigger]
    frame = LAYOUT.frames([0] * LAYOUT.axes)[0][row["seam"]]
    raw = (f / (trigger + ".range")).read_bytes()
    observed = collar.measure(raw, ticks, frame, row["station"])
    assert all(abs(x["height_mm"] - 3.3) < 0.08 for x in observed)
    with pytest.raises(ValueError, match="size"):
        collar.measure(collar.washer_region(raw), ticks, frame, row["station"])
    image = np.frombuffer(raw, dtype="<u2").reshape(-1, 17).copy()
    ref = observed[1]
    image[(ref["top_row"] + ref["bottom_row"]) // 2, ref["column"]] = 0
    with pytest.raises(ValueError, match="interrupted"):
        collar.measure(image.tobytes(), ticks, frame, row["station"])


def test_guard_band_rejects_an_apparently_in_spec_edge():
    r = [dict(column=8, height_mm=3.30)]
    assert collar.thickness_bounds([dict(column=8, thickness_mm=1.60)], r)[0][0] > 1.45
    with pytest.raises(ValueError, match="interval"):
        collar.thickness_bounds([dict(column=8, thickness_mm=1.47)], r)


@pytest.mark.parametrize(
    "case",
    [
        "old_epoch",
        "swapped",
        "repeat",
        "key",
        "reversed",
        "reference",
        "bool",
        "fraction",
        "missing",
        "signature",
    ],
)
def test_gauge_requires_bound_signed_raw_contacts(tmp_path, case):
    f = BASE / "refitted"
    driver = read(f / "driver.json")
    b = {
        k: driver[k]
        for k in ("assembly", "epoch", "installation_sha256", "scan_sha256")
    }
    cfg = read(BASE / "installation.json")["driver_witness"]["washer_range"]
    doc = read(f / "stock.json")
    rows = driver["stations"]
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes_raw()
    cfg["stock_key"] = public.hex()
    others = []
    assert doc["binding"] == b
    if case == "old_epoch":
        doc["binding"]["epoch"] = "0" * 32
    if case == "swapped":
        doc["parts"][:2] = reversed(doc["parts"][:2])
    if case == "repeat":
        doc["parts"][1]["token"] = rows[1]["stock_token"] = rows[0]["stock_token"]
    if case == "key":
        others.append(public)
    if case == "reversed":
        doc["parts"][0]["go_um"].reverse()
    if case == "reference":
        doc["depth_master"][1][1] += 15
    if case == "bool":
        doc["parts"][0]["station"][0] = True
    if case == "fraction":
        doc["parts"][0]["go_um"][0] = float(doc["parts"][0]["go_um"][0])
    if case == "missing":
        doc["parts"].pop()
    raw = json.dumps(doc).encode()
    (tmp_path / "stock.json").write_bytes(raw)
    (tmp_path / "stock.sig").write_bytes(key.sign(raw if case != "signature" else b"x"))
    with pytest.raises(ValueError):
        stock_gauge.verify(tmp_path, cfg, b, rows, others)


def test_imported_fork_and_recess_contact_agree_with_brep():
    refs = read(ROOT / "generated/collar-reference/gauge/contact.json")
    for r in refs:
        go, no, depth = contacts((r["height_mm"], r["socket_mm"]))
        assert bool(go > 20) == r["go"]["clear"]
        assert bool(no > 20) == r["no_go"]["clear"]
        assert abs(depth - r["probe_contact_mm"]) < 0.001


@pytest.mark.parametrize(
    "fault", ["missing", "incorrect_pose", "truncated", "wrong_station", "unqualified"]
)
def test_socket_requires_the_registered_installed_recess(fault):
    from assembly_scan import socket_range

    root = BASE.parent / "pickup-collar-seat-stock-socket-intact"
    src = root / "refitted"
    r = read(src / "driver.json")["stations"][0]
    t = r["socket_trigger"]
    cfg = read(root / "installation.json")["driver_witness"]["washer_range"]
    frame = LAYOUT.frames([0] * LAYOUT.axes)[0][r["seam"]]
    setting = cfg["socket_views"]["1-1"]
    ticks = read(src / "range-encoders.json")["captures"][t]
    raw = (src / (t + ".range")).read_bytes()
    assert (
        abs(socket_range.measure(raw, ticks, frame, 1, setting)["depth_mm"] - 2.08)
        < 0.09
    )
    station = 1
    if fault == "missing":
        im = np.frombuffer(raw, dtype="<u2").reshape(81, 17).copy()
        im[39, 8] = 0
        raw = im.tobytes()
    if fault == "truncated":
        raw = raw[:-2]
    if fault == "wrong_station":
        station = 2
    if fault == "incorrect_pose":
        ticks[0] += 300
    if fault == "unqualified":
        setting = [float("nan"), 0]
    with pytest.raises(ValueError, match="socket"):
        socket_range.measure(raw, ticks, frame, station, setting)


@pytest.mark.parametrize(
    "p,q,r,expected",
    [
        ((2, 2, -3), (2, 2, 3), 0.1, False),
        ((-5, 2, 0.8), (13, 2, 0.8), 1.0, False),
        ((-5, 2, 1.2), (13, 2, 1.2), 1.0, True),
        ((-5, -0.25, 0), (1, -0.25, 0), 0.50, False),
    ],
)
def test_continuous_scanner_route_against_triangle(p, q, r, expected):
    from assembly_scan.route_replay import clear
    from assembly_scan.edge_fixture import Scene

    scene = Scene([np.array([[[0.0, 0.0, 0.0], [10.0, 0.0, 0.0], [0.0, 10.0, 0.0]]])])
    assert (
        clear(scene, np.array(p, dtype=float), np.array(q, dtype=float), r) == expected
    )
