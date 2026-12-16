"""BHMS v0.4 Performance, Concurrency, Fair-Lease, Hardware E-Stop, and C99 Wire Benchmarks."""

from __future__ import annotations

import asyncio
import json
import os
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "sdk/python/src"))

from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.gateway.compact_bridge import CompactBridge, CompactUpstream, Timing
from bhms.runtime.authority import Policy, token_digest
from bhms.runtime.stop_thread import StopWatchdogThread
from bhms.server import DeviceServer
from bhms.testing.memory import connect_in_process


async def bench_batch_reads() -> dict[str, Any]:
    srv = DeviceServer("bench-reads", store=None)
    dev = srv.device("sensor-bank", resources=["bank"])
    for i in range(16):
        def _mk(idx: int):
            def _read() -> float:
                return float(idx) * 1.25
            return _read
        dev.property(name=f"ch_{i}", unit="V", evidence="measured")(_mk(i))
    await srv.start()
    try:
        async with await Client.from_transport(await connect_in_process(srv.rpc)) as c:
            props = [f"ch_{i}" for i in range(16)]
            # Warmup
            await c.properties_read_batch("sensor-bank", props)

            N = 80
            t0 = time.perf_counter()
            for _ in range(N):
                for p in props:
                    await c.properties_read("sensor-bank", p)
            t_indiv = time.perf_counter() - t0

            t1 = time.perf_counter()
            for _ in range(N):
                res = await c.properties_read_batch("sensor-bank", props)
                assert len(res["observations"]) == 16
            t_batch = time.perf_counter() - t1

            return {
                "channels": 16,
                "iterations": N,
                "individual_ms": round(t_indiv * 1000, 2),
                "batch_ms": round(t_batch * 1000, 2),
                "speedup_x": round(t_indiv / max(t_batch, 1e-9), 2),
            }
    finally:
        await srv.close()


async def bench_streams_pipe() -> dict[str, Any]:
    srv = DeviceServer("bench-streams", store=None)
    cam = srv.device("cam", resources=["cam"])
    cam.stream("raw", media_type="application/octet-stream")
    disp = srv.device("disp", resources=["disp"])
    latencies_ms: list[float] = []
    done_ev = asyncio.Event()
    total_frames = 300
    payload = b"\x5a" * 32768  # 32 KiB per frame (~9.6 MB total)

    disp.sink("in", media_type="application/octet-stream")
    async def _sink(frame: dict[str, Any], raw: bytes) -> None:
        ts_sent = (frame.get("metadata") or {}).get("t_ns")
        if ts_sent is not None:
            latencies_ms.append((time.perf_counter_ns() - ts_sent) / 1e6)
        if len(latencies_ms) >= total_frames:
            done_ev.set()

    await srv.start()
    srv.streams.register_sink("disp", "in", _sink)
    try:
        async with await Client.from_transport(await connect_in_process(srv.rpc)) as c:
            await c.streams_pipe("cam", "raw", "disp", "in", max_buffered=512)
            t0 = time.perf_counter()
            for i in range(total_frames):
                await cam.push_frame("raw", payload, metadata={"t_ns": time.perf_counter_ns()})
                if i % 16 == 15:
                    await asyncio.sleep(0)
            await asyncio.wait_for(done_ev.wait(), timeout=5.0)
            elapsed = time.perf_counter() - t0
            latencies_ms.sort()
            p50 = latencies_ms[len(latencies_ms) // 2]
            p99 = latencies_ms[int(len(latencies_ms) * 0.99)]
            return {
                "frames": total_frames,
                "frame_bytes": len(payload),
                "fps": round(total_frames / elapsed, 1),
                "throughput_mb_s": round((total_frames * len(payload)) / (elapsed * 1024 * 1024), 2),
                "p50_latency_ms": round(p50, 3),
                "p99_latency_ms": round(p99, 3),
            }
    finally:
        await srv.close()


async def bench_fair_leases_16_agents() -> dict[str, Any]:
    policy = Policy.from_document({
        "principals": {
            f"agent-{i}": {"tokens": [token_digest(f"tok-{i}")], "scopes": ["read", "lease"]}
            for i in range(16)
        }
    })
    srv = DeviceServer("bench-leases", store=None, policy=policy, lease_min_ttl_ms=50)
    srv.device("arm", resources=["arm/motion"])
    await srv.start()
    try:
        ws = await srv.listen("ws://127.0.0.1:0")
        url = f"ws://127.0.0.1:{ws.address[1]}"
        order: list[tuple[int, int]] = []

        async def _worker(idx: int, prio: int, holder_ready: asyncio.Event | None = None) -> None:
            async with await Client.connect(url, token=f"tok-{idx}") as c:
                if holder_ready is not None:
                    lease = (await c.leases_acquire(["arm/motion"], 2000)).lease
                    holder_ready.set()
                    await asyncio.sleep(0.08)
                    await c.leases_release(lease.lease_id)
                    return
                lease = (await c.leases_acquire(["arm/motion"], 2000, wait_ms=5000, priority=prio)).lease
                order.append((idx, prio))
                await asyncio.sleep(0.005)
                await c.leases_release(lease.lease_id)

        ready = asyncio.Event()
        holder = asyncio.create_task(_worker(0, 0, ready))
        await ready.wait()
        # Spawn 15 concurrent waiters: agents 1..10 priority=1, agents 11..15 priority=10 (high priority!)
        waiters = [asyncio.create_task(_worker(i, 10 if i >= 11 else 1)) for i in range(1, 16)]
        await asyncio.gather(holder, *waiters)
        await ws.close()

        high_positions = [pos for pos, (_idx, pr) in enumerate(order) if pr == 10]
        return {
            "total_agents": 16,
            "completed_waiters": len(order),
            "starved_agents": 15 - len(order),
            "high_priority_all_first_5": sorted(high_positions) == [0, 1, 2, 3, 4],
            "order_priorities": [pr for _, pr in order],
        }
    finally:
        await srv.close()


async def bench_estop_watchdog_under_wal_pressure() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="bhms-estop-bench-") as td:
        srv = DeviceServer("bench-estop", state_dir=Path(td))
        dev = srv.device("press", resources=["press/ram"])

        @dev.action(effect="reversible", idempotency="relative", max_duration_ms=2000)
        async def cycle(ctx: Any) -> bool:
            return True

        hw_stopped_at: list[int] = []
        wd = StopWatchdogThread(
            handler=lambda reason: hw_stopped_at.append(time.perf_counter_ns()),
        )
        await srv.start()
        try:
            async with await Client.from_transport(await connect_in_process(srv.rpc)) as c:
                # Hammer SQLite WAL with 20 concurrent durable action admissions while firing hardware E-stop!
                async def _hammer() -> None:
                    await asyncio.gather(*[
                        c.actions_invoke("press", "cycle", {}, wait_ms=2000) for _ in range(20)
                    ])
                hammer = asyncio.create_task(_hammer())
                await asyncio.sleep(0.01)
                t_fire = time.perf_counter_ns()
                wd.trigger("hw-estop")
                for _ in range(500):
                    if hw_stopped_at:
                        break
                    await asyncio.sleep(0.001)
                await hammer
                assert hw_stopped_at, "Watchdog did not fire"
                latency_ms = (hw_stopped_at[0] - t_fire) / 1e6
                return {
                    "concurrent_wal_ops": 20,
                    "estop_latency_ms": round(latency_ms, 3),
                    "sub_5ms_pass": latency_ms < 5.0,
                }
        finally:
            wd.close()
            await srv.close()


