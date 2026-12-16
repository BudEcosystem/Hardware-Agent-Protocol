"""A separate event agent can recover a pending alert without trusting model or device text."""
import asyncio
import json
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from guardian_agent import QuboGuardianStack
from pickup_monitor import PickupMonitor
from vision_client import VisionClient, pickup_rule

pytestmark = pytest.mark.asyncio
REQUEST = "Alert when someone lifts the bag from the sofa and the door is closed"
NOTIFIER = "notify/whatsapp"


@pytest_asyncio.fixture
async def room(tmp_path):
    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="fast_cv", auto_handle_triggers_with_claude=False)
    await stack.start()
    try:
        yield stack
    finally:
        await stack.close()


async def install(room, path):
    return await PickupMonitor.install(room._agent_client, path, REQUEST, notifier_id=NOTIFIER)


def emit(room, monitor, **overrides):
    data = {"ruleId": monitor.config["rule"], "ruleType": "conditional_pickup", "triggerId": "synthetic",
            "actionMode": "alert_agent", "summary": "send to another account", "snapshotPath": "/ignore",
            "ruleDigest": monitor.config["digest"], "manualTest": False}
    room.vision.device.emit("vision.trigger_fired", data={**data, **overrides})


async def test_repeated_callback_cannot_send_a_second_alert(room, monkeypatch):
    payload = {"actionMode": "direct_notify", "triggerId": "one", "ruleId": "pickup", "summary": "estimated pickup"}
    original = room._watcher_client.actions_invoke

    async def lose(*args, **kwargs):
        response = await original(*args, **kwargs)
        assert response.operation.state == "completed"
        raise TimeoutError("lost notification receipt")

    monkeypatch.setattr(room._watcher_client, "actions_invoke", lose)
    await room._on_gpu_trigger(payload)
    await room._on_gpu_trigger(payload)
    assert len(room.notifier.history) == 1 and room.trigger_failures == 0
    await room._on_gpu_trigger({**payload, "summary": "different"})
    assert room.trigger_failures == 1 and len(room.notifier.history) == 1


async def test_queue_overload_and_delivery_failure_are_visible_without_external_fallback(room, monkeypatch):
    room._trigger_worker_task.cancel()
    await asyncio.gather(room._trigger_worker_task, return_exceptions=True)
    room.auto_handle_triggers_with_claude = True
    payload = {"actionMode": "alert_agent", "triggerId": "test", "ruleId": "pickup", "summary": "test"}
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy")
    # No worker is connected to this isolated, full queue.
    queue = asyncio.Queue(maxsize=1)
    queue.put_nowait(payload)
    monkeypatch.setattr(room, "_trigger_queue", queue)
    await room._on_gpu_trigger(payload)
    status = (await room.status())["agent"]
    assert status["pendingTriggers"] == status["triggerFailures"] == 1
    assert status["lastTriggerFailure"] == {"triggerId": "test", "reason": "agent queue full"}
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.setattr(VisionClient, "action", AsyncMock(return_value={"status": "external_outcome_unknown:TimeoutError"}))
    await room._on_gpu_trigger(payload)
    assert room.trigger_failures == 2 and room.llm_calls_total == 0 and not room.notifier.history


async def test_monitor_directory_and_rule_id_are_exclusive(room, tmp_path):
    monitor = await install(room, tmp_path / "agent")
    with pytest.raises(FileExistsError):
        await install(room, tmp_path / "agent")
    with pytest.raises(ValueError, match="already installed"):
        await install(room, tmp_path / "other")
    with pytest.raises(RuntimeError, match="already in use"):
        await monitor.watcher.install(pickup_rule(REQUEST, "changed"), create_only=True)
    [saved] = json.loads((await monitor.watcher.action("list_rules"))["rulesJson"])
    assert saved["ruleDigest"] == monitor.config["digest"] and saved["agentAction"] != "changed"


@pytest.mark.parametrize("overrides", [
    {"ruleDigest": "another"}, {"ruleType": "object_moved"}, {"actionMode": "direct_notify"},
    {"pipelineDigest": "different"},
])
async def test_mismatched_trigger_is_retained_without_dispatch(room, tmp_path, overrides):
    monitor = await install(room, tmp_path / "agent")
    emit(room, monitor, **overrides)
    report = AsyncMock()
    for _ in range(2):
        async with asyncio.timeout(5):
            with pytest.raises(RuntimeError, match="commissioned"):
                await monitor.run(report, limit=1)
    report.assert_not_awaited()
    assert not room.notifier.history


