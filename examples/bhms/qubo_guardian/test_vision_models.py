"""Model provisioning, evidence quality and interrupted setup. No network, weights or GPU required."""
from __future__ import annotations

import asyncio
import hashlib
import io
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

import vision_models as models
from vision_profiles import FULL, REDUCED, select_pickup_profile
from guardian_agent import QuboGuardianStack
from pickup_evidence import Appearance, DoorReferences, SamAppearance, View

HERE = Path(__file__).resolve().parent
FILES = {"config.json": b"{}", "model.safetensors": b"test"}


def test_decoder_attention_matches_reference_and_leaves_masks_alone():
    torch = pytest.importorskip("torch")
    if pytest.importorskip("transformers").__version__ != "4.57.1":
        pytest.skip("decoder optimization only enabled on Transformers 4.57.1")
    from transformers.models.grounding_dino.modeling_grounding_dino import GroundingDinoMultiheadAttention
    from vision_cpu import _DecoderAttention

    with torch.random.fork_rng(devices=[]), torch.inference_mode():
        torch.random.default_generator.manual_seed(42)
        layer = GroundingDinoMultiheadAttention(SimpleNamespace(hidden_size=32, attention_dropout=0.), 4).eval()
        fast = _DecoderAttention(layer).eval()
        qkv = [torch.randn(2, 11, 32) for _ in range(3)]
        projected, weights = fast(*qkv, output_attentions=True)
        assert weights is None
        torch.testing.assert_close(projected, layer(*qkv)[0])
        mask = torch.zeros(2, 1, 11, 11)
        mask[..., -1] = -10000
        torch.testing.assert_close(fast(*qkv, mask, True), layer(*qkv, mask, True))


@pytest.mark.parametrize("fault", ["logits", "boxes", "exception", "version", None])
def test_decoder_probe_restores_every_original_layer_on_failure(monkeypatch, fault):
    torch = pytest.importorskip("torch")
    transformers = pytest.importorskip("transformers")
    from vision_cpu import enable_cpu_attention

    monkeypatch.setattr(transformers, "__version__", "unknown" if fault == "version" else "4.57.1")
    original = [torch.nn.Identity().eval() for _ in range(3)]
    blocks = [SimpleNamespace(self_attn=layer) for layer in original]
    reference = SimpleNamespace(logits=torch.zeros(1, 2), pred_boxes=torch.zeros(1, 4))

    class Detector:
        training = False
        config = SimpleNamespace(output_attentions=False)
        model = SimpleNamespace(decoder=SimpleNamespace(layers=blocks))

        def __call__(self):
            if fault == "version":
                pytest.fail("unknown decoder version must skip probing")
            if fault == "exception":
                raise RuntimeError("unsupported CPU kernel")
            return SimpleNamespace(logits=reference.logits + int(fault == "logits"),
                                   pred_boxes=reference.pred_boxes + int(fault == "boxes"))

    assert enable_cpu_attention(Detector(), {}, reference) is (fault is None)
    for layer, block in zip(original, blocks, strict=True):
        assert (block.self_attn is layer) is (fault is not None)


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setitem(models.CATALOG[models.DINO], "files", {
        name: {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}
        for name, body in FILES.items()
    })
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.delenv("TRANSFORMERS_OFFLINE", raising=False)
    monkeypatch.setattr(models, "_download", lambda url: pytest.fail("unexpected download"))
    return models.ModelStore(tmp_path / "models", hub_cache=tmp_path / "cache")


def test_budget_and_offline_controls(store, monkeypatch):
    with pytest.raises(models.ModelUnavailable, match="unknown"):
        store.prepare("other/repository")
    with pytest.raises(models.ModelUnavailable, match="disabled"):
        store.prepare("detect")
    store.downloads = True
    for flag in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):
        monkeypatch.setenv(flag, "TRUE")
        with pytest.raises(models.ModelUnavailable, match="disabled"):
            store.prepare("detect")
        monkeypatch.delenv(flag)
    store.limit = 5
    with pytest.raises(models.ModelUnavailable, match="over configured"):
        store.prepare("detect")
    assert not list(store.root.iterdir())


