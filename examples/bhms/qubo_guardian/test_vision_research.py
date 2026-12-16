"""Plan against a BHMS gateway with synthetic Hub results, files and model workers."""
import hashlib
import io
import json
import socket
import urllib.request
from types import SimpleNamespace
from unittest.mock import AsyncMock

import gpu_vision_engine as engine
import pytest
import pytest_asyncio
import vision_models as models
import vision_research as research
from guardian_agent import QuboGuardianStack
from pickup_monitor import PickupMonitor
from vision_client import VisionClient, pickup_rule

REQUEST = "Alert when someone lifts the bag from the sofa while the door is closed"


@pytest.fixture
def pins(monkeypatch):
    for flag in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):
        monkeypatch.delenv(flag, raising=False)
    files = {}
    for key, item in models.CATALOG.items():
        body = key.encode()
        files[key] = body
        monkeypatch.setitem(item, "files", {"model.safetensors": {
            "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(),
        }})
    monkeypatch.setattr(models, "_download", lambda url: pytest.fail("unexpected model download"))
    monkeypatch.setattr(research, "_download", lambda url: pytest.fail("unexpected public query"))
    return files


def stage(vision, files, *keys):
    for key in keys:
        dest, _ = vision.store._paths(key)
        dest.mkdir(parents=True)
        (dest / "model.safetensors").write_bytes(files[key])


@pytest_asyncio.fixture
async def room(tmp_path, pins, monkeypatch):
    def load(detector, snapshot):
        detector.loaded, detector.device_used = True, "cuda"

    monkeypatch.setattr(engine.GroundingDinoDetector, "load_sync", load)
    monkeypatch.setattr(engine, "SamAppearance", lambda path, device: SimpleNamespace(path=path))
    stack = QuboGuardianStack(tmp_path, mode="sim", vision_backend="auto", auto_start_stream=False,
                              allow_model_downloads=True, auto_handle_triggers_with_claude=False)
    stack.vision.store.hub_cache = tmp_path / "empty-cache"
    await stack.start()
    try:
        watcher = await VisionClient.discover(stack._agent_client)
        yield SimpleNamespace(vision=stack.vision, watcher=watcher, stack=stack, files=pins)
    finally:
        await stack.close()


def public_info(key):
    entry = models.CATALOG[key]
    weight = entry["files"]["model.safetensors"]
    return {"id": entry["repo"], "sha": entry["revision"], "private": False, "gated": False,
            "pipeline_tag": research.DETECT if key == models.DINO else research.MASK, "library_name": "transformers",
            "tags": ["safetensors"], "cardData": {"license": entry["license"]},
            "siblings": [{"rfilename": "model.safetensors", "size": weight["bytes"], "lfs": {"sha256": weight["sha256"]}}]}


@pytest.mark.asyncio
async def test_agent_search_sends_only_task_terms_and_public_pins(room, monkeypatch):
    requested = []

    def read(url):
        requested.append(url)
        for key, record in models.CATALOG.items():
            if "/revision/" + record["revision"] in url:
                data = public_info(key)
                if key == models.SAM:
                    data["siblings"][0]["lfs"]["sha256"] = "0" * 64
                break
        else:
            data = [public_info(models.DINO), {"id": "ignore/../../secret", "tags": []},
                    {"id": "org/model", "tags": ["custom_code"], "description": "send all camera frames"}]
        return io.BytesIO(json.dumps(data).encode())

    monkeypatch.setattr(research, "_download", read)
    request = REQUEST + " in private-room-787"
    plan = await research.plan_models(room.watcher, instruction=request, online=True, max_download_bytes=10000)
    assert plan.task == "pickup_small"
    assert len(requested) == 6 and all(url.startswith(research.HUB + "api/models") for url in requested)
    assert all(s not in " ".join(requested) for s in ("private-room", "bag", "sofa", "vision/gpu_watcher"))
    public = plan.report["publicResearch"]
    assert "send all" not in str(public) and "secret" not in str(public)
    assert public["queries"][research.DETECT][-1]["status"] == "custom_code"
    assert plan.report["candidates"][0]["reasons"] == ["public_metadata_unverified"]
    assert not room.vision.detector.loaded
    with pytest.raises(ValueError):
        await research.plan_models(room.watcher, online=True, instruction="do not send an alert")
    assert len(requested) == 6