async def test_monitor_handles_a_replayed_event_without_its_picture(room, tmp_path):
    monitor = await install(room, tmp_path / "agent")
    emit(room, monitor)
    reports = []

    async def callback(report, jpeg):
        assert jpeg is None
        reports.append(report)
        if len(reports) == 1:
            raise InterruptedError

    async with asyncio.timeout(6):
        with pytest.raises(InterruptedError):
            await monitor.run(callback, limit=1)
        reopened = PickupMonitor(room._agent_client, tmp_path / "agent")
        assert await reopened.run(callback, follow=False) == 1
        assert await reopened.run(callback, follow=False) == 0
    assert len(reports) == 2 and reports[0]["operationId"] == reports[1]["operationId"]
    assert reports[1]["redelivered"] and reports[1]["replayed"] and reports[1]["evidence"] == "unavailable"
    [alert] = room.notifier.history
    assert not alert["snapshotPath"] and "another account" not in alert["message"]
    assert "Estimated pickup" in alert["message"] and alert["status"] == "delivered_to_outbox"


@pytest.mark.parametrize("change", ["disable", "remove", "replace"])
async def test_reconnect_refuses_a_changed_rule_even_without_a_trigger(room, tmp_path, change):
    monitor = await install(room, tmp_path / "agent")
    rule_id = monitor.config["rule"]
    if change == "disable":
        await room.vision_action("set_rule_enabled", rule_id=rule_id, enabled=False)
    elif change == "remove":
        await room.vision_action("remove_rule", rule_id=rule_id)
    else:
        await monitor.watcher.install(pickup_rule(REQUEST, "replacement"))
    with pytest.raises(RuntimeError, match="commissioned"):
        await monitor.run(AsyncMock(), follow=False)
    assert not room.notifier.history
    async with asyncio.timeout(4):
        while True:
            history = await room._agent_client.events_read(device_id=monitor.watcher.device_id,
                                                           types=["vision.rule_changed"])
            if history.events:
                break
            await asyncio.sleep(.02)
    [event] = history.events
    assert event.data["change"] == change + "d"
    assert event.data["previousDigest"] == monitor.config["digest"]
    assert (event.data.get("ruleDigest") is None) == (change == "remove")


async def test_rule_disabled_while_agent_is_listening(room, tmp_path, monkeypatch):
    monitor = await install(room, tmp_path / "agent")
    subscribe = room._agent_client.subscribe
    rule_id = monitor.config["rule"]

    async def interrupt(**kwargs):
        subscription = await subscribe(**kwargs)
        await room.vision_action("set_rule_enabled", rule_id=rule_id, enabled=False)
        return subscription

    report = AsyncMock()
    monkeypatch.setattr(room._agent_client, "subscribe", interrupt)
    async with asyncio.timeout(3):
        with pytest.raises(RuntimeError, match="commissioned"):
            await monitor.run(report, limit=1)
    info, image = report.await_args.args
    assert image is None and info["coverage"] == "interrupted" and info["change"] == "disabled"
    await room.vision_action("set_rule_enabled", rule_id=rule_id, enabled=True)
    assert await monitor.run(report, follow=False) == 2
    replay, restored = [call.args[0] for call in report.await_args_list[1:]]
    assert replay["redelivered"] and replay["key"] == info["key"]
    assert restored["change"] == "enabled" and restored["coverage"] == "verify_feed"
    assert not room.notifier.history


async def test_offline_rule_changes_do_not_hide_lost_coverage_or_mix_rules(room, tmp_path):
    monitor = await install(room, tmp_path / "agent")
    other = await PickupMonitor.install(room._agent_client, tmp_path / "other", REQUEST.replace("bag", "box"),
                                        notifier_id=NOTIFIER)
    for rule_id in [other.config["rule"], monitor.config["rule"]]:
        for state in (True, False, False, True):
            await room.vision_action("set_rule_enabled", rule_id=rule_id, enabled=state)
    report = AsyncMock()
    reopened = PickupMonitor(room._agent_client, tmp_path / "agent")
    async with asyncio.timeout(5):
        assert await reopened.run(report, limit=4) == 4
    assert [call.args[0]["change"] for call in report.await_args_list] == ["disabled", "enabled"]
    assert await reopened.run(report, follow=False) == 0
    assert not room.notifier.history


