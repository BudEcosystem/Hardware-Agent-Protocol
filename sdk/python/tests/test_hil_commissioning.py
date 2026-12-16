"""Tests for the IQ/OQ/PQ Physical HIL Commissioning Suite (bhms.conformance.hil)."""

from __future__ import annotations

import sys
from pathlib import Path

from bhms.client.client import Client
from bhms.conformance.hil import HilOptions, render_hil_markdown, run_hil_commissioning
from bhms.testing.memory import connect_in_process

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "examples" / "bhms" / "drone"))
from drone_server import build_drone_server


async def test_hil_commissioning_iq_oq_pq_on_drone_server() -> None:
    srv, _plant, rt, _frames = build_drone_server(pre_arm_duration_ms=0, pre_arm_min_frames=0, deadman_ms=300)
    await srv.start()
    try:
        async with await Client.from_transport(await connect_in_process(srv.rpc)) as client:
            report = await run_hil_commissioning(
                HilOptions(
                    target="inproc://drone-1",
                    device_id="drone-1",
                    physical=False,
                    stream_soak_s=1.0,
                    stop_trials=2,
                ),
                client=client,
            )
            assert report["reportKind"] == "bhms-hil-commissioning-v1"
            assert report["devices"] == "simulated"
            assert report["overall"] == "passed", report
            assert report["counts"]["failed"] == 0
            assert report["reportDigest"].startswith("sha256:")
            check_ids = {c["id"] for c in report["checks"]}
            assert {
                "iq_discovery_and_version",
                "iq_device_description_and_digest",
                "iq_manual_and_pinning",
                "iq_os_clock_and_rt_profile",
                "oq_fresh_observations_and_challenge",
                "oq_hazardous_dry_run_guard",
                "oq_lease_exclusivity_and_fencing",
                "oq_stop_latency_and_quiescence",
                "pq_realtime_control_plane",
            } <= check_ids
            md = render_hil_markdown(report)
            assert "BHMS Hardware-in-the-Loop Commissioning Certificate" in md
            assert "BHMS-SEC-042" in md
    finally:
        rt.close()
        await srv.close()
