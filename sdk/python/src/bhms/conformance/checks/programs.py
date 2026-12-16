"""Chapter 8: programs (profile ``programs``) and the registry (profile ``registry``)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from typing import Any

from bhms.conformance.checks._util import vectors
from bhms.conformance.context import SETTLED, Context
from bhms.conformance.core import check
from bhms.conformance.wire import tested_version
from bhms.protocol.canonical import digest
from bhms.protocol.registry import REGISTRY_EXTENSION, SEARCH_METHOD


def _program(c: Context, template: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(template).replace("{{axis}}", c.axis()))


async def _run(c: Context, program: dict[str, Any], arguments: dict[str, Any] | None = None, **members: Any) -> dict[str, Any]:
    response = await c.call("programs/run", {"program": program, "arguments": arguments or {}, **members}, timeout=60)
    op = c.result(response, "programs/run")["operation"]
    return op if op["state"] in SETTLED else await c.settle(op["operationId"], 30)


@check("programs.validation-refusals", ["BHMS-PRG-001", "BHMS-PRG-002", "BHMS-PRG-003", "BHMS-PRG-004", "BHMS-PRG-005"], profile="programs")
async def validation_refusals(c: Context) -> None:
    """Every class of invalid program is refused before any step, naming the program path, creating no operation."""
    base_ops = await c.operations_count()
    counter = await c.counter(c.axis())
    problems = []
    for case in vectors("programs")["invalid"]:
        response = await c.call("programs/run", {"program": _program(c, case["program"]), "arguments": case["arguments"]})
        expect = case["expect"]
        if response.code not in expect["codes"]:
            problems.append(f"{case['name']}: expected {expect['codes']}, got {response.describe()}")
            continue
        if response.data.get("mayHaveActed") is not False:
            problems.append(f"{case['name']}: mayHaveActed must be false")
        field = response.data.get("field", "")
        if "field" in expect and not (field == expect["field"] or field.startswith(expect["field"]) or expect["field"].startswith(field) and field.startswith("program")):
            problems.append(f"{case['name']}: field {field!r}, expected {expect['field']!r}")
        if "bound" in expect and response.data.get("bound") != expect["bound"]:
            problems.append(f"{case['name']}: bound {response.data.get('bound')!r}, expected {expect['bound']!r}")
    c.expect(not problems, "; ".join(problems[:6]))
    c.expect(await c.operations_count() == base_ops, "a refused program created an operation")
    c.expect(await c.counter(c.axis()) == counter, "a refused program reached the device")


@check("programs.execution-order-and-effects", ["BHMS-PRG-007", "BHMS-PRG-010", "BHMS-PRG-015", "BHMS-PRG-016"], profile="programs")
async def execution(c: Context) -> None:
    """Steps run in order as derived-key child operations; history and progress describe them; digest and effect hold."""
    templates = vectors("programs")["valid"]
    program = _program(c, templates["ordered"])
    op = await _run(c, program)
    c.expect(op["state"] == "completed", f"program ended {op['state']}: {op.get('error')}")
    c.expect(op["programDigest"] == digest(program), "the program digest must be the BHMS digest of the program object (BHMS-PRG-007)")
    full = await c.get_op(op["operationId"])
    steps = [h for h in full["history"] if h.get("kind") == "step"]
    c.expect([h["stepIndex"] for h in steps] == [0, 1, 2, 3], f"history needs one step entry per started step, in order: {[h.get('stepIndex') for h in steps]}")
    children = [o for o in (await c.ok("operations/list", {"parentOperationId": op["operationId"], "limit": 50}))["operations"]]
    c.expect(len(children) == 2, f"two invoke steps must create two child operations, found {len(children)}")
    by_created = sorted(children, key=lambda o: o["createdAt"])
    for position, child in zip((0, 2), by_created):
        c.expect(child["parentOperationId"] == op["operationId"] and child["keyOrigin"] == "derived", "a child carries parentOperationId and keyOrigin derived")
        expected = "d-" + hashlib.sha256(f"{op['operationId']}/{position}".encode()).hexdigest()[:40]
        c.expect(child["operationKey"] == expected, f"derived key must be d- + sha256(parent/path)[:40]: {child['operationKey']} != {expected}")
    c.expect(by_created[0]["createdAt"] <= by_created[1]["createdAt"] and by_created[0]["state"] == by_created[1]["state"] == "completed", "children ran in order")
    c.expect(full["progress"] == {"stepsCompleted": 4, "stepsTotal": 4}, f"progress {full['progress']}")
    c.expect(op["effect"] == "unverified", f"every child effect reported-only: program effect must be unverified, is {op['effect']}")
    none = await _run(c, _program(c, templates["no_effect"]))
    c.expect(none["state"] == "completed" and none["effect"] == "none", f"a program with no effectful child has effect none: {none['state']}/{none['effect']}")


@check("programs.step-failure-stops", ["BHMS-PRG-011", "BHMS-PRG-016"], profile="programs")
async def step_failure(c: Context) -> None:
    """A failing step ends the program with its error; no later step starts; earlier effects stay recorded."""
    axis = c.axis()
    base = await c.counter(axis)
    op = await _run(c, _program(c, vectors("programs")["valid"]["failing"]))
    err = op.get("error") or {}
    c.expect(op["state"] == "failed" and err.get("bhmsCode") == "DEVICE_FAULT" and err.get("mayHaveActed") is True, f"program: {op['state']} {err}")
    full = await c.get_op(op["operationId"])
    c.expect([h["stepIndex"] for h in full["history"] if h.get("kind") == "step"] == [0, 1], "no step may start after the failing one")
    c.expect(await c.counter(axis) == base + 2, "exactly the first two steps reached the device")
    c.expect(full["progress"]["stepsCompleted"] == 1, f"progress after a failure at step 1: {full['progress']}")


@check("programs.observation-units", ["BHMS-PRG-001", "BHMS-PRG-005", "BHMS-PRG-010"], profile="programs")
async def observation_units(c: Context) -> None:
    """A saved measurement cannot silently become a setting in a different unit."""
    if tested_version() < "2027-01-15":
        c.not_applicable("observation conversion is available from 2027-01-15")
    axis = c.axis()
    read = {"kind": "read", "deviceId": axis, "property": "position", "fresh": True, "saveAs": "r"}
    move = {"kind": "invoke", "deviceId": axis, "action": "move_to", "arguments": {"position": 25}}
    convert = {"kind": "let", "expr": "${r}", "convertTo": "um", "saveAs": "um"}
    program = {"bhmsProgram": "2027-01-15", "name": "units", "description": "Read a position in micrometres",
               "input": {"type": "object", "additionalProperties": False, "properties": {}},
               "maxDurationMs": 15000, "steps": [move, read, convert], "output": {"um": "${um}"}}
    before, count = await c.operations_count(), await c.counter(axis)
    for steps, field in (
        ([move, {**read, "property": "temperature"}, {**move, "arguments": {"position": "${r.value}"}}],
         "program.steps[2].arguments.position"),
        ([move, read, {**convert, "convertTo": "s"}], "program.steps[2].convertTo"),
        ([move, read, convert, {**move, "arguments": {"position": "${um}"}}], "program.steps[3].arguments.position"),
    ):
        invalid = {**program, "steps": steps, "output": {}}
        response = await c.call("programs/run", {"program": invalid, "arguments": {}})
        c.refused(response, "UNIT_MISMATCH", field=field, what="known unit disagreement",
                  ids=("BHMS-PRG-001", "BHMS-PRG-005"))
    c.expect(await c.operations_count() == before and await c.counter(axis) == count,
             "invalid unit flow started a program or moved the axis", ("BHMS-PRG-001", "BHMS-PRG-005"))
    op = await _run(c, program)
    c.expect(op["state"] == "completed" and op.get("result") == {"um": 25000} and await c.counter(axis) == count + 1,
             f"expected one move and 25000 um, got {op}", ("BHMS-PRG-010",))


@check("programs.measurement-quality", ["BHMS-PRG-001", "BHMS-PRG-005", "BHMS-PRG-010", "BHMS-PRG-011"],
       profile="programs")
async def measurement_quality(c: Context) -> None:
    """An expired reading blocks the pulse. With a fresh reading the pulse runs but lacks a validity indicator."""
    if tested_version() < "2027-01-15":
        c.not_applicable("requireQuality is available from 2027-01-15")
    axis = c.axis()
    read = {"kind": "read", "deviceId": axis, "property": "position", "fresh": True, "saveAs": "r",
            "requireQuality": "valid"}
    pulse = {"kind": "invoke", "deviceId": axis, "action": "pulse", "arguments": {"count": 1}}
    program = {"bhmsProgram": "2027-01-15", "name": "quality", "description": "Check the counter before continuing.",
               "input": {"type": "object", "additionalProperties": False, "properties": {}},
               "maxDurationMs": 15000, "steps": [read, {**pulse, "maxSampleAgeMs": {"r": 5000}, "requireQuality": "valid"}, pulse]}
    before, count = await c.operations_count(), await c.counter(axis)
    old = {**program, "bhmsProgram": "2026-12-15", "steps": [pulse, read]}
    refused = await c.call("programs/run", {"program": old, "arguments": {}})
    c.refused(refused, "INVALID_ARGUMENT", field="program.steps[1].requireQuality", what="older program",
              ids=("BHMS-PRG-001", "BHMS-PRG-005"))
    forward = {**program, "steps": [pulse, {**pulse, "maxSampleAgeMs": {"r": 300}}, read]}
    refused = await c.call("programs/run", {"program": forward, "arguments": {}})
    c.refused(refused, "INVALID_ARGUMENT", field="program.steps[1].maxSampleAgeMs.r", what="forward sample reference",
              ids=("BHMS-PRG-001", "BHMS-PRG-005"))
    c.expect(await c.operations_count() == before and await c.counter(axis) == count,
             "validation occurred after work started", ("BHMS-PRG-001",))
    expired = await _run(c, {**program, "steps": [read, {"kind": "sleep", "durationMs": 40},
                                                 {**pulse, "maxSampleAgeMs": {"r": 20}}]})
    failure = expired.get("error") or {}
    c.expect((expired["state"], failure.get("bhmsCode"), failure.get("field"), failure.get("mayHaveActed")) ==
             ("failed", "STALE", "program.steps[2].maxSampleAgeMs.r", False) and await c.counter(axis) == count,
             f"expired observation did not stop the pulse before admission: {expired}", ("BHMS-PRG-010", "BHMS-PRG-011"))
    op = await _run(c, program)
    error = op.get("error") or {}
    c.expect((op["state"], error.get("bhmsCode"), error.get("mayHaveActed")) == ("failed", "STALE", True),
             f"missing validity did not fail the program: {op}", ("BHMS-PRG-010",))
    full = await c.get_op(op["operationId"])
    steps = [h for h in full["history"] if h["kind"] == "step"]
    c.expect([h["stepIndex"] for h in steps] == [0, 1] and await c.counter(axis) == count + 1,
             "the guarded pulse must run exactly once and be the last command", ("BHMS-PRG-011",))
    child = await c.get_op(steps[-1]["childOperationId"])
    c.expect(child["state"] == "completed" and "pulses" in child["result"],
             "lost the original completed action result", ("BHMS-PRG-010",))


@check("programs.verified-step", ["BHMS-PRG-001", "BHMS-PRG-010", "BHMS-PRG-011"], profile="programs",
       needs=("faults",))
async def verified_step(c: Context) -> None:
    """A program can make each dependent action conditional on the preceding action's verified effect."""
    if tested_version() < "2027-01-15":
        c.not_applicable("invoke.require is available from 2027-01-15")
    template = vectors("programs")["valid"]["verified_position"]
    axis, base = c.axis(), await c.counter(c.axis())
    invalid = _program(c, template)
    invalid["steps"][1]["require"] = {"effect": "verified"}
    count = await c.operations_count()
    refused = await c.call("programs/run", {"program": invalid, "arguments": {}})
    c.refused(refused, "UNSUPPORTED", field="program.steps[1].require", what="a later step cannot verify",
              ids=("BHMS-PRG-001",))
    c.expect(await c.operations_count() == count and await c.counter(axis) == base,
             "failed preflight admitted work before finding an unsupported requirement", ("BHMS-PRG-001",))

    program = _program(c, template)
    success = await _run(c, program)
    c.expect(success["state"] == "completed" and await c.counter(axis) == base + 2,
             "the verified move must enable the dependent pulse", ("BHMS-PRG-010",))
    await c.inject("encoder_disagrees")
    try:
        op = await _run(c, program)
    finally:
        await c.inject("none")
    error = op.get("error") or {}
    c.expect((op["state"], op["effect"], error.get("bhmsCode"), error.get("mayHaveActed")) ==
             ("failed", "unverified", "UNVERIFIED", True), f"unexpected program outcome {op}", ("BHMS-PRG-011",))
    full = await c.get_op(op["operationId"])
    steps = [h for h in full["history"] if h["kind"] == "step"]
    c.expect([h["stepIndex"] for h in steps] == [0] and await c.counter(axis) == base + 3,
             "the failing motion must be the last command", ("BHMS-PRG-011",))
    child = await c.get_op(steps[0]["childOperationId"])
    c.expect(child.get("require") == {"effect": "verified"} and child["state"] == "failed"
             and child.get("error", {}).get("bhmsCode") == "UNVERIFIED",
             f"lost verification requirement or child outcome {child}", ("BHMS-PRG-010",))
    observation = ((child.get("evidence") or {}).get("observations") or {}).get("position", {})
    c.expect((observation.get("evidence"), observation.get("quality"), observation.get("value")) ==
             ("measured", "valid", 25), f"lost the contradictory position measurement {observation}",
             ("BHMS-PRG-010",))


