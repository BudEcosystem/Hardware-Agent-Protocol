"""Exercise image provenance and specimen-independent exposure-limit scoring."""

from io import BytesIO
from types import SimpleNamespace

import numpy as np
from PIL import Image
import pytest

from joint_mount_chd_visual import render, ImageInspection
from rack_bead_focus import Inconclusive, exposure_limit_evidence


def native(a):
    buf = BytesIO()
    Image.fromarray(a).save(buf, format="PNG")
    return buf.getvalue()


def test_display_has_known_geometry_and_contrast():
    raw = np.full((48, 48), 500, dtype=np.uint16)
    raw[9, 35] = 1500
    view = np.asarray(Image.open(BytesIO(render(native(raw)))))
    assert view.shape == (650, 650, 3)
    assert (view[45 + 12 * 9 + 6, 45 + 12 * 35 + 6] == 255).all()
    assert (view[45 + 12 * 35 + 6, 45 + 12 * 9 + 6] == 0).all()
    assert render(native(raw)) != render(native(raw[:, ::-1]))


@pytest.mark.asyncio
async def test_changed_camera_frame_cannot_be_used_for_motion(tmp_path):
    p = tmp_path / "frames"
    p.mkdir()
    (p / "observed.png").write_bytes(b"substituted")
    agent = ImageInspection(None, folder=tmp_path)
    agent.last = dict(frame_id="observed", sha256="original")
    with pytest.raises(Inconclusive, match="receipt"):
        await agent.locate("unused", [])
    assert not (tmp_path / "visual-inputs").exists()


def test_dark_field_evidence_requires_matching_pose_gain_and_real_ceiling():
    gains = [0, 58]
    poses = {
        str(i): dict(light=g, focus=12, stage_x=6, stage_y=-3)
        for i, g in enumerate(gains)
    }
    data = [[dict(frame_id=str(i), peak_dn=p)] for i, p in enumerate((430, 960))]
    estimates = [
        dict(dial_deg=g, peak_dn=p, upper_dn=(p + 5) * 2 ** ((65 - g) / 50))
        for g, p in zip(gains, (430, 960))
    ]
    rig = SimpleNamespace(
        recorded_frame_angles=poses,
        camera_model=SimpleNamespace(volume=np.array([5000])),
    )

    def check():
        return exposure_limit_evidence(rig, data, estimates)["sufficient"]

    assert check()
    poses["0"]["stage_y"] += 1
    assert not check()
    poses["0"]["stage_y"] -= 1
    rig.camera_model.volume[0] = 12000
    assert not check()
    rig.camera_model.volume[0] = 5000
    estimates[0]["upper_dn"] -= 1
    assert not check()


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["pass", "weak peak", "fault"])
async def test_short_focus_only_retries_weak_optical_bracket(monkeypatch, scenario):
    from rack_bead_focus import FocusBracketError, Inspection

    requests = []

    async def measure(self, positions, stage):
        positions = list(positions)
        requests.append(positions)
        self.samples.extend(dict(stage=stage) for _ in positions)
        if len(requests) == 1 and scenario == "weak peak":
            raise FocusBracketError("weak test peak")
        if scenario == "fault":
            raise Inconclusive("stale frame")

    monkeypatch.setattr(Inspection, "focus", measure)
    agent = ImageInspection(None, folder=None, local_focus=True)
    agent.dials = {"focus": 49}
    full = tuple(range(-60, 61, 12))
    if scenario == "fault":
        with pytest.raises(Inconclusive, match="stale"):
            await agent.focus(full, "refine")
    else:
        await agent.focus(full, "refine")
    assert requests[0] == [12, 20, 28, 36, 44, 52, 60]
    assert requests[1:] == ([list(full)] if scenario == "weak peak" else [])
    if scenario == "weak peak":
        assert all(
            r["stage"] == "local bracket insufficient" for r in agent.samples[:7]
        )


@pytest.mark.asyncio
async def test_missing_model_reading_holds_position(tmp_path, monkeypatch):
    from hashlib import sha256
    import joint_mount_chd_visual

    async def invalid(_preview, _model):
        raise ValueError("malformed camera response")

    p = tmp_path / "frames"
    p.mkdir()
    blob = native(np.zeros((48, 48), dtype=np.uint16))
    (p / "fresh.png").write_bytes(blob)
    agent = ImageInspection(None, folder=tmp_path)
    agent.last = dict(frame_id="fresh", sha256=sha256(blob).hexdigest())
    monkeypatch.setattr(joint_mount_chd_visual, "locate", invalid)
    trace = []
    with pytest.raises(Inconclusive, match="no usable visual reading"):
        await agent.locate("unused", trace)
    assert not trace
    assert (tmp_path / "visual-inputs/fresh.png").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("interval", ["image localization", "action selection"])
