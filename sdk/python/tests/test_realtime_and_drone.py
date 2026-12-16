"""End-to-end tests for io.bhms/realtime.v1, 200 Hz Quadcopter Drone, 6-DOF dynamic frames, and device.md/1.0."""

from __future__ import annotations

import asyncio
import math
import sys
import time
from pathlib import Path

import pytest

from bhms.client.client import Client
from bhms.extensions.frames import FramesExtension
from bhms.extensions.realtime import (
    REALTIME_EXT_ID,
    REALTIME_EXT_KEY,
    decode_rt_frame,
    encode_rt_frame,
)
from bhms.protocol.errors import BhmsError
from bhms.runtime.manuals import DEVICE_MD_FORMAT, ManualDocument, render_device_md, validate_device_md
from bhms.testing.memory import connect_in_process

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "examples" / "bhms" / "drone"))
from drone_server import build_drone_server  # noqa: E402


async def test_drone_200hz_realtime_prearm_cbf_deadman_stop_lockout_and_6dof_frames():
    srv, plant, rt, frames = build_drone_server(
        pre_arm_duration_ms=40,
        pre_arm_min_frames=5,
        deadman_ms=100,
        rate_hz=200.0,
    )
    await srv.start()
    try:
        async with await Client.from_transport(await connect_in_process(srv.rpc)) as client:
            assert client.server is not None
            exts = client.server.capabilities.extensions or {}
            assert REALTIME_EXT_KEY in exts
            assert "io.bhms/frames.v1" in exts

            # 1. System-2 takeoff (requires lease + fresh battery_pct)
            lease = (await client.leases_acquire(["drone-1", "drone-1/flight_controller"], 10_000)).lease
            op = await client.actions_invoke(
                "drone-1", "takeoff", {"altitude_m": 5.0},
                operation_key="drone-takeoff-1", lease_id=lease.lease_id, wait_ms=5000,
            )
            assert op.operation.state == "completed"
            assert plant.z_m == pytest.approx(5.0, abs=0.2)
            assert plant.flight_mode == "HOVER"

            # 2. Open System-1 200 Hz velocity_body channel
            opened = await client.request(
                f"{REALTIME_EXT_ID}/channels/open",
                {"deviceId": "drone-1", "channel": "velocity_body", "leaseId": lease.lease_id},
            )
            ch = opened["channel"]
            cid = ch["channelId"]
            assert ch["state"] == "pre_arm"
            assert ch["fence"] == lease.fence

            # 3. PX4-style pre-arm warmup: first frame does not arm prematurely
            r1 = await client.request(
                f"{REALTIME_EXT_ID}/channels/setpoint",
                {"channelId": cid, "fence": lease.fence, "sequence": 1, "setpoint": {"vx": 1.0, "vy": 0.0, "vz": 0.0, "yaw_rate": 0.0}},
            )
            assert r1["state"] == "pre_arm"
            assert r1["applied"] is False

            # Stream continuous 200 Hz frames across warmup and active offboard flight
            seq = 1
            armed_seen = False
            for _ in range(30):
                seq += 1
                await asyncio.sleep(0.005)
                res = await client.request(
                    f"{REALTIME_EXT_ID}/channels/setpoint",
                    {"channelId": cid, "fence": lease.fence, "sequence": seq,
                     "setpoint": {"vx": 2.0, "vy": 0.0, "vz": 0.0, "yaw_rate": 15.0}},
                )
                if res["state"] == "armed":
                    armed_seen = True
            assert armed_seen
            assert plant.flight_mode == "OFFBOARD"
            assert plant.setpoints_applied >= 10
            assert plant.x_m > 0.0

            # 4. Safety Barrier (CBF): excessive 50 m/s command is clamped cleanly to <= 8 m/s
            seq += 1
            clamped_res = await client.request(
                f"{REALTIME_EXT_ID}/channels/setpoint",
                {"channelId": cid, "fence": lease.fence, "sequence": seq,
                 "setpoint": {"vx": 50.0, "vy": 50.0, "vz": 25.0, "yaw_rate": 400.0}},
            )
            assert clamped_res["clamped"] is True
            eff = clamped_res["effectiveSetpoint"]
            assert math.hypot(eff["vx"], eff["vy"]) <= 8.001
            assert eff["vz"] <= 4.001
            assert eff["yaw_rate"] <= 90.001

            # 5. VLA Action Chunk ingestion (10-step chunk played at 200 Hz)
            seq += 1
            chunk_res = await client.request(
                f"{REALTIME_EXT_ID}/channels/setpoint",
                {
                    "channelId": cid,
                    "fence": lease.fence,
                    "sequence": seq,
                    "chunkHz": 200.0,
                    "chunk": [{"vx": 1.0, "vy": 0.0, "vz": 0.0, "yaw_rate": 0.0} for _ in range(8)],
                },
            )
            assert chunk_res["applied"] is True
            assert chunk_res["bufferedSteps"] == 7

            # 6. Dynamic 6-DOF FramesExtension: world -> drone_body -> gimbal_cam
            pose_tf = await client.request(
                "io.bhms.frames.v1/transform_pose",
                {
                    "sourceFrame": "gimbal_cam",
                    "targetFrame": "world",
                    "unit": "m",
                    "pose": {"position": {"x": 0.0, "y": 0.0, "z": 0.0}, "orientation": [0.0, 0.0, 0.0, 1.0]},
                },
            )
            assert pose_tf["frame"] == "world"
            assert pose_tf["pose"]["position"]["z"] == pytest.approx(plant.z_m - 0.05, abs=0.15)

            # 7. Stats report jitter percentiles
            stats = (await client.request(f"{REALTIME_EXT_ID}/channels/stats", {"channelId": cid}))["stats"]
            assert stats["appliedFrames"] >= 10
            assert stats["clampedFrames"] >= 1
            assert stats["dispatchLatency"]["count"] >= 10

            # 8. Deadman watchdog: stop sending for > deadman_ms (100 ms) -> autonomous hover failsafe!
            await asyncio.sleep(0.18)
            assert plant.flight_mode == "HOVER"
            assert plant.failsafe_count >= 1
            with pytest.raises(BhmsError) as ei:
                await client.request(
                    f"{REALTIME_EXT_ID}/channels/setpoint",
                    {"channelId": cid, "fence": lease.fence, "sequence": seq + 1, "setpoint": {"vx": 1.0}},
                )
            assert ei.value.bhms_code == "PRECONDITION_FAILED"

            # 9. Emergency stop latches post-stop lockout across BOTH Core actions and Realtime channels!
            stops = (await client.stop("emergency-test", device_ids=["drone-1"], wait_ms=2000)).stops
            assert stops[0].outcome == "confirmed"
            assert plant.flight_mode == "EMERGENCY_CUT"
            assert plant.armed is False

            # Cannot takeoff or open realtime channel while locked out!
            lease2 = (await client.leases_acquire(["drone-1", "drone-1/flight_controller"], 10_000)).lease
            with pytest.raises(BhmsError) as ei_lock:
                await client.actions_invoke("drone-1", "takeoff", {"altitude_m": 2.0}, lease_id=lease2.lease_id)
            assert ei_lock.value.bhms_code == "PRECONDITION_FAILED"

            with pytest.raises(BhmsError) as ei_rt_lock:
                await client.request(
                    f"{REALTIME_EXT_ID}/channels/open",
                    {"deviceId": "drone-1", "channel": "velocity_body", "leaseId": lease2.lease_id},
                )
            assert ei_rt_lock.value.bhms_code == "PRECONDITION_FAILED"

            # 10. Explicit re-arm clears lockout
            rearm_op = await client.actions_invoke(
                "drone-1", "rearm", {"confirm_safe": True}, operation_key="rearm-1",
                lease_id=lease2.lease_id, wait_ms=2000,
            )
            assert rearm_op.operation.state == "completed"
            op2 = await client.actions_invoke(
                "drone-1", "takeoff", {"altitude_m": 2.5},
                operation_key="drone-takeoff-2", lease_id=lease2.lease_id, wait_ms=5000,
            )
            assert op2.operation.state == "completed"
            assert plant.z_m == pytest.approx(2.5, abs=0.2)
    finally:
        await srv.close()