@pytest.mark.parametrize("data", [b"te", b"teST", b"tests"])
def test_partial_or_mismatched_files_never_published(store, data, monkeypatch):
    store.downloads = True
    urls = []

    def download(url):
        urls.append(url)
        return io.BytesIO(b"{}" if url.endswith("config.json") else data)

    monkeypatch.setattr(models, "_download", download)
    with pytest.raises(models.ModelUnavailable, match="mismatch|excess"):
        store.prepare("detect")
    model = models.CATALOG[models.DINO]
    assert urls == [f"https://huggingface.co/{model['repo']}/resolve/{model['revision']}/{name}" for name in FILES]
    assert not list(store.root.iterdir())


def test_snapshot_revalidated_even_with_a_valid_cache(store):
    dest, cache = store._paths(models.DINO)
    cache.mkdir(parents=True)
    for name, data in FILES.items():
        (cache / name).write_bytes(data)
    assert store.prepare("detect") == {models.DINO: dest}
    extra = dest / "unlisted.py"
    extra.touch()
    with pytest.raises(models.ModelUnavailable, match="unexpected"):
        store.prepare("detect")
    extra.unlink()
    weight = dest / "model.safetensors"
    weight.write_bytes(b"fail")
    with pytest.raises(models.ModelUnavailable, match="digest"):
        store.prepare("detect")
    weight.unlink()
    weight.symlink_to(cache / weight.name)
    with pytest.raises(models.ModelUnavailable, match="invalid"):
        store.prepare("detect")


def test_door_labels_require_same_pose_and_separation():
    def view(intensity, angle=0, x=0):
        return View.sample(Image.new("RGB", (100, 100), (intensity,) * 3), (angle, 0), (x, 0, x+50, 90))

    refs = DoorReferences()
    refs.record("open", view(160))
    assert refs.classify(view(160)) == "unknown"
    for closed in [view(150), view(10, angle=1), view(10, x=20)]:
        with pytest.raises(ValueError, match="distinct"):
            refs.record("closed", closed)
    refs.record("closed", view(10))
    assert refs.classify(view(15, x=3)) == "closed"
    assert refs.classify(view(158)) == "open"
    for invalid in [view(80), view(10, angle=1), view(10, x=8), view(255)]:
        assert refs.classify(invalid) == "unknown"


@pytest.mark.parametrize("area,color,accept", [(110, 103, True), (200, 100, False), (110, 150, False), (0, 100, False)])
def test_reject_changes_in_mask_area_or_color(monkeypatch, area, color, accept):
    sam = SamAppearance.__new__(SamAppearance)
    samples = iter([Appearance(100, np.full(3, 100.), .9), Appearance(area, np.full(3, float(color)), .85) if area else None])
    monkeypatch.setattr(sam, "sample", lambda *args: next(samples))
    assert (sam.compare(None, None, None, None) is not None) == accept


@pytest.mark.parametrize("times,selected,sides", [
    ([.4, .4, 1., 1.], FULL, [1024, 1024]),
    ([.4, .6, .7, .8], FULL, [1024, 1024]),
    ([.4, 1.5, .25, .25], FULL, [1024, 1024]),
    ([.6, .8, 1., 1., .6, .7, .2, .2], REDUCED, [1024, 1024, 288, 288]),
    ([3., .6, 2.9], None, []),
    ([3., .6, 2., .5, .4], None, [288, 288]),
])
def test_pickup_selection_profiles_the_two_masks_and_does_not_relax_thresholds(tmp_path, times, selected, sides):
    remaining = iter(times)
    now = [0.]
    measured = []
    probes = []

    def detect(image, prompts, *, max_image_dim, box_threshold):
        assert box_threshold == .5 and image.size == (640, 360)
        probes.append((max_image_dim, len(prompts)))
        now[0] += next(remaining)

    class Mask:
        def __init__(self, snapshot, device, *, side):
            assert snapshot == tmp_path and device == "cpu"
            self.side = side
            now[0] += 10  # setup itself is outside the live deadline

        def sample(self, image, box):
            measured.append(self.side)
            now[0] += next(remaining)

    profile, masks, trials = select_pickup_profile(detect, tmp_path, mask_factory=Mask, clock=lambda: now[0])
    assert measured == sides and next(remaining, None) is None
    assert profile == selected and (masks is None) == (selected is None)
    assert trials[-1]["fits"] == (selected is not None)
    assert probes[0] == (FULL.reference, 1)
    if selected == FULL:
        assert trials[0]["refreshAfterMs"] == {.4: 2500, .6: 2400, 1.5: 2000}[times[1]]
        assert trials[0]["twoFrameOverBudget"]
        assert trials[0]["twoFrameEstimateMs"] == trials[0]["pickupMs"] + trials[0]["detectionMs"]
    if selected == REDUCED:
        assert trials[1]["refreshAfterMs"] == 2300
        assert trials[1]["twoFrameEstimateMs"] == 1800 and not trials[1]["twoFrameOverBudget"]
        assert probes[-2:] == [(REDUCED.reference, 1), (REDUCED.detection, 4)]
        assert not trials[0]["fits"] and trials[0]["pickupMs"] == 2800
        assert trials[1]["pickupMs"] == 1100 and masks.side == REDUCED.mask


