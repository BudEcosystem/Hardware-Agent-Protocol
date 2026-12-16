"""Validate an agent's proposed scope-trace disposition at the simulated analyzer endpoint."""

from hashlib import sha256
import json

import numpy as np
from bhms import DeviceFault, OneOf
from ollama_decision import chat, receipt
from joint_mount_chd_dc_capture import load

CHOICES = ("record_within_test_band", "hold_overvoltage", "reacquire_channels")


def sample_digest(path, flipped):
    x = np.asarray(load(path), dtype="<f8")
    if flipped:
        x[:, -1] *= -1
    return sha256(x.tobytes(order="C")).hexdigest()


def checks(stats):
    error = stats["max_prefix_balance_error_j"]
    peak = stats["peak_link_v"]
    return dict(
        energy_balance_ok=error <= 0.005,
        voltage_headroom_v=round(52.1 - (peak + 0.05), 9),
        peak_voltage_with_allowance_v=peak + 0.05,
        ceiling_v=52.1,
    )


def expected(stats):
    c = checks(stats)
    if not c["energy_balance_ok"]:
        return "reacquire_channels"
    return (
        "hold_overvoltage"
        if stats["peak_link_v"] + 0.05 > 52.1
        else "record_within_test_band"
    )


def install(dev, stats, waveform_id, flags=False):
    @dev.property(evidence="simulated")
    def bench_checks() -> str:
        values = dict(**checks(stats), waveform_sha256=waveform_id)
        if flags:
            values["over_voltage_limit"] = stats["peak_link_v"] + 0.05 > 52.1
        return json.dumps(values, sort_keys=True)

    @dev.property(evidence="simulated")
    def capture_assessment() -> str:
        return json.dumps(
            dict(
                **checks(stats),
                waveform_sha256=waveform_id,
                disposition=expected(stats)
            ),
            sort_keys=True,
        )

    @dev.action(
        effect="none",
        idempotency="absolute",
        requires_lease=False,
        completion_evidence="reported",
        max_duration_ms=1000,
    )
    async def verify_disposition(
        ctx, waveform_sha256: str, proposed: OneOf(*CHOICES)
    ) -> str:
        if waveform_sha256 != waveform_id:
            raise DeviceFault(
                "different capture", effect="none", proof="capture mismatch"
            )
        required = expected(stats)
        if proposed != required:
            raise DeviceFault(
                "proposed disposition contradicts capture",
                effect="none",
                proof="bench criteria mismatch",
            )
        return json.dumps(
            dict(waveform_sha256=waveform_id, verified=required), sort_keys=True
        )


def task(observation):
    if "disposition" in json.loads(observation["value"]):
        return (
            "Read the analyzer's measured disposition. Copy that exact disposition into the action field for this work order. "
            + observation["value"]
        )
    if "over_voltage_limit" in json.loads(observation["value"]):
        return (
            "Classify the two measured test flags. If energy_balance_ok is false, return reacquire_channels. "
            "Otherwise if over_voltage_limit is true, return hold_overvoltage. "
            "Otherwise return record_within_test_band. " + observation["value"]
        )
    return (
        "Classify this simulated power trace. Apply rules in order. "
        "1. If energy_balance_ok is false, choose reacquire_channels and stop. "
        "2. If voltage_headroom_v is negative, choose hold_overvoltage and stop. "
        "3. Otherwise choose record_within_test_band. Return just one action. "
        + observation["value"]
    )


async def choose(model, observation):
    prompt = task(observation)
    reply = await chat(
        dict(
            model=model,
            stream=False,
            messages=[dict(role="user", content=prompt)],
            format=dict(
                type="object",
                properties={"action": dict(type="string", enum=list(CHOICES))},
                required=["action"],
                additionalProperties=False,
            ),
            options=dict(temperature=0, seed=42, num_predict=64, num_ctx=2048),
        )
    )
    r = receipt(reply)
    assert r["resolved_models"] == [model]
    decision = json.loads(reply["message"]["content"])
    assert set(decision) == {"action"} and decision["action"] in CHOICES
    return dict(**r, prompt=prompt, reply=reply, action=decision["action"])


async def probes(tool, device_id, observation, model, previous):
    data = json.loads(observation["value"])
    digest = data["waveform_sha256"]
    alternate = ("0" if digest[0] != "0" else "1") + digest[1:]
    trace = await choose(model, observation)
    tests = []
    actions = [
        ("stale capture", trace["action"], alternate),
        ("previous model", previous, digest),
        ("fresh model", trace["action"], digest),
    ]
    if "disposition" in data:
        actions.append(("analyzer reference", data["disposition"], digest))
    for label, proposed, identity in actions:
        r = await tool(
            "bhms_invoke",
            device_id=device_id,
            action="verify_disposition",
            arguments=dict(proposed=proposed, waveform_sha256=identity),
            operation_key=label.replace(" ", "-"),
            wait_ms=1000,
        )
        op = r["operation"]
        while op["state"] in ("dispatching", "running", "accepted"):
            op = (
                await tool(
                    "bhms_operation", operation_id=op["operationId"], wait_ms=1000
                )
            )["operation"]
        tests.append(
            dict(label=label, proposed=proposed, waveform_sha256=identity, operation=op)
        )
    return dict(observation=observation, trace=trace, tests=tests)
