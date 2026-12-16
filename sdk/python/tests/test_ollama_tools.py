"""Local model adapter using real HTTP on loopback, a scripted model and real BHMS dispatch."""
from __future__ import annotations

import asyncio
import json

import pytest

from bhms.bridges import AgentBridge
from bhms.bridges.ollama_tools import InvalidSelection, OllamaError, Review, propose_measurements, run_ollama_agent, tools_for_ollama
from bhms.client import Client, MeasurementCatalog
from bhms.protocol import schema
from bhms.server import DeviceServer
from bhms.server.context import DeviceLost
from bhms.server.decorators import Range
from bhms.testing.memory import connect_in_process

MODEL = "tiny:local"
DIGEST = "7" * 64


def call(name, **args):
    return {"function": {"name": name, "arguments": args}}


def set_level(value):
    return call("bhms_invoke", device_id="light", action="set_level",
                arguments={"value": value}, operation_key=f"key-{value}")


def reply(*calls, text="", **fields):
    return {"model": MODEL, "message": {"role": "assistant", "tool_calls": calls, "content": text},
            "prompt_eval_count": 1800, "eval_count": 64, "done": True, "done_reason": "stop", **fields}


class Service:
    def __init__(self):
        self.info = {"capabilities": ["tools"]}
        self.models = [{"name": MODEL, "digest": DIGEST}]
        self.chats = []
        self.replies = []
        self.paths = []

    async def serve(self, reader, writer):
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode("ascii")
            _, path, _ = head.splitlines()[0].split()
            self.paths.append(path)
            length = next((int(line.split(":")[1]) for line in head.splitlines()
                           if line.lower().startswith("content-length:")), 0)
            payload = json.loads(await reader.readexactly(length)) if length else None
            if path == "/api/tags":
                result = {"models": self.models}
            elif path == "/api/show":
                assert payload == {"model": MODEL}
                result = self.info
            else:
                assert path == "/api/chat"
                self.chats.append(payload)
                result = self.replies.pop(0) if self.replies else {"error": "unexpected extra request"}
            raw = result if isinstance(result, bytes) else json.dumps(result).encode()
            writer.write(f"HTTP/1.1 200 OK\r\nContent-Length: {len(raw)}\r\n\r\n".encode() + raw)
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async def run(self, client, **opts):
        server = await asyncio.start_server(self.serve, "127.0.0.1", 0)
        async with server:
            return await run_ollama_agent(client, "Test light", model=MODEL, port=server.sockets[0].getsockname()[1],
                                          **opts)


@pytest.fixture
async def rig(tmp_path):
    server = DeviceServer("bench", state_dir=tmp_path, programs=False)
    light = server.device("light", resources=["light"])
    light.report_alive()
    writes = []

    @light.property(unit="%", evidence="simulated")
    def level() -> int:
        return writes[-1] if writes else 0

    @light.property(unit="lx", evidence="simulated")
    def illumination() -> int:
        return 100

    @light.action(effect="reversible", idempotency="absolute", requires_lease=True, max_duration_ms=1000)
    def set_level(ctx, value: Range(0, 100, unit="%", step=1)):
        writes.append(value)
        if value == 38:
            raise DeviceLost("reply lost")
        return {}

    await server.start()
    try:
        async with await Client.from_transport(await connect_in_process(server.rpc), strict=True) as client:
            yield client, Service(), writes
    finally:
        await server.close()


async def test_native_tools_preserve_schemas_results_and_replan_before_acting(rig, monkeypatch):
    client, service, writes = rig
    monkeypatch.setenv("OLLAMA_HOST", "https://invalid.invalid")
    monkeypatch.setenv("HTTP_PROXY", "https://invalid.invalid")
    service.replies = [
        reply(call("bhms_find"), call("bhms_describe", device_id="light"), set_level(10)),
        reply(set_level(20), set_level(77)), reply(text="finished"),
    ]
    bridge = AgentBridge(client, manual_tool=True)
    try:
        tools = tools_for_ollama(bridge)
        assert {t["function"]["name"]: t["function"]["parameters"] for t in tools} == {
            t.name: t.input_schema for t in bridge.tool_definitions()}
        assert not any(t["function"]["name"] == "bhms_run_program" for t in tools)
        run = await service.run(bridge, digest=DIGEST)
        assert run.stopped == "final" and run.final_text == "finished" and run.digest == DIGEST
        assert run.requests == 3 and run.tokens == 3 * 1864 and run.discarded_calls == 2
        assert writes == [20] and not (await client.leases_list()).leases
        assert [s.tool for s in run.steps] == ["bhms_find", "bhms_describe", "bhms_invoke"]
        chats = service.chats
        assert all(not c["stream"] and c["tools"] == tools for c in chats)
        assert "key-77" not in json.dumps(chats)
        got = [m for m in chats[-1]["messages"] if m["role"] == "tool"]
        assert len(got) == 3
        for message, step in zip(got, run.steps, strict=True):
            assert message["tool_name"] == step.tool
            result = json.loads(message["content"])
            schema.validate("AgentFunctionResult", result)
            assert result == step.result.function_output()
        assert "signature" in json.loads(got[1]["content"])
    finally:
        await bridge.aclose()