@pytest.mark.asyncio
async def test_insufficient_compute_blocks_pickup_and_can_be_retried_over_bhms(tmp_path, monkeypatch):
    import json

    import gpu_vision_engine as engine

    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="auto", auto_start_stream=False)
    await stack.start()
    try:
        vision = stack.vision
        monkeypatch.setattr(vision.store, "_missing", lambda key: 0)
        monkeypatch.setattr(vision.store, "prepare", lambda task, **kw: {models.DINO: tmp_path, models.SAM: tmp_path})
        monkeypatch.setattr(vision.detector, "loaded", True)
        monkeypatch.setattr(vision.detector, "device_used", "cpu")
        failed = [{"name": "reduced", "referenceMs": 3100, "fits": False}]
        available = [{"name": "reduced", "pickupMs": 2000, "refreshAfterMs": 2100, "fits": True}]
        choices = iter([(None, None, failed), (REDUCED, object(), available)])
        monkeypatch.setattr(engine, "select_pickup_profile", lambda *args: next(choices))
        catalog = json.loads((await stack.vision_action("list_vision_models"))["catalogJson"])
        assert catalog["pickup"]["cpuProbeLimitMs"] < catalog["pickup"]["frameLimitMs"] == 3000
        monitor = "Alert me when someone picks up the bag from the sofa while the door is closed"
        with pytest.raises(RuntimeError, match="setup budget"):
            await stack.compile_natural_language_rule(monitor, "Alert me", use_llm=False)
        status = vision.readiness()
        assert status["profileTrials"] == failed and status["pickupProfile"] is None
        assert not vision.rules and not status["segmentationLoaded"] and not status["pickupConfigured"]
        with pytest.raises(ValueError, match="Label"):
            await stack.compile_natural_language_rule(monitor, "Alert me", use_llm=False)
        status = vision.readiness()
        assert status["profileTrials"] == available and status["pickupProfile"] == REDUCED.wire()
        assert vision._refresh_after_s == 2.1
        assert status["setupError"] is None and not vision.rules and not status["pickupConfigured"]
        assert not stack.notifier.history and not stack.llm_calls_total
    finally:
        await stack.close()


@pytest.mark.parametrize("phase", ["detector", "profile"])
@pytest.mark.asyncio
async def test_cancellation_during_worker_cannot_publish_a_pipeline(tmp_path, monkeypatch, phase):
    import threading

    import gpu_vision_engine as engine

    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="auto", auto_start_stream=False)
    entered, release = threading.Event(), threading.Event()
    await stack.start()
    try:
        vision, client = stack.vision, stack._agent_client
        active = vision.detector
        original = vision._prepare
        signals = []

        async def prepare(task, cancelled, **kw):
            signals.append(cancelled)
            await original(task, cancelled, **kw)

        def gate():
            entered.set()
            assert release.wait(10)

        def load(detector, snapshot):
            detector.loaded, detector.device_used = True, "cpu"
            if phase == "detector":
                gate()

        def probe(*args):
            assert phase == "profile"
            gate()
            return REDUCED, object(), [{"name": "reduced", "fits": True}]

        monkeypatch.setattr(vision.store, "prepare", lambda task, **kw: {models.DINO: tmp_path, models.SAM: tmp_path})
        monkeypatch.setattr(vision, "_prepare", prepare)
        monkeypatch.setattr(engine.GroundingDinoDetector, "load_sync", load)
        monkeypatch.setattr(engine, "select_pickup_profile", probe)
        op = (await client.actions_invoke("vision/gpu_watcher", "prepare_vision", {"task": "pickup"},
                                          wait_ms=100)).operation
        assert await asyncio.to_thread(entered.wait, 3)
        assert vision.detector is active and not active.loaded
        await client.operations_cancel(op.operation_id)
        await asyncio.wait_for(signals[0].wait(), 3)
        release.set()
        final = (await client.operations_wait(op.operation_id, 3000)).operation
        assert final.state == "canceled" and final.cancel.state == "confirmed"
        assert vision.detector is active and not active.loaded and not vision.appearance
        assert not vision.readiness()["profileTrials"] and not vision.server.store.meta_get("vision:activation")
    finally:
        release.set()
        await stack.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", ["client", "server", None])