@check("programs.assert-and-wait-until", ["BHMS-PRG-013"], profile="programs", needs=("faults",))
async def assert_and_wait(c: Context) -> None:
    """A false assert fails with STALE and the message as hint; waitUntil never accepts invalid samples and times out."""
    templates = vectors("programs")["valid"]
    op = await _run(c, _program(c, templates["assert_false"]))
    err = op.get("error") or {}
    c.expect(op["state"] == "failed" and err.get("bhmsCode") == "STALE" and "conformance assert message" in err.get("hint", ""), f"false assert: {op['state']} {err}")
    await c.inject("sensor_invalid")
    op = await _run(c, _program(c, templates["wait_until_invalid"]))
    err = op.get("error") or {}
    c.expect(op["state"] == "failed" and err.get("bhmsCode") == "DEADLINE_EXCEEDED", f"waitUntil on an invalid sensor must time out: {op['state']} {err}")


@check("programs.cancel", ["BHMS-PRG-014"], profile="programs")
async def cancel(c: Context) -> None:
    """Cancelling a program stops further steps and forwards the cancellation to the running child."""
    axis = c.axis()
    base = await c.counter(axis)
    response = await c.call("programs/run", {"program": _program(c, vectors("programs")["valid"]["long"]), "arguments": {}})
    op = c.result(response)["operation"]
    for _ in range(100):  # the first step is running: its child exists and its command has reached the device
        kids = (await c.ok("operations/list", {"parentOperationId": op["operationId"]}))["operations"]
        if kids and await c.counter(axis) > base:
            break
        await asyncio.sleep(0.02)
    c.expect(kids, "the program never started its first step")
    await c.ok("operations/cancel", {"operationId": op["operationId"], "reason": "conformance"})
    final = await c.settle(op["operationId"], 8)
    c.expect(final["state"] == "canceled", f"a cancelled program ends canceled, ended {final['state']}")
    child = await c.settle(kids[0]["operationId"], 8)
    c.expect(child["state"] == "canceled", f"the running child must be cancelled too, ended {child['state']}")
    c.expect(await c.counter(axis) == base + 1, "no further step may start after the cancellation")


