import csv
import json

import numpy as np
import pytest

from kit import Layout, ROOT
from seam_inventory import SERVICE_ITEM, WASHER_ITEM, structural_inventory
from seam_service_trial import assess


OUT = ROOT / "generated/seam-service"


@pytest.mark.parametrize(
    "name,expected",
    [
        ("spindle", 0),
        ("planar", 24),
        ("spatial", 28),
        ("six-axis", 40),
        ("pickup-rack", 40),
    ],
)
def test_each_bom_line_matches_layout_and_seam_coordinates(name, expected):
    layout = Layout.read(ROOT / "layouts" / (name + ".json"))
    inventory = structural_inventory(layout)
    with (OUT / (name + ".bom.csv")).open(newline="") as f:
        rows = list(csv.reader(f))[1:]
    assert rows == [
        [layout.identity, str(item), str(qty), spec, scope]
        for item, qty, spec, scope in inventory
    ]
    quantities = {item: qty for item, qty, _, _ in inventory}
    assert quantities[SERVICE_ITEM] == quantities[WASHER_ITEM] == expected
    assert (
        quantities["Standoff washers"] == 8 * layout.axes
        and quantities["Housing washers"] == 6 * layout.axes
    )
    report = json.loads((OUT / (name + ".json")).read_bytes())
    assert report["assembly"] == layout.identity and len(report["stations"]) == expected
    assert assess(report, layout, layout.identity, [0] * layout.axes, [])["proceed"]
    matrices, _ = layout.frames([0] * layout.axes)
    for station in report["stations"]:
        frame = matrices[station["seam"]]
        local = np.linalg.solve(frame, [*station["axis_origin_mm"], 1])
        assert abs(np.linalg.norm(local[:2]) - 40) < 1e-5 and abs(local[2]) < 1e-5


def test_guard_and_wrong_fixture_plan_both_hold():
    layout = Layout.read(OUT / "guard-layout.json")
    clear = json.loads((OUT / "open-bench.json").read_bytes())
    restricted = json.loads((OUT / "restricted-bench.json").read_bytes())
    assert clear["assembly"] == restricted["assembly"]
    for report in (clear, restricted):
        assert not assess(
            report, layout, layout.identity, [0, 0], [OUT / "guard.step"]
        )["proceed"]
    assert not assess(clear, layout, layout.identity, [4, 0], [])["proceed"]
    assert not assess(clear, layout, "old", [0, 0], [])["proceed"]
    clear["stations"][1] = clear["stations"][0]
    assert not assess(clear, layout, layout.identity, [0, 0], [])["proceed"]


def test_service_matrix_covers_all_primitive_pairs_and_four_clocks():
    study = [
        row
        for parent in ("joint", "elbow", "link")
        for row in json.loads((OUT / (parent + ".json")).read_bytes())
    ]
    assert (
        len({(row["parent"], row["child"], row["clock"]) for row in study})
        == len(study)
        == 36
    )
    for row in study:
        assert [s["station"] for s in row["stations"]] == [1, 2, 3, 4]
        assert all(
            s["axial_pass"]
            and 0 <= s["entry_deg"] < 360
            and 0 <= s["driver_bisector_deg"] < 360
            for s in row["stations"]
        )


def test_static_bolt_circle_shares_for_axial_force_and_free_twist():
    from seam_service_loads import shares

    forces = shares(np.array([0.0, 0.0, 40.0]), np.array([0.0, 0.0, 1.0]))
    np.testing.assert_allclose(forces[:, 2], 10)
    np.testing.assert_allclose(np.linalg.norm(forces[:, :2], axis=1), 6.25)
    np.testing.assert_allclose(forces[0, :2], np.array([-1, 1]) * 6.25 / np.sqrt(2))