async def test_slow_dispatch_waits_for_same_operation(monkeypatch, origin):
    from unittest.mock import AsyncMock

    from bhms.runtime.operations import intent_digest

    monkeypatch.setattr("vision_client.secrets.token_hex", lambda n: "abcd")
    digest = intent_digest("actions/invoke", {"deviceId": "vision/gpu_watcher", "action": "prepare_vision",
                                               "arguments": {"task": "pickup"}})

    def response(state):
        op = SimpleNamespace(operation_id="original", operation_key="vision-abcd", device_id="vision/gpu_watcher",
                             action="prepare_vision", request_digest=digest, arguments={"task": "pickup"},
                             state=state, result={"ok": True})
        if state != "completed" or origin is not None:
            op.key_origin = "client" if state != "completed" else origin
        return SimpleNamespace(operation=op)

    client = SimpleNamespace(server=object(), actions_invoke=AsyncMock(return_value=response("accepted")),
                             operations_wait=AsyncMock(side_effect=[response(s) for s in ("dispatching", "running", "completed")]))
    pending = QuboGuardianStack.vision_action(SimpleNamespace(_agent_client=client), "prepare_vision", task="pickup")
    if origin == "client":
        assert await pending == {"ok": True}
    else:
        with pytest.raises(RuntimeError, match="does not match"):
            await pending
    client.actions_invoke.assert_awaited_once()
    assert [call.args[0] for call in client.operations_wait.await_args_list] == ["original"] * 3


# No orderly shutdown. Both gateway and upstream lose their in-memory operation state.
CRASH_WORKER = """
import asyncio, os, sys
from pathlib import Path
from guardian_agent import QuboGuardianStack

async def main(root, phase):
    stack = QuboGuardianStack(root, mode="sim", vision_backend="auto", auto_start_stream=False)
    await stack.start()
    resume = asyncio.Event()
    async def prepare(task, cancelled, **kw):
        await resume.wait()
        if phase == "before":
            os._exit(70)
    stack.vision._prepare = prepare
    store = stack.vision.server.store
    save = store.meta_set
    def persist(key, value, **kw):
        save(key, value, **kw)
        if key == "vision:activation":
            os._exit(70)
    store.meta_set = persist
    result = await stack._agent_client.actions_invoke(
        "vision/gpu_watcher", "prepare_vision", {"task": "detect"}, wait_ms=400)
    assert result.operation.state in ("dispatching", "running"), result.operation
    (root / "op").write_text(result.operation.operation_id)
    resume.set()
    await asyncio.sleep(5)
    raise AssertionError("did not reach crash point")

asyncio.run(main(Path(sys.argv[1]), sys.argv[2]))
"""


@pytest.mark.parametrize("phase,expected", [("before", "failed"), ("after", "completed")])
@pytest.mark.asyncio
async def test_interrupted_activation_reconciles_through_gateway(tmp_path, phase, expected):
    child = await asyncio.create_subprocess_exec(
        sys.executable, "-c", CRASH_WORKER, str(tmp_path), phase, cwd=HERE,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path), "HF_HUB_OFFLINE": "1", "ANTHROPIC_API_KEY": ""},
    )
    try:
        assert await asyncio.wait_for(child.wait(), 20) == 70
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()
    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="auto", auto_start_stream=False)
    await stack.start()
    try:
        op_id = (tmp_path / "op").read_text()
        for _ in range(100):
            op = (await stack._agent_client.operations_get(op_id)).operation
            if op.state in ("failed", "completed"):
                break
            await asyncio.sleep(.1)
        assert op.state == expected, op
        if phase == "after":
            assert models.DINO in op.result["modelsJson"]
        else:
            assert op.error.may_have_acted and op.effect == "unverified"
        assert not stack.vision.readiness()["detectorLoaded"]
    finally:
        await stack.close()