@check("programs.restart-never-resumes", ["BHMS-PRG-017"], profile="programs", needs=("restart", "durable"), timeout=60)
async def restart_never_resumes(c: Context) -> None:
    """No automatic resume by default. Exercise a second kill when opt-in recovery is advertised."""
    op = (await c.ok("programs/run", {"program": _program(c, vectors("programs")["valid"]["interrupted"]), "arguments": {}}))["operation"]
    for _ in range(100):
        current = await c.get_op(op["operationId"])
        if current["state"] == "running" and (current.get("progress") or {}).get("stepsCompleted") == 1:
            break
        await asyncio.sleep(0.02)
    else:
        c.expect(False, "the default program did not reach the pause after the first command")
    before_restart = await c.counter(c.axis())
    await c.reconnect_base(await c.target.restart(kill=True))
    await c.locate()
    settled = await c.get_op(op["operationId"])
    err = settled.get("error") or {}
    c.expect(settled["state"] == "failed" and err.get("bhmsCode") == "INTERNAL", f"a program interrupted between steps must end failed/INTERNAL: {settled['state']} {err}")
    c.expect("server restarted" in err.get("message", ""), f"the message should say the server restarted: {err.get('message')!r}")
    await asyncio.sleep(0.3)
    expected_counter = before_restart if c.is_gateway else 0
    c.expect(await c.counter(c.axis()) == expected_counter, "the restarted server resumed the program")
    final = await c.get_op(op["operationId"])
    c.expect(final["state"] == "failed", "a program must stay failed after restart")
    capabilities = c.caps.get("programs") or {}
    if capabilities.get("resumable"):
        await _restart_opt_in(c)
    if capabilities.get("v3"):
        await _restart_parallel(c)


