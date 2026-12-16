"""Exercise camera receipt gating and the interpretation of successive dial readings."""

import asyncio
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from joint_mount_chd_camera_loss import AXES, compare_dials
from joint_mount_chd_camera_steps import CameraSteps, setpoints


def reading(seq, angle):
    return dict(
        epoch="spindles",
        sequence=seq,
        quality="valid",
        acquiredAt="2026-12-04T10:00:00Z",
        value=json.dumps(dict.fromkeys(AXES, 0) | dict(focus=angle)),
    )


def test_net_displacement_and_intermediate_motion_have_separate_evidence():
    start = reading(1, 0)
    result = compare_dials(start, [reading(2, -3), reading(3, 0)])
    assert result["status"] == "within_window" and result["continued_motion_observed"]
    for bad in (
        None,
        reading(2, 0),
        reading(3, 0) | dict(epoch="restarted"),
        reading(3, 0) | dict(quality="stale"),
        reading(3, False),
        reading(3, 0) | dict(acquiredAt="2026-12-04T10:00:00"),
    ):
        assert (
            compare_dials(start, [reading(2, -2), bad])["status"]
            == "insufficient_evidence"
        )


@pytest.mark.parametrize(
    "start,target", [(0, -60), (-64, 64), (64, -64), (0, 8), (0, 0)]
)
def test_setpoints_keep_both_signs_within_eight_degrees(start, target):
    path = setpoints(start, target)
    assert path[-1] == target and all(
        abs(b - a) <= 8 for a, b in zip([start, *path], path)
    )


@pytest.mark.parametrize(
    "failure",
    [
        "none",
        "replayed",
        "changed_pixels",
        "dial_miss",
        "missing_burst",
        "earlier_camera",
        "stale_dial",
        "other_dial",
        "creeping_dial",
    ],
)
def test_no_later_setpoint_after_an_unacknowledged_camera_step(tmp_path, failure):
    frames = tmp_path / "frames"
    frames.mkdir()
    initial_frame = dict(
        seq=8 if failure == "earlier_camera" else 0,
        frame_id="camera-8" if failure == "earlier_camera" else "camera-0",
    )
    calls, targets = [
        dict(name="stream_frames", state="completed", result=[initial_frame])
    ], []

    async def arm_read(*args, **kwargs):
        return {"observation": dict(epoch="arm", quality="valid", value=[0] * 4)}

    async def spindle_read(*args, **kwargs):
        obs = reading(
            1 if failure == "stale_dial" and len(targets) == 2 else len(targets),
            (targets[-1] if targets else 0)
            + (4 if len(targets) == 2 and failure == "dial_miss" else 0),
        )
        vals = json.loads(obs["value"])
        if failure == "other_dial" and len(targets) == 2:
            vals["light"] -= 0.8
        if failure == "creeping_dial":
            vals["stage_x"] += 0.03 * len(targets)
        obs["value"] = json.dumps(vals)
        return {"observation": obs}

    async def drive(knob, target):
        targets.append(target)
        base = 1 + 8 * (len(targets) - 1)
        if len(targets) == 2 and failure == "replayed":
            base = 0
        images = []
        for seq in range(base, base + 8):
            fid = f"camera-{seq}"
            blob = fid.encode()
            (frames / (fid + ".png")).write_bytes(blob)
            images.append(dict(frame_id=fid, seq=seq, sha256=sha256(blob).hexdigest()))
        if len(targets) == 2 and failure == "changed_pixels":
            (frames / (images[-1]["frame_id"] + ".png")).write_bytes(b"corrupted")
        if len(targets) != 2 or failure != "missing_burst":
            calls.append(
                dict(
                    name="stream_frames",
                    state="completed",
                    result=images,
                    operation=f"cam-{len(targets)}",
                )
            )
        return dict(
            first_frame=images[0]["frame_id"], last_frame=images[-1]["frame_id"]
        )

    operator = SimpleNamespace(
        optical=SimpleNamespace(
            devices={"spindles": "spindle"}, rpc=spindle_read, calls=calls
        ),
        rpc=arm_read,
        did="arm",
        drive_knob=drive,
    )
    bounded = CameraSteps(operator, tmp_path)
    if failure == "none":
        asyncio.run(bounded.drive("focus", 24))
        assert targets == [8, 16, 24]
    else:
        with pytest.raises(ValueError, match="unacknowledged"):
            asyncio.run(bounded.drive("focus", 24))
        assert (
            targets == ([8] if failure == "earlier_camera" else [8, 16])
            and bounded.records[-1]["steps"][-1]["state"] == "unacknowledged"
        )