@pytest.mark.parametrize("text", [
    "Don't alert me if the bag on the sofa is picked up while the door is closed",
    "Alert me when the bag and the laptop on the sofa are picked up while the door is closed",
    "Alert me when the bag on the sofa and chair is picked up while the door is closed",
    "Alert me when the bag on the sofa is picked up without the door being closed",
])
def test_unsupported_monitor_expressions(text):
    assert QuboGuardianStack._pickup_prompts(text) is None


@pytest.mark.asyncio
async def test_old_stream_frames_cannot_be_labeled_or_used_to_trigger(tmp_path):
    import time

    from qubo_stream_decoder import SimSceneState, render_sim_room_jpeg

    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="auto", auto_start_stream=False)
    await stack.start()
    try:
        jpeg = render_sim_room_jpeg(SimSceneState())[0]
        meta = {"panDeg": 0, "tiltDeg": 0, "decodedAt": time.time()}
        await stack.vision.evaluate_frame(jpeg, meta)
        assert stack.vision.readiness()["cameraFresh"]
        for bad in ({"decodedAt": time.time() - 5}, {"decodedAt": time.time() + 5}, {"privacyEnabled": True},
                    {"decodedAt": meta["decodedAt"]}, {"decodedAt": meta["decodedAt"] - .1}, {"decodedAt": None}):
            assert not await stack.vision.evaluate_frame(jpeg, {**meta, **bad})
            assert not stack.vision.readiness()["cameraFresh"]
            assert stack.vision._latest_frame_jpeg is None
            assert stack.vision.readiness()["observationInterrupted"]
            assert stack.vision.readiness()["observationGaps"] == 1
        assert not await stack.vision.evaluate_frame(jpeg, {**meta, "decodedAt": time.time()})
        assert stack.vision.readiness()["cameraFresh"]
        assert not stack.vision.readiness()["observationInterrupted"]
    finally:
        await stack.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["expired", "new_pose", "canceled"])
async def test_reference_checks_the_original_frame_even_with_a_fresh_stream(tmp_path, monkeypatch, fault):
    import time

    import gpu_vision_engine as engine
    from qubo_stream_decoder import SimSceneState, render_sim_room_jpeg

    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="auto", auto_start_stream=False)
    await stack.start()
    try:
        vision = stack.vision
        ctx = SimpleNamespace(cancelled=asyncio.Event())
        clock = [time.monotonic()]
        with monkeypatch.context() as patch:
            patch.setattr(engine, "time", SimpleNamespace(monotonic=lambda: clock[0], time=time.time))
            jpeg = render_sim_room_jpeg(SimSceneState())[0]
            await vision.evaluate_frame(jpeg, {"panDeg": 0, "tiltDeg": 0})
            patch.setattr(vision, "appearance", object())

            def detect(*args, **kwargs):
                if fault == "expired":
                    clock[0] += 3
                    vision._latest_at = clock[0]  # a later camera frame cannot refresh the original
                elif fault == "new_pose":
                    vision._latest_frame_meta["panDeg"] = 25
                else:
                    ctx.cancelled.set()
                return [engine.Detection("a door", 0.98, (200, 50, 270, 290))]

            patch.setattr(vision.detector, "detect_sync", detect)
            reason = {"expired": "frame age 3.00 s", "new_pose": "view changed", "canceled": "canceled"}[fault]
            with pytest.raises(ValueError, match=reason):
                await vision._record_reference("closed", ctx)
            status = vision.readiness()
            assert status["cameraFresh"] and status["references"] == []
            assert status["expiredReferences"] == int(fault == "expired")
            if fault == "expired":
                assert status["lastReferenceAgeMs"] == 3000
    finally:
        await stack.close()


