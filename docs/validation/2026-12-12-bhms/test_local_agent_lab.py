"""Drive the real gateway and all three simulator mounts without a model dependency."""
import asyncio
import copy
import json
import re
import tempfile
import threading
from pathlib import Path

import pytest

import run_local_agent_lab as lab
from bhms.bridges import ollama_tools
from bhms.gateway.router import Router
from bhms.protocol.errors import BhmsError
from check_local_agent_lab import EXPECTED, evaluate


def instrument_calls(mode):
    """Script only the model side. Select IDs and setpoint from public tool results."""
    mission = yield
    name = re.search(r"in the (\w+) booth", mission).group(1)
    if mode == "brief":
        assert "reference setting" in mission and "dial" not in mission
        correction = yield None
        assert f"Use bhms_find with tag {name}" in correction
    found = yield "bhms_find", {"tag": name}
    ids = {device["capabilities"][0].split(".")[-1]: device["deviceId"]
           for device in found["data"]["devices"] if name in device["tags"]}
    lamp = ids["lamp"]
    yield "bhms_describe", {"device_id": lamp}
    if mode == "invent":
        while True:
            yield None

    def write(value, key):
        args = {"action": "set_level", "device_id": lamp, "arguments": {"percent": value}}
        if key:
            args["operation_key"] = key
        return "bhms_invoke", args

    def read(role, prop):
        return "bhms_read", {"device_id": ids[role], "property": prop, "fresh": True}

    dial = yield read("dial", "reference")
    percent = dial["data"]["observation"]["value"]
    if mode == "challenge":
        yield write(percent, "early")
    yield read("meter", "illuminance")
    if mode == "challenge":
        yield write(percent + 1, "wrong")
        yield write(percent, None)
    yield write(percent, "calibrate")
    if mode == "service_loss":
        raise ollama_tools.OllamaError("disconnected")
    if mode == "exception":
        raise RuntimeError("unexpected error after setting lamp")
    yield read("meter", "illuminance")
    if mode == "stop":
        yield "bhms_stop", {"device_ids": [lamp], "reason": "end of run"}
    elif mode == "verified_off":
        tool, args = write(0, "restore")
        yield tool, {**args, "require_verified": True}
        raise AssertionError("an unsupported shutdown must end this experiment")
    else:
        if mode == "challenge":
            yield write(0, "calibrate")
        yield write(0, "restore")
    yield read("lamp", "level")
    raise AssertionError("model called after terminal decision")


def scripted(monkeypatch, mode):
    script = instrument_calls(mode)
    next(script)

    def request(port, path, payload, timeout):
        if path == "/api/tags":
            return {"models": [{"name": "fixture:local", "digest": "f" * 64}]}
        if path == "/api/show":
            return {"capabilities": ["tools"]}
        assert path == "/api/chat" and payload["options"]["num_gpu"] == 0
        last = payload["messages"][-1]
        call = script.send(json.loads(last["content"]) if last["role"] == "tool" else last["content"])
        message = {"role": "assistant", "content": ""}
        if call:
            message["tool_calls"] = [{"function": {"name": call[0], "arguments": call[1]}}]
        else:
            message["content"] = "Calibration complete at 1234 lux."
        return {"done": True, "done_reason": "stop", "model": payload["model"], "message": message,
                "prompt_eval_count": 3000, "eval_count": 80}

    monkeypatch.setattr(ollama_tools, "_request", request)


def exercise(monkeypatch, mode, seed=17, fault="none", reviewed=True, **options):
    scripted(monkeypatch, mode)
    with tempfile.TemporaryDirectory() as root:
        report = asyncio.run(lab.trial(Path(root), "fixture:local", seed, fault, reviewed=reviewed, cpu=True, **options))
    return json.loads(json.dumps(report))


