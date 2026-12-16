"""Automated end-to-end API, WebSocket, persistence, and UI verification tests for Qubo Guardian Studio."""

from __future__ import annotations

from pathlib import Path

import pytest
from starlette.testclient import TestClient

from guardian_agent import QuboGuardianStack
from qubo_stream_decoder import SimSceneState
from run_guardian import create_app


def test_software_stop_does_not_confirm_missing_or_pending_devices(tmp_path, monkeypatch):
    from bhms.protocol.types import DeviceStop, StopResult

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="fast_cv", auto_start_stream=False)
    with TestClient(create_app(stack)) as client:
        outcomes = []

        async def partial_stop(*args, **kwargs):
            return StopResult(resultType="complete", stops=outcomes)

        monkeypatch.setattr(stack._agent_client, "stop", partial_stop)
        for device, status in [(None, None), ("qubo/cam360", "confirmed"),
                               ("notify/whatsapp", "confirmed"), ("vision/gpu_watcher", "initiated")]:
            if device:
                outcomes.append(DeviceStop(deviceId=device, outcome=status,
                                           evidence="reported" if status == "confirmed" else "none",
                                           canceledOperations=[], revokedLeases=[]))
            result = client.post("/api/stop").json()
            assert result["confirmed"] is False
            assert len(result["missing"]) == 3 - len(outcomes)
            expected = "no reply" if result["missing"] else "initiated"
            assert expected in result["message"]
            event = next(e for e in reversed(stack.activity_log) if e["type"] == "system")
            assert event["data"]["level"] == "error" and event["data"]["message"] == result["message"]