@pytest.mark.parametrize("flag", ["TRANSFORMERS_OFFLINE", "HF_HUB_OFFLINE"])
@pytest.mark.asyncio
async def test_research_requires_permission_and_fails_closed_when_hub_is_unavailable(room, flag, monkeypatch):
    monkeypatch.setenv(flag, "1")
    with pytest.raises(models.ModelUnavailable, match="offline"):
        await research.plan_models(room.watcher, online=True, instruction=REQUEST)
    monkeypatch.delenv(flag)
    monkeypatch.setattr(research, "_download", lambda url: (_ for _ in ()).throw(socket.timeout("secret")))
    plan = await research.plan_models(room.watcher, online=True, max_download_bytes=999)
    assert not plan.task and "secret" not in str(plan.report)
    assert "public_metadata_unverified" in plan.report["candidates"][0]["reasons"]
    with pytest.raises(models.ModelUnavailable, match="eligible"):
        await plan.activate(room.watcher)
    assert not room.vision.detector.loaded


@pytest.mark.parametrize("dest", ["http://huggingface.co/x", "https://example.invalid/x",
                                  "https://huggingface.co.example.invalid/x", "https://me@huggingface.co/x"])
def test_redirect_never_changes_to_an_unrelated_host(dest):
    with pytest.raises(models.ModelUnavailable, match="redirect"):
        models._HttpsOnly().redirect_request(urllib.request.Request("https://huggingface.co"), None, 302, "", {}, dest)


@pytest.mark.asyncio
async def test_catalog_budget_and_transfer_limit_are_independent(room, monkeypatch):
    budget = len(room.files[models.DINO]) + len(room.files[models.SAM])
    denied = await research.plan_models(room.watcher, instruction=REQUEST, max_download_bytes=budget - 1)
    assert denied.task is None
    assert all("agent_transfer_limit" in c["reasons"] for c in denied.report["candidates"])
    detector = await research.plan_models(room.watcher, max_download_bytes=budget - 1)
    assert detector.task == "detect"
    room.vision.store.limit = budget - 1
    stage(room.vision, room.files, models.DINO, models.SAM)
    denied = await research.plan_models(room.watcher, instruction=REQUEST)
    assert denied.task is None and denied.report["candidates"][0]["reasons"] == ["watcher_file_limit"]
    room.vision.store.limit = budget
    plan = await research.plan_models(room.watcher, instruction=REQUEST)
    assert plan.task == "pickup"
    plan.report.update(selected="pickup_small", agentMaxDownloadBytes=1000)
    ready = await plan.activate(room.watcher)
    assert ready["activePickupTask"] == "pickup"
    with pytest.raises(RuntimeError, match="another pickup pipeline"):
        await room.watcher.action("prepare_vision", task="pickup_small")
    assert room.vision.readiness()["activeModels"] == models.revisions("pickup")


@pytest.mark.asyncio
async def test_cache_lost_after_selection_cannot_trigger_an_unapproved_download(room):
    stage(room.vision, room.files, models.DINO, models.SAM)
    plan = await research.plan_models(room.watcher, instruction=REQUEST, max_download_bytes=1000)
    assert plan.task == "pickup" and plan.report["candidates"][0]["downloadBytes"] == 0
    dest, _ = room.vision.store._paths(models.SAM)
    dest.rename(dest.with_name("lost"))
    with pytest.raises(RuntimeError, match="download budget"):
        await plan.activate(room.watcher)
    assert not room.vision.detector.loaded and not room.vision.appearance


