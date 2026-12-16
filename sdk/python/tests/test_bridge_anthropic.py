"""Tests for the Anthropic Messages API BHMS bridge (no network calls)."""

from __future__ import annotations

import base64
import copy
import json
import logging
from pathlib import Path
from typing import Any

import pytest

from bhms.bridges import AgentBridge, tool_definitions
from bhms.bridges.anthropic_tools import (
    DEFAULT_MODEL,
    MIN_OUTPUT_TOKENS,
    SYSTEM_PROMPT,
    load_anthropic_api_key,
    run_anthropic_agent,
    tools_for_anthropic,
)
from bhms.client.client import Client
from bhms.protocol import schema
from bhms.server.decorators import Schema
from bhms.server.server import DeviceServer
from bhms.testing.conformance_device import build
from bhms.testing.memory import connect_in_process

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


class FakeAnthropic:
    """Scripted stand-in for ``anthropic.AsyncAnthropic`` capturing every request."""

    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.queue = copy.deepcopy(responses)
        self.requests: list[dict[str, Any]] = []
        outer = self

        class Messages:
            async def create(self, **kw: Any) -> dict[str, Any]:
                outer.requests.append(copy.deepcopy(kw))
                assert outer.queue, "unexpected extra messages.create request"
                return outer.queue.pop(0)

        self.messages = Messages()


@pytest.fixture
async def rig(tmp_path: Path):
    srv, sim = build(state_dir=str(tmp_path))
    await srv.start()
    client = await Client.from_transport(await connect_in_process(srv.rpc), strict=True)
    yield srv, sim, client
    await client.close()
    await srv.close()


def test_anthropic_tool_shapes_match_bridge_definitions():
    tools = tools_for_anthropic()
    refs = tool_definitions()
    assert [t["name"] for t in tools] == [r.name for r in refs]
    assert len(tools) == 8
    for tool, ref in zip(tools, refs, strict=True):
        assert set(tool) == {"name", "description", "input_schema"}
        assert tool["name"] == ref.name
        assert tool["description"] == ref.description
        assert tool["input_schema"] == ref.input_schema
        assert tool["input_schema"]["type"] == "object"
        assert "oneOf" not in tool["input_schema"] and "anyOf" not in tool["input_schema"]


async def test_anthropic_tools_include_opt_in_lease_and_stream_tools(rig):
    srv, sim, client = rig
    base_names = [t["name"] for t in tools_for_anthropic(client)]
    assert "bhms_lease" not in base_names and "bhms_capture_frame" not in base_names

    full_names = [t["name"] for t in tools_for_anthropic(client, session_lease_tool=True, stream_tools=True)]
    assert "bhms_lease" in full_names and "bhms_capture_frame" in full_names

    client.server.capabilities.programs = None
    assert "bhms_run_program" not in [t["name"] for t in tools_for_anthropic(client)]


async def test_multi_turn_loop_and_lease_cleanup(rig):
    srv, sim, client = rig
    llm = FakeAnthropic([
        {
            "content": [{"type": "tool_use", "id": "tu_1", "name": "bhms_find", "input": {}}],
            "usage": {"input_tokens": 300, "output_tokens": 40},
            "stop_reason": "tool_use",
        },
        {
            "content": [{
                "type": "tool_use",
                "id": "tu_2",
                "name": "bhms_invoke",
                "input": {
                    "device_id": "pump-1",
                    "action": "dispense",
                    "arguments": {"volume": 5},
                    "operation_key": "op-dispense-1",
                },
            }],
            "usage": {"input_tokens": 400, "output_tokens": 50},
            "stop_reason": "tool_use",
        },
        {
            "content": [{"type": "text", "text": "Dispensed 5 uL cleanly."}],
            "usage": {"input_tokens": 450, "output_tokens": 25},
            "stop_reason": "end_turn",
        },
    ])

    seen_steps: list[str] = []
    run = await run_anthropic_agent(
        client,
        "Find devices and dispense 5 uL.",
        llm=llm,
        budget=20_000,
        on_step=lambda step, _res: seen_steps.append(step.tool),
    )
    assert run.stopped == "final"
    assert run.final_text == "Dispensed 5 uL cleanly."
    assert run.turns == 3
    assert len(run.steps) == 2
    assert seen_steps == ["bhms_find", "bhms_invoke"]
    assert "completed: dispensed 5 uL" in run.steps[1].summary
    assert run.tokens == 300 + 40 + 400 + 50 + 450 + 25
    assert llm.requests[0]["model"] == DEFAULT_MODEL
    assert llm.requests[0]["system"] == SYSTEM_PROMPT

    # Auto-acquired pump-1/plunger lease must be released on exit
    lease = (await client.leases_acquire(["pump-1/plunger"], 5000)).lease
    await client.leases_release(lease.lease_id)


