"""BHMS v0.4 Multi-Channel Alert Notifier (WhatsApp Cloud API / Twilio / Webhook / Local Outbox).

Mounted as a BHMS DeviceServer (`whatsapp`, on Gateway as `notify/whatsapp`) so any BHMS
agent can dispatch text alerts. The local outbox keeps a snapshot reference and the
status of the provider request. A provider acknowledgement is not proof of receipt.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import secrets
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from bhms.runtime.authority import Policy
from bhms.server import DeviceServer, OneOf, Schema, Text

LOGGER = logging.getLogger("bhms.qubo_guardian.notifier")

WHATSAPP_MANUAL = """# Alert Notifier (WhatsApp / Webhook / Outbox) — BHMS Agent Manual

## overview
Dispatches concise, actionable alerts to the user via WhatsApp (Meta Cloud API or Twilio WhatsApp when credentials are configured in env vars), optional HTTP webhook (`ALERT_WEBHOOK_URL`), and a durable local outbox directory (`alerts/`).

## workflows
- Only call `send_alert` when you have verified a genuine event the user asked to be notified about (do NOT spam on false positives).
- Include a clear, specific `message`, accurate `severity` (`info` | `warning` | `critical`), `rule_id`, and optionally a local `snapshot_path`. The providers receive text only.
- Supply a stable operation key per alert. Inspect channel and status. A local outbox record alone does not establish remote delivery. Never repeat a request with an uncertain outcome.
"""


class AlertNotifierServer:
    """BHMS DeviceServer exposing ``whatsapp`` alert dispatch with real WhatsApp API + local outbox."""

    def __init__(
        self,
        outbox_dir: Path,
        *,
        policy: Policy | None = None,
        min_interval_s: float = 1.0,
        local_only: bool = False,
        on_alert: Any = None,
    ) -> None:
        self.outbox_dir = Path(outbox_dir)
        self.outbox_dir.mkdir(parents=True, exist_ok=True)
        self.min_interval_s = min_interval_s
        self.local_only = local_only
        self._on_alert = on_alert
        self.history: list[dict[str, Any]] = []
        self._last_sent_by_rule: dict[str, float] = {}
        self._load_existing_alerts()

        self.server = DeviceServer(
            "guardian-notifier-server",
            version="0.4.0",
            title="BHMS WhatsApp & Multi-Channel Alert Notifier",
            state_dir=self.outbox_dir / ".bhms",
            policy=policy,
        )
        self.device = self._build_device()

    @property
    def configured_channel(self) -> str:
        if self.local_only:
            return "local_whatsapp_outbox"
        if os.environ.get("WHATSAPP_ACCESS_TOKEN") and os.environ.get("WHATSAPP_PHONE_NUMBER_ID") and os.environ.get("WHATSAPP_TO_NUMBER"):
            return "whatsapp_cloud_api"
        if os.environ.get("TWILIO_ACCOUNT_SID") and os.environ.get("TWILIO_AUTH_TOKEN") and os.environ.get("TWILIO_WHATSAPP_TO"):
            return "twilio_whatsapp"
        if os.environ.get("ALERT_WEBHOOK_URL"):
            return "webhook"
        return "local_whatsapp_outbox"

    def _send_external(self, text: str, record: dict[str, Any]) -> tuple[str, str]:
        """Attempt configured external transport; always gracefully reports exact channel."""
        if self.local_only:
            return "local_whatsapp_outbox", "delivered_to_outbox"
        wa_tok = os.environ.get("WHATSAPP_ACCESS_TOKEN")
        wa_phone_id = os.environ.get("WHATSAPP_PHONE_NUMBER_ID")
        wa_to = os.environ.get("WHATSAPP_TO_NUMBER")
        if wa_tok and wa_phone_id and wa_to:
            url = f"https://graph.facebook.com/v20.0/{wa_phone_id}/messages"
            body = json.dumps({
                "messaging_product": "whatsapp",
                "to": wa_to,
                "type": "text",
                "text": {"body": text[:4096]},
            }).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=body,
                headers={"Authorization": f"Bearer {wa_tok}", "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                return "whatsapp_cloud_api", f"HTTP {resp.status}"

        tw_sid = os.environ.get("TWILIO_ACCOUNT_SID")
        tw_tok = os.environ.get("TWILIO_AUTH_TOKEN")
        tw_from = os.environ.get("TWILIO_WHATSAPP_FROM", "whatsapp:+14155238886")
        tw_to = os.environ.get("TWILIO_WHATSAPP_TO")
        if tw_sid and tw_tok and tw_to:
            url = f"https://api.twilio.com/2010-04-01/Accounts/{tw_sid}/Messages.json"
            form = urllib.parse.urlencode({"From": tw_from, "To": tw_to, "Body": text[:1600]}).encode("utf-8")
            auth = base64.b64encode(f"{tw_sid}:{tw_tok}".encode()).decode("ascii")
            req = urllib.request.Request(
                url,
                data=form,
                headers={"Authorization": f"Basic {auth}", "Content-Type": "application/x-www-form-urlencoded"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                return "twilio_whatsapp", f"HTTP {resp.status}"

        webhook = os.environ.get("ALERT_WEBHOOK_URL")
        if webhook:
            body = json.dumps({k: v for k, v in record.items() if k != "snapshotPath"}).encode("utf-8")
            req = urllib.request.Request(
                webhook, data=body, headers={"Content-Type": "application/json"}, method="POST"
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                return "webhook", f"HTTP {resp.status}"

        return "local_whatsapp_outbox", "delivered_to_outbox"

    def _save(self, record: dict[str, Any]) -> Path:
        # A crash between a provider accepting a message and our final write leaves an
        # explicit uncertain record. Never retry a pending provider call automatically.
        destination = self.outbox_dir / f"{record['alertId']}.json"
        with tempfile.NamedTemporaryFile(dir=self.outbox_dir, delete=False) as output:
            tmp = Path(output.name)
            try:
                output.write(json.dumps(record, indent=2).encode())
                output.flush()
                os.fsync(output.fileno())
                os.replace(tmp, destination)
            finally:
                tmp.unlink(missing_ok=True)
        fd = os.open(self.outbox_dir, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return destination

    def _build_device(self) -> Any:
        dev = self.server.device(
            "whatsapp",
            name="WhatsApp Guardian Alert Dispatcher",
            description="Sends verified room alerts via WhatsApp Cloud API / Twilio / Webhook + local outbox.",
            capabilities=["bhms.notify.whatsapp", "bhms.notify.alert"],
            resources=["whatsapp/outbound"],
        )
        dev.set_manual(WHATSAPP_MANUAL)
        dev.event(
            "notify.alert_dispatched",
            data=Schema({
                "type": "object", "additionalProperties": False,
                "required": ["alertId", "channel", "severity", "ruleId", "message"],
                "properties": {
                    "alertId": {"type": "string"},
                    "channel": {"type": "string"},
                    "status": {"type": "string"},
                    "severity": {"type": "string"},
                    "ruleId": {"type": "string"},
                    "message": {"type": "string"},
                },
            }),
            description="Emitted whenever a verified alert is dispatched.",
        )

        @dev.property(unit="1", evidence="reported", description="Total alerts dispatched in this session.")
        def alerts_sent() -> int:
            return len(self.history)

        @dev.property(evidence="reported", description="Active configured notification channel.")
        def active_channel() -> str:
            return self.configured_channel

        @dev.action(
            effect="irreversible", idempotency="relative", max_duration_ms=15_000,
            resources=["whatsapp/outbound"],
            description="Record an alert and attempt text delivery. Inspect channel and status. Snapshot paths stay local.",
            output=Schema({
                "type": "object", "additionalProperties": False,
                "required": ["alertId", "channel", "status", "outboxPath"],
                "properties": {
                    "alertId": {"type": "string"},
                    "channel": {"type": "string"},
                    "status": {"type": "string"},
                    "outboxPath": {"type": "string"},
                },
            }),
        )
        async def send_alert(
            ctx: Any,
            message: Text(min_length=1, max_length=2000),  # type: ignore[valid-type]
            severity: OneOf("info", "warning", "critical") = "warning",  # type: ignore[valid-type]
            rule_id: Text(min_length=1, max_length=80) = "general",  # type: ignore[valid-type]
            snapshot_path: Text(min_length=0, max_length=500) = "",  # type: ignore[valid-type]
        ) -> dict[str, Any]:
            now = time.time()
            alert_id = f"wa-{int(now * 1000)}-{secrets.token_hex(8)}"
            record = {
                "alertId": alert_id,
                "timestamp": now,
                "severity": severity,
                "ruleId": rule_id,
                "message": message,
                "snapshotPath": snapshot_path,
            }
            formatted = f"[Qubo Guardian | {severity.upper()} | {rule_id}]\n{message}"
            channel = self.configured_channel
            status = "delivered_to_outbox"
            if channel != "local_whatsapp_outbox":
                previous = self._last_sent_by_rule.get(rule_id)
                if previous is not None and now - previous < self.min_interval_s:
                    channel, status = "local_whatsapp_outbox", "rate_limited"
                else:
                    await asyncio.to_thread(self._save, {**record, "channel": channel, "status": "external_outcome_unknown"})
                    self._last_sent_by_rule[rule_id] = now
                    try:
                        channel, status = await asyncio.to_thread(self._send_external, formatted, record)
                    except Exception as exc:
                        LOGGER.warning("Alert provider outcome unknown (%s), saved locally", type(exc).__name__)
                        channel, status = "local_whatsapp_outbox", f"external_outcome_unknown:{type(exc).__name__}"

            record["channel"] = channel
            record["status"] = status
            out_file = await asyncio.to_thread(self._save, record)
            self.history.append(record)
            if self._on_alert is not None:
                try:
                    self._on_alert(record)
                except Exception:
                    pass
            dev.emit(
                "notify.alert_dispatched",
                severity="warning" if severity in ("warning", "critical") else "info",
                message=f"WhatsApp alert ({channel}): {message[:120]}",
                data={
                    "alertId": alert_id,
                    "channel": channel,
                    "status": status,
                    "severity": severity,
                    "ruleId": rule_id,
                    "message": message[:300],
                },
            )
            return {
                "alertId": alert_id,
                "channel": channel,
                "status": status,
                "outboxPath": str(out_file),
            }

        @dev.action(
            effect="none", idempotency="idempotent", max_duration_ms=2000,
            description="Return recent dispatched alert summaries.",
            output=Schema({
                "type": "object", "additionalProperties": False,
                "required": ["count", "alertsJson"],
                "properties": {
                    "count": {"type": "integer", "x-bhms-unit": "1"},
                    "alertsJson": {"type": "string"},
                },
            }),
        )
        async def list_alerts(ctx: Any) -> dict[str, Any]:
            return {"count": len(self.history), "alertsJson": json.dumps(self.history[-20:])}

        @dev.on_stop(evidence="reported", max_duration_ms=1000)
        async def on_stop(ctx: Any) -> None:
            return

        return dev

    def _load_existing_alerts(self) -> None:
        # Filenames carry the attempt time in milliseconds. A burst of suppressed
        # records can push the actual provider attempt beyond the UI history.
        cutoff = int((time.time() - self.min_interval_s) * 1000)
        for index, f in enumerate(sorted(self.outbox_dir.glob("wa-*.json"), reverse=True)):
            stamp = f.name.split("-", 2)[1]
            if index >= 50 and (not stamp.isdecimal() or int(stamp) < cutoff):
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("alertId"):
                    if index < 50:
                        self.history.append(data)
                    if (data.get("status") not in ("delivered_to_outbox", "rate_limited")
                            and isinstance(data.get("ruleId"), str) and isinstance(data.get("timestamp"), (int, float))):
                        key = data["ruleId"]
                        self._last_sent_by_rule[key] = max(self._last_sent_by_rule.get(key, 0), data["timestamp"])
            except (ValueError, OSError):
                LOGGER.warning("Unreadable alert record in local outbox")
        self.history.reverse()

    async def start(self) -> None:
        await self.server.start()

    async def close(self) -> None:
        await self.server.close()
