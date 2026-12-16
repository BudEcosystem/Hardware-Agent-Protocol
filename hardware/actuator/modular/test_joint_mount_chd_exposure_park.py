"""Exposure-limit closeout depends on the measured seat and downstream readback."""

import asyncio
import json
from types import SimpleNamespace

import pytest

import joint_mount_chd_exposure_park as finish
from joint_mount_chd_mount_cone import CandidateLayout, LAYOUT
from joint_mount_chd_seat_target import register_seat


@pytest.mark.parametrize(
    "fault",
    [
        "none",
        "creeping_dial",
        "lost_encoder",
        "wrong_station",
        "inconclusive",
        "drifting_seat",
    ],
)
def test_exposure_limit_remains_attached_to_original_frame(
    tmp_path, monkeypatch, fault
):
    science = "unresolved" if fault == "inconclusive" else "exposure_limited"

    async def inspect(*args):
        return science, "optical report"

    monkeypatch.setattr(finish.SteppedInspection, "inspect", inspect)
    run = object.__new__(finish.ParkAfterLimit)
    layout = CandidateLayout.read(LAYOUT)
    target = finish.target
    station = 65
    seat = "focus" if fault == "wrong_station" else "light"
    op = SimpleNamespace(
        moves=[
            dict(
                phase="turn light",
                state="completed",
                lease="lease",
                operation_id="last",
            )
        ],
        seat=seat,
        twin=SimpleNamespace(stations={"light": station}, layout=layout),
        fault=None,
    )
    op.operator = op
    q = register_seat(layout, target(station, seated=True, roll=48))
    time = 0

    def obs(seq, value):
        return dict(
            epoch="fixture",
            sequence=seq,
            acquiredAt="2026-12-04T00:00:00Z",
            quality="valid",
            value=value,
        )

    async def joints():
        nonlocal time
        time += 1
        row = obs(time, q.copy())
        if fault == "drifting_seat" and time == 1:
            row["value"][0] += 0.018
        if fault == "lost_encoder" and len(op.moves) == 2:
            row["epoch"] = "restart"
        return row

    axes = dict(stage_x=-30, stage_y=20, focus=40, light=47)

    async def dials(_):
        delta = 0.1 if fault == "creeping_dial" and len(op.moves) == 2 else 0
        return obs(time, json.dumps(dict(axes, stage_y=20 + delta)))

    async def move(phase, go):
        nonlocal q
        q = list(go)
        op.moves.append(dict(phase=phase, operation_id=phase))

    op.joints = joints
    op.move = move
    monkeypatch.setattr(finish, "dial_observation", dials)
    run.op, run.folder, run.last = op, tmp_path, dict(frame_id="camera-10")
    run.dials = axes
    run.light_bounds = [
        dict(upper_dn=1800, dial_deg=0),
        dict(upper_dn=1800, dial_deg=47),
    ]
    assert asyncio.run(run.inspect()) == (science, "optical report")
    trace = tmp_path / "exposure-park.json"
    if fault == "inconclusive":
        assert len(op.moves) == 1 and not trace.exists()
        return
    result = json.loads(trace.read_bytes())
    assert result["submitted_frame"] == "camera-10"
    phases = [m["phase"] for m in result["operations"]]
    if fault == "none":
        assert (
            phases == ["withdraw light", "park"]
            and result["state"] == "parked"
            and not op.fault
        )
    else:
        assert phases == (
            [] if fault in ("wrong_station", "drifting_seat") else ["withdraw light"]
        )
        assert result["state"] == "stopped" and op.fault
