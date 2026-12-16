"""Tests for BHMSConnectionManager, RealtimeClient, SKILL.md generation/registry, and Multi-SDK Adapters."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from bhms.bridges.core import AgentBridge
from bhms.bridges.harness_configs import SUPPORTED_HARNESSES, generate_harness_config
from bhms.bridges.langchain_tools import HardwareGraphState, HardwareSupervisorGraph, bhms_langchain_tools
from bhms.bridges.openai_agents_sdk import (
    bhms_mcp_server_params,
    bhms_openai_agents_tools,
    recommended_model_settings,
)
from bhms.bridges.skills import SkillRegistry, export_device_skills, generate_device_skill_md, validate_device_skill_md
from bhms.client.client import Client
from bhms.client.manager import BHMSConnectionManager, EndpointSpec, RealtimeClient
from bhms.testing.memory import connect_in_process

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "examples" / "bhms" / "drone"))
from drone_server import build_drone_server  # noqa: E402


async def test_connection_manager_realtime_client_and_emergency_stop():
    srv, plant, _rt, _frames = build_drone_server(pre_arm_duration_ms=20, pre_arm_min_frames=3, deadman_ms=200)
    await srv.start()
    try:
        async with BHMSConnectionManager() as mgr:
            ep = mgr.add(EndpointSpec(name="aerial", target="memory://drone"), connector=lambda: connect_in_process(srv.rpc))
            connected = await mgr.connect_all()
            assert connected == {"aerial": True}

            health = await mgr.health_all()
            assert health["aerial"]["healthy"] is True
            assert health["aerial"]["serverName"] == "drone-sim"

            devs = await mgr.list_all_devices()
            assert any(d["deviceId"] == "drone-1" for d in devs)

            client = await ep.ensure_connected()
            # Supervised lease + takeoff
            lease = await ep.acquire_supervised_lease(["drone-1", "drone-1/flight_controller"], ttl_ms=5000)
            op = await client.actions_invoke(
                "drone-1", "takeoff", {"altitude_m": 4.0},
                operation_key="mgr-to-1", lease_id=lease.lease_id, wait_ms=3000,
            )
            assert op.operation.state == "completed"
            await ep.release_supervised_lease(lease.lease_id)

            # High-rate RealtimeClient with warmup + setpoint + VLA chunk
            async with RealtimeClient(
                client, "drone-1", "velocity_body",
                resources=["drone-1", "drone-1/flight_controller"], lease_ttl_ms=5000,
            ) as rt_cli:
                await rt_cli.open(warmup_setpoint={"vx": 0.0, "vy": 0.0, "vz": 0.0, "yaw_rate": 0.0}, warmup_hz=200.0)
                assert rt_cli.state == "armed"
                ack = await rt_cli.send_setpoint({"vx": 1.5, "vy": 0.0, "vz": 0.0, "yaw_rate": 0.0})
                assert ack["applied"] is True
                ch_ack = await rt_cli.send_chunk([{"vx": 1.0, "vy": 0.0, "vz": 0.0, "yaw_rate": 0.0}] * 4, chunk_hz=200.0)
                assert ch_ack["bufferedSteps"] == 3
                stats = await rt_cli.stats()
                assert stats["appliedFrames"] >= 2

            # Fleet-wide emergency stop
            stops = await mgr.emergency_stop_all("fleet-drill")
            assert stops[0]["ok"] is True
            assert stops[0]["stops"][0]["outcome"] == "confirmed"
            assert plant.flight_mode == "EMERGENCY_CUT"
    finally:
        await srv.close()


async def test_skills_export_bridge_tool_and_multi_sdk_adapters(tmp_path):
    srv, plant, _rt, _frames = build_drone_server()
    await srv.start()
    try:
        async with await Client.from_transport(await connect_in_process(srv.rpc)) as client:
            # 1. Export device.md & SKILL.md + load via SkillRegistry
            exported = await export_device_skills(client, tmp_path / "devices")
            assert len(exported) == 1
            skill_text = exported[0].read_text(encoding="utf-8")
            assert validate_device_skill_md(skill_text) == []
            assert "velocity_body" in skill_text

            reg = SkillRegistry(tmp_path / "devices")
            listing = reg.list_skills()
            assert len(listing) == 1 and listing[0]["deviceId"] == "drone-1"
            assert reg.load("drone-1") is not None

            # 2. Live bhms_skill tool on AgentBridge
            bridge = AgentBridge(client, manual_tool=True, skill_tool=True)
            try:
                assert "bhms_skill" in [t.name for t in bridge.tool_definitions()]
                sk_res = await bridge.call("bhms_skill", {"device_id": "drone-1"})
                assert not sk_res.is_error
                assert "bhms-drone-1" in sk_res.text
            finally:
                await bridge.aclose()

            # 3. OpenAI Agents SDK adapter
            oa_tools, oa_bridge = bhms_openai_agents_tools(client, manual_tool=True, skill_tool=True)
            try:
                assert recommended_model_settings() == {"parallel_tool_calls": False}
                find_tool = next(t for t in oa_tools if t.name == "bhms_find")
                assert find_tool.strict_json_schema is False
                raw_out = await find_tool.on_invoke_tool(None, "{}")
                parsed = json.loads(raw_out)
                assert any(d["deviceId"] == "drone-1" for d in parsed["data"]["devices"])
                mcp_params = bhms_mcp_server_params("unix:/tmp/lab.sock", manual_tool=True)
                assert "--manual-tool" in mcp_params["args"]
            finally:
                await oa_bridge.aclose()

            # 4. LangChain & LangGraph supervisory workflow
            lc_tools, lc_bridge = bhms_langchain_tools(client, manual_tool=True)
            try:
                read_tool = next(t for t in lc_tools if t.name == "bhms_read")
                raw_obs = await read_tool.ainvoke({"device_id": "drone-1", "property": "battery_pct"})
                assert json.loads(raw_obs)["data"]["observation"]["value"] == pytest.approx(96.0, abs=1.0)

                # Hazardous action pauses without approval hook
                sup_no_hitl = HardwareSupervisorGraph(lc_bridge, approval_hook=None)
                st_paused = await sup_no_hitl.run(HardwareGraphState(
                    device_id="drone-1", action="takeoff", arguments={"altitude_m": 3.0},
                    operation_key="lg-to-paused", verify_property="altitude_m",
                ))
                assert st_paused.status == "awaiting_approval"
                assert plant.z_m == 0.0

                # With approval hook -> preflight -> approved -> executed -> verified!
                sup_ok = HardwareSupervisorGraph(lc_bridge, approval_hook=lambda _s: True)
                st_done = await sup_ok.run(HardwareGraphState(
                    device_id="drone-1", action="takeoff", arguments={"altitude_m": 3.0},
                    operation_key="lg-to-ok", verify_property="altitude_m", require_verified=True,
                ))
                assert st_done.status == "completed"
                assert st_done.verification is not None and not st_done.verification.is_error
                assert plant.z_m == pytest.approx(3.0, abs=0.2)
            finally:
                await lc_bridge.aclose()
    finally:
        await srv.close()


def test_harness_configs_all_targets():
    for h in SUPPORTED_HARNESSES:
        txt = generate_harness_config(h, "ws://127.0.0.1:8765", state_dir="/tmp/bhms", skills_dir="./devices")
        assert "bhms" in txt
        assert "--manual-tool" in txt
        if h != "codex":
            json.loads(txt)
