"""Notification delivery is tested with an in-process server and entirely simulated HTTP."""
import asyncio
import json
import threading
import time
import urllib.request
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from notifier import AlertNotifierServer

from bhms.client import Client
from bhms.testing.memory import connect_in_process

pytestmark = pytest.mark.asyncio
SETUPS = {
    "webhook": {"ALERT_WEBHOOK_URL": "https://example.invalid/test"},
    "twilio_whatsapp": {"TWILIO_ACCOUNT_SID": "fake", "TWILIO_AUTH_TOKEN": "fake", "TWILIO_WHATSAPP_TO": "dummy"},
    "whatsapp_cloud_api": {"WHATSAPP_ACCESS_TOKEN": "fake", "WHATSAPP_PHONE_NUMBER_ID": "dummy", "WHATSAPP_TO_NUMBER": "dummy"},
}
ARGS = {"message": "Estimated pickup", "rule_id": "test", "snapshot_path": "/private/snapshot.jpg"}


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    for setup in SETUPS.values():
        for name in setup:
            monkeypatch.delenv(name, raising=False)

    def unexpected(*args, **kwargs):
        raise AssertionError("unexpected provider request")

    monkeypatch.setattr(urllib.request, "urlopen", unexpected)


async def invoke(notifier, key):
    async with await Client.from_transport(await connect_in_process(notifier.server.rpc), strict=True) as client:
        op = await client.actions_invoke("whatsapp", "send_alert", ARGS, operation_key=key, wait_ms=5000)
        assert op.operation.state == "completed", op
        return op


@pytest.mark.parametrize("channel", list(SETUPS))
async def test_delivery_is_off_loop_and_persisted_before_sending(tmp_path, monkeypatch, channel):
    for key, value in SETUPS[channel].items():
        monkeypatch.setenv(key, value)
    calls = []
    loop_thread = threading.get_ident()

    def accept(req, timeout):
        assert threading.get_ident() != loop_thread
        assert timeout == 10 and req.get_method() == "POST" and b"/private/" not in req.data
        [receipt] = tmp_path.glob("wa-*.json")
        pending = json.loads(receipt.read_text())
        assert pending["channel"] == channel and pending["status"] == "external_outcome_unknown"
        assert not receipt.stat().st_mode & 0o077
        calls.append(pending["alertId"])
        return nullcontext(SimpleNamespace(status=202))

    monkeypatch.setattr(urllib.request, "urlopen", accept)
    notifier = AlertNotifierServer(tmp_path, min_interval_s=60)
    async with notifier.server:
        result = (await invoke(notifier, "once")).operation.result
        assert result["channel"] == channel and result["status"] == "HTTP 202", result
        assert calls == [result["alertId"]]
        assert notifier.history[0]["snapshotPath"] == ARGS["snapshot_path"]
    restarted = AlertNotifierServer(tmp_path, min_interval_s=60)
    async with restarted.server:
        replay = await invoke(restarted, "once")
        assert replay.replayed and replay.operation.result == result
        other = (await invoke(restarted, "other")).operation.result
        assert other["channel"] == "local_whatsapp_outbox" and other["status"] == "rate_limited"
        assert len(restarted.history) == 2 and calls == [result["alertId"]]


async def test_provider_timeout_records_uncertainty_without_blocking_or_repeat(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://example.invalid/secret-path")
    calls = []
    loop = asyncio.get_running_loop()
    active = asyncio.Event()
    unblock = threading.Event()

    def delay(*args, **kwargs):
        calls.append(1)
        loop.call_soon_threadsafe(active.set)
        assert unblock.wait(timeout=3)
        raise TimeoutError("secret-path")

    monkeypatch.setattr(urllib.request, "urlopen", delay)
    notifier = AlertNotifierServer(tmp_path)
    async with notifier.server:
        pending = asyncio.create_task(invoke(notifier, "timeout"))
        try:
            await asyncio.wait_for(active.wait(), 2)
            assert not pending.done()
        finally:
            unblock.set()
        result = (await pending).operation.result
        assert result["channel"] == "local_whatsapp_outbox"
        assert result["status"] == "external_outcome_unknown:TimeoutError"
        assert (await invoke(notifier, "timeout")).replayed
        assert calls == [1] and "secret-path" not in caplog.text


async def test_simulation_always_stays_local(tmp_path, monkeypatch):
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://example.invalid/test")
    notifier = AlertNotifierServer(tmp_path, local_only=True)
    async with notifier.server:
        result = (await invoke(notifier, "local")).operation.result
        assert result["status"] == "delivered_to_outbox"
        [saved] = tmp_path.glob("wa-*.json")
        assert json.loads(saved.read_text())["alertId"] == result["alertId"]


async def test_rate_limit_survives_more_than_one_page_of_receipts(tmp_path, monkeypatch):
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://example.invalid/test")
    calls = []

    def accept(*args, **kwargs):
        calls.append(1)
        return nullcontext(SimpleNamespace(status=202))

    monkeypatch.setattr(urllib.request, "urlopen", accept)
    start = time.time() - 10
    for index in range(55):
        stamp = start + index / 10
        alert_id = f"wa-{int(stamp * 1000)}-{index}"
        record = {"timestamp": stamp, "alertId": alert_id, "ruleId": ARGS["rule_id"],
                  "status": "rate_limited" if index else "external_outcome_unknown"}
        (tmp_path / f"{alert_id}.json").write_text(json.dumps(record))
    notifier = AlertNotifierServer(tmp_path, min_interval_s=60)
    assert len(notifier.history) == 50
    async with notifier.server:
        result = (await invoke(notifier, "recent")).operation.result
        assert not calls and result["status"] == "rate_limited"
