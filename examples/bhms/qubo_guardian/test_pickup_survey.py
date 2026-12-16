"""View commissioning through the agent client against simulated BHMS devices."""
import asyncio
import json
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from guardian_agent import QuboGuardianStack
from pickup_monitor import PickupMonitor
from pickup_survey import _assess, survey_pickup
from qubo_stream_decoder import SimSceneState, render_sim_room_jpeg
from vision_client import VisionClient

REQUEST = "Alert when someone lifts the bag from the sofa and the door is closed"
PROMPTS = ["a bag", "a sofa"]


@pytest_asyncio.fixture
async def room(tmp_path):
    scene = SimSceneState(sofa_present=True, door_closed=True, adult_present=True, bag_pos=(115, 225), pan_deg=700)
    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="fast_cv", sim_scene=scene,
                              default_fps=8, auto_handle_triggers_with_claude=False)
    await stack.start()
    try:
        watcher = await VisionClient.discover(stack._agent_client)
        async with asyncio.timeout(5):
            while not (await watcher.readiness())["cameraFresh"]:
                await asyncio.sleep(.03)
        yield stack, watcher
    finally:
        await stack.close()


@pytest.mark.asyncio
async def test_lost_move_receipt_and_later_reposition_to_same_coordinates(room, monkeypatch, tmp_path):
    stack, watcher = room
    client = watcher.client
    invoke = client.actions_invoke
    moves = []

    async def lose(device, action, args, **kw):
        reply = await invoke(device, action, args, **kw)
        if action == "pan_tilt_move":
            moves.append((args["x"], kw["lease_id"]))
            if len(moves) == 1:
                raise TimeoutError("lost move receipt")
        return reply

    monkeypatch.setattr(client, "actions_invoke", lose)
    report = await survey_pickup(watcher, REQUEST, [(-480, 0), (0, 0), (800, 0)])
    assert [x for x, lease in moves] == [-480, 0]
    assert moves[0][1] == moves[1][1]
    assert not (await client.leases_list()).leases
    assert report["origin"] == [700, 0] and report["selected"] == report["finalPosition"] == [0, 0]
    view = report["finalViewId"]
    old = report["views"][0]["viewId"]
    assert len({v["viewId"] for v in report["views"]}) == 3
    assert len({v["frameDigest"] for v in report["views"]}) == 3
    directory = tmp_path / "agent"
    with pytest.raises(RuntimeError, match="no longer current"):
        await PickupMonitor.install(client, directory, REQUEST, notifier_id="notify/whatsapp", expected_view_id=old)
    assert not directory.exists()
    monitor = await PickupMonitor.install(client, directory, REQUEST, notifier_id="notify/whatsapp", expected_view_id=view)
    assert PickupMonitor(client, directory).config["cameraViewId"] == view
    await monitor._verify_active()
    with pytest.raises(RuntimeError, match="enabled rules"):
        await survey_pickup(watcher, REQUEST, [(700, 0)])

    camera = VisionClient(client, report["camera"])
    grant = (await client.leases_acquire(["qubo/cam360/ptz"], 10000)).lease
    try:
        with pytest.raises(RuntimeError, match="failed"):
            await camera.action("pan_tilt_move", x=100, y=0, lease_id=grant.lease_id, expected_view_id=old)
        assert stack.camera.view_id == view and stack.camera.pan_deg == 0
        moved = await camera.action("pan_tilt_move", x=0, y=0, lease_id=grant.lease_id, expected_view_id=view)
        assert moved["viewId"] != view
    finally:
        await client.leases_release(grant.lease_id)
    async with asyncio.timeout(5):
        while (ready := await watcher.readiness())["viewId"] != moved["viewId"]:
            await asyncio.sleep(.04)
    assert ready["pendingRules"][monitor.config["rule"]] == "commissioned camera view"
    gaps = await client.events_read(device_id=watcher.device_id, types=["vision.observation_gap"])
    assert sum(e.data["reason"] == "camera_view_changed" for e in gaps.events) == 1
    with pytest.raises(RuntimeError, match="camera view"):
        await monitor._verify_active()


@pytest.mark.asyncio
async def test_normal_miss_returns_to_origin(room):
    stack, watcher = room
    first = stack.camera.view_id
    report = await survey_pickup(watcher, REQUEST, [(700, 0), (800, 0)])
    assert len(report["views"]) == 2 and report["selected"] is None
    assert report["finalPosition"] == report["origin"] == [700, 0]
    assert report["finalViewId"] == stack.camera.view_id != first
    assert not (await watcher.client.leases_list()).leases