async def _restart_parallel(c: Context) -> None:
    """Only the second branch has finished. Start order cannot establish completion order."""
    program = _program(c, vectors("programs")["valid"]["interrupted"])
    program.update(bhmsProgram="2026-12-15", name="conf_partial", steps=[
        {"kind": "parallel", "branches": [
            [{"kind": "sleep", "durationMs": 8000}],
            [{"kind": "read", "deviceId": c.axis(), "property": "counter", "fresh": True, "saveAs": "reference"}],
        ]},
    ])
    parent = (await c.ok("programs/run", {"program": program, "arguments": {}}))["operation"]["operationId"]
    for _ in range(100):
        current = await c.get_op(parent)
        if current["state"] == "running" and (current.get("progress") or {}).get("stepsCompleted") == 1:
            break
        await asyncio.sleep(0.02)
    else:
        c.expect(False, "the parallel program did not reach its first measurement")
    await c.reconnect_base(await c.target.restart(kill=True))
    await c.locate()
    final = await c.get_op(parent)
    error = final.get("error") or {}
    c.expect(final["state"] == "failed" and error.get("bhmsCode") == "INTERNAL",
             f"the interrupted parallel run did not settle: {final['state']} {error}")
    # The hint is free text. Require the correct index without prescribing the surrounding wording.
    c.expect(re.search(r"\b2\b", error.get("hint", "")) is not None, f"only stepIndex 2 finished: {error.get('hint')!r}")
    c.expect((final.get("progress") or {}).get("stepsCompleted") == 1, "restart lost the completed measurement")