def test_guardian_studio_ui_api_nl_rules_ws_ptz_and_persistence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify UI routes, monitor compilation, persistence, PTZ leases, WebSocket and software stop."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    scene = SimSceneState(ambient_light=0.85, child_present=False)
    stack = QuboGuardianStack(
        tmp_path,
        mode="sim",
        vision_backend="fast_cv",
        sim_scene=scene,
        auto_start_stream=True,
        default_fps=10.0,
        auto_handle_triggers_with_claude=True,
    )
    app = create_app(stack)

    with TestClient(app) as client:
        # 1. Static SPA & assets
        r_html = client.get("/")
        assert r_html.status_code == 200 and "Qubo Guardian Studio" in r_html.text
        assert "SOFTWARE STOP" in r_html.text and "EMERGENCY STOP" not in r_html.text
        assert client.get("/static/styles.css").status_code == 200
        assert client.get("/static/app.js").status_code == 200

        # 2. Live status, model switcher, & JPEG snapshot (with & without overlay)
        st = client.get("/api/status").json()
        assert st["mode"] == "sim" and st["camera"]["online"] is True
        assert st["agent"]["model"] == "claude-sonnet-5-5"
        m_resp = client.post("/api/agent/model", json={"model": "claude-sonnet-5-5"})
        assert m_resp.status_code == 200 and m_resp.json()["model"] == "claude-sonnet-5-5"
        snap = client.get("/api/snapshot.jpg?overlay=1")
        assert snap.status_code == 200 and snap.content.startswith(b"\xff\xd8")

        # 3. Natural-language Monitor -> Action rules (all 4 rule types!)
        r1 = client.post("/api/rules/nl", json={
            "monitor": "When my little son enters the room",
            "action": "Verify visually, take a snapshot, and send me a WhatsApp alert immediately.",
            "use_llm": False,
        })
        assert r1.status_code == 200
        j1 = r1.json()
        assert j1["rule"]["ruleType"] == "open_vocab_detect"
        assert "WhatsApp alert immediately" in j1["rule"]["agentAction"]
        son_rule_id = j1["rule"]["ruleId"]

        r2 = client.post("/api/rules/nl", json={
            "monitor": "When anything on the desk is moved",
            "action": "Compare before and after images and tell me on WhatsApp what moved.",
            "use_llm": False,
        })
        assert r2.status_code == 200 and r2.json()["rule"]["ruleType"] == "object_moved"

        r3 = client.post("/api/rules/nl", json={
            "monitor": "When it gets dark at night",
            "action": "Turn on night vision automatically without calling the LLM.",
            "use_llm": False,
        })
        assert r3.status_code == 200
        assert r3.json()["rule"]["ruleType"] == "luminance_automation"
        assert r3.json()["rule"]["actionMode"] == "bhms_program"
        night_rule_id = r3.json()["rule"]["ruleId"]

        r4 = client.post("/api/rules/nl", json={
            "monitor": "When there is an unusual anomaly or intruder",
            "action": "Pan gently to inspect the room, restore PTZ, and WhatsApp me if important.",
            "use_llm": False,
        })
        assert r4.status_code == 200 and r4.json()["rule"]["ruleType"] == "anomaly_watch"

        # 4. Toggle, manual test trigger (verifies snapshot serving & WhatsApp outbox!), and BHMS Inspector
        tog = client.post(f"/api/rules/{son_rule_id}/toggle", json={"enabled": False})
        assert tog.status_code == 200 and tog.json()["rule"]["enabled"] is False
        client.post(f"/api/rules/{son_rule_id}/toggle", json={"enabled": True})

        test_res = client.post(f"/api/rules/{son_rule_id}/test", json={"run_agent": True})
        assert test_res.status_code == 200
        trig = test_res.json()["trigger"]
        assert trig["snapshotUrl"].startswith("/api/captures/")
        cap_resp = client.get(trig["snapshotUrl"])
        assert cap_resp.status_code == 200 and cap_resp.content.startswith(b"\xff\xd8")

        # Path traversal security check on /api/captures/
        assert client.get("/api/captures/..%2F..%2Fetc%2Fpasswd").status_code in (400, 404)

        # Manual test of deterministic night-vision BHMS Program rule
        test_nv = client.post(f"/api/rules/{night_rule_id}/test", json={"run_agent": True})
        assert test_nv.status_code == 200

        # Alerts outbox received the triggered alert
        alerts = client.get("/api/alerts").json()
        assert alerts["count"] >= 1

        # 5. Camera PTZ (BHMS leased) & controls + dry-run siren + BHMS manuals
        ptz_r = client.post("/api/camera/ptz", json={"dx": 25, "dy": -10})
        assert ptz_r.status_code == 200 and ptz_r.json()["result"]["panDeg"] == 25.0
        assert client.post("/api/camera/ptz", json={"save_preset": "desk"}).status_code == 200
        assert client.post("/api/camera/control", json={"action": "night_vision", "value": "on"}).status_code == 200
        assert client.post("/api/camera/control", json={"action": "led", "value": False}).status_code == 200
        dry_r = client.post("/api/camera/control", json={"action": "siren_dry_run"})
        assert dry_r.status_code == 200 and dry_r.json()["result"]["admitted"] is True
        assert stack.camera.siren_active is False

        devs = client.get("/api/bhms/devices").json()
        assert devs["protocolVersion"] == "2027-01-15"
        assert len(devs["devices"]) == 3
        man = client.get("/api/bhms/manual?device_id=qubo/cam360").json()
        assert any(s["id"] == "enforced_constraints" for s in man["manual"]["sections"])

        # 6. WebSocket /ws/live initial status frame and software stop
        with client.websocket_connect("/ws/live") as ws:
            msg = ws.receive_json()
            assert msg["type"] == "status"
            assert msg["data"]["camera"]["online"] is True

        stop_r = client.post("/api/stop")
        assert stop_r.status_code == 200
        assert stop_r.json()["confirmed"] and not stop_r.json()["missing"]
        assert all(s["outcome"] == "confirmed" for s in stop_r.json()["stops"])

        # Delete one rule, keep 3 for persistence verification
        del_r = client.delete(f"/api/rules/{r4.json()['rule']['ruleId']}")
        assert del_r.status_code == 200 and del_r.json()["removed"] is True

    # 7. Restart fresh stack on same work_dir -> persisted 3 rules + custom agentActions MUST reload!
    stack2 = QuboGuardianStack(
        tmp_path,
        mode="sim",
        vision_backend="fast_cv",
        sim_scene=SimSceneState(),
        auto_start_stream=False,
    )
    app2 = create_app(stack2)
    with TestClient(app2) as client2:
        reloaded = client2.get("/api/rules").json()
        assert reloaded["count"] == 3
        by_id = {r["ruleId"]: r for r in reloaded["rules"]}
        assert son_rule_id in by_id
        assert "WhatsApp alert immediately" in by_id[son_rule_id]["agentAction"]
        assert client2.get("/api/alerts").json()["count"] >= 1