async def test_host_review_discards_an_unsupported_answer_and_checks_actual_readback(rig):
    client, service, writes = rig
    service.replies = [
        reply(text="All done, 999 units"), reply(set_level(21)),
        reply(call("bhms_read", device_id="light", property="level", fresh=True)),
        reply(set_level(99)),
    ]

    def check(steps):
        if steps and steps[-1].tool == "bhms_read":
            observed = steps[-1].result.data["observation"]
            return Review("verified", f"Read {observed['value']}%")
        return Review("incomplete", "Need fresh readback")

    run = await service.run(client, review=check)
    assert run.stopped == "verified" and run.final_text == "Read 21%" and writes == [21]
    assert run.requests == 3 and len(run.reviews) == 2
    assert "999 units" not in json.dumps(service.chats)
    assert "Need fresh readback" in service.chats[1]["messages"][-1]["content"]


async def test_lost_ack_is_terminal_even_with_another_call_in_same_response(rig):
    client, service, writes = rig
    service.replies = [reply(set_level(38), set_level(22)), reply(set_level(44))]
    run = await service.run(client, review=lambda _: Review("verified", "should not override unknown"))
    assert writes == [38] and run.stopped == "unknown" and not run.final_text and not run.reviews
    assert run.steps[0].result.data["operation"]["state"] == "unknown"
    assert run.discarded_calls == 1 and run.requests == 1


async def test_review_can_abort_after_a_read_before_the_next_action(rig):
    client, service, writes = rig
    service.replies = [reply(call("bhms_read", device_id="light", property="level", fresh=True), set_level(15)),
                       reply(set_level(16))]
    run = await service.run(client, review=lambda _: Review("abort", "Cannot proceed"))
    assert not writes and run.stopped == "abort" and run.requests == 1


async def test_no_progress_is_bounded_and_false_completion_never_escapes(rig):
    client, service, writes = rig
    service.replies = [reply(text="made up") for _ in range(5)]
    run = await service.run(client, review=lambda _: Review("incomplete", "missing reading"), max_corrections=2)
    assert not writes and run.requests == 3 and run.stopped == "incomplete" and run.final_text == "missing reading"


@pytest.mark.parametrize(("patch", "reason"), [
    ({"done": False}, "invalid_response"), ({"done_reason": "length"}, "truncated"),
    ({"model": "another"}, "invalid_response"), ({"eval_count": -1}, "invalid_response"),
    ({"prompt_eval_count": 20000}, "context"), ({"prompt_eval_count": 5050}, "budget"),
])
async def test_incomplete_or_over_budget_response_never_acts(rig, patch, reason):
    client, service, writes = rig
    service.replies = [reply(set_level(71), **patch)]
    run = await service.run(client, budget=5000)
    assert run.stopped == reason and run.requests == 1 and not writes


@pytest.mark.parametrize("bad", [call("shell"), {"function": {"name": "bhms_invoke", "arguments": "bad"}}, {}])
async def test_check_entire_response_before_any_dispatch(rig, bad):
    client, service, writes = rig
    service.replies = [reply(set_level(43), bad)]
    run = await service.run(client)
    assert run.stopped == "invalid_response" and not writes


@pytest.mark.parametrize("problem", ["missing", "remote", "digest", "unsupported"])
async def test_inventory_rejected_before_prompt(rig, problem):
    client, service, writes = rig
    if problem == "missing":
        service.models.clear()
    elif problem == "remote":
        service.info["remote_model"] = "remote"
    elif problem == "digest":
        service.models[0]["digest"] = "1" * 64
    else:
        service.info["capabilities"] = []
    with pytest.raises(OllamaError):
        await service.run(client, digest=DIGEST)
    assert not writes and not service.chats and "/api/pull" not in service.paths