def test_compact_rt_binary_frame_roundtrip():
    raw = encode_rt_frame("rt-abc123", 42, 7, (1.5, -0.25, 0.0, 12.5), execute_at_ns=123456789, flags=3)
    cid, seq, fence, exec_ns, flags, vals = decode_rt_frame(raw)
    assert cid == "rt-abc123"
    assert seq == 42
    assert fence == 7
    assert exec_ns == 123456789
    assert flags == 3
    assert vals == pytest.approx((1.5, -0.25, 0.0, 12.5))


def test_frames_alternate_fresh_path_and_vector_rotation():
    fe = FramesExtension()
    # Direct edge expires immediately; alternate path via intermediate frame stays fresh
    fe.set_transform("world", "tool", (10.0, 0.0, 0.0), ttl_s=0.001)
    fe.set_transform("world", "base", (1.0, 0.0, 0.0))
    fe.set_transform("base", "tool", (0.0, 2.0, 0.0), (0.0, 0.0, math.sin(math.pi / 4), math.cos(math.pi / 4)))
    time.sleep(0.01)
    # Should take the fresh path world -> base -> tool instead of failing on stale direct edge!
    pt = fe.transform_point({"x": 1.0, "y": 0.0, "z": 0.0}, "tool", "world")
    assert pt["point"]["x"] == pytest.approx(1.0, abs=1e-6)
    assert pt["point"]["y"] == pytest.approx(3.0, abs=1e-6)

    vec = fe.transform_vector([1.0, 0.0, 0.0], "tool", "world")
    assert vec["vector"]["x"] == pytest.approx(0.0, abs=1e-6)
    assert vec["vector"]["y"] == pytest.approx(1.0, abs=1e-6)


def test_device_md_v1_render_parse_and_validate():
    srv, _, _, _ = build_drone_server()
    desc = srv.devices["drone-1"].description()
    md = render_device_md(desc)
    assert f"bhmsManual: {DEVICE_MD_FORMAT}" in md
    issues = validate_device_md(md, desc)
    assert issues == []
    doc = ManualDocument.from_markdown(md)
    assert doc.format == DEVICE_MD_FORMAT
    assert "overview" in doc.sections
    assert "workflows" in doc.sections
    assert "shutdown_and_stop" in doc.sections
