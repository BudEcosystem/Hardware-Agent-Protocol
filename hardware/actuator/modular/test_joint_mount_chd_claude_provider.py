"""Check typed responses, provider isolation, credential-safe errors and the live denial evidence."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch
import pytest

from joint_mount_chd_claude_provider import ClaudeReader, MODEL, Unavailable
from joint_mount_chd_claude_verify import verify_hold, verify_inference
from joint_mount_chd_workcell_mount_trial import CASE

HERE = Path(__file__).resolve().parent
OUT = (
    HERE / "generated/post-mount/chd-20/arrangement-screen/mount-cone/microscope/claude"
)
OLD = (
    HERE
    / "generated/post-mount/chd-20/simulation/13000/visual-transfer/liu-row-8-initial"
)


def read(p):
    return json.loads(p.read_bytes())


@pytest.mark.parametrize("provider", ["anthropic-api", "claude-code"])
def test_decision_and_image_contracts(provider):
    # Exercise both transport envelopes with previously recorded scientific outputs.
    prior = read(OLD / "result.json")["trace"]
    action, spot = prior[0], prior[1]
    answers = iter([{"action": action["action"]}, spot["visual_measurement"]])

    def reply():
        value = next(answers)
        if provider == "claude-code":
            return dict(
                subtype="success",
                is_error=False,
                uuid="fixture",
                structured_output=value,
                modelUsage={MODEL: {}},
            )
        return dict(
            type="message",
            id="fixture",
            model=MODEL,
            stop_reason="end_turn",
            content=[dict(type="text", text=json.dumps(value))],
        )

    class Client:
        def request(self, route, body):
            assert route == "messages" and body["model"] == MODEL
            from claude_api import _output_contract

            assert _output_contract.get()["format"]["schema"]["type"] == "object"
            return reply()

    reader = ClaudeReader(provider, Client())

    async def cli(*args):
        return reply()

    with patch("joint_mount_chd_claude_provider.cli_request", side_effect=cli):
        trace = []
        assert (
            asyncio.run(
                reader.decide(MODEL, action["prompt"], action["choices"], trace)
            )
            == action["action"]
        )
        assert len(trace) == 1 and trace[0]["provider"] == provider
        img = (OLD / "visual-inputs" / (spot["frame_id"] + ".png")).read_bytes()
        located = asyncio.run(reader.locate(img, MODEL))
        assert located["visual_measurement"] == spot["visual_measurement"]
        assert located["preview_sha256"] == spot["preview_sha256"]
        assert all(a["state"] == "answered" for a in reader.attempts)


@pytest.mark.parametrize(
    "change,code",
    [
        (dict(is_error=True, result="You've hit your weekly limit"), "weekly_limit"),
        (dict(is_error=True, result="private-error-marker"), "cli_request_failed"),
        (dict(structured_output={"action": "move"}), "invalid_reply"),
        (dict(modelUsage={"unexpected": {}}), "invalid_reply"),
        (dict(uuid=""), "invalid_reply"),
    ],
)
def test_invalid_or_unavailable_response_never_becomes_an_action(change, code):
    reply = (
        dict(
            is_error=False,
            subtype="success",
            modelUsage={MODEL: {}},
            uuid="test",
            structured_output={"action": "hold"},
        )
        | change
    )
    reader = ClaudeReader("claude-code")
    trace = []
    with patch(
        "joint_mount_chd_claude_provider.cli_request", new=AsyncMock(return_value=reply)
    ):
        with pytest.raises(Unavailable, match=code):
            asyncio.run(reader.decide(MODEL, "inspection", ["hold"], trace))
    assert (
        not trace
        and "result_id" not in reader.attempts[0]
        and "reply" not in reader.attempts[0]
    )
    assert "private-error-marker" not in json.dumps(reader.attempts)


@pytest.mark.parametrize(
    "edit", ["extra_move", "stale_arm", "other_dial", "later_request", "earlier_image"]
)
def test_replay_rejects_inconsistent_post_failure_state(tmp_path, edit):
    folder = OUT / "cli-after-focus" / CASE
    r = read(folder / "provider-readback.json")
    live = read(folder / "result.json")
    attempts = read(folder / "provider-attempts.json")
    if edit == "extra_move":
        live["arm_moves"].append(live["arm_moves"][-1])
    elif edit == "stale_arm":
        r["after"] = r["before"]
    elif edit == "other_dial":
        r["dials"]["focus"] = 0
    elif edit == "later_request":
        live["calls"].append({"name": "turn_knob"})
    else:
        r["frames"][0]["seq"] -= 1
    (tmp_path / "mechanics.json").symlink_to(folder / "mechanics.json")
    (tmp_path / "provider-readback.json").write_text(json.dumps(r))
    with pytest.raises(AssertionError):
        verify_hold(tmp_path, live, attempts)


def test_failed_cli_request_id_cannot_be_counted_as_a_model_response():
    folder = OUT / "cli-parked"
    meta = read(folder / "run.json")
    live = read(folder / CASE / "result.json")
    attempts = read(folder / CASE / "provider-attempts.json")
    assert verify_inference(meta, live, attempts) == (0, 0)
    attempts[0]["result_id"] = attempts[0]["cli_error_uuid"]
    with pytest.raises(AssertionError):
        verify_inference(meta, live, attempts)


@pytest.mark.parametrize(
    "body, header, expected",
    [
        (
            b'{"error":{"type":"authentication_error","message":"private-error-marker"},"request_id":"req_body"}',
            "req_header",
            "req_header",
        ),
        (
            b'{"error":{"type":"authentication_error"},"request_id":"req_body"}',
            None,
            "req_body",
        ),
        (b"service temporarily unavailable", None, None),
    ],
)
def test_api_rejection_keeps_only_provider_status_type_and_request_id(
    monkeypatch, body, header, expected
):
    from io import BytesIO
    from urllib.error import HTTPError
    from claude_api import Claude

    class Transport:
        def open(self, request, timeout):
            raise HTTPError(
                request.full_url,
                401,
                "private-error-marker",
                {"request-id": header} if header else {},
                BytesIO(body),
            )

    monkeypatch.setenv("ANTHROPIC_API_KEY", "private-key-marker")
    monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", "private-workspace-marker")
    client = Claude()
    client.http = Transport()
    reader = ClaudeReader("anthropic-api", client)
    with pytest.raises(Unavailable):
        asyncio.run(reader.decide(MODEL, "microscope", ["hold"], []))
    event = reader.attempts[-1]
    assert event["http_status"] == 401 and event["http_request_id"] == expected
    assert event["code"] == (
        "authentication_error" if body.startswith(b"{") else "unknown"
    )
    assert "private-" not in json.dumps(event)


def test_local_retry_preserves_the_difference_between_a_reply_and_an_action():
    folder = OUT / "cli-after-focus"
    meta = read(folder / "run.json")
    live = read(folder / CASE / "result.json")
    attempts = read(folder / CASE / "provider-attempts.json")
    assert verify_inference(meta, live, attempts) == (len(live["trace"]), 0)
    live["trace"][-1]["action"] = "hold"
    with pytest.raises(AssertionError):
        verify_inference(meta, live, attempts)
