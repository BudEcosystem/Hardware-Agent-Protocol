"""Measurement validity is independent of an action's verified effect."""
import pytest

from bhms import DeviceServer, Reading
from bhms.bridges import AgentBridge
from bhms.bridges.render import summarize_operation
from bhms.protocol.errors import BhmsError
from bhms.protocol.quality import measurement_quality
from bhms.testing import connect


@pytest.mark.parametrize("result,expected", [
    (None, None), (42, None), ({"data": {"valid": True}}, None), ({"quality": None}, "malformed"),
    ({"valid": 1}, "malformed"), ({"valid": "true"}, "malformed"), ({"quality": []}, "malformed"),
    ({"valid": False}, "invalid"), ({"quality": "stale", "valid": False}, "stale"),
    ({"quality": "unknown"}, "unknown"), ({"quality": "invalid", "valid": True}, "conflicting"),
    ({"quality": "valid", "valid": False}, "conflicting"), ({"quality": "valid", "valid": True}, "valid"),
    ({"valid": True}, "valid"), ({"quality": "valid"}, "valid"),
])
def test_interpret_only_explicit_top_level_flags(result, expected):
    assert measurement_quality(result) == expected


def test_long_ids_never_displace_quality_effect_or_key_warning():
    op = dict(operationId="x" * 128, action="measure", state="completed", effect="unverified",
              result={"value": 123456, "quality": "stale"})
    line = summarize_operation(op, keyed=False, show_key=True)
    assert len(line) <= 200 and "completed" in line and "effect unverified" in line
    assert "stale quality" in line and "not retry-safe" in line and "123456" not in line


READ = dict(kind="read", deviceId="meter", property="sample", fresh=True, requireQuality="valid", saveAs="r")
EXPOSE = dict(kind="invoke", deviceId="meter", action="expose", arguments={}, requireQuality="valid",
              require={"effect": "verified"})
OFF = dict(kind="invoke", deviceId="meter", action="off", arguments={})


def recipe(step):
    return {"bhmsProgram": "2027-01-15", "name": "trial", "description": "Measure once.", "maxDurationMs": 10000,
            "input": {"type": "object", "properties": {}, "additionalProperties": False},
            "steps": [{"kind": "repeat", "times": 2, "steps": [step]}], "finally": [OFF]}


def setup(trace):
    server = DeviceServer("quality", store=None)
    meter = server.device("meter")

    @meter.property(unit="mW", evidence="simulated", read_effect="transaction")
    def sample() -> float:
        trace.append("read")
        return Reading(10, quality="stale")

    @meter.property(unit="1", evidence="measured")
    def position() -> float:
        return 1

    @meter.action(effect="reversible", idempotency="relative", max_duration_ms=1000,
                  completion_evidence="measured", verified_by=["position"],
                  output={"note": str, "value": "mW", "valid": bool})
    async def expose(ctx):
        trace.append("expose")
        await ctx.verify("position", lambda v: v == 1)
        return {"note": "background " * 40, "value": 123456, "valid": False}

    @meter.action(effect="none", idempotency="absolute", max_duration_ms=1000)
    async def off(ctx):
        trace.append("cleanup")
        return {}

    return server


@pytest.mark.parametrize("step", [READ, EXPOSE])
async def test_quality_failure_aborts_loop_but_keeps_cleanup_and_acquisition_history(step):
    calls = []
    async with connect(setup(calls)) as c:
        # Use the quality option alone for version checks to isolate it from invoke.require.
        unverified = {k: v for k, v in step.items() if k != "require"}
        old = dict(recipe(unverified), bhmsProgram="2026-12-15")
        with pytest.raises(BhmsError) as exc:
            await c.programs_run(program=old, arguments={})
        assert exc.value.bhms_code == "INVALID_ARGUMENT" and exc.value.field == "program.steps[0].steps[0].requireQuality"
        assert not (await c.programs_validate(recipe(dict(step, requireQuality=True)))).valid
        assert not calls and not (await c.operations_list()).operations
        info = (await c.programs_register(recipe(step))).info
        for replay in (False, True):
            result = await c.programs_run(digest=info.digest, arguments={}, operation_key="expose", wait_ms=3000)
            op = result.operation
            assert bool(result.replayed) == replay
            assert op.state == "failed" and op.error.bhms_code == "STALE" and op.error.may_have_acted
            assert calls == ["read" if step is READ else "expose", "cleanup"]
            assert op.effect == ("none" if step is READ else "verified")


