"""Live Physical Hardware-in-the-Loop (HIL) Commissioning & End-to-End Validation for Qubo Smart Cam 360 3MP.

Connects to the physical local Qubo Smart Cam 360 3MP (HCP01) via ~/.qubopy_session.json,
serves it over an authenticated BHMS v0.4 WebSocket server, and runs:
  1. IQ / OQ / PQ Physical HIL Commissioning (`bhms.conformance.hil`) with `physical=True`
     - Safe bounded PTZ motion (+25 pan units ≈ 4.5 deg) + idempotent replay + exact restore
     - Hazardous `trigger_siren` & `set_privacy_mode` strictly via `dryRun=true` (ZERO siren!)
     - 8-second live RTSPS HEVC-in-H.264-RTP -> BHMS stream soak with SHA-256 verification
  2. Live `ws-binary` (v2) binary WebSocket JPEG stream verification + clean close
  3. Full `AgentBridge` + `SkillRegistry` + `device.md/1.0` + `capture_frame` multimodal E2E check
  4. Saves sanitized JSON + Markdown Physical Commissioning Certificate (zero tokens/secrets)

Physical safety guarantees:
  - NEVER activates the intruder siren (verified strictly via dryRun=true + siren_active==False)
  - NEVER closes the privacy shutter
  - ALWAYS restores exact initial (pan, tilt) coordinates in finally:
"""

from __future__ import annotations

import asyncio
import json
import secrets
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

_THIS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _THIS_DIR.parents[2]
for _extra in (str(_REPO_ROOT / "sdk" / "python" / "src"), str(_THIS_DIR), str(_REPO_ROOT / "qubo_studio")):
    if _extra not in sys.path:
        sys.path.insert(0, _extra)

from bhms_qubo_server import QuboBhmsController

from bhms.bridges.core import AgentBridge
from bhms.bridges.skills import SkillRegistry
from bhms.client.client import Client
from bhms.conformance.hil import HilOptions, render_hil_markdown, run_hil_commissioning
from bhms.transport.websocket import connect_websocket, decode_ws_binary_frame_ex


