"""Regression tests for real core SDK bugs caught during live multimodal Claude & Qubo E2E testing."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import pytest

from bhms.client import Client
from bhms.extensions.frames import FramesExtension
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.protocol.errors import BhmsError
from bhms.runtime.authority import Policy, token_digest
from bhms.server import DeviceServer, Schema
from bhms.testing.memory import connect_in_process


@pytest.mark.asyncio
async def test_object_level_x_bhms_frame_enforces_frame_mismatch() -> None:
    """Structured pose objects declaring x-bhms-frame must reject wrong frames with FRAME_MISMATCH."""
    srv = DeviceServer("frame-obj-test", store=None)
    dev = srv.device("arm", resources=["arm/joints"])
    pose_schema = Schema({
        "type": "object",
        "additionalProperties": False,
        "x-bhms-frame": "arm_base",
        "required": ["frame", "x", "y", "z"],
        "properties": {
            "frame": {"type": "string"},
            "x": {"type": "number", "x-bhms-unit": "m"},
            "y": {"type": "number", "x-bhms-unit": "m"},
            "z": {"type": "number", "x-bhms-unit": "m"},
        },
    })

    @dev.action(effect="reversible", idempotency="absolute", max_duration_ms=2000)
    async def move_pose(ctx: Any, pose: pose_schema) -> bool:  # type: ignore[valid-type]
        return True

    await srv.start()
    try:
        async with await Client.from_transport(await connect_in_process(srv.rpc)) as c:
            with pytest.raises(BhmsError) as exc_info:
                await c.actions_dry_run("arm", "move_pose", {"pose": {"frame": "camera_optical", "x": 0.1, "y": 0.2, "z": 0.3}})
            assert exc_info.value.bhms_code == "FRAME_MISMATCH"
            assert exc_info.value.bound == "arm_base"

            ok = await c.actions_dry_run("arm", "move_pose", {"pose": {"frame": "arm_base", "x": 0.1, "y": 0.2, "z": 0.3}})
            assert ok["admitted"] is True
    finally:
        await srv.close()


@pytest.mark.asyncio
async def test_gateway_streams_pipe_forwards_sink_open_cleanly(tmp_path: Path) -> None:
    """Gateway streams/pipe must cleanly open upstream sink streams when params arrive as a dict."""
    up_policy = Policy.from_document({
        "principals": {"gw": {"uids": [os.getuid()], "scopes": ["admin"], "gateway": True}}
    })
    srv = DeviceServer("pipe-up", store=None, policy=up_policy)
    cam = srv.device("cam", resources=["cam/sensor"])
    cam.stream("video", media_type="application/octet-stream")
    disp = srv.device("disp", resources=["disp/screen"])
    got: list[bytes] = []

    @disp.sink("in", media_type="application/octet-stream")
    async def _on_frame(hdr: dict[str, Any], raw: bytes) -> None:
        got.append(raw)

    await srv.start()
    srv.streams.register_sink("disp", "in", _on_frame)
    gw = Gateway(
        GatewayConfig(
            id="pipe-gw",
            state_dir=tmp_path / "gw",
            upstreams=(UpstreamConfig(name="up", connector=lambda: connect_in_process(srv.rpc)),),  # type: ignore[arg-type]
        ),
        memory=True,
    )
    await gw.start()
    try:
        async with await Client.from_transport(await connect_in_process(gw.rpc)) as c:
            for _ in range(30):
                if {"up/cam", "up/disp"} <= {d.device_id for d in (await c.devices_list()).devices}:
                    break
                await asyncio.sleep(0.02)
            pipe_res = await c.streams_pipe("up/cam", "video", "up/disp", "in")
            assert pipe_res["pipe"]["pipeId"]
            await cam.push_frame("video", b"hello-pipe-frame")
            for _ in range(30):
                if got:
                    break
                await asyncio.sleep(0.02)
            assert got == [b"hello-pipe-frame"]
    finally:
        await gw.close()
        await srv.close()


@pytest.mark.asyncio
async def test_client_leases_acquire_priority_preserved_through_server_and_gateway(tmp_path: Path) -> None:
    """Client.leases_acquire(..., priority=...) must preserve waiter ordering on both DeviceServer and Gateway."""
    policy = Policy.from_document({
        "principals": {
            f"a{i}": {"tokens": [token_digest(f"t{i}")], "scopes": ["read", "lease"]}
            for i in range(4)
        }
    })
    srv = DeviceServer("prio-srv", store=None, policy=policy, lease_min_ttl_ms=50)
    srv.device("arm", resources=["arm/motion"])
    await srv.start()
    ws = await srv.listen("ws://127.0.0.1:0")
    url = f"ws://127.0.0.1:{ws.address[1]}"
    order: list[int] = []
    try:
        ready = asyncio.Event()

        async def _holder() -> None:
            async with await Client.connect(url, token="t0") as c:
                l = (await c.leases_acquire(["arm/motion"], 2000)).lease
                ready.set()
                await asyncio.sleep(0.08)
                await c.leases_release(l.lease_id)

        async def _waiter(tok: str, prio: int) -> None:
            async with await Client.connect(url, token=tok) as c:
                l = (await c.leases_acquire(["arm/motion"], 2000, wait_ms=3000, priority=prio)).lease
                order.append(prio)
                await asyncio.sleep(0.005)
                await c.leases_release(l.lease_id)

        t_hold = asyncio.create_task(_holder())
        await ready.wait()
        t_low = asyncio.create_task(_waiter("t1", 1))
        await asyncio.sleep(0.01)
        t_high = asyncio.create_task(_waiter("t2", 10))
        await asyncio.gather(t_hold, t_low, t_high)
        assert order == [10, 1]
    finally:
        await ws.close()
        await srv.close()


@pytest.mark.asyncio
async def test_frames_extension_missing_fields_raise_invalid_argument_not_internal() -> None:
    """io.bhms.frames.v1/transform & frames/set must return INVALID_ARGUMENT with hint on wrong field names."""
    srv = DeviceServer("frames-err-test", store=None)
    ext = FramesExtension()
    ext.set_transform("arm_base", "camera_optical", (0.25, 0.0, 0.50))
    ext.attach(srv)
    await srv.start()
    try:
        async with await Client.from_transport(await connect_in_process(srv.rpc)) as c:
            with pytest.raises(BhmsError) as exc_info:
                await c.request("io.bhms.frames.v1/transform", {"fromFrame": "camera_optical", "toFrame": "arm_base", "point": {"x": 0, "y": 0, "z": 0}})
            assert exc_info.value.bhms_code == "INVALID_ARGUMENT"
            assert exc_info.value.field == "sourceFrame"
            assert "sourceFrame" in (exc_info.value.hint or "")

            with pytest.raises(BhmsError) as exc2:
                await c.request("io.bhms.frames.v1/frames/set", {"parent": "a"})
            assert exc2.value.bhms_code == "INVALID_ARGUMENT"
            assert exc2.value.field == "child"
    finally:
        await srv.close()