@pytest.mark.asyncio
async def test_unknown_outcome_stops_moves_including_restore(room, monkeypatch):
    stack, watcher = room
    client = watcher.client
    invoke = client.actions_invoke
    moves = []

    async def lose(device, action, args, **kw):
        reply = await invoke(device, action, args, **kw)
        if action == "pan_tilt_move":
            moves.append(args["x"])
            raise TimeoutError
        return reply

    monkeypatch.setattr(client, "actions_invoke", lose)
    monkeypatch.setattr(client, "operations_lookup", AsyncMock(return_value=None))
    with pytest.raises(RuntimeError, match="outcome unknown"):
        await survey_pickup(watcher, REQUEST, [(-480, 0), (0, 0)])
    assert moves == [-480] and stack.camera.pan_deg == -480
    assert not (await client.leases_list()).leases


@pytest.mark.asyncio
async def test_invalid_or_unavailable_before_lease(room, monkeypatch):
    stack, watcher = room
    acquire = AsyncMock()
    monkeypatch.setattr(watcher.client, "leases_acquire", acquire)
    for point in [(1001, 0), (0, 151), (True, 50), (0, .8)]:
        with pytest.raises(ValueError):
            await survey_pickup(watcher, REQUEST, [(0, 0), point])
    with pytest.raises(ValueError):
        await survey_pickup(watcher, "somebody walking", [(0, 0)])
    for prop in ["motion_tracking", "privacy_enabled"]:
        with monkeypatch.context() as m:
            m.setattr(stack.camera, prop, True)
            with pytest.raises(RuntimeError, match="stationary streaming"):
                await survey_pickup(watcher, REQUEST, [(0, 0)])
    acquire.assert_not_called()
    assert stack.camera.pan_deg == 700


def test_two_queries_must_agree_on_visible_objects_and_relation():
    def assess(bag=(13, 30, 27, 50), second=None, extra=None):
        detections = [{"label": name, "score": .8, "box": box} for name, box in
                      zip([*PROMPTS, "a door"], [bag, (6, 40, 93, 80), (100, 12, 156, 80)], strict=True)]
        return _assess({"width": 160, "height": 90, "detectionsCount": 3 + bool(extra),
                        "detectionsJson": json.dumps(detections + ([detections[0]] if extra else [])),
                        "comparisonJson": json.dumps([dict(detections[0], box=second or bag), *detections[1:]])},
                       PROMPTS)
    assert assess() == "candidate"
    assert assess((0, 30, 25, 50)) == "cropped"
    assert assess((13, 12, 25, 26)) == "off_support"
    assert assess(extra=True) == "ambiguous"
    assert assess(second=(66, 30, 84, 50)) == "disagreement"
    with pytest.raises(ValueError, match="box"):
        assess(second=(float("nan"), 30, 25, 50))


@pytest.mark.asyncio
async def test_moves_during_decode_and_between_queries(tmp_path, monkeypatch):
    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="fast_cv", auto_start_stream=False)
    await stack.start()
    try:
        vision, camera = stack.vision, stack.camera
        jpeg = render_sim_room_jpeg(SimSceneState())
        original = camera.view_id
        publish = AsyncMock()

        async def move_during_store(*args):
            camera._mark_ptz_moving(1)
            await asyncio.sleep(0)
            camera._mark_ptz_moving(1)
            await asyncio.sleep(0)

        monkeypatch.setattr(camera.device, "push_frame", publish)
        monkeypatch.setattr(camera, "_store_frame", move_during_store)
        await camera._on_decoded_frame(*jpeg, {})
        assert camera.ptz_moving and original != camera.view_id
        publish.assert_not_called()

        calls = []

        def move_during_detection(image, query, **kwargs):
            calls.append(query)
            vision._latest_frame_meta["viewId"] = camera.view_id
            return []

        await vision.evaluate_frame(jpeg[0], {"panDeg": 0, "tiltDeg": 0, "viewId": original})
        monkeypatch.setattr(vision.detector, "detect_sync", move_during_detection)
        with pytest.raises(RuntimeError, match="no longer current"):
            await stack.vision_action("scan_latest_frame", prompts=PROMPTS, comparison_prompts=[*PROMPTS, "a mug"],
                                      expected_view_id=original)
        assert calls == [PROMPTS]
    finally:
        await stack.close()