async def test_multimodal_image_forwarded_in_tool_result():
    srv = DeviceServer("cam-srv", store=None)
    cam = srv.device("cam-1", name="Cam", capabilities=["io.bhms.camera.v1"], resources=["cam-1/sensor"])

    @cam.action(
        effect="none",
        idempotency="idempotent",
        max_duration_ms=2000,
        output=Schema({
            "type": "object",
            "additionalProperties": False,
            "required": ["blobId", "mediaType", "byteLength"],
            "properties": {
                "blobId": {"type": "string"},
                "mediaType": {"type": "string"},
                "byteLength": {"type": "integer", "x-bhms-unit": "By"},
            },
        }),
    )
    async def snap(ctx) -> dict[str, Any]:
        blob = srv.blobs.write(PNG_1X1, "image/png")
        return {"blobId": blob["blobId"], "mediaType": "image/png", "byteLength": len(PNG_1X1)}

    await srv.start()
    client = await Client.from_transport(await connect_in_process(srv.rpc), strict=True)
    try:
        llm = FakeAnthropic([
            {
                "content": [{
                    "type": "tool_use",
                    "id": "tu_cam",
                    "name": "bhms_invoke",
                    "input": {"device_id": "cam-1", "action": "snap", "arguments": {}},
                }],
                "usage": {"input_tokens": 200, "output_tokens": 30},
                "stop_reason": "tool_use",
            },
            {
                "content": [{"type": "text", "text": "Observed 1x1 PNG frame."}],
                "usage": {"input_tokens": 900, "output_tokens": 20},
                "stop_reason": "end_turn",
            },
        ])
        run = await run_anthropic_agent(client, "Snap a camera frame.", llm=llm, budget=20_000)
        assert run.stopped == "final"
        assert run.steps[0].image_count == 1

        # Verify exact Anthropic multimodal tool_result structure sent back on turn 2
        turn2_user_msg = llm.requests[1]["messages"][-1]
        assert turn2_user_msg["role"] == "user"
        tr = turn2_user_msg["content"][0]
        assert tr["type"] == "tool_result" and tr["tool_use_id"] == "tu_cam"
        assert isinstance(tr["content"], list) and len(tr["content"]) == 2
        assert tr["content"][0]["type"] == "text"
        schema.validate("AgentFunctionResult", json.loads(tr["content"][0]["text"]))
        img_block = tr["content"][1]
        assert img_block["type"] == "image"
        assert img_block["source"]["type"] == "base64"
        assert img_block["source"]["media_type"] == "image/png"
        assert base64.b64decode(img_block["source"]["data"]) == PNG_1X1
    finally:
        await client.close()
        await srv.close()