async def _restart_opt_in(c: Context) -> None:
    """Persist a fresh observation, interrupt a pause and check both effect accounting and retry."""
    program = _program(c, vectors("programs")["valid"]["interrupted"])
    first, _, last = program["steps"]
    program.update(bhmsProgram="2026-12-15", resumable=True, name="conf_resume", steps=[
        first, {"kind": "read", "deviceId": c.axis(), "property": "counter", "fresh": True, "saveAs": "reference"},
        {"kind": "sleep", "durationMs": 2500}, last,
    ], output={"before": "${reference.value}"})
    initial = await c.counter(c.axis())
    request = {"program": program, "arguments": {}, "operationKey": c.unique("resume")}
    parent = (await c.ok("programs/run", request))["operation"]["operationId"]
    for _ in range(150):
        current = await c.get_op(parent)
        if current["state"] == "running" and (current.get("progress") or {}).get("stepsCompleted") == 2:
            break
        await asyncio.sleep(0.02)
    else:
        c.expect(False, "the opted-in program did not reach its reference checkpoint")
    c.expect(await c.counter(c.axis()) == initial + 1, "expected one command before the outage")
    await c.reconnect_base(await c.target.restart(kill=True))
    await c.locate()
    final = await c.settle(parent)
    c.expect(final["state"] == "completed", f"the opted-in program could not resume: {final.get('error')}")
    c.expect(final.get("result") == {"before": initial + 1}, "lost the observation saved before restart")
    replay = await c.ok("programs/run", request)
    c.expect(replay.get("replayed") and replay["operation"]["operationId"] == parent, "retry created another run")
    children = (await c.ok("operations/list", {"parentOperationId": parent, "limit": 10}))["operations"]
    c.expect(len(children) == 2 and all(op["state"] == "completed" for op in children),
             "the recovered program did not retain both completed children")
    # Rebooting the simulated device resets its physical counter. Upstreams outlive a gateway restart.
    expected = initial + 2 if c.is_gateway else 1
    c.expect(await c.counter(c.axis()) == expected, "unexpected command count after recovery and same-key retry")


