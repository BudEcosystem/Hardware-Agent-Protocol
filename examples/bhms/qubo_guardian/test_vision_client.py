"""Guardian client checks with no model or camera dependencies."""
from __future__ import annotations

import base64
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from vision_client import VisionClient, pickup_rule

pytestmark = pytest.mark.asyncio


def connection(*candidates, quality="valid", value=None):
    async def devices(*, filter):
        assert filter == {"capability": "bhms.vision.trigger-engine"}
        for name, status in candidates:
            yield SimpleNamespace(device_id=name, status=status, capabilities=[filter["capability"]],
                                  actions=["add_rule", "list_rules", "list_vision_models", "prepare_vision"],
                                  properties=["vision_readiness"])

    ready = {"backend": "auto", "detectorLoaded": False, "segmentationLoaded": False, "pickupConfigured": False}
    obs = SimpleNamespace(quality=quality, value=json.dumps(ready) if value is None else value)
    return SimpleNamespace(iter_devices=devices, properties_read=AsyncMock(return_value=SimpleNamespace(observation=obs)),
                           actions_invoke=AsyncMock(), server=object())


async def test_discover_requires_unambiguous_watcher_and_a_live_read():
    client = connection(("a", "online"), ("b", "unknown"), ("c", "offline"))
    with pytest.raises(ValueError, match="found 2"):
        await VisionClient.discover(client)
    with pytest.raises(ValueError, match="found 0"):
        await VisionClient.discover(client, "c")
    client.properties_read.assert_not_awaited()
    watcher = await VisionClient.discover(client, "b")
    assert watcher.device_id == "b"
    client.properties_read.assert_awaited_once_with("b", "vision_readiness", fresh=True)
    client.actions_invoke.assert_not_awaited()


@pytest.mark.parametrize("quality,data", [("invalid", ""), ("stale", "{}"), ("valid", "{}"), ("valid", "oops")])
async def test_discovery_rejects_unusable_observations(quality, data):
    client = connection(("room", "unknown"), quality=quality, value=data)
    with pytest.raises(RuntimeError, match="readiness"):
        await VisionClient.discover(client)
    client.actions_invoke.assert_not_awaited()


@pytest.mark.parametrize("fault", ["missing", "other_intent", "changed_arguments", "changed_device", "wrong_origin",
                                   "changed_epoch", "unknown"])
async def test_lost_reply_cannot_verify_a_different_rule_or_cause_resubmission(fault):
    client = connection()
    client.actions_invoke.side_effect = TimeoutError("lost reply")
    client.server = SimpleNamespace(principal=SimpleNamespace(id="operator"), epoch="first",
                                    server_info=SimpleNamespace(name="room"))

    async def lookup(key, *, request_digest, original):
        assert original is client.server and key and request_digest
        if fault == "missing":
            return None
        if fault == "changed_epoch":
            client.server.epoch = "second"
        return SimpleNamespace(operation_id="id", operation_key=key,
            key_origin="server" if fault == "wrong_origin" else "client", request_digest=(
            "different" if fault == "other_intent" else request_digest),
            device_id="other" if fault == "changed_device" else "room", action="add_rule",
            arguments={"rule_id": "other" if fault == "changed_arguments" else "pickup"},
            state="unknown" if fault == "unknown" else "completed")

    client.operations_lookup = AsyncMock(side_effect=lookup)
    with pytest.raises(RuntimeError, match="unknown|does not match"):
        await VisionClient(client, "room").action("add_rule", rule_id="pickup")
    client.actions_invoke.assert_awaited_once()
    client.operations_lookup.assert_awaited_once()


async def test_installed_configuration_must_match_the_request():
    remote = VisionClient(connection(), "room")
    spec = pickup_rule("Lift a bag from the sofa when the door is closed", "alert")
    remote.readiness = AsyncMock(return_value={"backend": "fast_cv", "pickupConfigured": True})
    wrong = {"ruleId": spec["rule_id"], "ruleType": "conditional_pickup", "enabled": True,
             "prompts": ["a box", "a desk"]}
    remote.action = AsyncMock(side_effect=[wrong, {"rulesJson": json.dumps([wrong])}])
    with pytest.raises(RuntimeError, match="Cannot verify"):
        await remote.install(spec)
    assert [call.args[0] for call in remote.action.await_args_list] == ["add_rule", "list_rules"]


@pytest.mark.parametrize("fault", ["missing", "duplicate", "empty_revision", "wrong_revision"])
async def test_preparation_checks_the_catalog_and_completed_activation(fault):
    watcher = VisionClient(connection(), "room")
    entry = {"id": "detector", "revision": "revision1" if fault != "empty_revision" else ""}
    entries = [] if fault == "missing" else [entry] * (2 if fault == "duplicate" else 1)
    catalog = {"models": entries, "tasks": {"detect": ["detector"]}}
    watcher.action = AsyncMock(side_effect=[{"catalogJson": json.dumps(catalog)},
                                          {"modelsJson": json.dumps({"detector": "revision2"})}])
    with pytest.raises(RuntimeError, match="catalog|pipeline"):
        await watcher.prepare("detect")
    assert watcher.action.await_count == (2 if fault == "wrong_revision" else 1)


@pytest.mark.parametrize("fault", ["other_watcher", "no_digest", "wrong_rule", "too_large", "wrong_blob",
                                    "wrong_digest", "bad_base64", "altered_bytes"])
async def test_snapshot_must_match_trigger_and_descriptor(fault):
    client = connection()
    watcher = VisionClient(client, "room")
    raw = b"\xff\xd8pixels\xff\xd9"
    digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    event = SimpleNamespace(device_id="other" if fault == "other_watcher" else "room", type="vision.trigger_fired",
                            data={"triggerId": "id", "ruleId": "rule", "snapshotPath": "must-ignore",
                                  "snapshotDigest": "" if fault == "no_digest" else digest})
    ref = {"triggerId": "id", "ruleId": "other" if fault == "wrong_rule" else "rule", "digest": digest,
           "mediaType": "image/jpeg", "byteLength": 9_000_000 if fault == "too_large" else len(raw), "blobId": "b1"}
    watcher.action = AsyncMock(return_value=ref)
    blob = SimpleNamespace(blob_id="b2" if fault == "wrong_blob" else "b1", byte_length=len(raw),
                           media_type="image/jpeg", digest="other" if fault == "wrong_digest" else digest)
    encoded = base64.b64encode(raw.replace(b"pixels", b"edited") if fault == "altered_bytes" else raw).decode()
    reply = SimpleNamespace(blob=blob, data_base64="!" * len(encoded) if fault == "bad_base64" else encoded)
    client.blobs_read = AsyncMock(return_value=reply)
    with pytest.raises((ValueError, RuntimeError), match="event|snapshot"):
        await watcher.snapshot(event)
    if fault in ("other_watcher", "no_digest"):
        watcher.action.assert_not_awaited()
    if fault in ("other_watcher", "no_digest", "wrong_rule", "too_large"):
        client.blobs_read.assert_not_awaited()