async def test_refusal_malformed_args_budget_and_max_steps(rig):
    srv, sim, client = rig

    # 1. Refusal reaches model with is_error=True
    llm_refusal = FakeAnthropic([
        {
            "content": [{
                "type": "tool_use",
                "id": "tu_oob",
                "name": "bhms_invoke",
                "input": {"device_id": "axis-1", "action": "move_to", "arguments": {"position": 900}},
            }],
            "usage": {"input_tokens": 200, "output_tokens": 30},
            "stop_reason": "tool_use",
        },
        {
            "content": [{"type": "text", "text": "Move refused due to range."}],
            "usage": {"input_tokens": 250, "output_tokens": 20},
            "stop_reason": "end_turn",
        },
    ])
    run = await run_anthropic_agent(client, "Move out of range.", llm=llm_refusal, budget=20_000)
    assert run.steps[0].is_error and run.steps[0].summary.startswith("Refused:")
    sent_tr = llm_refusal.requests[1]["messages"][-1]["content"][0]
    assert sent_tr["is_error"] is True
    payload = json.loads(sent_tr["content"])
    schema.validate("AgentFunctionResult", payload)
    assert payload["error"]["bhmsCode"] == "OUT_OF_RANGE"

    # 2. Malformed non-object tool input
    llm_bad = FakeAnthropic([
        {
            "content": [{"type": "tool_use", "id": "tu_bad", "name": "bhms_find", "input": "not-an-object"}],
            "usage": {"input_tokens": 100, "output_tokens": 10},
            "stop_reason": "tool_use",
        },
        {
            "content": [{"type": "text", "text": "Stopped."}],
            "usage": {"input_tokens": 120, "output_tokens": 10},
            "stop_reason": "end_turn",
        },
    ])
    run_bad = await run_anthropic_agent(client, "Bad args.", llm=llm_bad)
    assert run_bad.steps[0].is_error and "INVALID_ARGUMENT" in json.dumps(run_bad.steps[0].error)

    # 3. Unknown tool name
    llm_unk = FakeAnthropic([
        {
            "content": [{"type": "tool_use", "id": "tu_u", "name": "bhms_teleport", "input": {}}],
            "usage": {"input_tokens": 100, "output_tokens": 10},
            "stop_reason": "tool_use",
        },
        {
            "content": [{"type": "text", "text": "Fallback."}],
            "usage": {"input_tokens": 110, "output_tokens": 10},
            "stop_reason": "end_turn",
        },
    ])
    run_unk = await run_anthropic_agent(client, "Unknown.", llm=llm_unk)
    assert run_unk.steps[0].is_error and "bhms_find" in run_unk.steps[0].summary

    # 4. Budget exhaustion prevents unexecuted tool calls
    llm_budget = FakeAnthropic([
        {
            "content": [{"type": "tool_use", "id": "tu_b", "name": "bhms_find", "input": {}}],
            "usage": {"input_tokens": 4950, "output_tokens": 20},
            "stop_reason": "tool_use",
        },
    ])
    run_budget = await run_anthropic_agent(client, "Tight budget.", llm=llm_budget, budget=5000)
    assert run_budget.stopped == "budget"
    assert len(run_budget.steps) == 0  # stopped before executing tool because remaining < MIN_OUTPUT_TOKENS
    assert MIN_OUTPUT_TOKENS == 64

    # 5. max_steps stops cleanly after executing up to max_steps tool calls
    llm_steps = FakeAnthropic([
        {
            "content": [
                {"type": "tool_use", "id": "s1", "name": "bhms_find", "input": {}},
                {"type": "tool_use", "id": "s2", "name": "bhms_describe", "input": {"device_id": "axis-1"}},
            ],
            "usage": {"input_tokens": 200, "output_tokens": 30},
            "stop_reason": "tool_use",
        },
    ])
    run_cap = await run_anthropic_agent(client, "Cap steps.", llm=llm_steps, max_steps=1)
    assert run_cap.stopped == "max_steps" and len(run_cap.steps) == 1