async def test_direct_and_replayed_action_summaries_preserve_the_result_and_warn():
    calls = []
    async with connect(setup(calls)) as c:
        agent = AgentBridge(c)
        try:
            args = dict(device_id="meter", action="expose", arguments={}, operation_key="expose", wait_ms=3000)
            for replay in (False, True):
                view = await agent.call("bhms_invoke", args)
                assert not view.is_error and ("replayed" in view.summary) == replay
                assert "invalid quality" in view.summary and "do not use" in view.summary and "123456" not in view.summary
                assert view.structured["operation"]["result"]["value"] == 123456
                assert calls == ["expose"]
        finally:
            await agent.aclose()


def sample_plan(*steps):
    return {**recipe(READ), "maxDurationMs": 15000, "steps": list(steps)}


@pytest.mark.parametrize("latency,quality,usable", [(700, "valid", False), (None, "valid", False),
                                                   (0, "stale", False), (0, "valid", True)])
async def test_parallel_sample_age_includes_acquisition_and_uses_all_observations(latency, quality, usable):
    calls = []
    server = setup(calls)
    ref = server.device("ref")

    @ref.property(unit="mW", evidence="simulated", read_effect="transaction")
    def reference() -> float:
        calls.append("sample")
        return Reading(10, latency_ms=latency, quality=quality)

    @ref.action(effect="none", idempotency="absolute", max_duration_ms=500)
    async def use(ctx):
        calls.append("use")
        return {}

    take = dict(kind="read", deviceId="ref", property="reference", fresh=True, saveAs="r")
    other = dict(kind="waitUntil", deviceId="meter", property="position", saveAs="other", timeoutMs=500,
                 predicate=dict(op="eq", left="${observed.value}", right=1))
    apply = dict(kind="invoke", deviceId="ref", action="use", arguments={}, maxSampleAgeMs={"other": 1500, "r": 500})
    body = [dict(kind="parallel", branches=[[take], [other]]), apply]
    program = sample_plan(dict(kind="repeat", times=2, steps=body))
    async with connect(server) as client:
        for replay in (False, True):
            result = await client.programs_run(program=program, arguments={}, operation_key="age", wait_ms=3000)
            assert bool(result.replayed) == replay
            op = result.operation
            if usable:
                assert op.state == "completed" and calls == ["sample", "use"] * 2 + ["cleanup"], op
            else:
                assert op.state == "failed" and op.error.bhms_code == "STALE" and op.error.may_have_acted, op
                assert op.error.field.endswith(".maxSampleAgeMs.r") and calls == ["sample", "cleanup"]


async def test_sample_age_requires_a_scoped_observation_before_starting_work():
    calls = []
    take = dict(kind="read", deviceId="meter", property="position", saveAs="r")
    apply = dict(OFF, maxSampleAgeMs={"r": 500})
    async with connect(setup(calls)) as client:
        for invalid in [
            dict(sample_plan(take, apply), bhmsProgram="2026-12-15"),
            sample_plan(OFF, apply, take),
            sample_plan(OFF, dict(OFF, saveAs="r"), apply),
            sample_plan(OFF, dict(kind="let", expr={"quality": "valid", "ageMs": 0}, saveAs="r"), apply),
            sample_plan(OFF, dict(kind="parallel", branches=[[take], [apply]])),
            *[sample_plan(OFF, take, dict(OFF, maxSampleAgeMs=bad)) for bad in
              ({}, {"r": True}, {"r": 0}, {"r": 86400001}, {"r.value": 1}, {"r": "${r}"})],
        ]:
            assert not (await client.programs_validate(invalid)).valid, invalid
            with pytest.raises(BhmsError) as exc:
                await client.programs_run(program=invalid, arguments={})
            assert exc.value.bhms_code == "INVALID_ARGUMENT"
        assert not calls and not (await client.operations_list()).operations
