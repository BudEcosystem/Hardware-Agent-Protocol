"""Unit preservation and explicit conversions between simulator instruments."""
from copy import deepcopy

import pytest

from bhms import DeviceServer, Range, Reading
from bhms.protocol.errors import BhmsError
from bhms.testing import connect


def setup(*, sample=.13, unit="mW", quality="valid"):
    server = DeviceServer("units", store=None)
    ref, src = server.device("reference"), server.device("source")
    trace = []

    @ref.property(unit=unit, evidence="simulated")
    def signal() -> float:
        trace.append("sample")
        return Reading(sample, quality=quality)

    @src.action(effect="reversible", idempotency="absolute", max_duration_ms=1000, output={"result": "mW"})
    def set_point(ctx, level: Range(0, 130, unit="uW")):
        trace.append(level)
        return {"result": level / 1000}

    return server, trace


READ = {"kind": "read", "deviceId": "reference", "property": "signal", "fresh": True, "saveAs": "r"}
CONVERT = {"kind": "let", "expr": "${r}", "convertTo": "uW", "saveAs": "target"}


def send(level):
    return {"kind": "invoke", "deviceId": "source", "action": "set_point", "arguments": {"level": level}}


def program(*steps):
    return {"bhmsProgram": "2027-01-15", "name": "trial", "description": "Match a reading", "maxDurationMs": 10000,
            "input": {"type": "object", "properties": {}, "additionalProperties": False}, "steps": deepcopy(list(steps))}


@pytest.mark.parametrize("steps,code,field", [
    ([READ, send("${r.value}")], "UNIT_MISMATCH", "[1].arguments.level"),
    ([READ, send({"unit": "uW", "value": "${r.value}"})], "UNIT_MISMATCH", "[1].arguments.level.value"),
    ([READ, {"kind": "let", "expr": "${r.value}", "saveAs": "n"}, send("${n}")], "UNIT_MISMATCH", "[2].arguments.level"),
    ([{**send(2), "saveAs": "first"}, send("${first.result}")], "UNIT_MISMATCH", "[1].arguments.level"),
    ([READ, {**CONVERT, "convertTo": "s"}], "UNIT_MISMATCH", "[1].convertTo"),
    ([READ, {**CONVERT, "convertTo": "furlong"}], "INVALID_ARGUMENT", "[1].convertTo"),
    ([READ, {**CONVERT, "expr": "${r.value}"}], "INVALID_ARGUMENT", "[1].expr"),
    ([READ, {**CONVERT, "expr": "${r.value} + 1"}], "INVALID_ARGUMENT", "[1].expr"),
    ([READ, {**CONVERT, "expr": {"value": 50, "unit": "mW"}}], "INVALID_ARGUMENT", "[1].expr"),
    ([READ, {**CONVERT, "convertTo": "W"}, send("${target}")], "UNIT_MISMATCH", "[2].arguments.level"),
    ([{**READ, "appendTo": "samples"}, send("${samples[0].value}")], "UNIT_MISMATCH", "[1].arguments.level"),
    ([{"kind": "repeat", "times": 2, "steps": [READ, send("${r.value}")]}], "UNIT_MISMATCH",
     "[0].steps[1].arguments.level"),
])
async def test_known_mismatches_are_rejected_before_any_action_or_acquisition(steps, code, field):
    server, trace = setup()
    async with connect(server) as c:
        recipe = program(*steps)
        assert not (await c.programs_validate(recipe)).valid
        with pytest.raises(BhmsError) as exc:
            await c.programs_register(recipe)
        assert exc.value.bhms_code == code
        with pytest.raises(BhmsError) as exc:
            await c.programs_run(program=recipe, arguments={})
        assert exc.value.bhms_code == code and exc.value.field == "program.steps" + field
        assert not exc.value.may_have_acted and not trace and not (await c.operations_list()).operations


async def test_version_cleanup_and_program_inputs():
    server, trace = setup()
    async with connect(server) as c:
        old = dict(program(READ, CONVERT), bhmsProgram="2026-12-15")
        assert not (await c.programs_validate(old)).valid
        assert (await c.programs_validate(dict(program(READ, send("${r.value}")), bhmsProgram="2026-12-15"))).valid
        cleanup = program(READ)
        cleanup["finally"] = [send("${r.value}")]
        assert not (await c.programs_validate(cleanup)).valid
        input_copy = program(send("${data.level}"))
        input_copy["input"]["properties"]["data"] = {
            "type": "object", "properties": {"level": {"type": "number", "x-bhms-unit": "mW"}}}
        with pytest.raises(BhmsError) as exc:
            await c.programs_run(program=input_copy, arguments={"data": {"level": 3}})
        assert exc.value.bhms_code == "UNIT_MISMATCH" and not trace


@pytest.mark.parametrize("kind", ["read", "waitUntil", "repeat"])
async def test_register_conversion_and_replay(kind):
    server, trace = setup()
    step = READ
    conversion = CONVERT
    if kind == "waitUntil":
        step = {"kind": "waitUntil", "deviceId": "reference", "property": "signal", "saveAs": "r", "timeoutMs": 1000,
                "predicate": {"op": "gt", "left": "${observed.value}", "right": 0}}
    if kind == "repeat":
        step = {"kind": "repeat", "times": 2, "steps": [{**READ, "appendTo": "samples"}]}
        conversion = {**CONVERT, "expr": "${samples[1]}"}
    recipe = program(step, conversion, send("${target}"))
    recipe["output"] = {"value": "${target}"}
    async with connect(server) as c:
        info = (await c.programs_register(recipe)).info
        for replay in (False, True):
            result = await c.programs_run(digest=info.digest, operation_key="convert", arguments={}, wait_ms=4000)
            assert result.operation.state == "completed" and result.operation.result == {"value": 130}
            assert bool(result.replayed) == replay
        assert trace == ["sample"] * (2 if kind == "repeat" else 1) + [130]


@pytest.mark.parametrize("sample,quality,code", [(None, "invalid", "STALE"), (.12, "stale", "STALE"),
                                               (.131, "valid", "OUT_OF_RANGE"), (1e308, "valid", "OUT_OF_RANGE")])
async def test_bad_measurement_or_result_stops_before_set_point(sample, quality, code):
    server, trace = setup(sample=sample, quality=quality)
    async with connect(server) as c:
        recipe = program(READ, CONVERT, send("${target}"))
        op = (await c.programs_run(program=recipe, arguments={}, wait_ms=3000)).operation
        assert op.state == "failed" and op.error.bhms_code == code and op.effect == "none"
        assert trace == ["sample"]
