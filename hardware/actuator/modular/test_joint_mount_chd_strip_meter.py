from io import BytesIO

import numpy as np
from PIL import Image
import pytest

from joint_mount_chd_strip_meter import LETTERS, assess, strips
from rack_bead_focus import Inconclusive


def raw(x, y):
    yy, xx = np.indices((48, 48))
    a = np.rint(12 + 800 * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / 5)).astype(
        np.uint16
    )
    out = BytesIO()
    Image.fromarray(a).save(out, format="PNG")
    return out.getvalue()


def test_boundary_rebins_and_checks_both_model_readings():
    views = [raw(23.5, 23.5)] * 3
    meters = strips(views)
    assert all(d["edges"][1] == 3 and d["gap"] > 0.9 for d in meters)
    agreed = dict(zip(("x", "y"), [LETTERS[m["bin"]] for m in meters]))
    fit = assess(views, meters, agreed)[0]
    assert fit["status"] == "located"
    np.testing.assert_allclose([fit["x"], fit["y"]], [23.5, 23.5], atol=0.02)
    assert assess(views, meters, dict(agreed, x="hold"))[0]["status"] == "hold"


def test_changed_or_clipped_spot_cannot_supply_stage_position():
    with pytest.raises(Inconclusive):
        strips([raw(12, 22), raw(23, 22), raw(36, 22)])
    views = [raw(2, 23)] * 3
    m = strips(views)
    assert (
        assess(views, m, dict(zip(("x", "y"), [LETTERS[a["bin"]] for a in m])))[0][
            "status"
        ]
        == "hold"
    )


def test_centroid_changes_inside_a_winning_strip():
    views = [raw(20, 20), raw(20, 20), raw(21.5, 20)]
    m = strips(views)
    fit, detail = assess(
        views, m, dict(zip(("x", "y"), [LETTERS[a["bin"]] for a in m]))
    )
    assert fit["status"] == "hold" and "moved" in detail["reason"]


def test_instrument_report_must_match_real_action_observation():
    import json
    from joint_mount_chd_strip_audit import ROOT, read, verify_instrument
    from joint_mount_chd_registered_focus import replay_sweeps

    folder = ROOT / "measured-position-zeiss-fs050"
    live = read(folder / "result.json")
    refs = replay_sweeps(folder, live)
    i, primary = next(
        (i, t)
        for i, t in enumerate(live["trace"])
        if "focus_reference" in t.get("instrument_reading", {})
    )
    action = dict(live["trace"][i + 1])
    assert (
        verify_instrument(folder, live, primary, None, refs, action)["status"]
        == "located"
    )
    prefix, payload = action["prompt"].split("{", 1)
    obs = json.loads("{" + payload)
    obs["camera_measurement"]["center_px"][0] += 1
    action["prompt"] = prefix + json.dumps(obs)
    with pytest.raises(AssertionError):
        verify_instrument(folder, live, primary, None, refs, action)