async def test_stale_dial_read_stops_before_using_model_answer(interval):
    from unittest.mock import AsyncMock
    from rack_bead_focus import Inspection

    pose = dict(focus=0.0, stage_x=0.0, stage_y=0.0, light=0.0)
    op = SimpleNamespace(
        fault=None, call=AsyncMock(side_effect=lambda *a: pose.copy()), move=AsyncMock()
    )
    camera = Inspection(op)
    camera.capture = AsyncMock()
    camera.focus = AsyncMock()
    camera.last = dict(frame_id="f", bead_center_px=[16, 30], peak_dn=2400)
    camera.dials = pose.copy()
    actions = []

    async def locate(*_):
        if interval == "image localization":
            pose["stage_x"] += 1.0
        return [16, 30]

    async def decide(model, prompt, choices, trace):
        actions.append(choices[0])
        if len(actions) == 2 and interval == "action selection":
            pose["stage_y"] += 1.0
        return choices[0]

    camera.locate = locate
    with pytest.raises(Inconclusive, match=f"dial changed during {interval}"):
        await camera.inspect("model", [], decide)
    assert len(actions) == (1 if interval == "image localization" else 2)
    assert [c.args[0] for c in op.call.await_args_list] == ["read_dials"] * len(
        op.call.await_args_list
    )
    assert op.move.await_count == 1 and camera.focus.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "value", [None, {}, {"stage_x": 0}, float("nan"), True, RuntimeError("offline")]
)
async def test_missing_or_invalid_pose_cannot_authorize_motion(value):
    from unittest.mock import AsyncMock
    from rack_bead_focus import Inspection

    nominal = dict(focus=0.0, stage_x=0.0, stage_y=0.0, light=0.0)
    read = AsyncMock()
    if isinstance(value, Exception):
        read.side_effect = value
    else:
        read.return_value = (
            value
            if isinstance(value, dict) or value is None
            else {**nominal, "focus": value}
        )
    camera = Inspection(SimpleNamespace(fault=None, call=read))
    camera.dials = nominal
    with pytest.raises(Inconclusive, match="dial read"):
        await camera.verify_pose("action selection")


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", ["finish", RuntimeError("provider unavailable")])
async def test_no_valid_survey_choice_cannot_finish_or_move(reply):
    from unittest.mock import AsyncMock
    from rack_bead_focus import Inspection

    pose = dict(focus=0.0, stage_x=0.0, stage_y=0.0, light=0.0)
    op = SimpleNamespace(
        fault=None, call=AsyncMock(return_value=pose), move=AsyncMock()
    )
    inspection = Inspection(op)
    inspection.capture = AsyncMock()
    inspection.dials = pose.copy()
    inspection.last = dict(frame_id="frame", bead_center_px=[22, 23], peak_dn=2400)
    decision = (
        AsyncMock(return_value=reply)
        if isinstance(reply, str)
        else AsyncMock(side_effect=reply)
    )
    with pytest.raises(
        Inconclusive,
        match="unavailable acquisition tool|no usable acquisition decision",
    ):
        await inspection.inspect("model", [], decision)
    op.move.assert_not_awaited()


@pytest.mark.asyncio
async def test_small_pose_changes_accumulate_from_the_frame_reference():
    from unittest.mock import AsyncMock
    from rack_bead_focus import Inspection

    pose = dict(focus=14.0, stage_x=0.0, stage_y=0.0, light=0.0)
    op = SimpleNamespace(
        fault=None,
        call=AsyncMock(
            side_effect=[
                {**pose, "stage_x": 0.04},
                {**pose, "stage_x": 0.08},
            ]
        ),
    )
    camera = Inspection(op)
    camera.dials = pose
    await camera.verify_pose("recorded exposure")
    with pytest.raises(Inconclusive, match="stage_x dial changed"):
        await camera.verify_pose("image localization")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "peak, expected, description",
    [
        (2199, "adjust_light", "increase"),
        (2200, "finish", "within"),
        (3100, "finish", "within"),
        (3101, "adjust_light", "decrease"),
        (4095, "adjust_light", "decrease"),
    ],
)
async def test_stage_decision_reports_exposure_window_and_respects_hold(
    peak, expected, description
):
    from unittest.mock import AsyncMock
    from rack_bead_focus import Inspection, stage_decision_prompt

    pose = dict(focus=0, stage_x=0, stage_y=0, light=0)
    op = SimpleNamespace(
        fault=None, call=AsyncMock(return_value=pose), move=AsyncMock()
    )
    inspection = Inspection(op, prompt_builder=stage_decision_prompt)
    inspection.capture = inspection.focus = AsyncMock()
    inspection.turn = AsyncMock()
    inspection.dials = pose.copy()
    inspection.last = dict(frame_id="f", bead_center_px=[23.5, 23.5], peak_dn=peak)
    seen = []

    async def select(model, prompt, choices, trace):
        seen.append(choices)
        if len(seen) < 3:
            return choices[0]
        assert choices == [expected, "hold"]
        assert (
            f"{peak} counts" in prompt
            and "2200 to 3100" in prompt
            and description in prompt
        )
        return "hold"

    with pytest.raises(Inconclusive, match="model held"):
        await inspection.inspect("fixture", [], select)
    assert seen[:2] == [["survey_focus", "hold"], ["refine_focus", "hold"]]
    inspection.turn.assert_not_awaited()


