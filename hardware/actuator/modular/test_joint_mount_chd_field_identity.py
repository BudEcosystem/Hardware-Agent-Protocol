from io import BytesIO
import numpy as np
import pytest
from PIL import Image

from joint_mount_chd_edge_probe import edge_direction, features, overlap
from joint_mount_chd_registered_spot import window
from joint_mount_chd_field_identity import knots, qualify
from rack_bead_focus import Inconclusive


def sensor(x, y, *, rival=False):
    yy, xx = np.indices((48, 48), dtype=float)
    a = 12 + 170 * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / 4)
    if rival:
        a += 220 * np.exp(-((xx - 8) ** 2 + (yy - 36) ** 2) / 5)
    return np.rint(a).astype(np.uint16)


def raw(a):
    b = BytesIO()
    Image.fromarray(a).save(b, format="PNG")
    return b.getvalue()


def test_edges_motion_and_corners():
    im = sensor(23, -0.5)
    assert edge_direction(features(im)) == ("stage_y", -1)
    assert edge_direction(features(sensor(0, 0))) is None
    assert edge_direction([[20, 0, 30], [47, 20, 25]]) is None
    assert overlap(im, sensor(23, 9.5), [0, -10]) > 0.99
    assert overlap(np.ones((48, 48)), im, [0, 0]) is None


def test_predict_staged_matched_patch_and_refuse_wrong_feature():
    q = dict(stage_x=0, stage_y=0, focus=4, light=0)
    old = raw(sensor(15, 25))
    new = raw(sensor(23, 25, rival=True))
    pose = dict(q, stage_x=-32)
    _, fit = window(new, old, [15, 25], q, pose)
    assert fit["residual_px"] < 0.1 and fit["patch_correlation"] > 0.99
    with pytest.raises(Inconclusive):
        window(raw(sensor(26, 25, rival=True)), old, [15, 25], q, pose)
    with pytest.raises(Inconclusive):
        window(new, old, [15, 25], q, dict(pose, focus=5))
    with pytest.raises(Inconclusive):
        window(new, old, [15, 25], q, dict(pose, stage_x=float("nan")))


def test_continuous_exclusion_agrees_with_real_camera():
    assert knots(20, 1.5, 0.5) == [18.5, 19.5, 20.5, 21.5]
    e = qualify("zeiss-fs100")
    assert len(e["cells"]) == 36 and e["min_source_gap"] > 140
    assert e["max_observed_filtered_delta_dn"] < e["admissible_uniform_pixel_error_dn"]
    assert e["min_observed_centroid_radius_px"] > 10


def test_calibrated_gain_and_distinct_plane():
    from joint_mount_chd_registered_focus import measure_plane

    pose = dict(stage_x=0, stage_y=0, focus=20, light=0)
    bright = dict(pose, light=50)
    a = sensor(20, 23)
    b = raw(2 * a)
    _, fit = window(b, raw(a), [20, 23], pose, bright, calibrated_gain=True)
    assert abs(fit["contrast_ratio"] - 1) < 1e-3
    with pytest.raises(Inconclusive):
        window(b, raw(a), [20, 23], pose, bright)
    with pytest.raises(Inconclusive):
        window(
            raw(np.minimum(4095, a * 50)),
            raw(a),
            [20, 23],
            pose,
            bright,
            calibrated_gain=True,
        )
    anchor = dict(xy=[20, 23], dials=pose)
    measured = measure_plane(
        raw(sensor(23, 24, rival=True)), anchor, dict(pose, focus=31)
    )
    assert measured["xy"] == [23, 24] and measured["global_xy"] == [8, 36]
    with pytest.raises(Inconclusive):
        measure_plane(b, anchor, dict(pose, stage_x=1))


@pytest.mark.asyncio
async def test_edge_choice_cannot_move_after_fault(monkeypatch):
    import json
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from joint_mount_chd_bearing_audit import ROOT
    from joint_mount_chd_edge_probe import EdgeProbe
    from joint_mount_chd_visual import ImageInspection

    folder = ROOT / "edge-probe-zeiss-fs100"
    p = json.loads((folder / "edge-probe.json").read_bytes())
    result = json.loads((folder / "result.json").read_bytes())
    burst = next(
        c
        for c in result["calls"]
        if c["name"] == "stream_frames" and c["result"][-1]["frame_id"] == p["frame_id"]
    )
    op = SimpleNamespace(
        calls=[burst], fault=None, call=AsyncMock(return_value=p["start"])
    )
    cam = EdgeProbe(op, folder=folder)
    cam.last = burst["result"][-1]
    cam.dials = p["start"]
    trace = [
        dict(
            frame_id=p["frame_id"],
            native_spot_fit=dict(reason="truncated fitting window"),
        )
    ]
    monkeypatch.setattr(
        ImageInspection, "locate", AsyncMock(side_effect=Inconclusive("edge"))
    )

    async def disconnect(_model, _prompt, _choices, t):
        op.fault = "camera disconnected"
        t.append(dict(result_id="late", action="inspect_edge"))
        return "inspect_edge"

    cam.decision = disconnect
    with pytest.raises(Inconclusive, match="camera disconnected"):
        await cam.locate("fixture", trace)
    assert all(c.args[0] == "read_dials" for c in op.call.await_args_list)
    assert not cam.probe["moves"]


def test_tracked_focus_replay_rejects_changed_camera_score(tmp_path):
    import json
    from joint_mount_chd_bearing_audit import ROOT
    from joint_mount_chd_registered_focus import replay_sweeps

    folder = ROOT / "registered-focus-zeiss-fs000"
    result = json.loads((folder / "result.json").read_bytes())
    (tmp_path / "frames").symlink_to(folder / "frames")
    sweeps = json.loads((folder / "tracked-focus.json").read_bytes())
    file = tmp_path / "tracked-focus.json"
    file.write_text(json.dumps(sweeps))
    assert replay_sweeps(tmp_path, result)
    sweeps[0]["observations"][2]["rows"][0]["signal"] += 0.1
    file.write_text(json.dumps(sweeps))
    with pytest.raises(AssertionError):
        replay_sweeps(tmp_path, result)


def test_numeric_projection_winner_can_be_visually_indistinguishable():
    import json
    from joint_mount_chd_bearing_audit import ROOT
    from joint_mount_chd_chart_visibility import observation

    folder = ROOT / "registered-focus-zeiss-fs050-first"
    r = json.loads((folder / "result.json").read_bytes())
    x, y = r["trace"][-2:]
    frame = (folder / "frames" / (x["frame_id"] + ".png")).read_bytes()
    a, b = observation(frame, x), observation(frame, y)
    assert (
        a["numeric_correct"]
        and not a["chart_supports_reading"]
        and a["visible_winners"] == ["D", "E"]
    )
    assert not b["numeric_correct"] and b["visible_winners"] == ["E"]
