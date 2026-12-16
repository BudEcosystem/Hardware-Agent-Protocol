"""Comprehensive automated unit, integration, GPU, and stress test suite for BHMS Qubo Guardian."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from pathlib import Path

import pytest

from guardian_agent import QuboGuardianStack
from qubo_stream_decoder import SimSceneState

from bhms.bridges.core import AgentBridge
from bhms.client import Client
from bhms.protocol.errors import BhmsError


@pytest.mark.asyncio
async def test_qubo_guardian_bhms_v04_controls_manuals_leases_and_dryrun(tmp_path: Path) -> None:
    """Verify full BHMS v0.4 surface across qubo/cam360, vision/gpu_watcher, and notify/whatsapp."""
    scene = SimSceneState()
    stack = QuboGuardianStack(
        tmp_path, mode="sim", vision_backend="fast_cv", sim_scene=scene,
        auto_start_stream=True, default_fps=10.0,
    )
    await stack.start()
    try:
        async with await Client.connect(stack.ws_url, token=stack.agent_token) as c:
            assert c.version == "2027-01-15"
            devs = {d.device_id for d in (await c.devices_list()).devices}
            assert {"qubo/cam360", "vision/gpu_watcher", "notify/whatsapp"} <= devs

            # Agent Manuals on gateway + all 3 devices (including machine-synthesized constraints!)
            for did in (None, "qubo/cam360", "vision/gpu_watcher", "notify/whatsapp"):
                toc = await c.manuals_toc(device_id=did)
                assert any(s["id"] == "enforced_constraints" and s["source"] == "machine-synthesized" for s in toc["sections"])

            # Batch properties/read on qubo/cam360
            batch = await c.properties_read_batch(
                "qubo/cam360",
                ["pan_deg", "tilt_deg", "night_vision_mode", "stream_active", "ambient_luma", "camera_online"],
            )
            obs = batch["observations"]
            assert obs["camera_online"]["value"] is True
            assert obs["stream_active"]["value"] is True
            assert obs["ambient_luma"]["value"] > 80.0
            assert all(o["quality"] == "valid" and o["evidence"] == "simulated" for o in obs.values())

            # Lease enforcement on pan_tilt_move (must fail without lease, succeed with lease!)
            with pytest.raises(BhmsError) as exc_info:
                await c.actions_invoke("qubo/cam360", "pan_tilt_move", {"x": 30.0, "y": -10.0}, wait_ms=2000)
            assert exc_info.value.bhms_code == "LEASE_REQUIRED"

            # Hazardous siren dryRun preflight (with lease -> admitted=True, siren stays OFF!)
            audio_lease = (await c.leases_acquire(["qubo/cam360/audio"], 5000)).lease
            try:
                dry = await c.actions_dry_run(
                    "qubo/cam360", "trigger_siren", {"enabled": True, "duration_s": 5.0},
                    lease_id=audio_lease.lease_id,
                )
                assert dry["admitted"] is True
                assert stack.camera.siren_active is False
            finally:
                await c.leases_release(audio_lease.lease_id)

            # PTZ move + preset save/goto + AgentBridge multimodal JPEG snapshot projection!
            ptz_lease = (await c.leases_acquire(["qubo/cam360/ptz"], 10_000)).lease
            try:
                mv = await c.actions_invoke(
                    "qubo/cam360", "pan_tilt_move", {"x": 45.0, "y": -15.0},
                    lease_id=ptz_lease.lease_id, wait_ms=3000,
                )
                assert mv.operation.state == "completed"
                assert stack.camera.pan_deg == 45.0 and stack.camera.tilt_deg == -15.0

                await c.actions_invoke("qubo/cam360", "ptz_preset_save", {"name": "desk"}, lease_id=ptz_lease.lease_id, wait_ms=2000)
                await c.actions_invoke(
                    "qubo/cam360", "pan_tilt_move", {"x": 0.0, "y": 0.0},
                    lease_id=ptz_lease.lease_id, wait_ms=3000,
                )
                await c.actions_invoke(
                    "qubo/cam360", "ptz_preset_goto", {"name": "desk"},
                    lease_id=ptz_lease.lease_id, wait_ms=3000,
                )
                assert stack.camera.pan_deg == 45.0 and stack.camera.tilt_deg == -15.0
            finally:
                await c.leases_release(ptz_lease.lease_id)

            # Multimodal JPEG projection via AgentBridge
            bridge = AgentBridge(c, manual_tool=True, stream_tools=True)
            snap = await bridge.call("bhms_invoke", {"device_id": "qubo/cam360", "action": "capture_frame", "arguments": {}})
            assert not snap.is_error
            assert len(snap.images) == 1
            raw_jpg = base64.b64decode(snap.images[0][0])
            assert raw_jpg.startswith(b"\xff\xd8") and snap.images[0][1] == "image/jpeg"
    finally:
        await stack.close()


@pytest.mark.asyncio
async def test_qubo_guardian_zero_llm_rules_night_vision_child_and_object_moved(tmp_path: Path) -> None:
    """Prove all 4 user rules operate locally at ZERO LLM cost until genuine triggers fire."""
    scene = SimSceneState(ambient_light=0.85, child_present=False, mug_pos=(460, 230))
    stack = QuboGuardianStack(
        tmp_path, mode="sim", vision_backend="fast_cv", sim_scene=scene,
        auto_start_stream=True, default_fps=12.0,
    )
    await stack.start()
    try:
        async with await Client.connect(stack.ws_url, token=stack.agent_token) as c:
            # Register all 4 rules via BHMS actions on vision/gpu_watcher
            await c.actions_invoke("vision/gpu_watcher", "add_rule", {
                "rule_id": "auto_night_vision",
                "description": "When it is night turn on night vision automatically",
                "rule_type": "luminance_automation",
                "dark_threshold": 60.0,
                "bright_threshold": 90.0,
                "cooldown_s": 0.5,
                "action_mode": "bhms_program",
            }, wait_ms=3000)
            await c.actions_invoke("vision/gpu_watcher", "add_rule", {
                "rule_id": "watch_object_moved",
                "description": "When anything in the room is moved alert me",
                "rule_type": "object_moved",
                "min_change_pct": 0.7,
                "min_consecutive_frames": 2,
                "cooldown_s": 0.5,
                "action_mode": "alert_agent",
            }, wait_ms=3000)
            await c.actions_invoke("vision/gpu_watcher", "add_rule", {
                "rule_id": "watch_little_son",
                "description": "When my little son is in the room alert me",
                "rule_type": "open_vocab_detect",
                "prompts": ["a small child", "a young boy", "a toddler"],
                "min_confidence": 0.4,
                "min_consecutive_frames": 2,
                "cooldown_s": 0.5,
                "action_mode": "direct_notify",
            }, wait_ms=3000)

            # Wait for clean baseline capture
            for _ in range(40):
                if stack.vision._baseline_rgb is not None and stack.vision.frames_processed >= 4:
                    break
                await asyncio.sleep(0.05)
            assert stack.vision._baseline_rgb is not None
            assert stack.llm_calls_total == 0

            # 1) Global lighting dim (night falls): MUST trigger autonomous night vision BHMS Program,
            #    MUST NOT false-trigger object_moved!
            scene.ambient_light = 0.14
            for _ in range(50):
                if stack.camera.night_vision_mode == "on":
                    break
                await asyncio.sleep(0.08)
            assert stack.camera.night_vision_mode == "on", "Deterministic BHMS Program failed to turn night vision ON"
            assert stack.vision.autonomous_program_runs >= 1
            assert stack.llm_calls_total == 0  # ZERO LLM calls!
            moved_during_dim = [t for t in stack.received_triggers if t["ruleId"] == "watch_object_moved"]
            assert len(moved_during_dim) == 0, f"Global lighting dim falsely triggered object_moved: {moved_during_dim}"

            # Brighten room back -> autonomous BHMS Program restores night vision to "auto"
            scene.ambient_light = 0.85
            for _ in range(50):
                if stack.camera.night_vision_mode == "auto":
                    break
                await asyncio.sleep(0.08)
            assert stack.camera.night_vision_mode == "auto"
            assert stack.vision.autonomous_program_runs >= 2
            await c.actions_invoke("vision/gpu_watcher", "reset_baseline", {}, wait_ms=2000)
            await asyncio.sleep(0.25)

            # 2) Physically move the red coffee mug + laptop across the desk -> MUST fire watch_object_moved
            #    with BEFORE/AFTER composite JPEG saved!
            scene.mug_pos = (330, 230)
            scene.laptop_pos = (380, 210)
            for _ in range(50):
                if any(t["ruleId"] == "watch_object_moved" for t in stack.received_triggers):
                    break
                await asyncio.sleep(0.08)
            moved_trigs = [t for t in stack.received_triggers if t["ruleId"] == "watch_object_moved"]
            assert len(moved_trigs) >= 1, "Moving objects on desk did not trigger watch_object_moved"
            snap_p = Path(moved_trigs[-1]["snapshotPath"])
            assert snap_p.exists() and snap_p.stat().st_size > 2000

            # 3) Child enters the room -> MUST fire watch_little_son and dispatch WhatsApp outbox alert!
            scene.child_present = True
            for _ in range(50):
                if any(t["ruleId"] == "watch_little_son" for t in stack.received_triggers) and len(stack.notifier.history) >= 1:
                    break
                await asyncio.sleep(0.08)
            child_trigs = [t for t in stack.received_triggers if t["ruleId"] == "watch_little_son"]
            assert len(child_trigs) >= 1, "Child entering room did not trigger watch_little_son"
            assert len(stack.notifier.history) >= 1
            assert stack.llm_calls_total == 0  # Still ZERO 24x7 LLM calls!
    finally:
        await stack.close()


@pytest.mark.asyncio
async def test_qubo_guardian_rtx3080_grounding_dino_real_gpu_inference(tmp_path: Path) -> None:
    """Verify real RTX 3080 FP16 Grounding DINO runs over BHMS stream with stable VRAM & low latency."""
    import torch

    if not torch.cuda.is_available():
        pytest.skip("CUDA GPU not available")

    scene = SimSceneState(ambient_light=0.85, child_present=True)
    stack = QuboGuardianStack(
        tmp_path, mode="sim", vision_backend="grounding_dino_cuda", sim_scene=scene,
        auto_start_stream=True, default_fps=6.0,
    )
    await stack.start()
    try:
        async with await Client.connect(stack.ws_url, token=stack.agent_token) as c:
            assert stack.vision.detector.device_used == "cuda"
            await c.actions_invoke("vision/gpu_watcher", "add_rule", {
                "rule_id": "gpu_dino_watch",
                "description": "Detect person, child, laptop, or coffee mug on RTX 3080",
                "rule_type": "open_vocab_detect",
                "prompts": ["a person", "a child", "a laptop", "a red mug"],
                "min_confidence": 0.22,
                "min_consecutive_frames": 1,
                "cooldown_s": 1.0,
                "action_mode": "alert_agent",
            }, wait_ms=5000)

            # Wait for >= 6 real RTX 3080 inference frames
            for _ in range(80):
                if stack.vision.frames_processed >= 6 and stack.vision.detector.last_inference_ms > 0:
                    break
                await asyncio.sleep(0.1)

            vram_start = stack.vision.detector.vram_mb
            assert stack.vision.frames_processed >= 6
            assert 1.0 < stack.vision.detector.last_inference_ms < 500.0
            assert 200.0 < vram_start < 4000.0

            # Also test on-demand scan_latest_frame action
            scan = await c.actions_invoke("vision/gpu_watcher", "scan_latest_frame", {
                "prompts": ["a desk", "a window", "a laptop", "a person"],
                "min_confidence": 0.20,
            }, wait_ms=10_000)
            assert scan.operation.state == "completed"
            vram_end = stack.vision.detector.vram_mb
            assert abs(vram_end - vram_start) < 250.0, f"Potential VRAM leak: {vram_start} -> {vram_end} MiB"
    finally:
        await stack.close()


@pytest.mark.asyncio
async def test_qubo_guardian_stress_multiconsumer_leases_and_emergency_stop(tmp_path: Path) -> None:
    """Stress test: high-FPS multi-consumer backpressure + lease contention + mid-patrol/mid-siren emergency stop."""
    scene = SimSceneState()
    stack = QuboGuardianStack(
        tmp_path, mode="sim", vision_backend="fast_cv", sim_scene=scene,
        auto_start_stream=True, default_fps=25.0,
    )
    await stack.start()
    try:
        async with await Client.connect(stack.ws_url, token=stack.agent_token) as c1, \
                   await Client.connect(stack.ws_url, token=stack.watcher_token) as c2:
            # Open 3 simultaneous stream consumers (1 slow consumer that never pulls -> tests drop-oldest isolation!)
            s_slow = (await c1.streams_open("qubo/cam360", "video_jpeg", delivery="inline-base64", max_buffered=4, drop_policy="drop-oldest")).stream.stream_id
            s_fast = (await c1.streams_open("qubo/cam360", "video_jpeg", delivery="inline-base64", max_buffered=8, drop_policy="drop-oldest")).stream.stream_id
            s_blob = (await c2.streams_open("qubo/cam360", "video_jpeg", delivery="blob-ref", max_buffered=4, drop_policy="drop-oldest")).stream.stream_id

            # Drain fast & blob consumers while slow consumer sits idle accumulating drops
            fast_count = 0
            for _ in range(12):
                pulled = await c1.streams_pull(s_fast, max_frames=8, timeout_ms=200)
                fast_count += len(pulled.frames)
                await c2.streams_pull(s_blob, max_frames=4, timeout_ms=100)
            assert fast_count >= 5

            # Start long PTZ patrol + sound siren (sim mode!), THEN slam emergency BHMS stop!
            lease = (await c1.leases_acquire(["qubo/cam360/ptz", "qubo/cam360/audio"], 20_000)).lease
            await c1.actions_invoke("qubo/cam360", "trigger_siren", {"enabled": True, "duration_s": 20.0},
                                    lease_id=lease.lease_id, wait_ms=2000)
            assert stack.camera.siren_active is True

            # Launch a long multi-waypoint patrol sweep asynchronously
            patrol_op = (await c1.actions_invoke(
                "qubo/cam360", "ptz_patrol_sweep",
                {"waypoints": [{"x": -60, "y": 0}, {"x": 0, "y": 20}, {"x": 60, "y": 0}, {"x": 0, "y": 0}], "dwell_ms": 3000},
                lease_id=lease.lease_id, wait_ms=0,
            )).operation

            assert patrol_op.state in ('accepted', 'dispatching', 'running')

            # Establish contention before the stop. The pending request belongs to the previous run.
            waiter_task = asyncio.create_task(
                c2.leases_acquire(["qubo/cam360/ptz"], 5000, wait_ms=5000)
            )
            async with asyncio.timeout(2):
                while not (await c1.leases_list()).queue_depth:
                    assert not waiter_task.done()
                    await asyncio.sleep(0.01)

            # Slam emergency BHMS stop from c2 under full streaming + patrol + siren load!
            t_stop = time.perf_counter()
            stop_res = await c2.stop("stress test emergency halt", scope="all", wait_ms=3000)
            stop_ms = (time.perf_counter() - t_stop) * 1000.0
            assert stop_ms < 500.0, f"Emergency stop took too long under streaming load: {stop_ms:.1f}ms"
            cam_stop = next(s for s in stop_res.stops if s.device_id == "qubo/cam360")
            assert cam_stop.outcome == "confirmed"
            assert stack.camera.siren_active is False, "Emergency stop MUST immediately silence intruder siren!"
            assert stack.camera.stop_invocations >= 1

            # A queued request cannot silently take control after the stop. Check both principals.
            with pytest.raises(BhmsError) as stopped:
                await asyncio.wait_for(waiter_task, timeout=1.0)
            assert stopped.value.bhms_code == "FENCED" and not stopped.value.may_have_acted
            listed = await c1.leases_list(resource="qubo/cam360/ptz")
            assert listed.queue_depth == 0 and not listed.leases
            with pytest.raises(BhmsError) as revoked:
                await c1.leases_renew(lease.lease_id, 5000)
            assert revoked.value.bhms_code == "FENCED"
            c2_lease = (await c2.leases_acquire(["qubo/cam360/ptz"], 5000)).lease
            assert c2_lease.fence > lease.fence and c2_lease.lease_id != lease.lease_id
            await c2.leases_release(c2_lease.lease_id)

            # Clean up open streams
            for cl, sid in ((c1, s_slow), (c1, s_fast), (c2, s_blob)):
                await cl.streams_close(sid)
    finally:
        await stack.close()


@pytest.mark.asyncio
async def test_conditional_pickup_from_nl_over_stream_to_local_outbox(tmp_path, monkeypatch):
    """The simulator changes only the JPEG scene. No detection or BHMS calls are mocked."""
    from PIL import Image
    from vision_client import VisionClient

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "invalid://must-never-be-contacted")
    scene = SimSceneState(sofa_present=True, door_closed=True, bag_pos=(115, 225))
    stack = QuboGuardianStack(
        tmp_path, mode="sim", vision_backend="fast_cv", sim_scene=scene,
        auto_handle_triggers_with_claude=True, default_fps=15,
    )

    async def observe(n=5):
        goal = stack.vision.frames_processed + n
        async with asyncio.timeout(8):
            while stack.vision.frames_processed < goal:
                await asyncio.sleep(0.02)

    await stack.start()
    try:
        result = await stack.compile_natural_language_rule(
            "Alert me when the bag is on the sofa and the door is closed, and someone picks it up",
            "Check the before and after frames and alert me.",
        )
        assert result["rule"]["ruleType"] == "conditional_pickup"
        rid = result["rule"]["ruleId"]
        assert json.loads((tmp_path / "rules.json").read_text())[0]["prompts"] == ["a bag", "a sofa"]
        await observe()
        assert stack.vision.rules[rid].pickup.before is not None

        scene.bag_pos = (115, 115)  # no person
        await observe()
        scene.bag_pos = (115, 225)
        scene.adult_present = True
        await observe()
        scene.bag_pos = None  # occlusion is not evidence of pickup
        await observe()
        scene.bag_pos = (115, 225)
        await observe()
        scene.door_closed = False
        scene.bag_pos = (115, 115)
        await observe()
        scene.door_closed = True  # already held when the door closes
        await observe()
        assert not stack.received_triggers and not stack.notifier.history

        scene.bag_pos = (115, 225)
        await observe()
        scene.bag_pos = (115, 205)
        await observe(3)
        scene.bag_pos = (115, 115)
        async with asyncio.timeout(5):
            while not stack.notifier.history:
                await asyncio.sleep(0.02)
        await observe()
        assert len(stack.received_triggers) == len(stack.notifier.history) == 1
        trigger = stack.received_triggers[0]
        assert trigger["ruleId"] == rid
        assert trigger["metadata"]["evidence"] == "estimated"
        assert trigger["metadata"]["before"][0]["box"][1] > trigger["metadata"]["after"][0]["box"][1]
        with Image.open(trigger["snapshotPath"]) as im:
            assert im.size == (2 * scene.width, scene.height)
        client = stack._agent_client
        remote = await VisionClient.discover(client)
        event, = (await client.events_read(device_id=remote.device_id, types=["vision.trigger_fired"])).events
        assert not event.data["snapshotPath"] and event.data["snapshotDigest"] == trigger["snapshotDigest"]
        assert await remote.snapshot(event) == Path(trigger["snapshotPath"]).read_bytes()
        history = json.loads((await remote.action("get_trigger_history"))["triggersJson"])
        assert not history[0]["snapshotPath"] and history[0]["snapshotDigest"] == trigger["snapshotDigest"]
        assert stack.vision.server.blobs.delete(stack.vision._snapshots[-1][2]["blobId"])
        with pytest.raises(RuntimeError, match="expired"):
            await remote.snapshot(event)
        record = json.loads(next((tmp_path / "alerts").glob("wa-*.json")).read_text())
        assert record["status"] == "delivered_to_outbox" and record["ruleId"] == rid
        assert "Possible pickup" in record["message"] and stack.llm_calls_total == 0
    finally:
        await stack.close()


def test_pickup_requires_unambiguous_continuous_evidence():
    from gpu_vision_engine import Detection, VisionRule
    from PIL import Image

    rule = VisionRule("test", "test", "conditional_pickup", ["a bag", "a sofa"])
    frame = Image.new("RGB", (640, 360))
    door = Detection("a closed door", .95, (480, 60, 570, 280))
    sofa = Detection("a sofa", .9, (50, 185, 240, 280))
    bag = Detection("a bag", .8, (100, 205, 145, 250))
    resting = [door, sofa, bag]
    lifted = [door, sofa, Detection("a bag", .9, (100, 100, 145, 145)), Detection("a person", .9, (80, 60, 160, 310))]
    for bad in (
        lifted[1:], lifted + [Detection("open door", .8, door.box_xyxy)],
        [Detection("door", .98, door.box_xyxy)] + lifted[1:],
        [Detection("closed door", .1, door.box_xyxy)] + lifted[1:],
        lifted + [bag], lifted[:-1], lifted[0:1] + lifted[2:],
    ):
        rule.pickup.reset()
        for i, observations in enumerate([resting, resting, lifted, bad, lifted, lifted]):
            assert rule.pickup.observe(rule, observations, frame, i + 1) is None
    for t, observations in [(1, resting), (2, resting), (8, lifted), (9, lifted)]:
        assert rule.pickup.observe(rule, observations, frame, t) is None


@pytest.mark.asyncio
async def test_camera_event_wakes_watcher_through_gateway_without_video(tmp_path):
    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="fast_cv", auto_start_stream=False)
    await stack.start()
    try:
        await stack.compile_natural_language_rule("Watch for unusual events", "Review the alert", use_llm=False)
        stack.camera._on_mqtt_event({"type": "mqtt_event", "service": "camera", "event_name": "personDetected"})
        async with asyncio.timeout(5):
            while not stack.received_triggers:
                await asyncio.sleep(0.02)
        assert stack.received_triggers[0]["metadata"]["mqttEvent"]["eventName"] == "personDetected"
        assert stack.vision.frames_processed == 0
    finally:
        await stack.close()


@pytest.mark.asyncio
async def test_video_reopen_discards_old_pickup_evidence(tmp_path):
    scene = SimSceneState(sofa_present=True, door_closed=True, bag_pos=(115, 225))
    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="fast_cv", sim_scene=scene, default_fps=15)
    await stack.start()
    try:
        for text in ("Pick up a bag from the sofa when the door is open",
                     "Lift a bag from the desk unless the door is closed"):
            with pytest.raises(ValueError, match="Unsupported pickup"):
                await stack.compile_natural_language_rule(text, "Alert me", use_llm=False)
        assert not stack.vision.rules
        await stack.compile_natural_language_rule(
            "Alert when someone picks up the bag from the sofa and the door stays closed", "Alert me", use_llm=False)
        rule, = stack.vision.rules.values()
        async with asyncio.timeout(6):
            while rule.pickup.before is None:
                await asyncio.sleep(.02)
        streams = stack.camera.server.streams
        active, = [sid for sid, st in streams._streams.items() if not st.closed]
        await streams.close(active)
        scene.bag_pos = (115, 106)
        scene.adult_present = True
        goal = stack.vision.frames_processed + 6
        async with asyncio.timeout(6):
            while stack.vision.frames_processed < goal:
                await asyncio.sleep(.02)
        assert stack.vision._running and rule.pickup.before is None
        ready = stack.vision.readiness()
        assert ready["observationGaps"] == 1 and ready["lastGapReason"] == "stream_interrupted"
        assert not ready["observationInterrupted"] and ready["cameraFresh"]
        events = (await stack._agent_client.events_read(
            device_id="vision/gpu_watcher", types=["vision.observation_gap"])).events
        assert len(events) == 1 and events[0].data["observationGaps"] == 1
        assert not stack.received_triggers
        assert len([s for s in streams._streams.values() if not s.closed]) == 1
        await stack.vision.stop_watching()
        await asyncio.sleep(.4)
        assert stack.vision.readiness()["observationGaps"] == 1
        assert all(st.closed for st in streams._streams.values())
    finally:
        await stack.close()


@pytest.mark.asyncio
async def test_silent_video_and_bad_wire_frames_break_evidence(tmp_path, monkeypatch):
    import gpu_vision_engine as engine
    from qubo_stream_decoder import render_sim_room_jpeg

    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="fast_cv", auto_start_stream=False)
    await stack.start()
    try:
        vision = stack.vision
        camera = stack.camera
        jpeg = render_sim_room_jpeg(SimSceneState())[0]
        original = stack._watcher_client.streams_pull
        fault = [None]
        delivered = asyncio.Event()

        async def pull(*args, **kwargs):
            result = await original(*args, **kwargs)
            if result.frames:
                key = fault[0]
                patch = {"device_id": "other", "source": "ir", "stream_id": "unknown", "sequence": 0,
                         "metadata": {}, "digest": "sha256:" + "a"*64, "byte_length": 1, "media_type": "text/plain"}
                frame = result.frames[0]
                if key:
                    result.frames[0] = frame.model_copy(update={key: patch[key]})
                delivered.set()
            return result.model_copy(update={"dropped": 7})

        monkeypatch.setattr(stack._watcher_client, "streams_pull", pull)
        async with asyncio.timeout(12):
            while not any(not s.closed for s in camera.server.streams._streams.values()):
                await asyncio.sleep(.02)

            async def sample(key=None):
                fault[0] = key
                delivered.clear()
                await camera.device.push_frame("video_jpeg", jpeg, media_type="image/jpeg",
                                               metadata={"decodedAt": time.time(), "panDeg": 0, "tiltDeg": 0})
                await delivered.wait()
                while vision.readiness()["observationInterrupted"] != bool(key):
                    await asyncio.sleep(.01)

            await sample()
            while vision.frames_processed < 1:
                await asyncio.sleep(.01)
            monkeypatch.setattr(engine, "FRAME_LIMIT_S", .25)
            while not vision.readiness()["observationInterrupted"]:
                await asyncio.sleep(.02)
            assert vision.readiness()["lastGapReason"] == "timeout"
            assert vision._latest_frame_jpeg is None
            monkeypatch.setattr(engine, "FRAME_LIMIT_S", 3)
            for index, field in enumerate(("device_id", "source", "stream_id", "sequence", "metadata",
                                           "digest", "byte_length", "media_type"), 1):
                await sample()
                await sample(field)
                ready = vision.readiness()
                assert ready["lastGapReason"] == "invalid_frame" and ready["observationGaps"] == index + 1
                assert ready["streamDrops"] == 7 and not ready["cameraFresh"]
                assert vision.frames_processed == index + 1
            assert not stack.notifier.history
    finally:
        await stack.close()


@pytest.mark.asyncio
async def test_panorama_missing_exposure_fails_and_releases_lease(tmp_path, monkeypatch):
    import bhms_qubo_server

    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="fast_cv", auto_start_stream=False)
    await stack.start()
    try:
        monkeypatch.setattr(bhms_qubo_server, "render_sim_room_jpeg", lambda _: (b"", 0, 0, 0.0))
        result = await stack._bridge.call("bhms_invoke", {
            "device_id": "qubo/cam360", "action": "scan_room_360", "arguments": {}, "wait_ms": 5000,
        })
        assert result.is_error
        assert result.data["operation"]["state"] == "failed"
        assert result.data["operation"]["error"]["bhmsCode"] == "DEVICE_FAULT"
        assert not (await stack._agent_client.leases_list()).leases
    finally:
        await stack.close()


@pytest.mark.asyncio
async def test_frame_observations_require_images_and_age_without_refresh(tmp_path):
    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="fast_cv", auto_start_stream=False)
    await stack.start()
    try:
        async with await Client.connect(stack.ws_url, token=stack.agent_token, strict=True) as client:
            async def read(name, **kw):
                device = "vision/gpu_watcher" if name == "last_luma" else "qubo/cam360"
                return (await client.properties_read(device, name, **kw)).observation

            for prop in ("frame_age_s", "ambient_luma", "last_luma"):
                before = await read(prop)
                assert (before.quality, before.value, before.evidence) == ("unknown", None, "simulated")
            assert (await stack.status())["camera"]["ambientLuma"] is None
            result = await client.actions_invoke("qubo/cam360", "capture_frame", {}, wait_ms=3000)
            assert result.operation.state == "completed"
            first = await read("ambient_luma", max_age_ms=1000)
            assert first.quality == "valid" and first.value == result.operation.result["ambientLuma"]
            assert first.evidence == "simulated"
            with pytest.raises(BhmsError) as stale:
                await read("ambient_luma", challenge="no-new-frame")
            assert stale.value.bhms_code == "STALE"
            await asyncio.sleep(.03)
            again = await read("ambient_luma")
            assert (again.sequence, again.acquired_at) == (first.sequence, first.acquired_at)
            assert again.age_ms >= first.age_ms + 20
            assert (await read("frame_age_s", fresh=True)).value >= .02

            await stack.vision.evaluate_frame(stack.camera.latest_frame, {"decodedAt": time.time() - 1})
            estimate = await read("last_luma")
            assert estimate.evidence == "simulated" and estimate.age_ms >= 1000
            await stack.vision.evaluate_frame(stack.camera.latest_frame, {"privacyEnabled": True})
            assert (await read("last_luma")).quality == "unknown"
            await stack.camera.device.publish("ambient_luma", first.value, latency_ms=4000)
            assert (await read("ambient_luma")).quality == "stale"
            with pytest.raises(BhmsError) as stale:
                await read("ambient_luma", max_age_ms=3000)
            assert stale.value.bhms_code == "STALE"

            lease = (await client.leases_acquire(["qubo/cam360/vision"], 5000)).lease
            try:
                closed = await client.actions_invoke("qubo/cam360", "set_privacy_mode", {"enabled": True},
                                                     wait_ms=3000, lease_id=lease.lease_id)
                assert closed.operation.state == "completed"
            finally:
                await client.leases_release(lease.lease_id)
            assert stack.camera.latest_frame is None and (await read("ambient_luma")).value is None
            blocked = await client.actions_invoke("qubo/cam360", "capture_frame", {}, wait_ms=3000)
            assert blocked.operation.state == "failed" and not blocked.operation.result
    finally:
        await stack.close()


@pytest.mark.asyncio
async def test_cloud_adapter_unknown_rssi_without_a_session(tmp_path):
    from bhms_qubo_server import QuboBhmsController
    from bhms.testing import connect

    # Start only a local protocol server. The cloud manager is never constructed.
    camera = QuboBhmsController(mode="live", state_dir=tmp_path)
    async with connect(camera.server) as client:
        for network, expected in [({}, None), ({"wifi_rssi": "-66"}, -66.0), ({"wifi_rssi": "nan"}, None)]:
            camera._sync_from_live_camera_dict({"device_id": "room", "network": network})
            await camera._publish_wifi()
            obs = (await client.properties_read("cam360", "wifi_rssi_dbm")).observation
            assert (obs.evidence, obs.value) == ("reported", expected)
            assert obs.quality == ("unknown" if expected is None else "valid")
            assert obs.age_ms is None and obs.acquired_at is None


@pytest.mark.asyncio
async def test_camera_selection_and_account_events_remain_bound_to_one_camera(tmp_path):
    from bhms_qubo_server import QuboBhmsController
    from bhms.testing import connect

    camera = QuboBhmsController(mode="live", device_uuid="room", state_dir=tmp_path)
    other, room = {"device_id": "lobby"}, {"device_id": "room"}
    for cameras in ([other], [room, room], []):
        with pytest.raises(RuntimeError, match="one matching"):
            camera._select_camera(cameras)
    auto = QuboBhmsController(mode="live", state_dir=tmp_path / "auto")
    assert auto._select_camera([room]) == room
    with pytest.raises(RuntimeError, match="one matching"):
        auto._select_camera([other, room])
    camera._sync_from_live_camera_dict(camera._select_camera([other, room]))
    with pytest.raises(ValueError, match="identity"):
        camera._sync_from_live_camera_dict(other)
    assert camera.cam_uuid == "room"
    event = {"type": "mqtt_event", "service": "panTiltControl", "event_name": "move",
             "parameters": {"horizontalVerticalPostion": "40,20"}}
    async with connect(camera.server) as client:
        camera.camera_online = True
        for msg in (event, {**event, "device_uuid": "lobby"}):
            camera._on_mqtt_event(msg)
            assert camera.pan_deg == 0 and camera.last_mqtt_event == "none"
        assert not (await client.events_read(types=["qubo.mqtt_event"])).events
        camera._on_mqtt_event({**event, "device_uuid": "room"})
        assert camera.pan_deg == 40 and camera.last_mqtt_event == "panTiltControl:move"
        assert len((await client.events_read(types=["qubo.mqtt_event"])).events) == 1