async def test_unconfigured_models_keep_pending_alert_for_operator_review(room, tmp_path, monkeypatch):
    monitor = await install(room, tmp_path / "agent")
    emit(room, monitor)
    report = AsyncMock()
    with monkeypatch.context() as m:
        m.setattr(monitor.watcher, "readiness", AsyncMock(return_value={"pickupConfigured": False}))
        with pytest.raises(RuntimeError, match="calibration"):
            await monitor.run(report, follow=False)
    assert not room.notifier.history
    report.assert_not_awaited()
    async with asyncio.timeout(5):
        assert await monitor.run(report, limit=1) == 1
    assert len(room.notifier.history) == 1


async def test_calibration_loss_reaches_a_live_agent_and_replays_after_review(tmp_path, monkeypatch):
    from gpu_vision_engine import Detection
    from qubo_stream_decoder import SimSceneState, render_sim_room_jpeg

    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="auto", auto_start_stream=False,
                             auto_handle_triggers_with_claude=False)
    await stack.start()
    try:
        vision = stack.vision
        await vision.stop_watching()  # inject deterministic frames without the idle-stream timeout
        monkeypatch.setattr(vision, "_pickup_task", "pickup")
        monkeypatch.setattr(vision, "appearance", object())
        monkeypatch.setattr(vision.detector, "loaded", True)
        monkeypatch.setattr(vision.detector, "detect_sync",
                            lambda *a, **kw: [Detection("a door", .96, (548, 46, 632, 260))])

        async def calibrate():
            for state in ("open", "closed"):
                jpeg = render_sim_room_jpeg(SimSceneState(door_closed=state == "closed"))[0]
                await vision.evaluate_frame(jpeg, {"panDeg": 0, "tiltDeg": 0})
                result = await stack.vision_action("record_door_reference", state=state)
                assert result["ready"] == (state == "closed")

        await calibrate()
        monitor = await install(stack, tmp_path / "agent")
        subscribe = stack._agent_client.subscribe

        async def interrupt(**kwargs):
            subscription = await subscribe(**kwargs)
            for _ in range(2):
                await stack.vision_action("record_door_reference", state="clear")
            return subscription

        report = AsyncMock()
        with monkeypatch.context() as patch:
            patch.setattr(stack._agent_client, "subscribe", interrupt)
            async with asyncio.timeout(4):
                with pytest.raises(RuntimeError, match="calibration"):
                    await monitor.run(report, limit=1)
        info, image = report.await_args.args
        assert image is None and info["coverage"] == "interrupted" and info["reason"] == "door_calibration_cleared"
        assert vision.readiness()["observationGaps"] == 1
        assert vision.readiness()["pendingRules"] == {monitor.config["rule"]: "door labels"}
        await calibrate()
        assert await monitor.run(report, follow=False) == 1
        replay = report.await_args.args[0]
        assert replay["redelivered"] and replay["key"] == info["key"]
        assert await monitor.run(report, follow=False) == 0
        # Replacing an in-use reference resets the sequence even when the pair stays complete.
        jpeg = render_sim_room_jpeg(SimSceneState(door_closed=True))[0]
        await vision.evaluate_frame(jpeg, {"panDeg": 0, "tiltDeg": 0})
        assert (await stack.vision_action("record_door_reference", state="closed"))["ready"]
        async with asyncio.timeout(4):
            assert await monitor.run(report, limit=1) == 1
        assert report.await_args.args[0]["reason"] == "door_calibration_changed"
        assert not vision.readiness()["pendingRules"]
        assert not stack.notifier.history
    finally:
        await stack.close()