def test_api_key_loading_and_no_leakage(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    secret = "sk-ant-test-0123456789SECRET"
    assert load_anthropic_api_key({"ANTHROPIC_API_KEY": secret}) == secret

    for text in (
        f"ANTHROPIC_API_KEY={secret}\n",
        f"export ANTHROPIC_API_KEY='{secret}'\n",
        f'# comment\nANTHROPIC_API_KEY = "{secret}"\n',
    ):
        p = tmp_path / "k.env"
        p.write_text(text)
        assert load_anthropic_api_key({}, p) == secret

    empty = tmp_path / "empty.env"
    empty.write_text("ANTHROPIC_API_KEY=\nOTHER=1\n")
    with caplog.at_level(logging.DEBUG), pytest.raises(RuntimeError) as err:
        load_anthropic_api_key({}, empty)
    assert "ANTHROPIC_API_KEY" in str(err.value)
    assert secret not in str(err.value) and secret not in caplog.text


def test_nested_tool_result_images_do_not_inflate_token_estimate():
    from bhms.bridges.anthropic_tools import _estimate_request_tokens

    big_b64 = "A" * 200_000
    msgs = [{
        "role": "user",
        "content": [{
            "type": "tool_result",
            "tool_use_id": "tu_1",
            "content": [
                {"type": "text", "text": '{"summary":"ok"}'},
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": big_b64}},
            ],
        }],
    }]
    est = _estimate_request_tokens("sys", [], msgs)
    assert 1000 <= est < 3000


async def test_extra_tools_and_sliding_window_image_compaction(rig):
    srv, sim, client = rig
    b64_img = base64.b64encode(PNG_1X1).decode("ascii")
    extra_tools = [{
        "name": "local_snap",
        "description": "Return a synthetic frame + echo value.",
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["tag"],
            "properties": {"tag": {"type": "string"}},
        },
    }]
    calls: list[str] = []

    def handler(name: str, args: dict[str, Any]):
        from bhms.bridges.core import ToolResult

        calls.append(f"{name}:{args['tag']}")
        return ToolResult(
            summary=f"captured {args['tag']}",
            data={"tag": args["tag"]},
            images=((b64_img, "image/png"),),
        )

    llm = FakeAnthropic([
        {
            "content": [{"type": "tool_use", "id": "t1", "name": "local_snap", "input": {"tag": "f1"}}],
            "usage": {"input_tokens": 100, "output_tokens": 20},
            "stop_reason": "tool_use",
        },
        {
            "content": [{"type": "tool_use", "id": "t2", "name": "local_snap", "input": {"tag": "f2"}}],
            "usage": {"input_tokens": 200, "output_tokens": 20},
            "stop_reason": "tool_use",
        },
        {
            "content": [{"type": "tool_use", "id": "t3", "name": "local_snap", "input": {"tag": "f3"}}],
            "usage": {"input_tokens": 300, "output_tokens": 20},
            "stop_reason": "tool_use",
        },
        {
            "content": [{"type": "text", "text": "Done 3 frames."}],
            "usage": {"input_tokens": 350, "output_tokens": 15},
            "stop_reason": "end_turn",
        },
    ])

    run = await run_anthropic_agent(
        client,
        "Run 3 local snaps.",
        llm=llm,
        extra_tools=extra_tools,
        extra_tool_handler=handler,
        max_images_in_context=2,
    )
    assert run.stopped == "final" and calls == ["local_snap:f1", "local_snap:f2", "local_snap:f3"]
    assert all(s.duration_ms >= 0.0 for s in run.steps)
    # On turn 4 (index 3), only the 2 newest images (t2, t3) remain live; t1 was compacted to text
    last_req_msgs = llm.requests[3]["messages"]
    live_images = sum(
        1
        for m in last_req_msgs
        if isinstance(m.get("content"), list)
        for b in m["content"]
        if isinstance(b, dict) and b.get("type") == "tool_result" and isinstance(b.get("content"), list)
        for s in b["content"]
        if isinstance(s, dict) and s.get("type") == "image"
    )
    assert live_images == 2


def test_compaction_strips_signed_thinking_after_compacted_image():
    from bhms.bridges.anthropic_tools import _compact_old_images

    b64 = base64.b64encode(PNG_1X1).decode("ascii")
    msgs = [
        {"role": "user", "content": "start"},
        {"role": "assistant", "content": [{"type": "thinking", "thinking": "t0", "signature": "sig0"}, {"type": "tool_use", "id": "u1", "name": "snap", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "u1", "content": [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64}}]}]},
        {"role": "assistant", "content": [{"type": "thinking", "thinking": "t1", "signature": "sig1"}, {"type": "tool_use", "id": "u2", "name": "snap", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "u2", "content": [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64}}]}]},
    ]
    out = _compact_old_images(msgs, 1)
    assert any(b.get("type") == "thinking" for b in out[1]["content"])  # before compacted msg[2]: intact!
    assert all(b.get("type") != "thinking" for b in out[3]["content"])  # after compacted msg[2]: stripped!
    assert any(b.get("type") == "tool_use" for b in out[3]["content"])