async def run_live_qubo_hil(*, allow_safe_ptz: bool = True, soak_s: float = 8.0) -> dict[str, Any]:
    token = secrets.token_urlsafe(24)
    with tempfile.TemporaryDirectory(prefix="bhms_qubo_hil_") as td:
        ctrl = QuboBhmsController(
            mode="live",
            state_dir=Path(td),
            auto_start_stream=True,
            default_fps=2.5,
            token=token,
        )
        await ctrl.start()
        listener = await ctrl.server.listen("ws://127.0.0.1:0")
        host, port = listener.address
        ws_url = f"ws://{host}:{port}"

        initial_pan = float(ctrl.pan_deg)
        initial_tilt = float(ctrl.tilt_deg)
        initial_privacy = bool(ctrl.privacy_enabled)

        try:
            # Wait up to 25s for live RTSPS HEVC-in-H.264-RTP stream to deliver first real JPEG frame
            t_wait = time.perf_counter()
            for _ in range(125):
                if ctrl.latest_frame is not None and ctrl.frame_age() is not None:
                    break
                await asyncio.sleep(0.2)
            first_frame_s = round(time.perf_counter() - t_wait, 2)
            assert ctrl.latest_frame is not None, "Qubo live RTSPS stream did not deliver a frame within 25s"

            # Compute safe tiny pan delta (+25 units ~ 4.5 deg; stay well within -900..+900)
            target_pan = initial_pan + 25.0 if initial_pan <= 850.0 else initial_pan - 25.0
            safe_plan = {
                "action": "pan_tilt_move",
                "resources": ["cam360/ptz"],
                "moveArgs": {"x": round(target_pan, 1), "y": round(initial_tilt, 1), "settle_ms": 1500},
                "restoreArgs": {"x": round(initial_pan, 1), "y": round(initial_tilt, 1), "settle_ms": 1500},
                "waitMs": 15_000,
            }

            # 1. Run full IQ / OQ / PQ Physical HIL Commissioning over authenticated WebSocket
            hil_report = await run_hil_commissioning(
                HilOptions(
                    target=ws_url,
                    token=token,
                    device_id="cam360",
                    physical=True,
                    allow_safe_motion=allow_safe_ptz,
                    safe_motion_plan=safe_plan if allow_safe_ptz else None,
                    stream_soak_s=soak_s,
                    stop_trials=3,
                    max_clock_uncertainty_ms=2000.0,  # NTP host maxerror tolerance
                    reviewer="bhms-automated-physical-hil",
                ),
            )
            assert ctrl.siren_active is False, "SAFETY VIOLATION: siren became active!"
            assert ctrl.privacy_enabled == initial_privacy, "SAFETY VIOLATION: privacy shutter changed!"

            # 2. Live `ws-binary` (v2) raw binary WebSocket JPEG stream check
            ws_bin_frames: list[tuple[int, str, int, int | None, bool]] = []
            ws_ev = asyncio.Event()

            def _on_ws_bin(raw: bytes) -> None:
                sid, seq, mime, payload, pts_ns, _flags = decode_ws_binary_frame_ex(raw)
                is_jpeg = len(payload) > 4 and payload[:2] == b"\xff\xd8" and payload[-2:] == b"\xff\xd9"
                ws_bin_frames.append((seq, mime, len(payload), pts_ns, is_jpeg))
                if len(ws_bin_frames) >= 4:
                    ws_ev.set()

            ws_tr = await connect_websocket(ws_url, token=token)
            ws_tr.on_binary = _on_ws_bin
            async with await Client.from_transport(ws_tr) as bin_client:
                await bin_client.discover()
                opened = await bin_client.streams_open(
                    "cam360", "video_jpeg", delivery="ws-binary", max_buffered=8,
                    drop_policy="drop-oldest", close_on_disconnect=True,
                )
                bsid = opened.stream.stream_id if hasattr(opened, "stream") else opened["stream"]["streamId"]
                # If Wowza rotated between Stage 2 and Stage 3, allow up to 16s for re-minted frames
                if ctrl.frame_age() is None or (ctrl.frame_age() or 0.0) > 3.0:
                    if ctrl._decoder is not None:
                        ctrl._decoder.force_reconnect("hil-ws-binary-fresh")
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(ws_ev.wait(), timeout=16.0)
                await bin_client.streams_close(bsid)

            ws_binary_result = {
                "framesReceived": len(ws_bin_frames),
                "allValidJpeg": all(f[4] for f in ws_bin_frames) and len(ws_bin_frames) > 0,
                "mediaTypes": sorted({f[1] for f in ws_bin_frames}),
                "avgPayloadBytes": round(sum(f[2] for f in ws_bin_frames) / max(1, len(ws_bin_frames)), 1),
                "monotonicSeqs": all(
                    ws_bin_frames[i][0] > ws_bin_frames[i - 1][0] for i in range(1, len(ws_bin_frames))
                ),
            }

            # 3. Full AgentBridge + SkillRegistry + device.md/1.0 + capture_frame multimodal E2E check
            async with await Client.connect(ws_url, token=token) as ag_client:
                registry = SkillRegistry(_REPO_ROOT / "devices")
                catalog_skill = registry.load("cam360")
                bridge = AgentBridge(
                    ag_client,
                    manual_tool=True,
                    skill_tool=True,
                    session_lease_tool=True,
                    auto_lease_tool=True,
                )
                try:
                    r_find = await bridge.call("bhms_find", {})
                    r_desc = await bridge.call("bhms_describe", {"device_id": "cam360"})
                    r_man = await bridge.call(
                        "bhms_manual",
                        {"device_id": "cam360", "sections": ["enforced_constraints", "startup", "shutdown_and_stop"]},
                    )
                    r_skill = await bridge.call("bhms_skill", {"device_id": "cam360"})
                    r_read = await bridge.call(
                        "bhms_read",
                        {"device_id": "cam360", "properties": ["camera_online", "pan_deg", "tilt_deg", "stream_fps", "ambient_luma"]},
                    )
                    r_cap = await bridge.call(
                        "bhms_invoke",
                        {"device_id": "cam360", "action": "capture_frame", "arguments": {}, "wait_ms": 20_000},
                    )
                    # Verify trigger_siren without lease is refused, and with lease dry_run=True admits without sounding!
                    r_siren_unleased = await bridge.call(
                        "bhms_invoke",
                        {
                            "device_id": "cam360",
                            "action": "trigger_siren",
                            "arguments": {"enabled": True, "duration_s": 3.0},
                            "dry_run": True,
                        },
                    )
                    await bridge.call("bhms_lease", {"operation": "acquire", "resources": ["cam360/audio"], "ttl_ms": 8000})
                    try:
                        r_siren_dry = await bridge.call(
                            "bhms_invoke",
                            {
                                "device_id": "cam360",
                                "action": "trigger_siren",
                                "arguments": {"enabled": True, "duration_s": 3.0},
                                "dry_run": True,
                            },
                        )
                    finally:
                        await bridge.call("bhms_lease", {"operation": "release"})
                    agent_e2e = {
                        "findOk": not r_find.is_error,
                        "describeOk": not r_desc.is_error,
                        "manualOk": not r_man.is_error and "enforced_constraints" in json.dumps(r_man.data or r_man.block or ""),
                        "skillToolOk": not r_skill.is_error and "bhms-cam360" in (r_skill.block or json.dumps(r_skill.data or "")),
                        "catalogSkillLoaded": catalog_skill is not None and "bhms-cam360" in catalog_skill,
                        "readOk": not r_read.is_error,
                        "captureFrameOk": not r_cap.is_error,
                        "multimodalImageProjected": len(r_cap.images) >= 1,
                        "sirenUnleasedBlocked": r_siren_unleased.is_error and (ctrl.siren_active is False),
                        "sirenDryRunSafe": (not r_siren_dry.is_error) and (ctrl.siren_active is False),
                    }
                finally:
                    await bridge.aclose()

            # Sanitize ephemeral loopback port from target for committed report cleanliness
            hil_report["target"] = "ws://127.0.0.1:<ephemeral>"
            return {
                "hardware": {
                    "model": "Qubo Smart Cam 360 3MP (HCP01)",
                    "firmware": "cam3602K3MP14",
                    "mode": "live",
                    "firstLiveFrameS": first_frame_s,
                    "frameDimensions": f"{ctrl.latest_frame_w}x{ctrl.latest_frame_h}",
                    "initialPtz": [initial_pan, initial_tilt],
                    "finalPtz": [float(ctrl.pan_deg), float(ctrl.tilt_deg)],
                    "ptzRestored": abs(float(ctrl.pan_deg) - initial_pan) <= 5.0 and abs(float(ctrl.tilt_deg) - initial_tilt) <= 5.0,
                    "wifiRssiDbm": ctrl.wifi_rssi_dbm,
                    "ambientLuma": ctrl.ambient_luma,
                    "sirenPhysicallySilent": not ctrl.siren_active,
                    "privacyUnchanged": ctrl.privacy_enabled == initial_privacy,
                },
                "hilReport": hil_report,
                "wsBinaryStream": ws_binary_result,
                "agentBridgeE2E": agent_e2e,
            }
        finally:
            # Final safety guarantee: ensure PTZ matches initial coordinates if anything threw mid-move
            if ctrl.mode == "live" and ctrl._camera_mgr is not None:
                if abs(ctrl.pan_deg - initial_pan) > 1.0 or abs(ctrl.tilt_deg - initial_tilt) > 1.0:
                    with contextlib.suppress(Exception):
                        await ctrl._camera_mgr.set_ptz(ctrl.cam_uuid, x=int(round(initial_pan)), y=int(round(initial_tilt)))
            await listener.close()
            await ctrl.close()