async def bench_c99_compact_v3_rtt() -> dict[str, Any]:
    sim_bin = Path("/tmp/build_sdk_c/sim_universal_mcu")
    sidecar = Path(__file__).resolve().parents[3] / "sdk/c/firmware/bhms-io-kit/io_kit.sidecar.json"
    with tempfile.TemporaryDirectory(prefix="bhms-c99-bench-") as td:
        ep = Path(td) / "mcu.epoch"
        bridge = CompactBridge(
            "mcu", f"spawn:{sim_bin} --epoch {ep}", sidecar,
            timing=Timing(reply=0.5, retries=1, poll=0.5, probe=5.0, hello=0.3), prefer_v3=True,
        )
        gw = Gateway(GatewayConfig(id="c99-bench", state_dir=Path(td) / "gw",
                                   upstreams=(UpstreamConfig(name="mcu", connector=CompactUpstream(bridge)),)),
                     memory=True)
        await gw.start()
        try:
            async with await Client.from_transport(await connect_in_process(gw.rpc)) as c:
                for _ in range(60):
                    if "mcu/bhms-universal-1" in [d.device_id for d in (await c.devices_list()).devices]:
                        break
                    await asyncio.sleep(0.05)
                rtts: list[float] = []
                for _ in range(50):
                    t0 = time.perf_counter()
                    obs = (await c.properties_read("mcu/bhms-universal-1", "analog_in_0", fresh=True)).observation
                    assert obs is not None
                    rtts.append((time.perf_counter() - t0) * 1000)
                rtts.sort()
                return {
                    "samples": len(rtts),
                    "p50_rtt_ms": round(statistics.median(rtts), 3),
                    "p99_rtt_ms": round(rtts[int(len(rtts) * 0.99)], 3),
                    "min_rtt_ms": round(rtts[0], 3),
                }
        finally:
            await gw.close()


async def main() -> None:
    report = {
        "batch_reads": await bench_batch_reads(),
        "streams_pipe_32kib": await bench_streams_pipe(),
        "fair_leases_16_agents": await bench_fair_leases_16_agents(),
        "hardware_estop_under_wal": await bench_estop_watchdog_under_wal_pressure(),
        "c99_compact_v3_pty_rtt": await bench_c99_compact_v3_rtt(),
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
