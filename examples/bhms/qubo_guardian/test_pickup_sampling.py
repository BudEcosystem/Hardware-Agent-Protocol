"""Continuous video ingestion and sparse pickup inference on the simulated room."""
from __future__ import annotations

import asyncio
import io
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from PIL import Image

from gpu_vision_engine import Detection, VisionRule
from guardian_agent import QuboGuardianStack
from pickup_evidence import DoorReferences, View
from pickup_sampling import (
    PickupWindow, RefreshSuperseded, Sample, changed, closed_preview, quiet, refresh_checkpoints,
)
from qubo_stream_decoder import SimSceneState, render_sim_room_jpeg

DOOR = (548, 46, 632, 260)
BAG = (90, 205, 140, 245)
HELD = (90, 95, 140, 135)


def room_frame(lift=False, closed=True):
    scene = SimSceneState(sofa_present=True, bag_pos=(115, 115 if lift else 225),
                          door_closed=closed, adult_present=lift)
    return render_sim_room_jpeg(scene)[0]


def image(jpeg):
    with Image.open(io.BytesIO(jpeg)) as frame:
        return frame.convert("RGB")


def references():
    door = DoorReferences()
    for label in ("closed", "open"):
        door.record(label, View.sample(image(room_frame(closed=label == "closed")), (0, 0), DOOR))
    return door


def test_preview_only_allows_a_calibrated_closed_view():
    door = references()
    resting, held = image(room_frame()), image(room_frame(True))
    assert closed_preview(door, resting, (0, 0)) and closed_preview(door, held, (0, 0))
    assert not closed_preview(door, image(room_frame(True, False)), (0, 0))
    assert not closed_preview(door, image(room_frame(True, None)), (0, 0))
    assert not closed_preview(door, resting, (1, 0))
    assert not closed_preview(DoorReferences(), resting, (0, 0))
    assert quiet(resting, resting) and not quiet(resting, held)
    assert changed(held, resting, BAG) and not changed(resting, resting, BAG)


def test_fixed_storage_retains_order_and_never_splices_two_short_changes():
    window = PickupWindow()
    for i in range(10000):
        window.offer(Sample(b"", {}, i < 5000, i))
        assert len(window.pending) <= 3
    assert window.coalesced == 9997
    assert [window.take()[0].acquired for _ in range(3)] == [4998, 4999, 9999]
    assert window.selected == 2
    for i, moved in enumerate([True, False, True, False]):
        window.offer(Sample(b"", {}, moved, i))
    assert [s.acquired for s in window.pending] == [2, 3]
    assert window.take()[1]
    window.clear()
    assert not window.pending and window.door_closed is None


async def until(condition):
    async with asyncio.timeout(3):
        while not condition():
            await asyncio.sleep(.005)


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["none", "open", "unknown", "separate", "disabled", "drop", "corrupt", "stale",
                                   "close", "ptz", "pose", "reordered", "privacy", "mask-open", "mask-disabled"])