def test_studio_survey_only_moves_to_explicit_points_and_binds_deployment(tmp_path):
    import time

    from run_guardian import create_app
    from starlette.testclient import TestClient

    scene = SimSceneState(sofa_present=True, door_closed=True, bag_pos=(115, 225), pan_deg=700)
    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="fast_cv", sim_scene=scene,
                              default_fps=8, auto_handle_triggers_with_claude=False)
    with TestClient(create_app(stack)) as client:
        assert 'id="survey-start"' in client.get("/").text
        deadline = time.monotonic() + 5
        while not stack.vision.readiness()["cameraFresh"]:
            assert time.monotonic() < deadline
            time.sleep(.04)
        endpoint = "/api/vision/survey"
        for bad in [[[0, False]], [[1001, 0]], [[0, 0], [0, 0]]]:
            assert client.post(endpoint, json={"monitor": REQUEST, "positions": bad}).status_code == 422
        first = client.post(endpoint, json={"monitor": REQUEST}).json()
        assert first["selected"] is None and first["finalPosition"] == [700, 0]
        data = client.post(endpoint, json={"monitor": REQUEST, "positions": [[0, 0], [50, 0]]}).json()
        assert data["selected"] == [0, 0] and len(data["views"]) == 2
        deploy = {"monitor": REQUEST, "action": "Report here", "expected_view_id": first["finalViewId"]}
        assert client.post("/api/rules/nl", json=deploy).status_code == 409
        assert not stack.vision.rules
        deploy["expected_view_id"] = data["finalViewId"]
        assert client.post("/api/rules/nl", json={**deploy, "monitor": "see a mug"}).status_code == 422
        rule, = client.post("/api/rules/nl", json=deploy).json()["rules"]
        assert rule["cameraViewId"] == data["finalViewId"]
        assert client.post(endpoint, json={"monitor": REQUEST, "positions": [[50, 0]]}).status_code == 409
        assert stack.camera.pan_deg == 0


@pytest.mark.asyncio
async def test_studio_drops_idle_subscription_on_browser_disconnect(tmp_path, monkeypatch):
    from run_guardian import create_app

    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="fast_cv", auto_start_stream=False)
    endpoint = next(route.endpoint for route in create_app(stack).routes if route.path == "/ws/live")
    first_status = asyncio.Event()

    async def disconnect():
        await first_status.wait()
        assert len(stack._ui_subscribers) == 1
        return {"type": "websocket.disconnect"}

    async def receive_status(payload):
        assert payload["type"] == "status"
        first_status.set()

    monkeypatch.setattr(stack, "status", AsyncMock(return_value={}))
    browser = AsyncMock()
    browser.receive.side_effect = disconnect
    browser.send_json.side_effect = receive_status
    async with asyncio.timeout(1):
        await endpoint(browser)
    assert not stack._ui_subscribers
    browser.send_json.assert_awaited_once()


@pytest.mark.asyncio
async def test_guarded_door_labels_require_one_view_even_at_same_pose(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from gpu_vision_engine import Detection

    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="auto", auto_start_stream=False)
    await stack.start()
    try:
        vision = stack.vision
        ctx = SimpleNamespace(cancelled=asyncio.Event())
        frame = render_sim_room_jpeg(SimSceneState(door_closed=True))[0]
        view = stack.camera.view_id
        await vision.evaluate_frame(frame, {"panDeg": 0, "tiltDeg": 0, "viewId": view})
        monkeypatch.setattr(vision, "appearance", object())
        monkeypatch.setattr(vision.detector, "detect_sync", lambda *a, **kw: [Detection("a door", .95, (548, 46, 632, 260))])
        with pytest.raises(ValueError, match="does not match"):
            await vision._record_reference("closed", ctx, "old")
        await vision._record_reference("closed", ctx, view)
        assert vision._reference_views == {"closed": view}
        vision._latest_frame_meta["viewId"] = "changed"
        with pytest.raises(ValueError, match="previous camera view"):
            await vision._record_reference("open", ctx, "changed")
        assert not vision.door.ready
        await vision._record_reference("clear", ctx)
        assert not vision._reference_views and not vision.door.views
    finally:
        await stack.close()