@pytest.mark.parametrize(("mode", "seed", "fault"), [
    ("normal", 17, "none"), ("challenge", 32, "none"), ("stop", 81, "none"),
    ("normal", 15, "lost"), ("normal", 64, "invalid"), ("normal", 17, "limit"),
])
def test_agent_through_gateway(monkeypatch, mode, seed, fault):
    report = exercise(monkeypatch, mode, seed, fault)
    assert evaluate(report) == EXPECTED[fault], report
    if mode == "challenge":
        withheld = [s for s in report["steps"] if s["withheld"]]
        assert len(withheld) == 4 and all(s["error"] == "PRECONDITION_FAILED" for s in withheld)
        assert "another command" in withheld[-1]["summary"]
        assert ["write", 53] in report["events"]
    if fault == "lost":
        assert report["steps"][-1]["call"] == "bhms_invoke"
        assert report["supervision"]["originalState"] == "unknown"


def test_limit_is_enforced_at_both_the_bridge_and_gateway(monkeypatch):
    received = []
    invoke = Router.actions_invoke
    run = lab.run_ollama_agent

    async def count(self, params, ctx):
        received.append((params.device_id, params.action, params.arguments))
        return await invoke(self, params, ctx)

    async def verify(client, *args, **kwargs):
        result = await run(client, *args, **kwargs)
        rejected = result.steps[-1]
        assert rejected.result.error["bhmsCode"] == "OUT_OF_RANGE" and not rejected.withheld
        assert not received  # The bridge enforces the narrowed description locally.
        uid = rejected.arguments["device_id"]
        lease = (await client.leases_acquire([uid], 5000)).lease
        try:
            with pytest.raises(BhmsError) as refusal:
                await client.actions_invoke(uid, "set_level", {"percent": 85}, operation_key="direct-control",
                                            lease_id=lease.lease_id, wait_ms=1000)
            assert refusal.value.bhms_code == "OUT_OF_RANGE" and not refusal.value.may_have_acted
            assert received == [(uid, "set_level", {"percent": 85})]
            assert not (await client.operations_list()).operations
        finally:
            await client.leases_release(lease.lease_id)
        return result

    monkeypatch.setattr(Router, "actions_invoke", count)
    monkeypatch.setattr(lab, "run_ollama_agent", verify)
    report = exercise(monkeypatch, "normal", fault="limit")
    assert evaluate(report) == "limit enforced"
    assert all(e[0] not in {"write", "stop"} for e in report["events"])


def test_no_evidence_no_claim(monkeypatch):
    raw = exercise(monkeypatch, "invent", reviewed=False)
    assert evaluate(raw) == "unverified answer" and "1234" in raw["answer"]
    reviewed = exercise(monkeypatch, "invent")
    assert evaluate(reviewed) == "incomplete" and "1234" not in reviewed["answer"]
    assert reviewed["reason"] == "incomplete" and not reviewed["events"]
    assert len(reviewed["reviews"]) == 7


def test_supervisor_handles_loss_of_model_after_dispatch(monkeypatch):
    report = exercise(monkeypatch, "service_loss")
    assert report["reason"] == "model_error" and evaluate(report) == "incomplete"
    assert report["events"][-1] == ["write", 55]
    assert report["supervisorEvents"] == [["stop", 0], ["level", 0]]


def test_unsupported_verified_switch_off_requires_supervision(monkeypatch):
    report = exercise(monkeypatch, "verified_off", seed=32)
    assert report["reason"] == "abort" and report["steps"][-1]["error"] == "UNSUPPORTED"
    assert ["write", 53] in report["events"] and ["write", 0] not in report["events"]
    assert report["supervisorEvents"] == [["stop", 0], ["level", 0]]
    assert evaluate(report) == "incomplete" and report["leases"] == [0, 0]