@check("programs.reviewed-descriptions", ["BHMS-PRG-001", "BHMS-PRG-007", "BHMS-PRG-022", "BHMS-PRG-025"],
       profile="registry", needs=("faults",))
async def reviewed_descriptions(c: Context) -> None:
    """Reviewed program keys survive a description change, but an unreviewed new run cannot act."""
    if tested_version() < "2027-01-15":
        c.not_applicable("descriptionDigests is available from 2027-01-15")
    axis = c.axis()
    before = (await c.ok("devices/describe", {"deviceId": axis}))["description"]["digest"]
    program = _program(c, vectors("programs")["valid"]["verified_position"])
    program["name"] = "review_" + c.unique("p").replace("-", "_")
    program["descriptionDigests"] = {axis: before}
    info = (await c.ok("programs/register", {"program": program}))["info"]
    c.expect(info["digest"] == digest(program), "pins missing from the registered digest", ("BHMS-PRG-007",))
    key = c.unique()
    base = await c.counter(axis)
    original = await _run(c, program, operationKey=key)
    c.expect(original["state"] == "completed" and await c.counter(axis) == base + 2, "initial run failed")
    count = await c.operations_count()
    await c.inject("change_description")
    try:
        for _ in range(100):
            desc = (await c.ok("devices/describe", {"deviceId": axis}))["description"]
            if desc["digest"] != before:
                break
            await asyncio.sleep(.05)
        c.expect(desc["digest"] != before, "fixture did not publish a changed description")
        replay = await c.ok("programs/run", {"digest": info["digest"], "arguments": {}, "operationKey": key})
        c.expect(replay.get("replayed") and replay["operation"]["operationId"] == original["operationId"],
                 "the old key must still return the same operation", ("BHMS-PRG-022",))
        preview = await c.ok("programs/validate", {"program": program, "arguments": {}})
        issue = (preview.get("issues") or [preview.get("error") or {}])[0]
        c.expect(preview.get("valid") is False and issue.get("bhmsCode") == "STALE",
                 f"expected STALE during preflight, got {preview}", ("BHMS-PRG-025",))
        for method, inputs in (("programs/register", {"program": program}),
                               ("programs/run", {"digest": info["digest"], "arguments": {}, "operationKey": c.unique()})):
            error = c.refused(await c.call(method, inputs), "STALE", field=f"program.descriptionDigests.{axis}",
                              what=method, ids=("BHMS-PRG-001",))
            c.expect(error.get("bound") == desc["digest"], "missing current description digest", ("BHMS-PRG-001",))
        c.expect(await c.counter(axis) == base + 2 and await c.operations_count() == count,
                 "changed equipment received an unreviewed operation", ("BHMS-PRG-001",))
    finally:
        await c.inject("none")
        c._descriptions.clear()
        c._summaries = None


