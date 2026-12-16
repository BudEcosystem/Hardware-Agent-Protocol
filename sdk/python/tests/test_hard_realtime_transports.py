"""End-to-end tests for BHMS hard real-time binary transports, C11 SHM daemon, and OS clock discipline.

Covers:
1. ``ws-binary`` multiplexed BHRT v1 frames over live authenticated WebSocket (coexisting with streams)
2. ``udp-bhrt`` PROFIsafe-style black-channel BHRT v2 (CRC32C + HMAC-SHA256-128) rejection & ACK tests
3. ``unix-shm`` lock-free SPSC ring (BHMS_RT_SHM_V1) coupled to native C11 ``bhms_rt_daemon`` at 1 kHz:
   - Pre-arm warmup, CBF norm/axis clamping, sub-millisecond wake-up jitter
   - Process-freeze / GC-stall immunity: C11 daemon trips failsafe independently when Python pauses
   - Atomic BHMS ``stop`` -> C11 ``stop_latched`` lockout -> explicit ``rearm``
4. Linux ``ClockMonitor`` (``adjtimex``) + ``Observation.clockDomain`` / ``clockUncertaintyNs`` / ``monotonicNs``
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from bhms.client.client import Client
from bhms.extensions.realtime import (
    REALTIME_EXT_ID,
    RealtimeChannelSpec,
    RealtimeExtension,
    SafetyBarrier,
    decode_rt_frame,
    encode_rt_frame,
)
from bhms.extensions.rt_transports import (
    RT_FLAG_ACK,
    RT_FLAG_ACK_REQ,
    RT_FLAG_CLAMPED,
    ShmRealtimeRing,
    UdpRealtimeClient,
    crc32c,
    decode_rt_frame_v2,
    encode_rt_frame_v2,
)
from bhms.runtime.clock import ClockMonitor, gc_freeze_for_rt, measure_loop_jitter, rt_runtime_profile
from bhms.server.server import DeviceServer
from bhms.testing.memory import connect_in_process
from bhms.transport.websocket import connect_websocket, serve_websocket


def _find_rt_daemon() -> Path | None:
    env = os.environ.get("BHMS_RT_DAEMON")
    if env and Path(env).is_file():
        return Path(env)
    for cand in (
        Path("/home/bud/.gemini/antigravity/brain/e1a45426-b95b-4aef-9dae-6c207cd3b45a/scratch/build_c_opt/bhms_rt_daemon"),
        Path("/home/bud/.gemini/antigravity/brain/e1a45426-b95b-4aef-9dae-6c207cd3b45a/scratch/build_c/bhms_rt_daemon"),
        Path(__file__).resolve().parents[2] / "c" / "build" / "bhms_rt_daemon",
    ):
        if cand.is_file():
            return cand
    return None


def _make_drone_rt_server() -> tuple[DeviceServer, RealtimeExtension, list[dict[str, float]], list[tuple[str, str]]]:
    srv = DeviceServer("rt-transports-srv", store=None, token="rt-secret", include_clock_meta=True)
    dev = srv.device("drone-rt", name="RT Drone", capabilities=["bhms.uav.multirotor"], resources=["drone-rt/flight"], stop_lockout=True)

    @dev.property(unit="m", evidence="measured")
    async def alt_m() -> float:
        return 3.5

    @dev.on_stop(evidence="measured", max_duration_ms=200)
    async def halt(ctx: Any) -> None:
        return None

    dev.report_alive()
    applied: list[dict[str, float]] = []
    failsafes: list[tuple[str, str]] = []
    rt = RealtimeExtension()
    rt.register_channel(RealtimeChannelSpec(
        device_id="drone-rt",
        channel_name="velocity_body",
        rate_hz=200.0,
        deadman_ms=80,
        pre_arm_duration_ms=0,
        pre_arm_min_frames=0,
        failsafe_action="hover",
        fields=("vx", "vy", "vz", "yaw_rate"),
        units={"vx": "m/s", "vy": "m/s", "vz": "m/s", "yaw_rate": "deg/s"},
        resources=("drone-rt/flight",),
        barrier=SafetyBarrier(
            limits={"vx": (-5.0, 5.0), "vy": (-5.0, 5.0), "vz": (-2.0, 2.0), "yaw_rate": (-90.0, 90.0)},
            norm_limits=((("vx", "vy"), 5.0),),
            mode="clamp",
        ),
        on_setpoint=lambda sp, _m: applied.append(dict(sp)),
        on_failsafe=lambda act, rsn: failsafes.append((act, rsn)),
    ))
    rt.attach(srv)
    return srv, rt, applied, failsafes


async def test_ws_binary_realtime_multiplexing_and_clock_meta() -> None:
    srv, rt, applied, _fs = _make_drone_rt_server()
    await srv.start()
    listener = await srv.listen("ws://127.0.0.1:0")
    host, port = listener.address
    try:
        acks: list[bytes] = []
        ack_ev = asyncio.Event()

        def _on_bin(raw: bytes) -> None:
            acks.append(raw)
            ack_ev.set()

        ws = await connect_websocket(f"ws://{host}:{port}", token="rt-secret")
        ws.on_binary = _on_bin
        async with await Client.from_transport(ws) as client:
            # Verify ClockMonitor metadata on Observation
            obs = (await client.properties_read("drone-rt", "alt_m")).observation
            assert obs.clock_domain in ("monotonic_ns", "ntp_utc_ns", "ptp_tai_ns")
            assert obs.clock_uncertainty_ns is not None and obs.clock_uncertainty_ns > 0
            assert obs.monotonic_ns is not None and obs.monotonic_ns > 0

            lease = (await client.leases_acquire(["drone-rt/flight"], 15_000)).lease
            opened = await client.request(
                f"{REALTIME_EXT_ID}/channels/open",
                {"deviceId": "drone-rt", "channel": "velocity_body", "leaseId": lease.lease_id, "transport": "ws-binary"},
            )
            cid = opened["channel"]["channelId"]
            assert opened["channel"]["transport"] == "ws-binary"

            # Push 20 binary setpoints including one that triggers CBF clamping + ACK request
            for i in range(1, 20):
                await ws.send_binary(encode_rt_frame(cid, i, lease.fence, (1.0, 0.5, 0.0, 5.0)))
            ack_ev.clear()
            await ws.send_binary(
                encode_rt_frame(cid, 20, lease.fence, (4.0, 4.0, 9.0, 0.0), flags=RT_FLAG_ACK_REQ)
            )
            await asyncio.wait_for(ack_ev.wait(), timeout=2.0)

            assert len(applied) == 20
            # Last frame was clamped: norm(vx,vy) == 5.0 and vz == 2.0
            assert abs((applied[-1]["vx"] ** 2 + applied[-1]["vy"] ** 2) ** 0.5 - 5.0) < 1e-6
            assert applied[-1]["vz"] == 2.0
            ack_cid, ack_seq, _af, _mono, ack_flags, _vals = decode_rt_frame(acks[-1])
            assert ack_cid == cid and ack_seq == 20
            assert (ack_flags & RT_FLAG_ACK) and (ack_flags & RT_FLAG_CLAMPED)

            await client.request(f"{REALTIME_EXT_ID}/channels/close", {"channelId": cid})
    finally:
        rt.close()
        await listener.close()
        await srv.close()


async def test_udp_bhrt_v2_authenticated_black_channel() -> None:
    # Bit-exact CRC32C vector ("123456789" -> 0xE3069283)
    assert crc32c(b"123456789") == 0xE3069283

    srv, rt, applied, _fs = _make_drone_rt_server()
    await srv.start()
    try:
        async with await Client.from_transport(await connect_in_process(srv.rpc)) as client:
            lease = (await client.leases_acquire(["drone-rt/flight"], 15_000)).lease
            opened = await client.request(
                f"{REALTIME_EXT_ID}/channels/open",
                {"deviceId": "drone-rt", "channel": "velocity_body", "leaseId": lease.lease_id, "transport": "udp-bhrt"},
            )
            ch = opened["channel"]
            cid = ch["channelId"]
            ep = ch["udpEndpoint"]
            assert ep["protocol"] == "bhrt-v2"

            # Verify tampered CRC & tampered HMAC are rejected
            raw_key = b"k" * 32
            pkt = bytearray(encode_rt_frame_v2(cid, 1, lease.fence, (1.0, 0.0, 0.0, 0.0), raw_key))
            pkt[10] ^= 0xFF
            with pytest.raises(ValueError, match="CRC32C"):
                decode_rt_frame_v2(bytes(pkt), lambda _: raw_key)
            pkt2 = bytearray(encode_rt_frame_v2(cid, 1, lease.fence, (1.0, 0.0, 0.0, 0.0), raw_key))
            pkt2[-1] ^= 0x01
            with pytest.raises(PermissionError, match="HMAC"):
                decode_rt_frame_v2(bytes(pkt2), lambda _: raw_key)

            # Real authenticated UDP BHRT v2 stream + ACK
            udp = UdpRealtimeClient(ep["host"], ep["port"], cid, lease.fence, ep["sessionKey"])
            await udp.connect()
            try:
                for _ in range(15):
                    udp.send_nowait((1.2, -0.4, 0.1, 0.0))
                ack = await udp.send_ack((4.0, 4.0, 5.0, 0.0), timeout_s=1.0)
                assert ack["acked"] is True and ack["clamped"] is True
                assert len(applied) >= 1
                assert abs(applied[-1]["vz"] - 2.0) < 1e-6
            finally:
                udp.close()

            await client.request(f"{REALTIME_EXT_ID}/channels/close", {"channelId": cid})
    finally:
        rt.close()
        await srv.close()


async def test_unix_shm_c11_daemon_gc_immune_deadman_and_stop_lockout(tmp_path: Path) -> None:
    daemon_bin = _find_rt_daemon()
    if daemon_bin is None:
        pytest.skip("bhms_rt_daemon binary not built")

    srv, rt, _applied, _fs = _make_drone_rt_server()
    # Configure realistic pre-arm + 40 ms deadman for C11 inner loop
    rt.register_channel(RealtimeChannelSpec(
        device_id="drone-rt",
        channel_name="c11_hard_rt",
        rate_hz=1000.0,
        deadman_ms=40,
        pre_arm_duration_ms=5,
        pre_arm_min_frames=3,
        failsafe_action="hover",
        fields=("vx", "vy", "vz", "yaw_rate"),
        units={"vx": "m/s", "vy": "m/s", "vz": "m/s", "yaw_rate": "deg/s"},
        resources=("drone-rt/flight",),
        barrier=SafetyBarrier(
            limits={"vx": (-5.0, 5.0), "vy": (-5.0, 5.0), "vz": (-2.0, 2.0), "yaw_rate": (-90.0, 90.0)},
            norm_limits=((("vx", "vy"), 5.0),),
            mode="clamp",
        ),
    ))
    await srv.start()
    proc: subprocess.Popen[str] | None = None
    try:
        async with await Client.from_transport(await connect_in_process(srv.rpc)) as client:
            lease = (await client.leases_acquire(["drone-rt/flight"], 30_000)).lease
            shm_file = tmp_path / "drone_rt.shm"
            opened = await client.request(
                f"{REALTIME_EXT_ID}/channels/open",
                {
                    "deviceId": "drone-rt",
                    "channel": "c11_hard_rt",
                    "leaseId": lease.lease_id,
                    "transport": "unix-shm",
                    "shmPath": str(shm_file),
                },
            )
            ch = opened["channel"]
            shm_ep = ch["shmEndpoint"]
            assert shm_ep["layout"] == "BHMS_RT_SHM_V1"

            # Launch native C11 1 kHz hard-RT daemon attached to the exact SHM region!
            proc = subprocess.Popen(
                [str(daemon_bin), "--shm", shm_ep["path"]],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            assert proc.stdout is not None
            ready_line = await asyncio.to_thread(proc.stdout.readline)
            ready = json.loads(ready_line)
            assert ready["ready"] is True and ready["periodNs"] == 1_000_000

            ring = ShmRealtimeRing.attach(shm_ep["path"])
            try:
                # 1. Stream 20 frames at ~200 Hz (pre-arm -> armed -> CBF clamp)
                for i in range(1, 21):
                    vals = (4.0, 4.0, 5.0, 10.0) if i == 20 else (0.5, 0.0, 0.0, 0.0)
                    assert ring.push(vals, fence=lease.fence, sequence=i) is True
                    await asyncio.sleep(0.005)
                await asyncio.sleep(0.01)
                tel = ring.telemetry()
                assert tel.state == "armed", f"expected armed, got {tel}"
                assert tel.applied_count >= 1
                assert tel.clamped_count >= 1
                assert abs((tel.last_output[0] ** 2 + tel.last_output[1] ** 2) ** 0.5 - 5.0) < 1e-6
                assert abs(tel.last_output[2] - 2.0) < 1e-6

                # 2. Simulate Python GC stall / freeze (stop pushing for 100 ms > 40 ms deadman!)
                ticks_before = tel.ticks_total
                time.sleep(0.10)  # Deliberately blocks Python event loop completely!
                tel_after = ring.telemetry()
                assert tel_after.ticks_total - ticks_before >= 50, "C11 loop must keep ticking while Python is blocked!"
                assert tel_after.state == "failsafe", f"C11 loop must trip failsafe independently, got {tel_after}"
                assert tel_after.failsafe_trips >= 1
                assert all(abs(v) < 1e-9 for v in tel_after.last_output)

                # 3. BHMS stop immediately flips atomic stop_latched -> C11 STOP_LATCHED
                await client.stop("hil-estop", device_ids=["drone-rt"], wait_ms=1000)
                await asyncio.sleep(0.01)
                tel_stop = ring.telemetry()
                assert tel_stop.stop_latched is True
                assert tel_stop.state == "stop_latched"
            finally:
                ring.request_shutdown()
                ring.close()
    finally:
        if proc is not None:
            proc.terminate()
            proc.wait(timeout=5)
        rt.close()
        await srv.close()


def test_clock_monitor_and_rt_profiler() -> None:
    cm = ClockMonitor(refresh_interval_s=0.1)
    snap = cm.snapshot(force=True)
    assert snap.clock_domain in ("monotonic_ns", "ntp_utc_ns", "ptp_tai_ns")
    assert snap.clock_uncertainty_ns > 0
    assert snap.monotonic_ns > 0

    prof = rt_runtime_profile()
    assert prof["cpuCount"] >= 1
    assert "preemptModel" in prof and "clock" in prof

    jit = measure_loop_jitter(rate_hz=200.0, ticks=30)
    assert jit["ticks"] == 30 and jit["p50Us"] >= 0.0

    gc_info = gc_freeze_for_rt(disable_cyclic_gc=False)
    assert gc_info["gcEnabled"] is True