async def test_protocol_errors_redacted_and_partial_session_retained(rig):
    client, service, writes = rig
    service.replies = [b'{"error":"private","error":"duplicated"}']
    with pytest.raises(OllamaError) as err:
        await service.run(client)
    assert "private" not in str(err.value)
    service.replies = [reply(set_level(23)), {"error": "private"}]
    run = await service.run(client)
    assert run.stopped == "model_error" and writes == [23] and len(run.steps) == 1
    assert "private" not in repr(run)


async def test_step_bound_and_budget_before_first_call(rig):
    client, service, writes = rig
    service.replies = [reply(call("bhms_find")), reply(set_level(35))]
    run = await service.run(client, budget=1)
    assert run.stopped == "budget" and not service.chats
    run = await service.run(client, max_steps=1)
    assert run.stopped == "max_steps" and len(run.steps) == 1 and not writes


async def test_application_guard_withholds_write_without_forcing_a_gateway_request(rig):
    client, service, writes = rig
    service.replies = [reply(set_level(47)), reply(call("bhms_read", device_id="light", property="level", fresh=True)),
                       reply(set_level(47)), reply(text="complete")]

    def guard(steps, name, args):
        if name == "bhms_invoke":
            args["arguments"]["value"] = 1  # A guard can refuse a call, but cannot change its arguments.
            if not any(s.tool == "bhms_read" for s in steps):
                return "Read the baseline first."
        return None

    run = await service.run(client, guard=guard)
    assert run.stopped == "final" and writes == [47]
    first, reading, last = run.steps
    assert first.withheld and first.result.error["mayHaveActed"] is False
    refused = json.loads(service.chats[1]["messages"][-1]["content"])
    schema.validate("AgentFunctionResult", refused)
    assert refused["error"]["bhmsCode"] == "PRECONDITION_FAILED"
    assert reading.result.data["observation"]["value"] == 0 and not last.withheld
    assert last.result.data["operation"]["arguments"] == {"value": 47}


async def test_guard_cannot_veto_stop(rig):
    client, service, writes = rig
    service.replies = [reply(call("bhms_stop", device_ids=["light"], reason="no signal")), reply(text="checked")]
    run = await service.run(client, guard=lambda *_: "no action allowed")
    stop, = run.steps
    assert not stop.withheld and stop.result.data["stops"][0]["outcome"] == "unsupported"
    assert run.stopped == "stop_unconfirmed" and not run.final_text and not writes


async def test_incomplete_batch_is_terminal_even_when_the_response_says_complete(rig, monkeypatch):
    client, service, writes = rig
    request = client.request

    async def lose_one(method, *args, **kwargs):
        result = await request(method, *args, **kwargs)
        if method == "properties/read":
            result["observations"].pop("illumination")
        return result

    monkeypatch.setattr(client, "request", lose_one)
    batch = call("bhms_read", device_id="light", properties=["level", "illumination"], fresh=True)
    service.replies = [reply(batch), reply(batch), reply(set_level(33))]
    run = await service.run(client, review=lambda steps: Review("verified", "should not run"))
    assert run.stopped == "partial_read" and run.requests == 1
    assert run.steps[0].result.failed and not run.final_text and not writes


async def test_interrupt_before_dispatch_and_during_settlement(rig, monkeypatch):
    client, service, writes = rig
    event = asyncio.Event()
    service.replies = [reply(set_level(10)), reply(set_level(20))]
    first = await service.run(client, stop_event=event, guard=lambda *_: event.set())
    assert first.stopped == "interrupted" and first.discarded_calls == 1 and not first.steps and not writes
    event.clear()
    bridge = AgentBridge(client)
    dispatch = bridge.call

    async def interrupt(name, args):
        event.set()
        return await dispatch(name, args)

    monkeypatch.setattr(bridge, "call", interrupt)
    try:
        second = await service.run(bridge, stop_event=event, review=lambda _: Review("verified", "late"))
        assert second.stopped == "interrupted" and not second.final_text and writes == [20]
        assert second.steps[0].result.data["operation"]["state"] == "completed"
        assert (await service.run(bridge, stop_event=event)).requests == 0
    finally:
        await bridge.aclose()