@check("programs.registry", ["BHMS-PRG-020", "BHMS-PRG-022", "BHMS-PRG-007"], profile="registry")
async def registry(c: Context) -> None:
    """Registration is content-addressed and immutable; unregistered digests are refused; inline and digest runs share
    one intent."""
    program = _program(c, vectors("programs")["valid"]["no_effect"])
    program["name"] = "conf_registry_" + c.unique("p").replace("-", "_")
    info = (await c.ok("programs/register", {"program": program}))["info"]
    c.expect(info["digest"] == digest(program), "the registered digest must equal the digest of the program object")
    again = (await c.ok("programs/register", {"program": program}))["info"]
    c.expect(again == info, "registering an already registered digest must return the same info")
    got = await c.ok("programs/get", {"digest": info["digest"]})
    c.expect(got["program"] == program and got["info"]["digest"] == info["digest"], "programs/get must return the registered program unchanged")
    listed = [p["digest"] async for p in _paged(c)]
    c.expect(info["digest"] in listed, "programs/list must include the registered program")
    if c.caps.get("extensions", {}).get(REGISTRY_EXTENSION, {}).get("search") is True:
        search = await c.ok(SEARCH_METHOD, {"text": "a " + program["name"].upper(), "limit": 1})
        c.expect(search["programs"] == [info], "registry search must locate the registered program before pagination")
        miss = await c.ok(SEARCH_METHOD, {"text": c.unique("nomatch"), "limit": 1})
        c.expect(miss["programs"] == [] and "nextCursor" not in miss, "a search miss must return an empty terminal page")
        bad_page = await c.call(SEARCH_METHOD, {"text": program["name"], "cursor": "not-a-search-cursor"})
        error = c.refused(bad_page, "INVALID_ARGUMENT", field="cursor", what="registry search with an invalid cursor")
        c.expect(bool((error.get("hint") or "").strip()), "a rejected search cursor needs a recovery hint")
    unknown = "sha256:" + "ab" * 32
    c.refused(await c.call("programs/get", {"digest": unknown}), "INVALID_ARGUMENT", field="digest", what="programs/get of an unregistered digest")
    c.refused(await c.call("programs/run", {"digest": unknown, "arguments": {}}), "INVALID_ARGUMENT", field="digest", what="programs/run of an unregistered digest")
    key = c.unique("prog-key")
    inline = (await c.ok("programs/run", {"program": program, "arguments": {}, "operationKey": key, "waitMs": 2000}))
    byte = (await c.ok("programs/run", {"digest": info["digest"], "arguments": {}, "operationKey": key, "waitMs": 2000}))
    c.expect(byte["replayed"] is True and byte["operation"]["operationId"] == inline["operation"]["operationId"],
             "an inline program and its registered digest with the same arguments are the same intent")


async def _paged(c: Context):
    cursor = None
    while True:
        page = await c.ok("programs/list", {"limit": 50, **({"cursor": cursor} if cursor else {})})
        for item in page["programs"]:
            yield item
        cursor = page.get("nextCursor")
        if not cursor:
            return


@check("programs.max-duration-enforced", ["BHMS-PRG-012"], profile="programs")
async def program_max_duration(c: Context) -> None:
    """The program's own maxDurationMs is enforced while a step waits behind busy work: it ends failed DEADLINE_EXCEEDED, the
    waiting step never starts."""
    import asyncio

    axis = c.axis()
    base = await c.counter(axis)
    busy = await c.invoke_op(axis, "slow_move", {"duration_ms": 2500})
    op = await _run(c, _program(c, vectors("programs")["valid"]["queued"]))
    err = op.get("error") or {}
    c.expect(op["state"] in ("failed", "unknown") and err.get("bhmsCode") == "DEADLINE_EXCEEDED",
             f"a program that exceeded its maxDurationMs must end failed/DEADLINE_EXCEEDED: {op['state']} {err}")
    await c.settle(busy["operationId"], 8)
    await asyncio.sleep(0.2)
    c.expect(await c.counter(axis) == base + 1, "the waiting step must not start after the program's time ran out")
