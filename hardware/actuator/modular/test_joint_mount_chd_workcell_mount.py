"""Exercise mount calibration, physical torque signs and refusal readback failures."""

import asyncio
from pathlib import Path
from unittest.mock import patch
import json

import mujoco
import numpy as np
import pytest

from joint_mount_chd_mount_cone import CandidateLayout, LAYOUT
from joint_mount_chd_foundation_registration import HomeRegistration
from joint_mount_chd_workcell_mount import InclinedMount, INSTALLATION
from joint_mount_chd_refusal_readback import ReadbackInspection, validate_readback
from joint_mount_chd_fractional_grid import IndexedInspection
from rack_bead_focus import Inconclusive
from twin import Twin


def test_native_gravity_and_load_envelope_at_nonzero_mount():
    plant = Twin(CandidateLayout.read(LAYOUT))
    mount = InclinedMount(8, 170)
    mount.configure(plant)
    token = INSTALLATION.set(mount)
    try:
        reg = HomeRegistration(plant.layout, [])
        np.testing.assert_allclose(reg.model.opt.gravity, plant.model.opt.gravity)
        np.testing.assert_allclose(reg.moment(np.zeros(4)), reg.home)
    finally:
        INSTALLATION.reset(token)
    q = np.random.default_rng(42).uniform(-60, 60, (24, 4))
    actual = mount.gravity_torques(plant, np.radians(q))
    for i, pose in enumerate(q):
        static = plant.state(pose)
        np.testing.assert_allclose(actual[i], -static.qfrc_bias, atol=1e-10, rtol=0)
        v = mount.demands(plant, static, 0.0)
        jac = np.empty((3, 4))
        tcp = static.site("tcp")
        for z in (0.025, 0.0375, 0.05):
            mujoco.mj_jac(
                plant.model,
                static,
                jac,
                None,
                tcp.xpos + z * tcp.xmat.reshape(3, 3)[:, 2],
                plant.model.body("flange").id,
            )
            assert np.all(
                abs(static.qfrc_bias) + 10 * np.linalg.norm(jac, axis=0) <= v + 1e-10
            )


def test_readback_failure_preserves_refusal_and_prior_frame(tmp_path):
    class Operator:
        fault = "original holding refusal"
        last_turn = (0, None, dict(knob="stage_x", target_deg=10))
        moves = [dict(state="failed")]

        async def joints(self):
            raise OSError("arm readback unavailable")

        async def call(self, name, **_):
            if name == "read_dials":
                return dict(focus=2, light=0, stage_x=0, stage_y=0)
            if name == "stream_frames":
                return {"error": "camera offline"}
            raise AssertionError(name)

    inspection = object.__new__(ReadbackInspection)
    inspection.op = Operator()
    inspection.folder = tmp_path
    inspection.last = dict(frame_id="previous", seq=20)
    with patch.object(
        IndexedInspection, "inspect", side_effect=Inconclusive(Operator.fault)
    ):
        with pytest.raises(Inconclusive, match=Operator.fault):
            asyncio.run(inspection.inspect(None, [], None))
    r = json.loads((tmp_path / "refusal-readback.json").read_bytes())
    assert not r["readback_complete"] and set(r["errors"]) == {"after", "frames"}
    assert r["dials"]["focus"] == 2 and inspection.last["frame_id"] == "previous"


def test_stale_readbacks_are_marked_unusable(tmp_path):
    sample = dict(
        value=[0] * 4,
        quality="valid",
        epoch="a",
        sequence=7,
        acquiredAt="2026-01-01T00:00:00Z",
    )
    report = dict(
        before=sample,
        after=sample,
        dials={},
        frames=[dict(seq=i, frame_id=str(i)) for i in (98, 99, 100)],
        errors={},
    )
    validate_readback(report, dict(seq=100), tmp_path)
    assert (
        set(report["errors"]) == {"after", "dials", "frames"}
        and not report["readback_complete"]
    )


def test_endpoint_state_requires_ordered_same_epoch_encoder_observations():
    from joint_mount_chd_refusal_state import (
        ENCODER_COUNT_DEG,
        endpoint_summary,
        terminal_state,
    )

    b = dict(
        value=[0.0] * 4,
        epoch="boot-1",
        sequence=1,
        quality="valid",
        acquiredAt="2026-12-04T00:00:00+00:00",
    )
    a = b | dict(sequence=2, value=[ENCODER_COUNT_DEG, 0, 0, 0])
    assert endpoint_summary(b, a)["net_arm_endpoint"] == "same_endpoint"
    a["value"] = [-36.94, 0, 0, 0]
    assert endpoint_summary(b, a)["net_arm_endpoint"] == "different_endpoint"
    for fault in (
        None,
        a | {"epoch": "boot-2"},
        a | {"quality": "unknown"},
        b,
        a | {"value": [False, 0, 0, 0]},
        a | {"value": [float("nan")] * 4},
    ):
        assert endpoint_summary(b, fault)["net_arm_endpoint"] == "insufficient_evidence"
    last = dict(
        operation_id="failed-move",
        phase="insert stage_x",
        state="failed",
        effect="none",
        error=dict(mayHaveActed=False),
    )
    record = dict(
        knob="stage_x",
        before=b,
        after=a,
        final_arm_operation=last,
        phases=[dict(state="completed", phase="withdraw focus"), last],
        errors={},
    )
    state = terminal_state(record)
    assert (
        state["last_primitive_effect"] == "none"
        and state["net_arm_endpoint"] == "different_endpoint"
    )
    assert (
        state["completed_phases"] == ["withdraw focus"]
        and state["inspection_outcome"] == "unresolved"
    )


def test_interrupted_work_order_keeps_its_installation_receipt(tmp_path):
    from joint_mount_chd_workcell_mount_trial import acquire, acceptance
    import joint_mount_chd_workcell_mount_trial as trial

    output = tmp_path / "trial"
    with patch.object(
        trial, "model_digest", return_value=acceptance.CHECKPOINT
    ), patch.object(
        acceptance, "run_case", side_effect=RuntimeError("camera disconnected")
    ):
        with pytest.raises(RuntimeError, match="camera disconnected"):
            asyncio.run(acquire(output, "stage"))
    receipt = json.loads((output / "installation.json").read_bytes())
    assert receipt["state"] == "interrupted" and receipt["error_type"] == "RuntimeError"
    assert receipt["ended_at"] >= receipt["started_at"] and INSTALLATION.get() is None
