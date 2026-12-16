"""Regression cases for distributed voltage review on the enrolled arm."""

import csv
from io import StringIO
import json

import numpy as np
import pytest

from joint_mount_chd_terminal_bus import STUDY, digest, routes
from joint_mount_chd_terminal_review import assess, capture_set

OUT = STUDY / "terminals"


def test_harness_follows_the_enrolled_primitive_chain():
    path = STUDY.parents[1] / "simulation/13000/layout.json"
    rows = routes(json.loads(path.read_text()))
    assert [b.module_index for b in rows] == [0, 4, 8, 10]
    np.testing.assert_allclose(
        [b.one_way_m for b in rows], [0.732, 1.360761, 1.989522, 2.368903], atol=1e-6
    )
    assert (
        digest(path) == json.loads((OUT / "results.json").read_text())["layout_sha256"]
    )
    with pytest.raises(ValueError):
        routes({"modules": [["joint", 0]]})


def test_motion_work_and_local_transient_witnesses():
    cases = json.loads((OUT / "results.json").read_text())["cases"]
    previous = json.loads((STUDY / "circuit/comparison.json").read_text())["cases"]
    for case, parent in [("recovery", "shunt"), ("stop", "stop-shunt")]:
        result = cases[case]
        assert result["parent_netlist_sha256"] == digest(
            STUDY / "circuit" / (parent + ".cir")
        )
        np.testing.assert_allclose(
            result["drive_work_j"],
            previous[parent]["measured"]["drive_signed_input_j"],
            rtol=0,
            atol=0.0002,
        )
        assert result["balance_prefix_error_j"] < 0.0001
    for name in ["pulse-22u", "pulse-220u"]:
        stats = cases[name]
        assert stats["peak_v"][0] + 0.05 < 52.10 < stats["peak_v"][4]
        assert (
            stats["ode_witness"]["max_j4_error_v"] < 0.0002
            and stats["half_step_peak_change_v"] < 0.0001
        )
    with (OUT / "sensitivity.csv").open() as f:
        sweep = list(csv.DictReader(f))
    assert (
        len({(s["j4_cap_uf"], s["inductance_factor"], s["edge_us"]) for s in sweep})
        == 24
    )
    assert all(
        float(s["peak_cabinet_v"]) + 0.05 <= 52.10 < float(s["peak_j4_v"])
        for s in sweep
    )


def test_terminal_review_requires_all_channels_and_time_resolution():
    raw = capture_set(OUT)
    results = {k: assess(v) for k, v in raw.items()}
    assert len({r["waveform_sha256"] for r in results.values()}) == 4
    assert results["full"]["limiting_channel"] == "j4_v"
    assert {k: r["disposition"] for k, r in results.items()} == {
        "full": "hold_overvoltage",
        "low-return": "record_within_test_band",
        "cabinet-only": "reacquire_channels",
        "low-cadence": "reacquire_channels",
    }
    # Pin labels to signals even when acquisition software reorders the columns.
    reader = csv.reader(StringIO(raw["full"].decode()))
    out = StringIO()
    writer = csv.writer(out)
    for row in reader:
        writer.writerow([row[0], *row[1:][::-1]])
    reordered = assess(out.getvalue().encode())
    assert reordered["peak_v"] == results["full"]["peak_v"]


@pytest.mark.parametrize(
    "damaged",
    [
        b"",
        b"\xff",
        b"time_s,j4_v,j4_v\n0,48,48",
        b"time_s,cabinet_v,j1_v,j2_v,j3_v,j4_v\n0,52,x,52,52,52",
        b"time_s,cabinet_v,j1_v,j2_v,j3_v,j4_v\n0,52,52,nan,52,52",
    ],
)
def test_incomplete_samples_have_no_voltage_disposition(damaged):
    assert assess(damaged)["disposition"] == "reacquire_channels"
