"""Deterministic full-stack tests for the autonomous 10-device perovskite fab cell."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[3]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from bhms.bridges.core import AgentBridge  # noqa: E402
from bhms.client.client import Client  # noqa: E402
from examples.bhms.autonomous_fab.fab_cell import (  # noqa: E402
    DEFAULT_SIM_ARM,
    DEFAULT_SIM_BENCH,
    TOK_AGENT,
    TOK_OPERATOR,
    TS_CAROUSEL,
    FabLabCell,
)
from examples.bhms.autonomous_fab.local_sandbox import LocalWorkspaceSandbox  # noqa: E402
from examples.bhms.autonomous_fab.perovskite_physics import STATION_MAP  # noqa: E402
from examples.bhms.autonomous_fab.protocol_auditor import ProtocolAuditor  # noqa: E402


@pytest.mark.asyncio
async def test_10_device_fab_cell_arm_knobs_scpi_jv_programs_and_sandbox(tmp_path: Path) -> None:
    include_subs = DEFAULT_SIM_ARM.is_file() and DEFAULT_SIM_BENCH.is_file() and TS_CAROUSEL.is_file()
    async with FabLabCell(tmp_path, include_subprocesses=include_subs) as cell:
        sandbox = LocalWorkspaceSandbox(tmp_path / "workspace", octet_url=cell.octet_url, token=TOK_AGENT)
        auditor = ProtocolAuditor(cell, sandbox, operator_token=TOK_OPERATOR)
        await auditor.start()
        try:
            async with await Client.connect(cell.ws_url, token=TOK_AGENT) as agent:
                devices = {d.device_id async for d in agent.iter_devices()}
                assert {
                    "thermal/reactor-1",
                    "smu/keithley-sim",
                    "lab/microscope-1",
                    "lab/cell-cam-1",
                    "lab/tool-dock-1",
                    "lab/pump-1",
                    "lab/interlock-1",
                    "lab/laser-1",
                }.issubset(devices)

                bridge = AgentBridge(agent, session_lease_tool=True, stream_tools=True)
                try:
                    # 1. Overhead cam snap + http_octet fetch + OpenCV dial analysis script
                    oh = await bridge.call("bhms_invoke", {"device_id": "lab/cell-cam-1", "action": "snap_overhead", "arguments": {}})
                    assert not oh.is_error, oh.error
                    blob_id = oh.data["operation"]["result"]["blobId"]
                    fetched = await sandbox.call_tool("workspace_fetch_blob", {"blob_id": blob_id, "save_as": "overhead.png"})
                    assert not fetched.is_error and fetched.data["bytes"] > 1000

                    await sandbox.call_tool(
                        "workspace_write_script",
                        {
                            "filename": "check_img.py",
                            "content": (
                                "import cv2, json\n"
                                "img = cv2.imread('overhead.png')\n"
                                "print(json.dumps({'shape': list(img.shape), 'mean': float(img.mean())}))\n"
                            ),
                        },
                    )
                    run_py = await sandbox.call_tool("workspace_run_python", {"filename": "check_img.py"})
                    assert not run_py.is_error and "384" in run_py.data["stdout"]

                    # 2. C sim_arm physical knob coupling via tool-dock-1 + move_joints + turn
                    if include_subs:
                        en = await bridge.call("bhms_invoke", {"device_id": "arm/bhms-arm", "action": "enable", "arguments": {}})
                        assert not en.is_error, en.error
                        mate = await bridge.call("bhms_invoke", {"device_id": "lab/tool-dock-1", "action": "mate_tool", "arguments": {"tool_name": "knob_turner"}})
                        assert not mate.is_error, mate.error
                        tm = await bridge.call("bhms_invoke", {"device_id": "arm/bhms-arm", "action": "tool_mount", "arguments": {}})
                        assert not tm.is_error, tm.error

                        n2_pose = {**STATION_MAP["n2_valve"]["joints"], "speed_pct": 80}
                        mv = await bridge.call("bhms_invoke", {"device_id": "arm/bhms-arm", "action": "move_joints", "arguments": n2_pose})
                        assert not mv.is_error, mv.error

                        turn = await bridge.call("bhms_invoke", {"device_id": "arm/bhms-arm", "action": "turn", "arguments": {"angle_deg": 135.0, "torque_pct": 2.0}})
                        assert not turn.is_error, turn.error
                        assert cell.world.n2_valve_deg >= 150.0 and cell.world.rh_pct < 15.0

                        # Move to lamp_dimmer while spindle is at 135 deg -> target 245 deg gives +110 deg delta (45 -> 155 deg)
                        lamp_pose = {**STATION_MAP["lamp_dimmer"]["joints"], "speed_pct": 80}
                        mv2 = await bridge.call("bhms_invoke", {"device_id": "arm/bhms-arm", "action": "move_joints", "arguments": lamp_pose})
                        assert not mv2.is_error, mv2.error
                        turn2 = await bridge.call("bhms_invoke", {"device_id": "arm/bhms-arm", "action": "turn", "arguments": {"angle_deg": 245.0, "torque_pct": 2.0}})
                        assert not turn2.is_error, turn2.error
                        assert abs(cell.world.lamp_dimmer_deg - 155.0) <= 2.0

                    # 3. BHMS v0.3 bounded program running parallel thermal read & pump prime + finally
                    prog = {
                        "bhmsProgram": "2026-12-15",
                        "name": "prep_line_check",
                        "description": "Read RH and prime fluidics in one program.",
                        "input": {"type": "object", "additionalProperties": False, "properties": {}},
                        "maxDurationMs": 8000,
                        "steps": [
                            {"kind": "read", "deviceId": "lab/microscope-1", "property": "chamber_rh_pct", "saveAs": "rh"},
                            {"kind": "invoke", "deviceId": "lab/pump-1", "action": "prime", "arguments": {}},
                            {"kind": "invoke", "deviceId": "lab/pump-1", "action": "dispense", "arguments": {"volume_ul": 45.0, "rate_ul_s": 25.0}},
                        ],
                        "finally": [
                            {"kind": "read", "deviceId": "lab/pump-1", "property": "line_pressure_kpa", "saveAs": "p_end"},
                        ],
                        "output": {"rh": "${rh}", "p_end": "${p_end}"},
                    }
                    pr = await bridge.call("bhms_run_program", {"program": prog, "arguments": {}})
                    assert not pr.is_error, pr.error

                    # 4. Deposit wafer + TCP SCPI J-V sweep + laser edge scribe boosting Rsh & PCE
                    dep = await bridge.call(
                        "bhms_invoke",
                        {
                            "device_id": "lab/cell-cam-1",
                            "action": "deposit_recipe_wafer",
                            "arguments": {
                                "slot": 1,
                                "precursor_ratio": 1.03,
                                "precursor_ul": 60.0,
                                "antisolvent_ul": 45.0,
                                "anneal_temp_c": 102.0,
                            },
                        },
                    )
                    assert not dep.is_error, dep.error
                    jv1 = await bridge.call("bhms_invoke", {"device_id": "smu/keithley-sim", "action": "run_jv_sweep", "arguments": {}})
                    assert not jv1.is_error, jv1.error
                    jv_blob = await sandbox.call_tool("workspace_fetch_blob", {"blob_id": jv1.data["operation"]["result"]["blobId"], "save_as": "jv1.csv"})
                    assert not jv_blob.is_error and "voltage_v" in (tmp_path / "workspace" / "jv1.csv").read_text()

                    rsh_before = cell.world.wafers[1].r_shunt_ohm
                    scribe = await bridge.call("bhms_invoke", {"device_id": "lab/laser-1", "action": "fire_trim_pulse", "arguments": {"energy_mj": 10.0}})
                    assert not scribe.is_error, scribe.error
                    assert cell.world.wafers[1].r_shunt_ohm > rsh_before * 2.0

                    # 5. RBAC refusal on lab/pump-1/purge
                    denied = await bridge.call("bhms_invoke", {"device_id": "lab/pump-1", "action": "purge", "arguments": {"volume_ul": 50.0}})
                    assert denied.is_error and denied.error["bhmsCode"] == "UNAUTHORIZED"
                finally:
                    await bridge.aclose()
        finally:
            await auditor.close()
