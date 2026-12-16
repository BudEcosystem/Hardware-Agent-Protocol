"""Run a recoverable, deterministic pickup agent over BHMS without a local model runtime."""
from __future__ import annotations

import json
import os
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from vision_client import VisionClient, pickup_rule

from bhms.bridges import AgentBridge, OperationJournal
from bhms.client import Client, EventDelivery, EventInbox
from bhms.protocol.canonical import digest
from bhms.protocol.errors import BhmsError
from bhms.transport.base import TransportError

TRIGGER = "vision.trigger_fired"
RULE_CHANGED = "vision.rule_changed"
EVENTS = [TRIGGER, RULE_CHANGED, "vision.evaluation_expired", "vision.observation_gap", "device.offline", "device.replaced"]
Report = Callable[[dict[str, Any], bytes | None], Awaitable[None]]


class PickupMonitor:
    """One already-commissioned rule and notification target. Reopen the same directory after restart."""

    def __init__(self, client: Client, directory: Path):
        self.client = client
        self.directory = Path(directory)
        self.config = json.loads((self.directory / "monitor.json").read_text())
        self.watcher = VisionClient(client, self.config["watcher"])
        self.inbox = EventInbox(self.directory / "events.sqlite", consumer=digest(self.config),
                                device_id=self.watcher.device_id, types=EVENTS)
        self.journal = OperationJournal(self.directory / "actions.sqlite")

    @classmethod
    async def install(cls, client: Client, directory: Path, instruction: str, *, notifier_id: str,
                      watcher_id: str | None = None, expected_pipeline: str | None = None,
                      expected_view_id: str | None = None) -> PickupMonitor:
        """Commission once. Require an explicit notification target and a fresh private directory."""
        directory = Path(directory)
        if directory.exists():
            raise FileExistsError("reopen the existing monitor or reconcile incomplete installation")
        spec = pickup_rule(instruction, "Alert me with the before and after frames")
        watcher = await VisionClient.discover(client, watcher_id)
        source = (await client.devices_describe(watcher.device_id)).description
        if source.device_id != watcher.device_id or not {TRIGGER, RULE_CHANGED}.issubset(source.events or {}):
            raise ValueError("select a watcher with trigger and rule change events")
        target = (await client.devices_describe(notifier_id)).description
        if (target.device_id != notifier_id or "bhms.notify.alert" not in target.capabilities
                or "send_alert" not in target.actions):
            raise ValueError("select a notifier with the send_alert action")
        # Capture the starting position before installation. Never silently replace an existing rule.
        existing = json.loads((await watcher.action("list_rules"))["rulesJson"])
        if any(rule["ruleId"] == spec["rule_id"] for rule in existing):
            raise ValueError("a rule with this ID is already installed")
        pin = await watcher.ensure_ready(spec["rule_type"], expected_pipeline=expected_pipeline)
        if expected_view_id is not None:
            ready = await watcher.readiness()
            if not expected_view_id or not ready["cameraFresh"] or ready.get("viewId") != expected_view_id:
                raise RuntimeError("Surveyed view is no longer current")
        cursor = None
        while True:
            page = await client.events_read(after=cursor, device_id=watcher.device_id, types=EVENTS)
            if page.gap or cursor == page.cursor and page.events:
                raise RuntimeError("cannot establish initial event position")
            cursor = page.cursor
            if not page.events:
                break
        directory.mkdir(mode=0o700)
        OperationJournal.create(directory / "actions.sqlite", client)
        rule, _ = await watcher.install(spec, create_only=True, expected_pipeline=pin, expected_view_id=expected_view_id)
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", rule.get("ruleDigest", "")):
            raise RuntimeError("watcher cannot identify the installed rule")
        config = {"watcher": watcher.device_id, "watcherDigest": source.digest,
                  "notifier": notifier_id, "notifierDigest": target.digest,
                  "rule": rule["ruleId"], "digest": rule["ruleDigest"], "prompts": rule["prompts"]}
        if pin:
            config["pipelineDigest"] = pin
        if expected_view_id:
            config["cameraViewId"] = expected_view_id
        with (directory / "monitor.json").open("x") as file:
            json.dump(config, file)
            file.flush()
            os.fsync(file.fileno())
        monitor = cls(client, directory)
        monitor.inbox.initialize(client, after=cursor)
        return monitor

    async def _verify_active(self) -> None:
        # A disabled or removed rule may never produce another trigger to check.
        source = (await self.client.devices_describe(self.watcher.device_id)).description
        if source.device_id != self.watcher.device_id or source.digest != self.config["watcherDigest"]:
            raise RuntimeError("watcher description changed")
        rules = json.loads((await self.watcher.action("list_rules"))["rulesJson"])
        matching = [r for r in rules if r["ruleId"] == self.config["rule"]]
        if (len(matching) != 1 or matching[0].get("enabled") is not True
                or matching[0].get("ruleDigest") != self.config["digest"]):
            raise RuntimeError("commissioned pickup rule is disabled, removed or changed")
        ready = await self.watcher.readiness()
        if (matching[0].get("pipelineDigest") != self.config.get("pipelineDigest")
                or ready.get("pipelineDigest") != self.config.get("pipelineDigest")):
            raise RuntimeError("commissioned model pipeline changed")
        view_id = self.config.get("cameraViewId")
        if view_id and (matching[0].get("cameraViewId") != view_id or ready.get("viewId") != view_id):
            raise RuntimeError("Commissioned camera view is unavailable or changed")
        if not ready["pickupConfigured"] or self.config["rule"] in ready.get("pendingRules", {}):
            raise RuntimeError("commissioned pickup rule requires model or calibration review")

    async def run(self, report: Report, *, follow: bool = True, limit: int | None = None) -> int:
        """Report each alert or coverage issue. Replays can call report again with the same key."""
        bridge = AgentBridge(self.client, operation_journal=self.journal)

        async def handle(delivery: EventDelivery) -> None:
            event = delivery.event
            key = delivery.operation_key("notify")
            info = {"type": event.type, "time": event.time, "redelivered": delivery.redelivered, "key": key}
            if event.type == "device.replaced":
                raise RuntimeError("watcher replaced, reconcile the original rule")
            if event.type == RULE_CHANGED:
                data = event.data or {}
                if not data.get("ruleId"):
                    raise RuntimeError("malformed rule change")
                if data["ruleId"] != self.config["rule"]:
                    return
                change = data.get("change")
                if change not in ("disabled", "enabled", "removed", "replaced"):
                    raise RuntimeError("unknown rule change")
                resumed = change == "enabled" and data.get("ruleDigest") == self.config["digest"]
                await report({**info, "change": change, "coverage": "verify_feed" if resumed else "interrupted"}, None)
                await self._verify_active()
                return
            if event.type != TRIGGER:
                if event.type == "vision.observation_gap":
                    info["reason"] = (event.data or {}).get("reason")
                await report({**info, "coverage": "interrupted"}, None)
                if info.get("reason") in ("watcher_restarted", "door_calibration_cleared",
                                          "door_calibration_changed", "camera_view_changed"):
                    await self._verify_active()
                return
            data = event.data
            if not data or not data.get("ruleId"):
                raise RuntimeError("malformed vision trigger")
            if data["ruleId"] != self.config["rule"]:
                return
            if (data.get("ruleDigest") != self.config["digest"] or data.get("actionMode") != "alert_agent"
                    or data.get("pipelineDigest") != self.config.get("pipelineDigest")
                    or data.get("ruleType") != "conditional_pickup" or not data.get("triggerId")):
                raise RuntimeError("trigger does not match the commissioned pickup rule")
            if data.get("manualTest") is True:
                await report({**info, "manualTest": True}, None)
                return
            if data.get("manualTest") is not False:
                raise RuntimeError("watcher did not distinguish a test from a detection")

            jpeg = None
            if data.get("snapshotDigest"):
                try:
                    jpeg = await self.watcher.snapshot(event)
                except (BhmsError, TransportError, TimeoutError, RuntimeError, ValueError):
                    # Expired or unverifiable media cannot erase the event. Never forward unchecked bytes.
                    pass
            target = self.config["notifier"]
            description = await bridge.description(target, refresh=True)
            if description["digest"] != self.config["notifierDigest"]:
                raise RuntimeError("notification target changed")
            obj, support = self.config["prompts"]
            # Only trusted, locally compiled terms enter the message. Its intent is stable
            # even if the picture expires between the first attempt and redelivery.
            message = (f"Estimated pickup at {event.time}. The watcher saw {obj} lifted from {support} "
                       "near a person while the door appeared closed.")
            result = await bridge.call("bhms_invoke", {
                "device_id": target, "action": "send_alert", "operation_key": key,
                "arguments": {"rule_id": self.config["rule"], "message": message, "severity": "warning"},
                "wait_ms": 15000,
            })
            op = result.data.get("operation") if result.data else None
            if result.is_error or not op or op["state"] != "completed":
                raise RuntimeError(f"alert outcome requires reconciliation for {key}")
            receipt = op["result"]
            await report({**info, "operationId": op["operationId"], "replayed": result.data["replayed"],
                          "alertId": receipt["alertId"], "channel": receipt["channel"], "status": receipt["status"],
                          "evidence": "verified_bytes" if jpeg else "unavailable"}, jpeg)

        try:
            return await self.inbox.consume(self.client, handle, follow=follow, limit=limit, on_start=self._verify_active)
        finally:
            await bridge.aclose()