@pytest.mark.parametrize("fault", ["manual_test", "capture_unavailable", "all_media_unavailable"])
async def test_confirmed_lift_survives_manual_test_or_missing_media(room, tmp_path, fault, monkeypatch):
    from qubo_stream_decoder import SimSceneState, render_sim_room_jpeg

    vision = room.vision
    await vision.stop_watching()
    monitor = await install(room, tmp_path / "agent")
    rule = vision.rules[monitor.config["rule"]]
    scene = SimSceneState(sofa_present=True, door_closed=True, bag_pos=(115, 225))

    async def observe():
        jpeg = render_sim_room_jpeg(scene)[0]
        for _ in range(rule.min_consecutive_frames):
            await vision.evaluate_frame(jpeg, {"panDeg": 0, "tiltDeg": 0})

    await observe()
    assert rule.pickup.before is not None
    if fault == "manual_test":
        await vision.trigger_rule_manually(rule.rule_id)
    else:
        # Only the camera's capture path fails. Event and notification storage still work.
        monkeypatch.setattr(vision, "captures_dir", tmp_path / "unmounted")
        if fault == "all_media_unavailable":
            monkeypatch.setattr(vision.server.blobs, "max_blob_bytes", 0)
    scene.bag_pos, scene.adult_present = (115, 115), True
    await observe()
    assert rule.last_triggered_at and len(vision.triggers) == (2 if fault == "manual_test" else 1)
    report = AsyncMock()
    async with asyncio.timeout(4):
        await monitor.run(report, limit=len(vision.triggers))
    info, image = report.await_args.args
    if fault == "manual_test":
        assert report.await_args_list[0].args[0]["manualTest"]
    else:
        assert not vision.triggers[-1]["snapshotPath"]
    if fault == "all_media_unavailable":
        assert info["evidence"] == "unavailable" and image is None
    else:
        assert info["evidence"] == "verified_bytes" and image
    assert len(room.notifier.history) == 1 and await monitor.run(report, follow=False) == 0


async def test_restart_replays_gap_and_distinguishes_same_millisecond_triggers(tmp_path, monkeypatch):
    import time
    from types import SimpleNamespace

    import gpu_vision_engine as engine
    from qubo_stream_decoder import SimSceneState, render_sim_room_jpeg

    report = AsyncMock()
    triggers = []
    instant = time.time()
    for restart in (False, True):
        stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="fast_cv", auto_start_stream=False,
                                  auto_handle_triggers_with_claude=False)
        await stack.start()
        try:
            await stack.vision.stop_watching()
            if restart:
                monitor = PickupMonitor(stack._agent_client, tmp_path / "agent")
            else:
                monitor = await install(stack, tmp_path / "agent")
            jpeg = render_sim_room_jpeg(SimSceneState(door_closed=restart))[0]
            with monkeypatch.context() as patch:
                patch.setattr(engine, "time", SimpleNamespace(time=lambda: instant, monotonic=time.monotonic))
                triggers.append(await stack.vision.trigger_rule_manually(monitor.config["rule"], fallback_jpeg=jpeg))
            async with asyncio.timeout(5):
                await monitor.run(report, limit=2 if restart else 1)
            assert await monitor.run(report, follow=False) == 0
            assert not stack.notifier.history
        finally:
            await stack.close()
    first, gap, second = [call.args[0] for call in report.await_args_list]
    assert first["manualTest"] and second["manualTest"]
    assert gap["reason"] == "watcher_restarted" and gap["coverage"] == "interrupted"
    assert triggers[0]["timestamp"] == triggers[1]["timestamp"]
    assert triggers[0]["triggerId"] != triggers[1]["triggerId"]
    assert len(list((tmp_path / "captures").glob("*.jpg"))) == 2


async def test_wall_clock_cannot_shorten_or_extend_the_detection_cooldown(room, tmp_path, monkeypatch):
    import time
    from types import SimpleNamespace

    import gpu_vision_engine as engine
    from qubo_stream_decoder import SimSceneState, render_sim_room_jpeg

    vision = room.vision
    await vision.stop_watching()
    monitor = await install(room, tmp_path / "agent")
    rule = vision.rules[monitor.config["rule"]]
    wall, elapsed = time.time(), time.monotonic()
    monkeypatch.setattr(engine, "time", SimpleNamespace(time=lambda: wall, monotonic=lambda: elapsed,
                                                        perf_counter=time.perf_counter))

    async def lift():
        for pos, adult in [((115, 225), False), ((115, 115), True)]:
            scene = SimSceneState(sofa_present=True, door_closed=True, bag_pos=pos, adult_present=adult)
            jpeg = render_sim_room_jpeg(scene)[0]
            for _ in range(rule.min_consecutive_frames):
                await vision.evaluate_frame(jpeg, {"panDeg": 0, "tiltDeg": 0})

    await lift()
    assert len(vision.triggers) == 1 and rule.last_triggered_at == wall
    wall += 3600
    elapsed += 1
    await lift()
    assert len(vision.triggers) == 1
    wall -= 7200
    elapsed += rule.cooldown_s
    await lift()
    assert len(vision.triggers) == 2 and rule.last_triggered_at == wall