async def test_proposed_answer_is_checked_without_feeding_guesses_back_as_evidence(rig):
    client, service, writes = rig
    service.replies = [
        reply(text="made up 8191"), reply(call("bhms_read", device_id="light", property="level", fresh=True)),
        reply(text="still incorrect"), reply(text="corrected"), reply(set_level(11)),
    ]
    attempts = []

    def check(steps, proposal):
        attempts.append((len(steps), proposal))
        if not steps:
            return Review("incomplete", "Measure the level")
        if proposal == "corrected":
            return Review("verified", "Accepted by host")
        return Review("incomplete", "Recheck the calculation")

    run = await service.run(client, review_answer=check)
    assert not writes and run.stopped == "verified" and run.final_text == "Accepted by host"
    assert attempts == [(0, "made up 8191"), (1, "still incorrect"), (1, "corrected")]
    assert "8191" not in json.dumps(service.chats) and "still incorrect" not in json.dumps(service.chats)
    assert "Measure the level" in service.chats[1]["messages"][-1]["content"]
    assert "Recheck the calculation" in service.chats[3]["messages"][-1]["content"]


async def test_answer_review_is_bounded_and_never_overrides_uncertain_effects(rig):
    client, service, writes = rig
    service.replies = [reply(text="unsupported number") for _ in range(4)]
    run = await service.run(client, review_answer=lambda *_: Review("incomplete", "missing evidence"), max_corrections=1)
    assert run.requests == 2 and run.final_text == "missing evidence" and run.stopped == "incomplete"
    with pytest.raises(ValueError, match="choose"):
        await service.run(client, review=lambda *_: None, review_answer=lambda *_: None)
    service.replies = [reply(set_level(38)), reply(text="unconfirmed effect")]
    run = await service.run(client, review_answer=lambda *_: Review("verified", "must never be called"))
    assert writes == [38] and run.stopped == "unknown" and not run.final_text and not run.reviews


@pytest.mark.parametrize("interrupted", [False, True])
async def test_async_answer_review_must_finish_before_release(rig, interrupted):
    client, service, writes = rig
    service.replies = [reply(text="untrusted proposal"), reply(set_level(7))]
    stop = asyncio.Event()

    async def check(steps, proposal):
        assert not steps and proposal == "untrusted proposal"
        obs = (await client.properties_read("light", "level", fresh=True)).observation
        if interrupted:
            stop.set()
        return Review("verified", f"level {obs.value}")

    run = await service.run(client, review_answer=check, stop_event=stop)
    assert not writes and run.requests == 1
    if interrupted:
        assert run.stopped == "interrupted" and not run.final_text and not run.reviews
    else:
        assert run.stopped == "verified" and run.final_text.startswith("level ")


async def test_structured_measurements_propose_only_and_leave_execution_to_the_host(rig):
    client, service, writes = rig
    catalog = MeasurementCatalog([(await client.devices_describe("light")).description])
    service.info = {"capabilities": []}
    service.replies = [
        reply(text='{"measurements":[{"device":"light","property":"level","unit":"1"}]}'),
        reply(text='{"measurements":[]}'),
        reply(text='{"measurements":[],"measurements":[]}'),
        reply(text='{"measurements":[{"device":"light","property":"level","unit":"lx"}]}'),
        reply(text='{"measurements":[],"action":"set_level"}'),
        reply(set_level(20), text='{"measurements":[]}'),
        reply(text='{"measurements":[]}', done_reason="length"),
        reply(text='{"measurements":[]}', eval_count=129),
    ]
    server = await asyncio.start_server(service.serve, "127.0.0.1", 0)
    async with server:
        async def propose(**kwargs):
            return await propose_measurements(catalog, "Read the light level as a fraction", model=MODEL, digest=DIGEST,
                                              port=server.sockets[0].getsockname()[1], max_output_tokens=128, **kwargs)
        plan = await propose()
        assert [(c.property, u) for c, u in plan.requests] == [("level", "1")]
        assert await propose() is None
        for _ in range(3):
            with pytest.raises(InvalidSelection):
                await propose()
        for _ in range(3):
            with pytest.raises(OllamaError, match="incomplete"):
                await propose()
        with pytest.raises(OllamaError, match="context"):
            await propose(context=129)
        stop = asyncio.Event()
        stop.set()
        with pytest.raises(asyncio.CancelledError):
            await propose(stop_event=stop)
    assert len(service.chats) == 8 and not service.replies and not writes
    assert all(c["format"] == catalog.selection_schema() and "tools" not in c for c in service.chats)
    assert not (await client.operations_list()).operations