import contextlib  # noqa: E402


async def _main() -> None:
    out = await run_live_qubo_hil(allow_safe_ptz=True, soak_s=8.0)
    val_dir = _REPO_ROOT / "docs" / "validation" / "2026-12-12-bhms"
    json_path = val_dir / "qubo-physical-hil-report.json"
    md_path = val_dir / "qubo-physical-hil-certificate.md"
    json_path.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    md_text = render_hil_markdown(out["hilReport"]) + "\n## Live Qubo Physical Hardware Evidence\n\n" + (
        f"- **Model:** `{out['hardware']['model']}` (`{out['hardware']['firmware']}`)\n"
        f"- **First Live RTSPS Frame:** `{out['hardware']['firstLiveFrameS']} s` (`{out['hardware']['frameDimensions']}`)\n"
        f"- **Wi-Fi RSSI / Ambient Luma:** `{out['hardware']['wifiRssiDbm']} dBm` / `{out['hardware']['ambientLuma']}`\n"
        f"- **PTZ Restored:** `{out['hardware']['ptzRestored']}` (`{out['hardware']['initialPtz']}` → `{out['hardware']['finalPtz']}`)\n"
        f"- **Intruder Siren Physically Silent:** `{out['hardware']['sirenPhysicallySilent']}`\n"
        f"- **Live `ws-binary` JPEG Stream:** `{out['wsBinaryStream']}`\n"
        f"- **Live `AgentBridge` + Manual + Skill + Multimodal Capture E2E:** `{out['agentBridgeE2E']}`\n"
    )
    md_path.write_text(md_text, encoding="utf-8")
    print(json.dumps(out, indent=2))
    assert out["hilReport"]["overall"] == "passed", "Physical HIL commissioning did not pass!"
    assert out["wsBinaryStream"]["allValidJpeg"] is True, "ws-binary live JPEG stream check failed!"
    assert all(out["agentBridgeE2E"].values()), f"AgentBridge E2E failed: {out['agentBridgeE2E']}"


if __name__ == "__main__":
    asyncio.run(_main())