@pytest.mark.asyncio
async def test_expired_inference_cannot_finish_a_rule_or_an_agent_scan(tmp_path, monkeypatch):
    import time

    import gpu_vision_engine as engine
    from qubo_stream_decoder import SimSceneState, render_sim_room_jpeg

    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="fast_cv", auto_start_stream=False)
    await stack.start()
    try:
        vision = stack.vision
        await stack.compile_natural_language_rule("When I see a mug", "Log it", use_llm=False)
        rule, = vision.rules.values()
        jpeg = render_sim_room_jpeg(SimSceneState())[0]
        meta = {"panDeg": 0, "tiltDeg": 0}
        clock, delay = [time.monotonic()], [0]

        def detect(*args, **kwargs):
            clock[0] += delay[0]
            return [engine.Detection(rule.prompts[0], 0.99, (20, 20, 75, 90))]

        with monkeypatch.context() as patch:
            patch.setattr(engine, "time", SimpleNamespace(monotonic=lambda: clock[0], time=time.time))
            patch.setattr(vision.detector, "detect_sync", detect)
            assert not await vision.evaluate_frame(jpeg, meta)
            assert rule.consecutive_hits == 1
            result = await stack.vision_action("scan_latest_frame", prompts=["a mug"])
            assert result["detectionsCount"] == 1
            delay[0] = 3
            assert not await vision.evaluate_frame(jpeg, meta)
            assert vision.readiness()["expiredEvaluations"] == 1
            assert rule.consecutive_hits == 0 and not vision.latest_detections
            with pytest.raises(RuntimeError, match="fresh stationary frame"):
                await stack.vision_action("scan_latest_frame", prompts=["a mug"])
            delay[0] = 0
            assert not await vision.evaluate_frame(jpeg, meta)
            delay[0] = 3
            with pytest.raises(RuntimeError, match="frame no longer current"):
                await stack.vision_action("scan_latest_frame", prompts=["a mug"])
            assert vision.frames_processed == 3 and not vision.triggers
            kind = "vision.evaluation_expired"
            # The next expiry is counted without repeating the warning. Once
            # the window closes the new warning must carry the cumulative count.
            assert not await vision.evaluate_frame(jpeg, meta)
            clock[0] += 60
            assert not await vision.evaluate_frame(jpeg, meta)
            assert vision.readiness()["expiredEvaluations"] == 3
            async with asyncio.timeout(4):
                while True:
                    events = (await stack._agent_client.events_read(
                        device_id="vision/gpu_watcher", types=[kind])).events
                    if len(events) >= 2:
                        break
                    await asyncio.sleep(.02)
            assert [event.data["expiredEvaluations"] for event in events] == [1, 3]
            assert all(event.data["frameAgeMs"] == event.data["frameLimitMs"] == 3000 for event in events)
            assert not stack.received_triggers and not stack.notifier.history
    finally:
        await stack.close()


@pytest.mark.asyncio
async def test_missing_models_after_restart_leave_the_gateway_usable(tmp_path, monkeypatch):
    from qubo_stream_decoder import SimSceneState, render_sim_room_jpeg

    first = QuboGuardianStack(tmp_path, mode="sim", vision_backend="fast_cv", auto_start_stream=False)
    await first.start()
    try:
        rule = await first.compile_natural_language_rule(
            "Lift a bag from the sofa when the door is closed", "Alert me", use_llm=False)
        rid = rule["rule"]["ruleId"]
        detection = await first.compile_natural_language_rule("When I see a mug", "Log it", use_llm=False)
        did = detection["rule"]["ruleId"]
    finally:
        await first.close()
    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="auto",
                              model_budget_bytes=1, auto_start_stream=False)
    await stack.start()
    try:
        ready = stack.vision.readiness()
        assert "over configured limit" in ready["setupError"]
        assert ready["pendingRules"] == {rid: "pickup models", did: "detector"}
        assert ready["references"] == []
        assert (await stack.vision_action("list_rules"))["count"] == 2
        monkeypatch.setattr(stack.vision.store, "prepare", lambda *args: pytest.fail("per-frame setup retry"))
        jpeg = render_sim_room_jpeg(SimSceneState())[0]
        assert not await stack.vision.evaluate_frame(jpeg)
        assert (await stack.vision_action("remove_rule", rule_id=rid))["removed"]
    finally:
        await stack.close()