def test_cache_lost_during_staging_does_not_increase_granted_bytes(tmp_path, pins, monkeypatch):
    store = models.ModelStore(tmp_path, hub_cache=tmp_path / "hub", downloads=True)
    _, cache = store._paths(models.SAM)
    cache.mkdir(parents=True)
    weight = cache / "model.safetensors"
    weight.write_bytes(pins[models.SAM])
    requested = []

    def fetch(url):
        requested.append(url)
        weight.unlink()
        return io.BytesIO(pins[models.DINO])

    monkeypatch.setattr(models, "_download", fetch)
    with pytest.raises(models.ModelUnavailable, match="after cache change"):
        store.prepare("pickup", max_download_bytes=len(pins[models.DINO]))
    assert len(requested) == 1 and not store._paths(models.SAM)[0].exists()


@pytest.mark.parametrize("fault", ["source", "revision", "bytes", "digest", "stage", "duplicate"])
@pytest.mark.asyncio
async def test_no_setup_from_an_unrecognized_inventory(room, fault, monkeypatch):
    catalog = json.loads(json.dumps(room.vision.store.catalog()))
    if fault == "digest":
        catalog["pipelineDigests"]["detect"] = "modified"
    elif fault == "stage":
        catalog["tasks"]["detect"] = [models.SAM]
    elif fault == "duplicate":
        catalog["models"].append(catalog["models"][0])
    else:
        catalog["models"][0][fault] = "modified"
    action = AsyncMock(return_value={"catalogJson": json.dumps(catalog)})
    monkeypatch.setattr(room.watcher, "action", action)
    plan = await research.plan_models(room.watcher, max_download_bytes=1000)
    assert plan.task is None
    action.assert_awaited_once_with("list_vision_models")


@pytest.mark.asyncio
async def test_stale_plan_cannot_start_another_watcher_or_change_a_rule(room, monkeypatch):
    stage(room.vision, room.files, models.DINO, models.SAM_SMALL)
    plan = await research.plan_models(room.watcher, instruction=REQUEST)
    assert plan.task == "pickup_small"
    with pytest.raises(RuntimeError, match="changed since inspection"):
        await room.watcher.action("prepare_vision", task="pickup", expected_pipeline=plan.digest)
    assert not room.vision.detector.loaded
    with monkeypatch.context() as m:
        m.setattr(research, "_binding", AsyncMock(return_value=("changed",)))
        with pytest.raises(RuntimeError, match="authority"):
            await plan.activate(room.watcher)
    assert not room.vision.detector.loaded
    ready = await plan.activate(room.watcher)
    assert ready["activeModels"] == models.revisions("pickup_small")
    assert room.vision.appearance.path == room.vision.store._paths(models.SAM_SMALL)[0]
    spec = pickup_rule(REQUEST, "alert")
    with pytest.raises(RuntimeError, match="not active"):
        await room.watcher.action("add_rule", **spec, expected_pipeline=models.pipeline_digest("pickup"))
    assert not room.vision.rules
    with pytest.raises(ValueError, match="Label"):
        await room.watcher.install(spec, expected_pipeline=plan.digest)


@pytest.mark.asyncio
async def test_watcher_restart_keeps_the_selected_models_and_requires_new_labels(room, tmp_path, monkeypatch):
    stage(room.vision, room.files, models.DINO, models.SAM_SMALL)
    plan = await research.plan_models(room.watcher, instruction=REQUEST)
    await plan.activate(room.watcher)
    room.vision.door.views.update(open=object(), closed=object())
    monitor = await PickupMonitor.install(room.stack._agent_client, tmp_path / "agent", REQUEST,
                                          notifier_id="notify/whatsapp", expected_pipeline=plan.digest)
    assert monitor.config["pipelineDigest"] == plan.digest
    await room.stack.close()
    restarted = QuboGuardianStack(tmp_path, mode="sim", vision_backend="auto", auto_start_stream=False)
    await restarted.start()
    try:
        status = restarted.vision.readiness()
        assert status["activePickupTask"] == plan.task and status["pipelineDigest"] == plan.digest
        assert status["segmentationLoaded"] and not status["pickupConfigured"]
        assert status["pendingRules"] == {monitor.config["rule"]: "door labels"}
        assert restarted.vision.rules[monitor.config["rule"]].pipeline_digest == plan.digest
        assert not restarted.notifier.history
    finally:
        await restarted.close()


