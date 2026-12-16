"""A BHMS-only client for Guardian watchers. No model runtime or camera adapter required."""

from __future__ import annotations

import asyncio
import base64
import copy
import binascii
import hashlib
import json
import re
import secrets
from typing import Any

from bhms.client import Client
from bhms.protocol.errors import BhmsError
from bhms.runtime.operations import intent_digest
from bhms.transport.base import TransportError


def mentions_pickup(text: str) -> bool:
    return bool(re.search(r"\b(?:pick(?:s|ed|ing)?\b.{0,40}\bup|lift(?:s|ed|ing)?|tak(?:e|es|en|ing))\b", text, re.I))


def pickup_prompts(text: str) -> list[str] | None:
    """Recognize the supported pickup sequence before applying single-object fallbacks."""
    text = " ".join(text.lower().split())
    if not mentions_pickup(text):
        return None
    if not re.search(r"\bdoor\b", text):
        return None
    objects = set(re.findall(r"\b(bag|backpack|handbag|laptop|package|box|phone|mug)\b", text))
    supports = set(re.findall(r"\b(sofa|couch|table|desk|chair|bed)\b", text))
    if len(objects) != 1 or len(supports) != 1:
        return None
    support = re.search(r"\b(?:on|off|from) (?:the |my |a )?(sofa|couch|table|desk|chair|bed)\b", text)
    closed = re.search(r"\b(?:door (?:is |stays |remains |was )?(?:closed|shut)|(?:closed|shut) door)\b", text)
    if not (support and closed) or re.search(r"(?:\b(?:no|not|never|open(?:s|ed|ing)?|unless|or|without)|n['’]t)\b", text):
        return None
    return [f"a {objects.pop()}", f"a {support[1]}"]


def pickup_rule(monitor_text: str, action_text: str) -> dict:
    monitor_text = monitor_text.strip()
    pickup = pickup_prompts(monitor_text)
    if not pickup:
        raise ValueError("Unsupported pickup condition. Specify one object on a support and a closed door.")
    slug = re.sub(r"[^a-z0-9]+", "_", monitor_text.lower()).strip("_")[:36]
    rule_id = f"nl_{slug}"
    # Long monitor descriptions often share the first 36 characters.
    rule_id += "_" + hashlib.sha256(monitor_text.encode()).hexdigest()[:12]
    return {
        "rule_id": rule_id, "description": monitor_text.strip()[:280],
        "rule_type": "conditional_pickup", "prompts": pickup,
        "min_confidence": 0.50, "min_consecutive_frames": 2, "cooldown_s": 25.0,
        "action_mode": "alert_agent", "agent_action": action_text.strip()[:950],
    }