async def test_busy_detector_cannot_hide_an_interruption(tmp_path, monkeypatch, fault):
    """Hold one model call while actual JPEG frames traverse the authenticated gateway."""
    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="auto", auto_start_stream=False)
    vision = stack.vision
    await stack.start()
    entered, release = threading.Event(), threading.Event()
    try:
        vision.door = references()
        block_mask = fault.startswith("mask-")

        def compare(*args):
            if block_mask:
                entered.set()
                assert release.wait(4)
            return {"minPredictedMaskIoU": 0.95}

        vision.appearance = SimpleNamespace(compare=compare)
        rule = VisionRule("lift", "bag on sofa", "conditional_pickup", prompts=["a bag", "a sofa"], min_confidence=.5)
        vision.rules = {rule.rule_id: rule}
        calls = []

        def detect(frame, *_args, **_kwargs):
            lifted = frame.getpixel((115, 115))[0] > frame.getpixel((115, 115))[1]
            calls.append(lifted)
            if lifted and not block_mask and not entered.is_set():
                entered.set()
                assert release.wait(4)
            return [Detection("a door", .9, DOOR), Detection("a sofa", .9, (24, 196, 205, 296)),
                    Detection("a person", .9, (75, 45, 160, 270)),
                    Detection("a bag", .9, HELD if lifted else BAG)]

        monkeypatch.setattr(vision.detector, "detect_sync", detect)
        await until(lambda: any(not s.closed for s in stack.camera.server.streams._streams.values()))
        stream, = [s for s in stack.camera.server.streams._streams.values() if not s.closed]
        camera = stack.camera.device

        async def send(lift=False, door=True, *, bad=None, **meta):
            received = vision.readiness()["framesReceived"]
            stamp = time.time() - (4 if bad == "stale" else 0)
            if bad == "reordered":
                stamp = vision._received_decoded_at
            await camera.push_frame("video_jpeg", b"not a jpeg" if bad == "corrupt" else room_frame(lift, door),
                                    media_type="image/jpeg", metadata={"decodedAt": stamp, "panDeg": 0, "tiltDeg": 0,
                                                                        "privacyEnabled": bad == "privacy", **meta})
            if bad:
                await until(lambda: vision.readiness()["observationGaps"] > 0)
            else:
                await until(lambda: vision.readiness()["framesReceived"] > received)

        await send()
        await until(lambda: rule.pickup.resting == 1)
        await send()
        await until(lambda: rule.pickup.before is not None)
        await send()
        await until(lambda: vision.readiness()["quietRefreshes"] == 1)
        assert calls == [False, False]
        await send(True)
        if block_mask:
            await until(lambda: rule.pickup.lifting == 1)
            await send(True)
        await until(entered.is_set)
        if fault == "drop":
            original = stack._watcher_client.streams_pull

            async def dropped(*args, **kwargs):
                result = await original(*args, **kwargs)
                return result.model_copy(update={"dropped": 1})

            monkeypatch.setattr(stack._watcher_client, "streams_pull", dropped)
        if fault == "separate":
            await send()
        if fault in ("open", "unknown", "mask-open"):
            await send(True, None if fault == "unknown" else False)
        if fault in ("corrupt", "stale", "privacy", "reordered"):
            await send(True, bad=fault)
        if fault in ("ptz", "pose"):
            await send(True, ptzMoving=fault == "ptz", panDeg=2 if fault == "pose" else 0)
            assert vision._ptz_settle_until > time.monotonic() and vision._baseline_img is None
        if fault not in ("corrupt", "stale"):
            await send(True)
        if fault in ("disabled", "mask-disabled"):
            await stack.vision_action("set_rule_enabled", rule_id="lift", enabled=False)
        if fault == "close":
            await stack.camera.server.streams.close(stream.stream_id)
            await until(lambda: vision.readiness()["observationGaps"] > 0)
        if fault not in ("disabled", "mask-disabled", "close", "corrupt", "stale"):
            await send()
        assert len(calls) == (4 if block_mask else 3)
        release.set()
        await until(lambda: not vision._infer_lock.locked() and not vision._window.pending)
        if fault == "none":
            await until(lambda: len(stack.received_triggers) == 1)
            assert calls[:4] == [False, False, True, True]
            assert stack.received_triggers[0]["metadata"]["doorEvidence"] == "paired-reference"
        else:
            assert not vision.triggers and not stack.received_triggers
            if fault in ("open", "unknown", "mask-open"):
                assert vision.readiness()["doorInterruptions"] == 1
            if fault == "drop":
                assert vision.readiness()["lastGapReason"] == "stream_drops"
    finally:
        release.set()
        await stack.close()


def test_window_selects_only_the_outstanding_lift_and_preserves_newest():
    window = PickupWindow()
    for i in [1, 2, 3, 4]:
        window.offer(Sample(b"", {}, True, i))
        if i == 1:
            assert window.take()[0].acquired == 1
    window.offer(Sample(b"", {}, False, 5))
    assert window.take(needed=1)[0].acquired == 4
    assert window.take(needed=0)[0].acquired == 5
    assert window.coalesced == 2


@pytest.mark.asyncio
async def test_retained_samples_cannot_drive_an_unrelated_program_or_outlive_capture(tmp_path):
    room = QuboGuardianStack(tmp_path, mode="sim", vision_backend="auto", auto_start_stream=False)
    vision = room.vision
    await room.start()
    try:
        lighting = VisionRule("nv", "night", "luminance_automation", dark_threshold=255)
        vision.rules = {lighting.rule_id: lighting}
        meta = {"panDeg": 0, "tiltDeg": 0, "decodedAt": time.time()}
        assert not await vision.evaluate_frame(room_frame(True), meta, pickup_only=True, acquired_mono=time.monotonic())
        assert vision._luma_ema is None and vision.autonomous_program_runs == 0 and lighting.last_night_state is None
        meta["decodedAt"] = time.time()
        assert not await vision.evaluate_frame(room_frame(True), meta, acquired_mono=time.monotonic() - 4)
        assert vision.readiness()["observationInterrupted"] and not vision.triggers
    finally:
        await room.close()


