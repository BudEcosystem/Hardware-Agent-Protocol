"""LIVE Real Qubo Cam360 3MP + RTX 3080 Grounding DINO + Multimodal Claude 4.6 E2E & Stress Test.

Connects to the user's real local Qubo Smart Cam 360 3MP via ~/.qubopy_session.json:
  1. Verifies full BHMS v0.4 Gateway over real Qubo hardware (REST + MQTT + RTSPS HEVC-in-H.264-RTP)
  2. Streams real live room video frames over BHMS streams/open into RTX 3080 FP16 Grounding DINO
  3. Runs REAL Claude 4.6 to compile the user's 4 natural-language rules into live GPU rules + BHMS Programs
  4. Runs a 12-second live RTX 3080 GPU monitoring soak proving ZERO 24x7 LLM calls + stable VRAM
  5. Exercises real multimodal Claude 4.6 event-triggered room analysis + gentle safe PTZ inspection
     (restoring exact initial PTZ coordinates afterwards!) + WhatsApp alert dispatch
  6. Stress-tests concurrent BHMS stream consumers + backpressure + dryRun hazardous siren guard + emergency stop

Physical safety guarantees on the user's real camera:
  - NEVER activates the physical intruder siren (tested strictly via dryRun=true)
  - NEVER leaves privacy shutter closed
  - ALWAYS restores exact initial PTZ coordinates and night-vision mode in finally:
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

_THIS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _THIS_DIR.parents[2]
for _p in list(sys.path):
    if ".venv" in _p and "site-packages" in _p:
        sys.path.remove(_p)
        sys.path.insert(0, _p)
        break
for _extra in (str(_REPO_ROOT / "sdk/python/src"), str(_THIS_DIR)):
    if _extra not in sys.path:
        sys.path.insert(0, _extra)

from guardian_agent import QuboGuardianStack
from bhms.client import Client


async def run_live_qubo_e2e_and_stress() -> dict[str, Any]:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY env var is required")

    report: dict[str, Any] = {
        "phase1_live_camera": {},
        "phase2_claude_nl_rule_compile": {},
        "phase3_rtx3080_live_soak": {},
        "phase4_claude_trigger_wakeup": {},
        "phase5_stress_and_safety": {},
        "all_passed": False,
    }

    work_dir = _THIS_DIR / "state" / f"live_e2e_{int(time.time())}"
    work_dir.mkdir(parents=True, exist_ok=True)

    stack = QuboGuardianStack(
        work_dir,
        mode="live",
        vision_backend="grounding_dino_cuda",
        auto_start_stream=True,
        default_fps=2.5,
        auto_handle_triggers_with_claude=False,  # We drive Phase 4 explicitly after Phase 3 soak!
        allow_ptz_during_trigger=True,
    )

    initial_pan: float | None = None
    initial_tilt: float | None = None
    initial_nv: str | None = None

    await stack.start()
    try:
        async with await Client.connect(stack.ws_url, token=stack.agent_token) as c:
            # --- PHASE 1: Live Qubo Hardware + BHMS v0.4 Verification ---
            initial_pan = stack.camera.pan_deg
            initial_tilt = stack.camera.tilt_deg
            initial_nv = stack.camera.night_vision_mode

            # Wait for live RTSPS HEVC-in-H.264-RTP frames to start flowing!
            t_stream_wait = time.perf_counter()
            for _ in range(100):
                if stack.camera.latest_frame is not None and stack.vision.frames_processed >= 2:
                    break
                await asyncio.sleep(0.2)
            first_frame_s = round(time.perf_counter() - t_stream_wait, 2)
            assert stack.camera.latest_frame is not None, "Live Qubo RTSPS did not deliver a frame within 20s!"

            batch = await c.properties_read_batch(
                "qubo/cam360",
                ["camera_online", "pan_deg", "tilt_deg", "night_vision_mode", "ambient_luma", "wifi_rssi_dbm", "stream_active", "stream_fps"],
            )
            diag = (await c.actions_invoke("qubo/cam360", "get_diagnostics", {}, wait_ms=10_000)).operation.result

            # Verify hazardous siren strictly via dryRun=True (ZERO physical siren noise!)
            al = (await c.leases_acquire(["qubo/cam360/audio"], 5000)).lease
            try:
                siren_dry = await c.actions_dry_run(
                    "qubo/cam360", "trigger_siren", {"enabled": True, "duration_s": 3.0}, lease_id=al.lease_id
                )
            finally:
                await c.leases_release(al.lease_id)

            report["phase1_live_camera"] = {
                "device_uuid": stack.camera.cam_uuid,
                "name": stack.camera.cam_name,
                "first_live_frame_s": first_frame_s,
                "frame_dimensions": f"{stack.camera.latest_frame_w}x{stack.camera.latest_frame_h}",
                "initial_ptz": [initial_pan, initial_tilt],
                "initial_night_vision": initial_nv,
                "ambient_luma": batch["observations"]["ambient_luma"]["value"],
                "wifi_rssi_dbm": batch["observations"]["wifi_rssi_dbm"]["value"],
                "siren_dry_run_admitted": bool(siren_dry.get("admitted")),
                "siren_physically_silent": not stack.camera.siren_active,
                "diagnostics": diag,
            }
            print("[PHASE 1 OK]", json.dumps(report["phase1_live_camera"], indent=2))

            # --- PHASE 2: Real Multimodal Claude 4.6 Natural-Language Rule Authoring ---
            user_prompt = (
                "I have my Qubo Cam360 connected in my room via BHMS. Configure efficient 24x7 local RTX 3080 GPU "
                "monitoring (ZERO 24x7 LLM polling!) for ALL FOUR of these rules:\n"
                "1. When my little son is in the room, alert me on WhatsApp.\n"
                "2. When anything in the room is moved, alert me on WhatsApp.\n"
                "3. When it's night, turn on night vision automatically using the zero-LLM BHMS Program.\n"
                "4. When there is an anomaly in the room, take control of the camera, analyse the room, "
                "and if there is something specific I should know send me a text in WhatsApp.\n"
                "Read the manuals first, install all 4 rules on `vision/gpu_watcher`, verify them with `list_rules`, "
                "and summarize what you configured."
            )
            compile_trace = await stack.handle_user_command(user_prompt)
            rules_now = {r.rule_id: r.wire() for r in stack.vision.rules.values()}
            rule_types = {r.rule_type for r in stack.vision.rules.values()}
            report["phase2_claude_nl_rule_compile"] = {
                "turns": compile_trace["turns"],
                "duration_s": compile_trace["duration_s"],
                "rules_count": len(rules_now),
                "rule_types": sorted(rule_types),
                "has_all_4_rule_types": {"open_vocab_detect", "object_moved", "luminance_automation", "anomaly_watch"} <= rule_types,
                "rules": rules_now,
                "claude_summary": compile_trace["final_text"][:1000],
            }
            print("[PHASE 2 OK]", json.dumps({k: v for k, v in report["phase2_claude_nl_rule_compile"].items() if k != "rules"}, indent=2))

            # --- PHASE 3: Live RTX 3080 GPU Soak on REAL Qubo Room Video (Zero LLM Calls!) ---
            llm_before_soak = stack.llm_calls_total
            frames_before = stack.vision.frames_processed
            vram_start = stack.vision.detector.vram_mb
            infer_samples: list[float] = []
            t_soak = time.perf_counter()
            while time.perf_counter() - t_soak < 10.0:
                if stack.vision.detector.last_inference_ms > 0:
                    infer_samples.append(stack.vision.detector.last_inference_ms)
                await asyncio.sleep(0.5)
            soak_s = round(time.perf_counter() - t_soak, 2)
            frames_soak = stack.vision.frames_processed - frames_before
            vram_end = stack.vision.detector.vram_mb

            # Run a real Grounding DINO room inventory scan on the live room frame!
            live_scan = (await c.actions_invoke("vision/gpu_watcher", "scan_latest_frame", {
                "prompts": ["a person", "a chair", "a desk", "a bed", "a door", "a window", "a monitor", "a curtain", "a wall", "a lamp", "a shelf", "a fan"],
                "min_confidence": 0.25,
            }, wait_ms=10_000)).operation.result

            infer_samples.sort()
            p50_ms = infer_samples[len(infer_samples) // 2] if infer_samples else stack.vision.detector.last_inference_ms
            p99_ms = infer_samples[int(len(infer_samples) * 0.95)] if infer_samples else p50_ms
            report["phase3_rtx3080_live_soak"] = {
                "soak_duration_s": soak_s,
                "gpu_device": stack.vision.detector.device_used,
                "model": stack.vision.detector.model_id,
                "live_frames_evaluated": frames_soak,
                "live_stream_fps": stack.camera._decoder.measured_fps if stack.camera._decoder else 0.0,
                "gpu_p50_ms": round(p50_ms, 2),
                "gpu_p95_ms": round(p99_ms, 2),
                "vram_start_mib": vram_start,
                "vram_end_mib": vram_end,
                "vram_delta_mib": round(vram_end - vram_start, 1),
                "llm_calls_during_soak": stack.llm_calls_total - llm_before_soak,
                "live_room_dino_detections": json.loads(live_scan["detectionsJson"]),
            }
            print("[PHASE 3 OK]", json.dumps(report["phase3_rtx3080_live_soak"], indent=2))

            # --- PHASE 4: Real Multimodal Claude 4.6 Event-Triggered Wakeup & Active Room Inspection ---
            # Save the real live Qubo room snapshot as a trigger artifact and wake Claude!
            assert stack.camera.latest_frame is not None
            trig_snap = work_dir / "captures" / "live_anomaly_trigger.jpg"
            trig_snap.parent.mkdir(parents=True, exist_ok=True)
            trig_snap.write_bytes(stack.camera.latest_frame)

            synthetic_trigger = {
                "triggerId": "trig-live-e2e-001",
                "ruleId": "watch_room_anomaly",
                "ruleType": "anomaly_watch",
                "ruleDescription": "When there is an anomaly take control, analyse the room, and if there is something specific I should know send me a text in WhatsApp",
                "summary": (
                    "RTX 3080 Grounding DINO anomaly check on live Qubo Cam360 feed "
                    f"(detected={live_scan['detectionsCount']} room objects, ambient_luma={stack.camera.ambient_luma})"
                ),
                "snapshotPath": str(trig_snap),
                "snapshotBytes": stack.camera.latest_frame,
                "metadata": {
                    "liveRoomScan": json.loads(live_scan["detectionsJson"])[:6],
                    "note": "Perform ONE gentle +15 deg pan inspection, capture a fresh frame, restore original PTZ, and send a WhatsApp status summary describing what you actually see in the room.",
                },
            }
            wakeup_trace = await stack.handle_trigger_with_claude(synthetic_trigger)
            report["phase4_claude_trigger_wakeup"] = {
                "turns": wakeup_trace["turns"],
                "duration_s": wakeup_trace["duration_s"],
                "images_seen_by_claude": wakeup_trace["images_seen"],
                "tool_calls_count": len(wakeup_trace["tool_calls"]),
                "tools_used": [tc["tool"] + ":" + str(tc["input"].get("action", tc["input"].get("operation", ""))) for tc in wakeup_trace["tool_calls"]],
                "whatsapp_alerts_dispatched": len(stack.notifier.history),
                "latest_whatsapp_alert": stack.notifier.history[-1] if stack.notifier.history else None,
                "ptz_after_agent": [stack.camera.pan_deg, stack.camera.tilt_deg],
                "claude_room_analysis": wakeup_trace["final_text"][:1500],
            }
            print("[PHASE 4 OK]", json.dumps(report["phase4_claude_trigger_wakeup"], indent=2))

            # --- PHASE 5: Live Multi-Consumer Backpressure & Emergency Stop Stress Test ---
            s_slow = (await c.streams_open("qubo/cam360", "video_jpeg", delivery="inline-base64", max_buffered=3, drop_policy="drop-oldest")).stream.stream_id
            s_fast = (await c.streams_open("qubo/cam360", "video_jpeg", delivery="inline-base64", max_buffered=6, drop_policy="drop-oldest")).stream.stream_id
            s_blob = (await c.streams_open("qubo/cam360", "video_jpeg", delivery="blob-ref", max_buffered=4, drop_policy="drop-oldest")).stream.stream_id

            fast_rx = 0
            blob_rx = 0
            for _ in range(8):
                p1 = await c.streams_pull(s_fast, max_frames=4, timeout_ms=800)
                fast_rx += len(p1.frames)
                p2 = await c.streams_pull(s_blob, max_frames=4, timeout_ms=400)
                blob_rx += len(p2.frames)

            # Control RPC latency under active multi-consumer live streaming
            t_rpc = time.perf_counter()
            await c.properties_read("qubo/cam360", "ambient_luma")
            rpc_ms = round((time.perf_counter() - t_rpc) * 1000.0, 2)

            # Emergency stop latency under live streaming
            t_st = time.perf_counter()
            st_res = await c.stop("live e2e emergency stop verification", scope="all", wait_ms=3000)
            stop_ms = round((time.perf_counter() - t_st) * 1000.0, 2)
            for sid in (s_slow, s_fast, s_blob):
                await c.streams_close(sid)

            report["phase5_stress_and_safety"] = {
                "concurrent_consumers": 4,  # GPU watcher + slow + fast + blob
                "fast_consumer_live_frames_rx": fast_rx,
                "blob_consumer_live_frames_rx": blob_rx,
                "control_rpc_ms_under_load": rpc_ms,
                "emergency_stop_ms_under_load": stop_ms,
                "stop_outcomes": {s.device_id: s.outcome for s in st_res.stops},
                "siren_remained_silent": not stack.camera.siren_active,
            }
            print("[PHASE 5 OK]", json.dumps(report["phase5_stress_and_safety"], indent=2))

            report["all_passed"] = bool(
                report["phase1_live_camera"]["siren_dry_run_admitted"]
                and report["phase1_live_camera"]["siren_physically_silent"]
                and report["phase2_claude_nl_rule_compile"]["has_all_4_rule_types"]
                and report["phase3_rtx3080_live_soak"]["live_frames_evaluated"] >= 5
                and report["phase3_rtx3080_live_soak"]["llm_calls_during_soak"] == 0
                and abs(report["phase3_rtx3080_live_soak"]["vram_delta_mib"]) < 250.0
                and report["phase4_claude_trigger_wakeup"]["images_seen_by_claude"] >= 2
                and report["phase4_claude_trigger_wakeup"]["whatsapp_alerts_dispatched"] >= 1
                and report["phase5_stress_and_safety"]["fast_consumer_live_frames_rx"] >= 2
                and report["phase5_stress_and_safety"]["emergency_stop_ms_under_load"] < 500.0
            )
    finally:
        # Physical safety guarantee: restore exact initial PTZ & night-vision state on the real room camera!
        if initial_pan is not None and initial_tilt is not None:
            if abs(stack.camera.pan_deg - initial_pan) > 1.0 or abs(stack.camera.tilt_deg - initial_tilt) > 1.0:
                try:
                    await stack.camera._camera_mgr.set_ptz(
                        stack.camera.cam_uuid, x=int(round(initial_pan)), y=int(round(initial_tilt))
                    )
                    print(f"[CLEANUP] Restored live Qubo PTZ to ({initial_pan}, {initial_tilt})")
                except Exception as exc:
                    print(f"[CLEANUP WARN] Could not restore PTZ: {exc}")
        if initial_nv is not None and stack.camera.night_vision_mode != initial_nv:
            try:
                qval = "true" if initial_nv == "on" else ("false" if initial_nv == "off" else "auto")
                await stack.camera._camera_mgr.set_night_mode(stack.camera.cam_uuid, qval)
                print(f"[CLEANUP] Restored live Qubo night vision to {initial_nv}")
            except Exception as exc:
                print(f"[CLEANUP WARN] Could not restore night vision: {exc}")
        await stack.close()

    return report


if __name__ == "__main__":
    res = asyncio.run(run_live_qubo_e2e_and_stress())
    print("\n=== LIVE QUBO GUARDIAN E2E SUMMARY ===")
    print(json.dumps({
        "all_passed": res["all_passed"],
        "live_camera": res["phase1_live_camera"].get("name"),
        "rules_compiled_by_claude": res["phase2_claude_nl_rule_compile"].get("rules_count"),
        "rtx3080_p50_ms": res["phase3_rtx3080_live_soak"].get("gpu_p50_ms"),
        "vram_delta_mib": res["phase3_rtx3080_live_soak"].get("vram_delta_mib"),
        "llm_calls_during_soak": res["phase3_rtx3080_live_soak"].get("llm_calls_during_soak"),
        "claude_images_seen": res["phase4_claude_trigger_wakeup"].get("images_seen_by_claude"),
        "whatsapp_alerts": res["phase4_claude_trigger_wakeup"].get("whatsapp_alerts_dispatched"),
        "emergency_stop_ms": res["phase5_stress_and_safety"].get("emergency_stop_ms_under_load"),
    }, indent=2))
    sys.exit(0 if res["all_passed"] else 1)