class VisionClient:
    def __init__(self, client: Client, device_id: str):
        self.client = client
        self.device_id = device_id
        self.calls = 0

    @classmethod
    async def discover(cls, client: Client, device_id: str | None = None) -> VisionClient:
        """Resolve an unambiguous watcher and probe it before preparing or installing anything."""
        required = {"add_rule", "list_rules", "prepare_vision", "list_vision_models"}
        options = []
        async for dev in client.iter_devices(filter={"capability": "bhms.vision.trigger-engine"}):
            if device_id is not None and dev.device_id != device_id:
                continue
            if (dev.status in ("online", "unknown") and "bhms.vision.trigger-engine" in dev.capabilities
                    and required <= set(dev.actions) and "vision_readiness" in dev.properties):
                options.append(dev.device_id)
        if len(options) != 1:
            raise ValueError(f"Expected one accessible vision watcher, found {len(options)}. Select a device explicitly.")
        # A newly discovered service can be unknown until its first acquisition.
        # Require an actual response, even if the summary was already online.
        watcher = cls(client, options[0])
        await watcher.readiness()
        return watcher

    async def readiness(self) -> dict:
        self.calls += 1
        response = await self.client.properties_read(self.device_id, "vision_readiness", fresh=True)
        obs = response.observation
        if obs is None or obs.quality != "valid" or not isinstance(obs.value, str):
            raise RuntimeError("Missing or invalid watcher readiness")
        try:
            ready = json.loads(obs.value)
        except ValueError as exc:
            raise RuntimeError("Malformed watcher readiness") from exc
        if (not isinstance(ready, dict) or not isinstance(ready.get("backend"), str)
                or any(type(ready.get(k)) is not bool for k in ("detectorLoaded", "segmentationLoaded", "pickupConfigured"))):
            raise RuntimeError("Malformed watcher readiness")
        return ready

    async def action(self, action: str, *, operation_key: str | None = None, lease_id: str | None = None,
                     description_digest: str | None = None, **arguments: Any) -> dict:
        """Dispatch once. Verify a lost reply against the original journal and intent."""
        key = "vision-" + secrets.token_hex(16) if operation_key is None else operation_key
        original = self.client.server

        def identity(server):
            return (server.server_info.name, server.epoch, server.principal.id) if getattr(server, "principal", None) else None

        peer = identity(original)
        arguments = copy.deepcopy(arguments)
        digest = intent_digest("actions/invoke", {"deviceId": self.device_id, "action": action,
                                                   "arguments": arguments, "descriptionDigest": description_digest})
        self.calls += 1
        try:
            op = (await self.client.actions_invoke(self.device_id, action, arguments,
                                                   operation_key=key, wait_ms=1000, lease_id=lease_id,
                                                   description_digest=description_digest)).operation
        except (BhmsError, TransportError, TimeoutError) as exc:
            if isinstance(exc, BhmsError) and not exc.may_have_acted:
                raise
            try:
                self.calls += 1
                op = await self.client.operations_lookup(key, request_digest=digest, original=original)
            except (BhmsError, TransportError, TimeoutError) as lookup_error:
                raise RuntimeError(f"{action} outcome unknown for {key}. Reconcile before retrying.") from lookup_error
        if op is None:
            raise RuntimeError(f"{action} outcome unknown for {key}. Reconcile before retrying.")
        ident = op.operation_id
        try:
            async with asyncio.timeout(250):
                while True:
                    if (peer != identity(self.client.server) or getattr(op, "key_origin", None) != "client"
                            or op.operation_id != ident or op.operation_key != key or op.device_id != self.device_id
                            or (lease_id is not None and op.lease_id != lease_id)
                            or op.action != action or op.request_digest != digest or op.arguments != arguments):
                        raise RuntimeError(f"Operation evidence does not match {action} for {key}")
                    if op.state not in ("accepted", "dispatching", "running"):
                        break
                    self.calls += 1
                    op = (await self.client.operations_wait(ident, 2000)).operation
        except (BhmsError, TransportError, TimeoutError) as exc:
            raise RuntimeError(f"{action} outcome unknown for {ident}. Reconcile before retrying.") from exc
        if op.state == "unknown":
            raise RuntimeError(f"{action} outcome unknown for {ident}. Reconcile before retrying.")
        if op.state != "completed":
            message = op.error.message if op.error else op.state
            raise RuntimeError(f"{action} {op.state} ({ident}) {message}")
        return op.result

    async def prepare(self, task: str) -> dict:
        catalog = json.loads((await self.action("list_vision_models"))["catalogJson"])
        if task not in catalog["tasks"]:
            raise ValueError("unsupported vision task")
        pipeline = catalog["tasks"][task]
        entries = [m for m in catalog["models"] if m["id"] in pipeline]
        revisions = {m["id"]: m["revision"] for m in entries}
        if (not revisions or len(revisions) != len(entries) or len(revisions) != len(pipeline)
                or set(revisions) != set(pipeline)
                or not all(isinstance(v, str) and v.strip() for v in revisions.values())):
            raise RuntimeError("Incomplete or ambiguous model catalog")
        result = await self.action("prepare_vision", task=task)
        if json.loads(result["modelsJson"]) != revisions:
            raise RuntimeError("Activated models do not match the advertised pipeline")
        return result

    async def snapshot(self, event: Any) -> bytes:
        """Read an expiring annotated JPEG. Bind the bytes to the original event, including after replay."""
        if event.device_id != self.device_id or event.type != "vision.trigger_fired" or not isinstance(event.data, dict):
            raise ValueError("Expected a trigger event from this watcher")
        data = event.data
        digest = data.get("snapshotDigest")
        if (not isinstance(digest, str) or not re.fullmatch(r"sha256:[a-f0-9]{64}", digest)
                or not all(isinstance(data.get(k), str) and data[k] for k in ("triggerId", "ruleId"))):
            raise ValueError("Event has no verifiable snapshot")
        ref = await self.action("get_trigger_snapshot", trigger_id=data["triggerId"])
        size = ref.get("byteLength")
        if (ref.get("triggerId") != data["triggerId"] or ref.get("ruleId") != data["ruleId"]
                or ref.get("digest") != digest or ref.get("mediaType") != "image/jpeg"
                or not isinstance(ref.get("blobId"), str) or not ref["blobId"]
                or type(size) is not int or not 0 < size <= 8 * 1024 * 1024):
            raise RuntimeError("Trigger snapshot reference does not match the event or exceeds the size limit")
        self.calls += 1
        reply = await self.client.blobs_read(ref["blobId"], length=size)
        blob = reply.blob
        if (blob.blob_id != ref["blobId"] or blob.byte_length != size or blob.media_type != "image/jpeg"
                or blob.digest != digest or len(reply.data_base64) != 4 * ((size + 2) // 3)):
            raise RuntimeError("Trigger snapshot descriptor mismatch")
        try:
            raw = base64.b64decode(reply.data_base64, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise RuntimeError("Invalid trigger snapshot encoding") from exc
        if (len(raw) != size or "sha256:" + hashlib.sha256(raw).hexdigest() != digest
                or not raw.startswith(b"\xff\xd8") or not raw.endswith(b"\xff\xd9")):
            raise RuntimeError("Invalid trigger snapshot content")
        return raw

    async def prepare_pickup(self) -> dict:
        """Select a compatible reviewed pair, honoring the watcher's offline and file limits."""
        from vision_models import DEFAULT_LIMIT
        from vision_research import plan_for_task

        plan = await plan_for_task(self, pickup=True, max_download_bytes=DEFAULT_LIMIT)
        return await plan.activate(self)

    async def ensure_ready(self, kind: str, *, expected_pipeline: str | None = None) -> str | None:
        """Prepare missing models and check operator calibration before committing an installation."""
        if kind in ("conditional_pickup", "open_vocab_detect", "anomaly_watch"):
            ready = await self.readiness()
            if kind == "conditional_pickup":
                if expected_pipeline is not None and (not expected_pipeline or ready.get("pipelineDigest") != expected_pipeline):
                    raise RuntimeError("The selected pickup pipeline is not active")
                if expected_pipeline is None and ready.get("backend") != "fast_cv" and not ready["segmentationLoaded"]:
                    ready = await self.prepare_pickup()
                if ready["backend"] != "fast_cv" and (not ready["detectorLoaded"] or not ready["segmentationLoaded"]):
                    raise RuntimeError("The watcher has no active pickup models after setup")
                if not ready["pickupConfigured"]:
                    raise ValueError("Pickup models ready. Label a closed and an open door view at the same camera "
                                     "position with record_door_reference before installing this rule.")
                if ready["backend"] != "fast_cv":
                    from vision_models import PICKUP_MODELS, pipeline_digest, revisions

                    selected, pin = ready.get("activePickupTask"), ready.get("pipelineDigest")
                    if (selected not in PICKUP_MODELS or pin != pipeline_digest(selected)
                            or ready.get("activeModels") != revisions(selected)):
                        raise RuntimeError("Cannot identify the active pickup pipeline")
                    return pin
            elif not ready["detectorLoaded"]:
                await self.prepare("detect")
                if not (await self.readiness())["detectorLoaded"]:
                    raise RuntimeError("The watcher has no active detector after setup")

    async def install(self, spec: dict, *, create_only: bool = False, expected_pipeline: str | None = None,
                      expected_view_id: str | None = None) -> tuple[dict, list[dict]]:
        """Prepare dependencies, submit the rule, then read the active configuration back."""
        kind = spec["rule_type"]
        pin = await self.ensure_ready(kind, expected_pipeline=expected_pipeline)
        options = {"expected_pipeline": pin} if pin else {}
        if expected_view_id is not None:
            if kind != "conditional_pickup" or not expected_view_id:
                raise ValueError("Expected a non-empty surveyed view for a pickup rule")
            options["expected_view_id"] = expected_view_id
        result = await self.action("add_rule", **spec, **options, **({"create_only": True} if create_only else {}))
        listing = await self.action("list_rules")
        rules = json.loads(listing["rulesJson"])
        found = [r for r in rules if r["ruleId"] == spec["rule_id"]]
        expected = {re.sub(r"_([a-z])", lambda m: m[1].upper(), key): value for key, value in spec.items()}
        if (result["ruleId"] != spec["rule_id"] or result["ruleType"] != kind or len(found) != 1
                or result.get("ruleDigest") != found[0].get("ruleDigest")
                or pin != found[0].get("pipelineDigest") or expected_view_id != found[0].get("cameraViewId")
                or found[0].get("enabled") is not True or any(found[0].get(k) != v for k, v in expected.items())):
            raise RuntimeError("Cannot verify the requested rule in the watcher's active configuration")
        return found[0], rules