@pytest.mark.asyncio
async def test_scan_room_360_panorama_projection_and_lease_hygiene(tmp_path: Path) -> None:
    """Verify scan_room_360 sweeps full 360° + upper ceiling, projects all 8 JPEGs, restores home, and leaves 0 leases."""
    scene = SimSceneState(ambient_light=0.85, pan_deg=45.0, tilt_deg=-180.0)
    stack = QuboGuardianStack(
        tmp_path,
        mode="sim",
        vision_backend="fast_cv",
        sim_scene=scene,
        auto_start_stream=False,
    )
    await stack.start()
    try:
        assert stack._bridge is not None and stack._agent_client is not None
        # Move to a non-zero starting pose first
        stack.camera.pan_deg = 45.0
        stack.camera.tilt_deg = -180.0

        res = await stack._bridge.call(
            "bhms_invoke",
            {
                "device_id": "qubo/cam360",
                "action": "scan_room_360",
                "arguments": {"include_upper": True, "include_floor": True, "pan_stops": 6, "restore_home": True},
                "wait_ms": 58_000,
            },
        )
        assert not res.is_error, f"scan_room_360 failed: {res.summary} {res.error}"
        op_res = res.structured["operation"]["result"]
        assert op_res["framesCaptured"] == 10
        assert op_res["restoredHome"] is True
        assert op_res["originPanDeg"] == 45.0
        assert op_res["originTiltDeg"] == -180.0
        assert stack.camera.pan_deg == 45.0
        assert stack.camera.tilt_deg == -180.0

        # Verify TRUE full 360° horizontal span (-1000..+1000) + upper ceiling (0) + floor (-450)
        frames = op_res["frames"]
        eye_pans = [f["panDeg"] for f in frames if f["angleLabel"].startswith("eye_360_")]
        upper_tilts = [f["tiltDeg"] for f in frames if f["angleLabel"].startswith("upper_")]
        floor_tilts = [f["tiltDeg"] for f in frames if f["angleLabel"].startswith("low_floor_")]
        assert eye_pans == [-1000.0, -600.0, -200.0, 200.0, 600.0, 1000.0]
        assert upper_tilts == [0.0, 0.0, 0.0]
        assert floor_tilts == [-450.0]

        # Verify AgentBridge projected all 10 JPEG frames natively for multimodal Claude!
        assert len(res.images) == 10
        assert all(mime == "image/jpeg" and len(b64) > 500 for b64, mime in res.images)

        # Verify ZERO leaked leases after scan_room_360
        leases = await stack._agent_client.leases_list()
        assert len(leases.leases) == 0
    finally:
        await stack.close()


def test_ptz_endpoint_returns_409_on_lease_conflict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify UI /api/camera/ptz returns a clean HTTP 409 (not 500) when another principal holds qubo/cam360/ptz."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    stack = QuboGuardianStack(
        tmp_path,
        mode="sim",
        vision_backend="fast_cv",
        sim_scene=SimSceneState(),
        auto_start_stream=False,
    )
    app = create_app(stack)
    with TestClient(app) as client:
        # Hold a conflicting PTZ lease via the watcher client (different principal!)
        assert stack._watcher_client is not None
        lease_id = client.portal.call(
            lambda: stack._watcher_client.leases_acquire(["qubo/cam360/ptz"], 15_000)
        ).lease.lease_id
        try:
            r_busy = client.post("/api/camera/ptz", json={"dx": 15, "dy": 0})
            assert r_busy.status_code == 409
            assert "currently in use" in r_busy.json()["detail"].lower()
        finally:
            client.portal.call(lambda: stack._watcher_client.leases_release(lease_id))

        # Immediately succeeds once released!
        r_ok = client.post("/api/camera/ptz", json={"dx": 15, "dy": 0})
        assert r_ok.status_code == 200
        assert r_ok.json()["result"]["panDeg"] == 15.0