def test_checkpoint_scope_and_cleanup():
    torch = pytest.importorskip("torch")
    encoder = torch.nn.Module()
    encoder.layers = torch.nn.ModuleList([torch.nn.Identity()])
    model = SimpleNamespace(model=SimpleNamespace(encoder=encoder))
    signal = threading.Event()
    layer = encoder.layers[0]

    with refresh_checkpoints(model, signal):
        assert layer(1) == 1
        signal.set()
        # A concurrent call on a different thread must not inherit this job's cancellation.
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(layer, 2).result() == 2
        with pytest.raises(RefreshSuperseded):
            layer(1)
    assert layer(1) == 1
    with pytest.raises(RefreshSuperseded), refresh_checkpoints(model, signal):
        pytest.fail("already superseded")
    signal.clear()
    with pytest.raises(ValueError), refresh_checkpoints(model, signal):
        raise ValueError("detector failure")
    assert not encoder._forward_pre_hooks and not layer._forward_pre_hooks


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["pickup", "queued", "single", "open", "expired", "cuda"])
async def test_motion_can_supersede_only_a_redundant_cpu_refresh(tmp_path, monkeypatch, case):
    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="auto", auto_start_stream=False)
    vision = stack.vision
    entered, release = threading.Event(), threading.Event()
    calls, comparisons = [], []

    def detect(frame, *args, interrupt=None, **kwargs):
        lifted = frame.getpixel((115, 115))[0] > frame.getpixel((115, 115))[1]
        calls.append((lifted, interrupt))
        if len(calls) == 3:
            entered.set()
            assert release.wait(4)
            if interrupt is not None and interrupt.is_set():
                raise RefreshSuperseded
        return [Detection("a door", .9, DOOR), Detection("a sofa", .9, (24, 196, 205, 296)),
                Detection("a person", .9, (75, 45, 160, 270)),
                Detection("a bag", .9, HELD if lifted else BAG)]

    def compare(before, old_box, after, new_box):
        comparisons.append((old_box, new_box))
        return {"minPredictedMaskIoU": .95}

    async def send(lift=False, closed=True):
        n = vision.readiness()["framesReceived"]
        await stack.camera.device.push_frame(
            "video_jpeg", room_frame(lift, closed), media_type="image/jpeg",
            metadata={"decodedAt": time.time(), "panDeg": 0, "tiltDeg": 0},
        )
        await until(lambda: vision.readiness()["framesReceived"] > n)

    await stack.start()
    try:
        vision.door = references()
        vision.appearance = SimpleNamespace(compare=compare)
        monkeypatch.setattr(vision.detector, "detect_sync", detect)
        monkeypatch.setattr(vision.detector, "device_used", "cuda" if case == "cuda" else "cpu")
        rule = VisionRule("lift", "bag on sofa", "conditional_pickup", prompts=["a bag", "a sofa"], min_confidence=.5)
        vision.rules = {rule.rule_id: rule}
        await until(lambda: any(not s.closed for s in stack.camera.server.streams._streams.values()))
        await send()
        await until(lambda: rule.pickup.resting == 1)
        await send()
        await until(lambda: rule.pickup.before is not None)
        # Make a periodic refresh due. In the expired case it is the only way to re-establish rest.
        rule.pickup.last_seen -= 3.1 if case == "expired" else 2.55
        previous = rule.pickup.last_seen
        if case == "queued":
            # An unrelated model call holds the lock. The new sample is
            # already waiting when the resting check gets the worker.
            async with vision._infer_lock:
                await send()
                await until(lambda: vision._last_decoded_at == vision._received_decoded_at)
                await send(True)
            await until(entered.is_set)
        else:
            await send()
            await until(entered.is_set)
            await send(True)
        token = calls[2][1]
        if case == "cuda":
            assert token is None
        else:
            assert token.is_set() == (case != "expired")
        assert rule.pickup.last_seen == previous and not comparisons and not vision.triggers
        if case != "single":
            await send(True, closed=case != "open")
        release.set()
        await until(lambda: not vision._infer_lock.locked() and not vision._window.pending)
        assert vision._rest_refresh is None
        assert vision.readiness()["yieldedRefreshes"] == int(case not in ("expired", "cuda"))
        assert calls[:2] == [(False, None)] * 2
        if case in ("pickup", "queued", "cuda"):
            await until(lambda: len(stack.received_triggers) == 1)
            assert calls[3:] == [(True, None)] * 2 and comparisons == [(BAG, HELD)]
        else:
            assert not vision.triggers and not stack.received_triggers and not comparisons
    finally:
        release.set()
        await stack.close()