def test_secondary_axis_reading_requires_the_measured_focus_and_gain():
    from joint_mount_chd_axis_readout import eligible

    reference = dict(focus=20.0, light=-4.0, signal_dn=100)
    pose = dict(focus=20.0, light=-4.0)
    assert eligible(reference, pose, 94)
    assert not eligible(None, pose, 100)
    assert not eligible(reference, dict(pose, focus=21), 100)
    assert not eligible(reference, dict(pose, light=1), 100)
    assert not eligible(reference, pose, 93.9)


@pytest.mark.asyncio
async def test_camera_failure_between_chart_readings_stops_the_confirmation(
    monkeypatch,
):
    from unittest.mock import AsyncMock
    import joint_mount_chd_axis_readout as axes

    pose = dict(focus=20, light=0, stage_x=0, stage_y=0)
    op = SimpleNamespace(fault=None, call=AsyncMock(return_value=pose))
    inspection = ImageInspection(op, folder=None)
    inspection.dials = pose.copy()
    inspection.score = 100
    inspection.returned_focus = dict(pose, signal_dn=100, frame_id="return")

    async def read(*_):
        op.fault = "lost camera"
        return dict(axis=0, result_id="first")

    reader = AsyncMock(side_effect=read)
    monkeypatch.setattr(axes, "read_axis", reader)
    trace = []
    with pytest.raises(Inconclusive, match="lost camera"):
        await axes.confirm_position(
            inspection, "fixture", b"", dict(frame_id="f", sha256="h"), trace
        )
    assert reader.await_count == 1 and len(trace) == 1
    assert "confirmed_measurement" not in trace[-1]
    assert all(c.args[0] == "read_dials" for c in op.call.await_args_list)


def test_exposure_uses_reachable_band_after_two_gain_observations():
    from rack_bead_focus import exposure_target_angle

    angle = 56.65435021346707
    peak = 2126
    target = exposure_target_angle(angle, peak)
    assert angle < target < 65
    # The observed positive-flank drive offset and downstream lag both fit.
    assert target + 0.0443 < 65
    assert 2200 < peak * 2 ** ((target - 1.346 - angle) / 50) < 3100
    assert exposure_target_angle(0, 589) > 65
    assert exposure_target_angle(0, 2650) == 0
    assert -65 < exposure_target_angle(0, 4095) < 0


def test_optical_grade_records_an_unproven_final_limit():
    import json
    from joint_mount_chd_foundation_dynamics import FOLDER
    from rack_bead_focus import grade
    from bead_volume import BeadCamera
    folder=FOLDER.parent/"simulation/13000/bearing-gravity/field-transfer-liu-row-13-axes"
    r=json.loads((folder/"result.json").read_bytes())
    rig=SimpleNamespace(camera_model=BeadCamera(field="liu-row-13"),dials=lambda:r["final_dials"],
                        recorded_frame_angles=r["transmission"]["exposure_dials"])
    bursts=[c["result"] for c in r["calls"] if c["name"]=="stream_frames"]
    assert r["answer"]["outcome"]=="exposure_limited" and not grade(r,rig,bursts)
    assert len(r["exposure_limit_evidence"]["verified_gain_frames"])==2
    assert r["exposure_limit_evidence"]["source_signal_ceiling_dn"]>2200
    assert abs(r["specimen_check"]["error_voxels"][2])>1.25


def test_native_sampling_rejects_missing_return_or_extra_travel(tmp_path):
    import json
    from joint_mount_chd_bearing_audit import ROOT
    from joint_mount_chd_detector_audit import check_sampling

    folder = ROOT / "detector-sampling-liu-row-13"
    result = json.loads((folder / "result.json").read_bytes())
    data = json.loads((folder / "detector-sampling.json").read_bytes())
    (tmp_path / "mechanics.json").symlink_to(folder / "mechanics.json")
    path = tmp_path / "detector-sampling.json"
    path.write_text(json.dumps(data))
    assert check_sampling(tmp_path, result)
    for corrupted in (dict(data, command_limit_deg=65), dict(data, return_frames=[])):
        path.write_text(json.dumps(corrupted))
        with pytest.raises(AssertionError):
            check_sampling(tmp_path, result)
