"""Exercise local recovery request binding, shutter gaps, and inhibition after partial travel."""

import asyncio
import json
from hashlib import sha256
from types import SimpleNamespace
import pytest

from joint_mount_chd_workcell_mount_trial import acceptance
import joint_mount_chd_recovery as recovery
from joint_mount_chd_camera_loss import AXES
from joint_mount_chd_mount_cone import CandidateLayout, LAYOUT
from joint_mount_chd_seat_target import register_seat
from pickup_rack import target
from rack_bead_focus import Inconclusive


def reading(seq, value):
    return dict(
        epoch="device",
        sequence=seq,
        acquiredAt="2026-12-04T00:00:00Z",
        quality="valid",
        value=value,
    )


def frame(folder, seq, epoch="camera"):
    fid = f"{epoch}-{seq}"
    data = fid.encode()
    (folder / "frames" / (fid + ".png")).write_bytes(data)
    return dict(frame_id=fid, seq=seq, sha256=sha256(data).hexdigest())


@pytest.mark.parametrize(
    "failure,expected_moves",
    [
        ("none", 2),
        ("pixel_after_withdraw", 1),
        ("wrist_after_withdraw", 1),
        ("dial_before_withdraw", 0),
        ("old_arm_epoch", 0),
        ("old_camera_epoch", 0),
        ("gap_inside_burst", 0),
        ("replayed_shutter", 0),
        ("wrong_observed_pose", 0),
        ("dropped_lease", 0),
        ("wrong_last_operation", 0),
    ],
)
def test_require_readback_at_each_boundary(
    tmp_path, monkeypatch, failure, expected_moves
):
    (tmp_path / "frames").mkdir()
    layout = CandidateLayout.read(LAYOUT)
    pose = register_seat(layout, target(80, seated=True, roll=-24))
    previous = dict(
        phase="turn focus",
        target=pose,
        state="completed",
        lease=failure != "dropped_lease",
        operation_id="survey",
    )
    op = SimpleNamespace(
        moves=[previous],
        seat="focus",
        fault=None,
        twin=SimpleNamespace(layout=layout, stations={"focus": 80}),
        digest=layout.identity,
    )
    op.operator = op
    dial = reading(0, json.dumps(dict.fromkeys(AXES, 0)))

    async def dials(operator):
        return dial

    monkeypatch.setattr(recovery, "dial_observation", dials)
    inspection = object.__new__(recovery.RecoveryInspection)
    inspection.op = op
    inspection.folder = inspection.mailbox = tmp_path
    inspection.window = 5
    inspection.last = frame(tmp_path, 0)

    async def joints():
        return reading(0, pose)

    op.joints = joints

    async def move(phase, q):
        op.moves.append(
            dict(
                phase=phase, target=q, state="completed", lease=True, operation_id=phase
            )
        )

    op.move = move
    count = 0

    async def snap():
        nonlocal count
        count += 1
        q = op.moves[-1]["target"].copy()
        if failure == "wrong_observed_pose" and count == 2:
            q[0] += 1
        if failure == "wrist_after_withdraw" and count == 3:
            q[-1] += 0.011
        a = reading(count, q)
        if failure == "old_arm_epoch" and count == 2:
            a["epoch"] = "restarted"
        angles = dict.fromkeys(AXES, 0)
        if failure == "dial_before_withdraw" and count == 2:
            angles["focus"] = 0.06
        # A camera can skip shutters between independently requested bursts.
        start = count * 10
        seq = [start, start + 1, start + 2]
        if failure == "gap_inside_burst" and count == 2:
            seq[-1] += 1
        if failure == "replayed_shutter" and count == 2:
            seq = [12, 13, 14]
        images = [
            frame(
                tmp_path,
                s,
                "new" if failure == "old_camera_epoch" and count == 2 else "camera",
            )
            for s in seq
        ]
        if failure == "pixel_after_withdraw" and count == 3:
            (tmp_path / "frames" / (images[0]["frame_id"] + ".png")).write_bytes(
                b"wrong"
            )
        return dict(joints=a, dials=reading(count, json.dumps(angles)), frames=images)

    inspection.snapshot = snap
    publish = recovery.publish

    def respond(path, offer):
        publish(path, offer)
        request = recovery.request_for(offer)
        if failure == "wrong_last_operation":
            request["last_operation"] = "old"
        publish(tmp_path / "request.json", request)

    monkeypatch.setattr(recovery, "publish", respond)
    with pytest.raises(Inconclusive):
        asyncio.run(inspection.interrupt_image(b"image", "test"))
    result = json.loads((tmp_path / "recovery.json").read_bytes())
    assert result["state"] == ("parked" if failure == "none" else "stopped")
    assert result["operations"] == op.moves[1:] and len(op.moves) - 1 == expected_moves
    assert [m["phase"] for m in result["operations"]] == ["withdraw focus", "park"][
        :expected_moves
    ]


def test_recovery_request_is_bound_and_written_once(tmp_path):
    offer = dict(
        work_order="run", offer_id="id", assembly="a", last_operation="op", frame="f"
    )
    recovery.publish(tmp_path / "offer.json", offer)
    recovery.send_request(tmp_path)
    request = (tmp_path / "request.json").read_bytes()
    with pytest.raises(FileExistsError):
        recovery.send_request(tmp_path)
    assert (tmp_path / "request.json").read_bytes() == request
    assert json.loads(request) == dict(command="withdraw_focus_and_park", **offer)
