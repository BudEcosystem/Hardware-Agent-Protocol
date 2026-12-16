"""Reviewed programs bind all explicit devices, including reads and cleanup."""
import asyncio
from copy import deepcopy

import pytest
from helpers.gateway_rig import principals, rig

from bhms import DeviceServer
from bhms.protocol.canonical import digest
from bhms.protocol.errors import BhmsError
from bhms.testing import connect


def procedure(pins):
    return {
        "bhmsProgram": "2027-01-15", "name": "capture", "description": "Capture one reading.",
        "descriptionDigests": pins, "maxDurationMs": 5000,
        "input": {"type": "object", "properties": {}, "additionalProperties": False},
        "steps": [{"kind": "repeat", "times": 1, "steps": [
            {"kind": "read", "deviceId": "meter", "property": "counts", "saveAs": "sample", "fresh": True}]}],
        "finally": [{"kind": "invoke", "deviceId": "lamp", "action": "off", "arguments": {}}],
        "output": {"reading": "${sample.value}"},
    }


async def test_pins_cover_nested_reads_and_cleanup_before_the_first_sample():
    server = DeviceServer("lab", store=None)
    meter, lamp = server.device("meter"), server.device("lamp")
    trace = []

    @meter.property(unit="1", evidence="simulated")
    def counts() -> int:
        trace.append("sample")
        return 1

    @lamp.action(effect="reversible", idempotency="absolute", max_duration_ms=1000)
    def off(ctx):
        trace.append("off")
        return {}

    async with connect(server) as c:
        good = {"meter": meter.digest, "lamp": lamp.digest}
        scan = procedure(good)
        assert (await c.programs_validate(scan)).valid
        for pins in ({}, {"meter": meter.digest}, {"lamp": lamp.digest},
                     {**good, "unrelated": lamp.digest}, {**good, "meter": "invalid"}):
            assert not (await c.programs_validate(procedure(pins))).valid
        assert not (await c.programs_validate({**scan, "bhmsProgram": "2026-12-15"})).valid
        for name in good:
            bad = procedure({**good, name: "sha256:" + "0" * 64})
            with pytest.raises(BhmsError) as exc:
                await c.programs_run(program=bad, arguments={})
            assert exc.value.bhms_code == "STALE" and exc.value.field == f"program.descriptionDigests.{name}"
            assert exc.value.bound == good[name] and not exc.value.may_have_acted
        assert trace == [] and not (await c.operations_list()).operations
        run = (await c.programs_run(program=scan, arguments={}, wait_ms=3000)).operation
        assert run.state == "completed" and trace == ["sample", "off"]
        child, = (await c.operations_list(parent_operation_id=run.operation_id)).operations
        assert child.request_digest == digest({"method": "actions/invoke", "deviceId": "lamp", "action": "off",
                                               "arguments": {}, "descriptionDigest": lamp.digest})


@pytest.mark.parametrize("kind", ["read", "waitUntil"])
async def test_description_change_during_acquisition_never_enables_a_following_command(kind):
    server = DeviceServer("lab", store=None)
    meter, lamp = server.device("meter"), server.device("lamp")
    started, finish = asyncio.Event(), asyncio.Event()
    trace = []

    @meter.property(unit="1", evidence="simulated")
    async def counts() -> int:
        started.set()
        await finish.wait()
        return 1

    @lamp.action(effect="reversible", idempotency="absolute", max_duration_ms=1000)
    def off(ctx):
        trace.append("off")
        return {}

    async with connect(server) as c:
        scan = procedure({"meter": meter.digest, "lamp": lamp.digest})
        scan["steps"].extend(scan.pop("finally"))
        if kind == "waitUntil":
            scan["steps"][0]["steps"] = [{"kind": kind, "deviceId": "meter", "property": "counts",
                                          "saveAs": "sample", "timeoutMs": 2000,
                                          "predicate": {"op": "eq", "left": "${observed.value}", "right": 1}}]
        task = asyncio.create_task(c.programs_run(program=scan, arguments={}, wait_ms=4000))
        await asyncio.wait_for(started.wait(), 2)
        meter.name = "Updated calibration"
        meter.invalidate()
        finish.set()
        op = (await task).operation
        assert op.state == "failed" and op.error.bhms_code == "STALE"
        assert not trace and op.result is None


async def test_program_checks_policy_specific_served_digest_and_translates_it_for_the_upstream(tmp_path):
    scopes = ["read", "programs:run", "invoke:*/*"]
    doc = principals(agent_scopes=scopes, bounds={"a/axis-1/move_to": {"target": {"maximum": 20}}})
    async with rig(tmp_path, names=("a",), principals_doc=doc) as r:
        c = await r.client()
        external = (await c.devices_describe("a/axis-1")).description.digest
        current = r.gateway.catalog["a/axis-1"]
        upstream = current.upstream_description["digest"]
        assert external not in (upstream, current.digest)
        program = procedure({"a/axis-1": external})
        del program["finally"], program["output"]
        program["steps"] = [{"kind": "invoke", "deviceId": "a/axis-1", "action": "move_to",
                             "arguments": {"target": 8}, "require": {"effect": "verified"}}]
        for other in (current.digest, upstream):
            wrong = deepcopy(program)
            wrong["descriptionDigests"]["a/axis-1"] = other
            assert not (await c.programs_validate(wrong)).valid
        assert not r.axes["a"].commands["move_to"]
        result = (await c.programs_run(program=program, arguments={}, wait_ms=3000)).operation
        assert result.state == "completed" and result.effect == "verified"
        child, = (await c.operations_list(parent_operation_id=result.operation_id)).operations
        assert r.gateway.journal.get(child.operation_id).private["upstreamRequest"]["descriptionDigest"] == upstream
        assert r.axes["a"].commands["move_to"] == 1