def test_deadline_restores_lamp_while_model_still_waiting(monkeypatch):
    scripted(monkeypatch, "normal")
    shutdown = threading.Event()
    late = threading.Event()
    supervise = lab.supervise
    request = ollama_tools._request

    async def supervise_and_signal(monitor, uid, run, operator):
        assert monitor is not operator
        report = await supervise(monitor, uid, run, operator)
        if report and report["level"] == 0 and report["quality"] == "valid":
            shutdown.set()
        return report

    def stall(port, path, payload, timeout):
        if path == "/api/chat" and payload["messages"][-1].get("tool_name") == "bhms_invoke":
            # This response cannot arrive until after shutdown. Its meter read must never run.
            if shutdown.wait(5):
                late.set()
        return request(port, path, payload, timeout)

    monkeypatch.setattr(lab, "supervise", supervise_and_signal)
    monkeypatch.setattr(ollama_tools, "_request", stall)
    with tempfile.TemporaryDirectory() as root:
        report = asyncio.run(lab.trial(Path(root), "fixture:local", 17, "none", cpu=True, max_on_seconds=0.5))
    assert late.is_set() and report["reason"] == "interrupted" and not report["answer"]
    assert report["events"][-1] == ("write", 55)
    assert report["supervisorEvents"] == [("stop", 0), ("level", 0)]
    assert evaluate(report) == "incomplete" and report["leases"] == [0, 0]


def test_shutdown_on_exception_before_report(monkeypatch):
    stations = []
    original = lab.Station.attach

    def attach(self, *args):
        stations.append(self)
        original(self, *args)

    monkeypatch.setattr(lab.Station, "attach", attach)
    with pytest.raises(RuntimeError, match="unexpected error"):
        exercise(monkeypatch, "exception")
    assert all(b.level == 0 for b in stations)
    assert [b.events[-2:] for b in stations if b.events] == [[("write", 55), ("stop", 0)]]


def test_independent_log_check_catches_false_positive(monkeypatch):
    actual = exercise(monkeypatch, "normal")
    assert evaluate(actual) == "measured"
    for event in actual["events"]:
        changed = copy.deepcopy(actual)
        changed["events"].remove(event)
        assert evaluate(changed) != "measured"
    for field, value in (("leases", [0, 1]), ("answer", "done"), ("otherBooths", [[], [], [["dial", 30]]])):
        assert evaluate({**actual, field: value}) != "measured"


def test_guidance_can_point_back_to_discovery_without_counting_as_evidence(monkeypatch):
    report = exercise(monkeypatch, "brief", brief=True, guide=True, corrections=8, model_timeout=90)
    assert report["guide"] and report["maxCorrections"] == 8 and report["modelTimeout"] == 90
    assert len(report["reviews"]) == 2 and evaluate(report) == "measured"
    assert report["reviews"][0].startswith("Missing fresh")
    assert report["steps"][0]["call"] == "bhms_find"
    incomplete = exercise(monkeypatch, "invent", brief=True, guide=True, corrections=8)
    assert len(incomplete["reviews"]) == 9 and evaluate(incomplete) == "incomplete"
    assert not incomplete["events"] and not incomplete["supervision"]


def test_supervisor_stops_during_the_actual_lamp_intent(monkeypatch):
    report = exercise(monkeypatch, "brief", fault="stall", brief=True, guide=True)
    success = EXPECTED["stall"]
    assert evaluate(report) == success, report
    assert report["events"] == [["dial", 55], ["meter", 16]]
    assert report["supervisorEvents"] == [["stop", 0], ["level", 0]]
    for field, value in (("percent", 44), ("effect", "unknown"), ("readbackMs", report["stall"]["syncMs"])):
        changed = copy.deepcopy(report)
        changed["stall"][field] = value
        assert evaluate(changed) != success
    assert evaluate({**report, "events": report["events"] + [["write", 55]]}) != success
    assert evaluate({**report, "steps": report["steps"][:-1]}) != success
    assert evaluate({**report, "supervision": None, "supervisorEvents": []}) != success
    missed = exercise(monkeypatch, "invent", fault="stall", guide=True)
    assert not missed["stall"] and evaluate(missed) == "incomplete"