@pytest.mark.asyncio
async def test_claude_loop_guaranteed_synthesis_and_session_lease_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even if an LLM acquires a session lease and exhausts max_turns, the loop MUST synthesize a real answer and release the lease."""
    from types import SimpleNamespace

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-mock-key-only")

    class _FakeMessages:
        def __init__(self) -> None:
            self.calls = 0

        async def create(self, **kwargs):
            self.calls += 1
            # Turn 1: acquire a session lease on qubo/cam360/ptz (never released by the LLM!)
            if self.calls == 1:
                return SimpleNamespace(content=[
                    SimpleNamespace(
                        type="tool_use",
                        id="tu_1",
                        name="bhms_lease",
                        input={"operation": "acquire", "resources": ["qubo/cam360/ptz"]},
                    )
                ])
            # Turn 2: call capture_frame (exhausts max_turns=2 without emitting text!)
            if self.calls == 2:
                return SimpleNamespace(content=[
                    SimpleNamespace(
                        type="tool_use",
                        id="tu_2",
                        name="bhms_invoke",
                        input={"device_id": "qubo/cam360", "action": "capture_frame", "arguments": {}},
                    )
                ])
            # Forced final synthesis turn (no tools passed!)
            assert "tools" not in kwargs
            return SimpleNamespace(content=[
                SimpleNamespace(type="text", text="Synthesized full room inventory from all captured views.")
            ])

    fake_msgs = _FakeMessages()

    class _FakeClient:
        def __init__(self, api_key: str) -> None:
            self.messages = fake_msgs

    import anthropic
    monkeypatch.setattr(anthropic, "AsyncAnthropic", _FakeClient)

    stack = QuboGuardianStack(
        tmp_path,
        mode="sim",
        vision_backend="fast_cv",
        sim_scene=SimSceneState(),
        auto_start_stream=False,
    )
    await stack.start()
    try:
        trace = await stack._run_claude_loop(
            "Inspect the entire room.",
            source="user",
            max_turns=2,
            include_chat_history=True,
        )
        # 1. Never returns empty / "Completed."
        assert "Synthesized full room inventory" in trace["final_text"]
        assert trace["turns"] == 3  # 2 tool turns + 1 forced synthesis turn
        # 2. Session lease was automatically released in finally:
        assert stack._bridge is not None
        assert stack._bridge._session_lease is None
        leases = await stack._agent_client.leases_list()
        assert len(leases.leases) == 0
        # 3. Rolling chat memory captured the exchange
        assert len(stack._chat_history) == 2
    finally:
        await stack.close()


def test_pickup_setup_and_simulation_controls(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="auto", model_budget_bytes=1,
                              auto_start_stream=False)
    with TestClient(create_app(stack)) as client:
        html = client.get("/").text
        assert 'id="pickup-setup"' in html and 'id="pickup-sim"' in html
        assert 'id="pickup-expiry-count"' in html and 'id="pickup-expiry-detail"' in html
        assert 'id="pickup-profile"' in html
        ready = client.get("/api/status").json()["gpuVision"]["readiness"]
        assert ready["device"] == "unloaded" and not ready["profileTrials"] and ready["pickupProfile"] is None
        assert not ready["detectorLoaded"] and not ready["cameraFresh"] and not ready["pickupConfigured"]
        assert ready["expiredReferences"] == ready["expiredEvaluations"] == 0
        assert ready["observationGaps"] == ready["streamDrops"] == 0 and not ready["observationInterrupted"]
        for field in ("framesReceived", "framesCoalesced", "quietRefreshes", "yieldedRefreshes",
                      "motionSelections", "doorInterruptions"):
            assert ready[field] == 0
        stack.vision._expired_references = 1
        stack.vision._expired_evaluations = 2
        ready = client.get("/api/status").json()["gpuVision"]["readiness"]
        assert (ready["expiredReferences"], ready["expiredEvaluations"]) == (1, 2)
        assert client.post("/api/sim/pickup", json={"scene": "lift"}).status_code == 409
        for name in ["open", "closed"]:
            assert client.post("/api/sim/pickup", json={"scene": name}).status_code == 200
            assert stack.camera.scene.door_closed == (name == "closed")
            assert stack.camera.scene.bag_pos == (115, 225)
            client.post("/api/sim/pickup", json={"scene": "lift"}).raise_for_status()
            assert stack.camera.scene.bag_pos == (115, 115) and stack.camera.scene.adult_present
            assert stack.camera.scene.door_closed == (name == "closed")
        denied = client.post("/api/vision/prepare")
        assert denied.status_code == 409 and "over configured limit" in denied.json()["detail"]
        ref = "/api/vision/door-reference"
        assert client.post(ref, json={"state": "open"}).status_code == 409
        assert client.post(ref, json={"state": "closed", "path": "fake"}).status_code == 422
        assert client.post(ref, json={"state": "unknown"}).status_code == 422
        assert client.post(ref, json={"state": "clear"}).json()["ready"] is False
        assert client.post("/api/rules/nl", json={"monitor": "Pick up the bag if the door is open"}).status_code == 422
        assert not stack.vision.rules


def test_rule_write_failure_preserves_last_saved_monitor(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="fast_cv", auto_start_stream=False)
    with TestClient(create_app(stack)) as client:
        rule = {"monitor": "Alert when someone lifts the bag on the sofa and the door is closed"}
        rid = client.post("/api/rules/nl", json=rule).json()["rule"]["ruleId"]
        first = stack.vision.rules[rid]
        persisted = stack.vision.rules_path.read_bytes()
        original = Path.replace

        def fail(path, target):
            if target == stack.vision.rules_path:
                raise OSError("simulated storage failure")
            return original(path, target)

        monkeypatch.setattr(Path, "replace", fail)
        assert client.post("/api/rules/nl", json={**rule, "action": "Changed"}).status_code == 409
        assert client.post(f"/api/rules/{rid}/toggle", json={"enabled": False}).status_code == 409
        assert client.delete(f"/api/rules/{rid}").status_code == 409
        assert stack.vision.rules[rid] is first and first.enabled
        assert stack.vision.rules_path.read_bytes() == persisted


@pytest.mark.parametrize("run_agent", [False, True])
def test_manual_rule_dispatch_has_one_owner(tmp_path, monkeypatch, run_agent):
    from unittest.mock import AsyncMock

    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="fast_cv", auto_start_stream=False,
                              auto_handle_triggers_with_claude=True)
    handle = AsyncMock(return_value={"test": True})
    monkeypatch.setattr(stack, "handle_trigger_with_claude", handle)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "simulated")
    with TestClient(create_app(stack)) as client:
        rule = client.post("/api/rules/nl", json={
            "monitor": "When anything on the desk is moved", "use_llm": False,
        }).json()["rule"]
        assert rule["actionMode"] == "alert_agent"
        result = client.post(f"/api/rules/{rule['ruleId']}/test", json={"run_agent": run_agent})
        assert result.status_code == 200
        assert ("agentReport" in result.json()) == run_agent
        client.portal.call(stack._trigger_queue.join)
        assert len(stack.received_triggers) == 1 and not stack.notifier.history
        assert handle.await_count == int(run_agent)


@pytest.mark.asyncio
async def test_discover_and_capture_live_jpeg_while_the_room_watcher_runs(tmp_path: Path) -> None:
    import asyncio
    import base64
    import io

    from PIL import Image

    from bhms.client import Client

    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="fast_cv", default_fps=8)
    await stack.start()
    try:
        bridge = stack._bridge
        assert bridge is not None and stack._watcher_client.supports_stream_cleanup
        cameras = await bridge.call("bhms_find", {"capability": "bhms.vision.camera"})
        assert not cameras.is_error
        camera, = cameras.data["devices"]
        device = camera["deviceId"]
        assert camera["status"] == "online" and device == "qubo/cam360"
        response = await bridge.call("bhms_describe", {"device_id": device})
        desc = response.data["description"]
        assert desc["digest"] == camera["digest"]
        channels = desc["extensions"]["io.bhms/streams.v1"]
        channel, = [name for name, info in channels["sources"].items() if info["mediaType"] == "image/jpeg"]
        assert channel == "video_jpeg" and not channels["sinks"]

        async def wait_for_watcher(after):
            async with asyncio.timeout(6):
                while stack.vision.frames_processed <= after:
                    await asyncio.sleep(.02)

        await wait_for_watcher(0)
        streams = stack.camera.server.streams

        def active():
            return {sid for sid, stream in streams._streams.items() if not stream.closed}

        watcher, = active()
        assert streams.get_stream(watcher).disconnect
        async with await Client.connect(stack.ws_url, token=stack.watcher_token, strict=True) as extra:
            preview = await extra.streams_open(device, channel, close_on_disconnect=True)
            assert preview.stream.close_on_disconnect and len(active()) == 2
            picture = await bridge.call("bhms_capture_frame", {"device_id": device, "stream": channel, "timeout_ms": 2000})
            assert not picture.is_error and len(active()) == 2
            (data, media_type), = picture.images
            with Image.open(io.BytesIO(base64.b64decode(data, validate=True))) as image:
                assert media_type == "image/jpeg" and image.format == "JPEG"
                image.verify()
        async with asyncio.timeout(5):
            while active() != {watcher}:
                await asyncio.sleep(.02)
        await wait_for_watcher(stack.vision.frames_processed)
    finally:
        await stack.close()