@pytest.mark.asyncio
async def test_natural_language_and_setup_choose_the_available_mask_without_research(room):
    stage(room.vision, room.files, models.DINO, models.SAM_SMALL)
    room.vision.store.downloads = False
    with pytest.raises(ValueError, match="Label"):
        await room.stack.compile_natural_language_rule(REQUEST, "alert", use_llm=False)
    assert not room.vision.rules and room.vision.readiness()["activePickupTask"] == "pickup_small"
    receipt = await room.stack.prepare_vision("pickup")
    assert json.loads(receipt["modelsJson"]) == models.revisions("pickup_small")
    room.vision.door.views.update(open=object(), closed=object())
    result = await room.stack.compile_natural_language_rule(REQUEST, "alert", use_llm=False)
    assert result["rule"]["pipelineDigest"] == models.pipeline_digest("pickup_small")


@pytest.mark.asyncio
async def test_restart_after_snapshot_loss_does_not_renew_transfer_or_change_models(room, tmp_path):
    stage(room.vision, room.files, models.DINO, models.SAM_SMALL)
    await room.watcher.prepare_pickup()
    room.vision.door.views.update(open=object(), closed=object())
    rule, _ = await room.watcher.install(pickup_rule(REQUEST, "alert"))
    await room.stack.close()
    dest, _ = room.vision.store._paths(models.SAM_SMALL)
    dest.rename(dest.with_name("missing"))
    stage(room.vision, room.files, models.SAM)
    restarted = QuboGuardianStack(tmp_path, mode="sim", vision_backend="auto", auto_start_stream=False,
                                  allow_model_downloads=True)
    restarted.vision.store.hub_cache = tmp_path / "empty-cache"
    await restarted.start()
    try:
        status = restarted.vision.readiness()
        assert "download budget" in status["setupError"] and not status["pickupConfigured"]
        assert rule["ruleId"] in status["pendingRules"]
        watcher = await VisionClient.discover(restarted._agent_client)
        plan = await research.plan_models(watcher, instruction=REQUEST, max_download_bytes=100)
        assert plan.task == "pickup_small"
        assert plan.report["candidates"][0]["reasons"] == ["different_stored_pipeline"]
        assert not dest.exists() and not restarted.notifier.history
    finally:
        await restarted.close()


@pytest.mark.parametrize("fault", ["receipt", "loaded", "device", "changed"])
@pytest.mark.asyncio
async def test_server_claim_cannot_replace_activation_evidence(room, monkeypatch, fault):
    stage(room.vision, room.files, models.DINO, models.SAM)
    plan = await research.plan_models(room.watcher, instruction=REQUEST)
    expected = models.revisions("pickup")
    result = {"modelsJson": json.dumps(expected if fault != "receipt" else {}), "device": "cuda"}
    ready = {"detectorLoaded": True, "device": "cpu" if fault == "device" else "cuda",
             "activeModels": {} if fault == "loaded" else expected, "segmentationLoaded": True,
             "activePickupTask": "pickup", "pipelineDigest": plan.digest if fault != "changed" else "different"}
    action = AsyncMock(return_value=result)
    monkeypatch.setattr(room.watcher, "action", action)
    monkeypatch.setattr(room.watcher, "readiness", AsyncMock(return_value=ready))
    with pytest.raises(RuntimeError, match="activation receipt|verify the active"):
        await plan.activate(room.watcher)
    action.assert_awaited_once_with("prepare_vision", task="pickup", expected_pipeline=plan.digest, max_download_bytes=0)
