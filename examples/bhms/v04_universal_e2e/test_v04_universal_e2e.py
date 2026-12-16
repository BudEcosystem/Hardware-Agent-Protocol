"""Deterministic full-stack E2E verification for the BHMS v0.4/v0.5/v1.0 Universal Workcell."""

from __future__ import annotations

import asyncio
import base64
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from workcell import live_v04_workcell

from bhms.bridges.core import AgentBridge
from bhms.client import Client
from bhms.protocol.errors import BhmsError
from bhms.runtime.elicitation import ELICITATION_META_KEY


@pytest.mark.asyncio
async def test_v04_universal_workcell_full_stack_e2e(tmp_path: Path) -> None:
    async with live_v04_workcell(tmp_path) as cell:
        assert len(cell["i2c_modules"]) >= 2, f"Expected SHT31/INA219 on C99 sim_universal_mcu, got {cell['i2c_modules']}"

        async with await Client.connect(cell["ws_url"], token=cell["token"]) as client:
            assert client.version == "2027-01-15"
            caps = client.server.capabilities  # type: ignore[union-attr]
            assert caps.manuals is not None and caps.elicitation is not None

            # 1. Agent Manuals (server + C99 compact MCU sidecar manual + device live constraints)
            srv_toc = await client.manuals_toc()
            assert any(s["id"] == "enforced_constraints" and s["source"] == "machine-synthesized" for s in srv_toc["sections"])
            mcu_toc = await client.manuals_toc(device_id="mcu/bhms-universal-1")
            assert any(s["id"] == "enforced_constraints" for s in mcu_toc["sections"])

            # 2. Mode A: read real C99 SHT31 temp & INA219 voltage via auto-mounted bench_io virtual devices
            devs = [d.device_id for d in (await client.devices_list()).devices]
            sht_id = next(d for d in devs if "sht31" in d)
            ina_id = next(d for d in devs if "ina219" in d)
            t_obs = (await client.properties_read(sht_id, "temperature", fresh=True)).observation
            v_obs = (await client.properties_read(ina_id, "bus_voltage", fresh=True)).observation
            assert t_obs is not None and 20.0 <= t_obs.value <= 28.0
            assert v_obs is not None and 4.5 <= v_obs.value <= 5.5

            # 3. Zero-Trust Discovery: inspect rogue TV (must flag prompt injection) vs legitimate spectrometer
            cands = (await client.request("io.bhms.discovery.v1/candidates/list", {}))["candidates"]
            assert len(cands) == 2
            spec_cid = next(c["candidateId"] for c in cands if "spec-lan-1" in c["name"])
            rogue_cid = next(c["candidateId"] for c in cands if "rogue-tv-99" in c["name"])

            rogue_insp = await client.request("io.bhms.discovery.v1/candidates/inspect", {"candidateId": rogue_cid})
            assert rogue_insp["suspiciousProseDetected"] is True
            # Reject rogue TV explicitly
            await client.request("io.bhms.discovery.v1/candidates/reject", {"candidateId": rogue_cid, "reason": "prompt injection"})

            # Commission legitimate spectrometer via MRTR Elicitation TOFU
            spec_insp = await client.request("io.bhms.discovery.v1/candidates/inspect", {"candidateId": spec_cid})
            assert spec_insp["suspiciousProseDetected"] is False
            elicit = await client.request("io.bhms.discovery.v1/candidates/commission",
                                          {"candidateId": spec_cid, "upstreamName": "lan_spec"})
            assert elicit["resultType"] == "input_required"
            comm = await client.request(
                "io.bhms.discovery.v1/candidates/commission",
                {
                    "candidateId": spec_cid,
                    "upstreamName": "lan_spec",
                    "_meta": {
                        "bhms/protocolVersion": "2027-01-15",
                        ELICITATION_META_KEY: {
                            "requestState": elicit["elicitation"]["requestState"],
                            "action": "accept",
                            "data": {"approved": True, "confirm_fingerprint": cell["spec_spki"]},
                        },
                    },
                },
            )
            assert comm["commissioned"] is True
            wl = (await client.properties_read("lan_spec/uv_spec", "peak_wavelength_nm", fresh=True)).observation
            assert wl is not None and wl.value == pytest.approx(532.4)

            # 4. 3D Frame transform + FRAME_MISMATCH rejection + dryRun + arm-mediated focus + multimodal PNG!
            xf = await client.request("io.bhms.frames.v1/transform", {
                "sourceFrame": "camera_optical",
                "targetFrame": "arm_base",
                "point": {"x": 0.10, "y": 0.02, "z": -0.22},
                "unit": "m",
            })
            arm_pt = xf["point"]
            assert arm_pt["x"] == pytest.approx(0.35, abs=1e-4)

            with pytest.raises(BhmsError) as exc_info:
                await client.actions_dry_run("optics/zeiss_manual", "turn_focus_knob", {
                    "pose": {"frame": "camera_optical", **arm_pt}, "target_um": 120.0,
                })
            assert exc_info.value.bhms_code == "FRAME_MISMATCH"

            dry = await client.actions_dry_run("optics/zeiss_manual", "turn_focus_knob", {
                "pose": {"frame": "arm_base", **arm_pt}, "target_um": 120.0,
            })
            assert dry["admitted"] is True

            # Capture before-focus PNG via AgentBridge -> multimodal ImageContent!
            bridge = AgentBridge(client, manual_tool=True, stream_tools=True)
            snap1 = await bridge.call("bhms_invoke", {"device_id": "optics/overhead_cam", "action": "capture_snapshot", "arguments": {}})
            assert len(snap1.images) == 1 and base64.b64decode(snap1.images[0][0]).startswith(b"\x89PNG")
            assert snap1.structured["operation"]["result"]["inFocus"] is False

            # Move real C99 arm + turn mediated Zeiss focus knob -> sharp focus!
            arm_lease = (await client.leases_acquire(["arm/bhms-arm/joints", "arm/bhms-arm/power"], 10_000)).lease
            try:
                await client.actions_invoke("arm/bhms-arm", "enable", {}, lease_id=arm_lease.lease_id, wait_ms=5000)
                arm_mv = await client.actions_invoke(
                    "arm/bhms-arm", "move_joints",
                    {"base_yaw": 10.0, "shoulder_pitch": 15.0, "elbow_pitch": 20.0, "wrist_pitch": 0.0, "wrist_roll": 0.0, "speed_pct": 50},
                    lease_id=arm_lease.lease_id, wait_ms=5000,
                )
                assert arm_mv.operation.state == "completed"
            finally:
                await client.leases_release(arm_lease.lease_id)

            # Ghost Hand emitted device.state_perturbed on optics/zeiss_manual!
            evs = (await client.events_read(types=["device.state_perturbed"])).events
            assert any(e.device_id == "optics/zeiss_manual" for e in evs)

            # Adjust focus knob to 120 um and pipe overhead_cam -> projector_4k!
            await client.streams_pipe("optics/overhead_cam", "live_video", "optics/projector_4k", "display_in")
            await client.actions_invoke("optics/zeiss_manual", "turn_focus_knob",
                                        {"pose": {"frame": "arm_base", **arm_pt}, "target_um": 120.0}, wait_ms=2000)
            snap2 = await bridge.call("bhms_invoke", {"device_id": "optics/overhead_cam", "action": "capture_snapshot", "arguments": {}})
            assert snap2.structured["operation"]["result"]["inFocus"] is True
            assert len(snap2.images) == 1
            await asyncio.sleep(0.1)
            assert len(cell["state"]["projector_frames"]) >= 1

            # 5. Media session on 4K projector + cascading stop on arm/arm stops zeiss_manual + blanks projector!
            msess = await client.request("io.bhms.media.v1/sessions/open", {
                "deviceId": "optics/projector_4k",
                "transport": "webrtc",
                "offerSdp": "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\na=rtpmap:96 H264/90000\r\n",
            })
            assert msess["session"]["state"] == "playing"

            # 6. Mode B: compile + PTY-verify custom C99 BHMS-Compact v3 firmware
            built = await client.request("io.bhms.provisioning.v1/firmware/build", {
                "boardId": "bench-mcu-0",
                "deviceId": "bench-custom-fw",
                "appName": "env_monitor",
                "properties": [{"name": "temp_c", "unit": "Cel", "initial": 24.5}],
                "actions": [{"name": "set_fan", "unit": "%", "min": 0.0, "max": 100.0}],
            })
            ver = await client.request("io.bhms.provisioning.v1/firmware/verify", {"buildId": built["build"]["buildId"]})
            assert ver["verification"]["passed"] is True

            # 7. Cascading stop on arm/bhms-arm stops both arm/bhms-arm and optics/zeiss_manual; stopping projector blanks display!
            st_arm = await client.stop("workcell cascade check", device_ids=["arm/bhms-arm"], wait_ms=2000)
            stopped_ids = {s.device_id for s in st_arm.stops}
            assert {"arm/bhms-arm", "optics/zeiss_manual"} <= stopped_ids
            assert cell["state"]["zeiss_stopped"] >= 1
            await client.stop("blank projector", device_ids=["optics/projector_4k"], wait_ms=2000)
            assert cell["state"]["projector_blanked"] >= 1
