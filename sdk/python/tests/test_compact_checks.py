"""Measured evidence behind a Compact effect, with independent VALUEs after RESULT."""
import json
import struct
from copy import deepcopy

import pytest
from helpers.compact_rig import BENCH, ROOT
from helpers.compact_script import scripted_rig

from bhms.bridges.render import signature_block
from bhms.gateway.compact_bridge import CompactBridge
from bhms.protocol import schema
from bhms.protocol.errors import BhmsError
from bhms.protocol.types import ActionDescription, CompactCheck, to_wire
from bhms.transport import compact as cp

FILTER = json.loads((ROOT / "sdk/c/tests/host/filter.sidecar.json").read_text())


async def test_unrecognized_sensor_evidence_cannot_inherit_measured_from_description(tmp_path):
    legacy = deepcopy(BENCH)
    legacy["actions"]["set_level"].update(completionEvidence="measured", verifiedBy=["temp"])
    async with scripted_rig(tmp_path, sidecar=legacy) as (client, _, ep):
        ep.on[cp.Invoke] = lambda e, m: e.say(cp.Result(m.handle, cp.ST_COMPLETED, cp.EVIDENCE_MEASURED, 0, b"\x01"))
        ep.on[cp.Read] = lambda e, m: e.say(cp.Value(m.request, m.prop, cp.Q_VALID, 5, 1, 0, struct.pack("<f", 27.0)))
        op = (await client.actions_invoke("bench-rig", "set_level", {"value": 10}, wait_ms=3000,
                                          require={"effect": "verified"})).operation
        assert op.state == "failed" and op.effect == "unverified", to_wire(op)
        assert op.error.bhms_code == "UNVERIFIED"


def test_application_units_and_inclusive_decimal_boundaries():
    assert not cp.layout_problems(FILTER)
    action = FILTER["actions"]["tune"]
    assert to_wire(ActionDescription.model_validate(action)) == action
    schema.validate("CompactActionLayout", action["compact"])
    assert "checks=observed=target±0.5,locked=true" in signature_block(FILTER)
    peak, lock = cp.layouts_from_description(FILTER).actions["tune"].checks
    assert peak.matches(512.8, {"target": 512.3}) and peak.matches(511.8, {"target": 512.3})
    assert not peak.matches(512.800001, {"target": 512.3})
    assert not peak.matches(512.3, {}) and not peak.matches(float("nan"), {"target": 512.3})
    assert lock.matches(True, {}) and not lock.matches(1, {}) and not lock.matches(False, {})
    assert not peak.matches(True, {"target": 1})
    assert cp.EffectCheck("p", None, .1, .2).matches(.3, {})
    assert not cp.EffectCheck("p", None, .1, .2).matches(.30000000000000004, {})
    assert cp.EffectCheck("on", "enabled", None, 0).matches(False, {"enabled": False})


@pytest.mark.parametrize("entry", [
    {"property": "locked"},
    {"property": "locked", "argument": "target", "equals": True},
    {"property": "locked", "equals": None},
    {"property": "locked", "equals": True, "tolerance": 0},
    {"property": "observed", "equals": 550, "tolerance": -1},
    {"property": "observed", "argument": "target", "tolerance": False},
    {"property": "locked", "equals": True, "anything": 1},
])
def test_malformed_checks_are_closed_wire_objects(entry):
    with pytest.raises(ValueError):
        CompactCheck.model_validate(entry)
    with pytest.raises(BhmsError) as exc:
        schema.validate("CompactCheck", entry)
    assert exc.value.bhms_code == "INVALID_ARGUMENT"


@pytest.mark.parametrize("fault", [
    "empty", "partial", "duplicate", "unrelated", "unknown", "echo", "transaction", "argument", "unit",
    "bool", "nonfinite", "negative", "both", "unmeasured", "none", "unsupported", "wrongConstant", "null",
])
def test_invalid_check_refuses_a_sidecar_before_opening_the_line(fault):
    bad = deepcopy(FILTER)
    action = bad["actions"]["tune"]
    checks = action["compact"]["checks"]
    prop = bad["properties"]["observed"]
    if fault == "empty":
        checks.clear()
    elif fault == "partial":
        checks.pop()
    elif fault == "duplicate":
        checks[1] = checks[0]
    elif fault == "unrelated":
        action["verifiedBy"] = ["locked"]
    elif fault == "unknown":
        del bad["properties"]["locked"]
    elif fault == "echo":
        prop["evidence"] = "reported"
    elif fault == "transaction":
        prop["readEffect"] = "transaction"
    elif fault == "argument":
        checks[0]["argument"] = "missing"
    elif fault == "unit":
        prop["schema"]["x-bhms-unit"] = "mm"
    elif fault == "bool":
        checks[1]["tolerance"] = 0
    elif fault == "nonfinite":
        checks[0]["tolerance"] = float("inf")
    elif fault == "negative":
        checks[0]["tolerance"] = -1
    elif fault == "both":
        checks[0]["equals"] = 550
    elif fault == "unmeasured":
        action["completionEvidence"] = "reported"
    elif fault == "none":
        action["effect"] = "none"
    elif fault == "unsupported":
        checks[0]["expression"] = "x"
    elif fault == "wrongConstant":
        checks[1]["equals"] = 1
    else:
        checks[0]["argument"] = None
    assert "BHMS-DEV-070" in {code for code, _ in cp.layout_problems(bad)}
    with pytest.raises(cp.CompactError):
        cp.layouts_from_description(bad)
    with pytest.raises(ValueError, match="BHMS-DEV-070"):
        CompactBridge("bad", "unix:/unused", bad)


@pytest.mark.parametrize("require", [False, True])
@pytest.mark.parametrize("fault", ["valid", "displaced", "unlocked", "old", "unknown", "invalid", "reported"])
async def test_failed_checks_preserve_readback_and_never_retry_the_command(tmp_path, require, fault):
    async with scripted_rig(tmp_path, sidecar=FILTER) as (client, bridge, ep):
        lease = (await client.leases_acquire(["filter/band"], 10000)).lease
        calls = []

        def sample(e, m):
            calls.append(m.prop)
            assert m.fresh
            if m.prop == 1:
                e.say(cp.Value(m.request, 1, cp.Q_VALID, 0, 1, 0, bytes([fault != "unlocked"])))
                return
            if fault == "invalid":
                e.say(cp.Value(m.request, 0, cp.Q_INVALID, 0, 1, 0))
                return
            age = {"unknown": cp.AGE_UNKNOWN, "old": 1}.get(fault, 0)
            raw = struct.pack("<H", 5506 if fault == "displaced" else 5505)
            e.say(cp.Value(m.request, 0, cp.Q_VALID, int(fault == "reported"), 1, age, raw))

        ep.on[cp.Read] = sample
        ep.on[cp.Invoke] = lambda e, m: e.say(cp.Result(m.handle, cp.ST_COMPLETED, cp.EVIDENCE_MEASURED, 0))
        options = {"lease_id": lease.lease_id, "operation_key": "one-tune", "wait_ms": 5000}
        if require:
            options["require"] = {"effect": "verified"}
        try:
            first = await client.actions_invoke("filter", "tune", {"target": 550}, **options)
            op = to_wire(first.operation)
            assert op["effect"] == ("verified" if fault == "valid" else "unverified"), op
            assert op["state"] == ("failed" if require and fault != "valid" else "completed")
            if op["state"] == "failed":
                assert op["error"]["bhmsCode"] == "UNVERIFIED" and op["error"]["mayHaveActed"]
            readings = op["evidence"]["observations"]
            assert readings["locked"]["value"] == (fault != "unlocked")
            primary = readings["observed"]
            assert primary["quality"] == {"old": "stale", "unknown": "stale", "invalid": "invalid"}.get(fault, "valid")
            if fault == "displaced":
                assert primary["value"] == 550.6
            if fault == "unknown":
                assert primary["ageMs"] is None
            # Equipment has since returned to the target. Replaying the old receipt cannot resample or upgrade it.
            fault = "valid"
            replay = await client.actions_invoke("filter", "tune", {"target": 550}, **options)
            assert replay.replayed and replay.operation.operation_id == first.operation.operation_id
            assert to_wire(replay.operation)["evidence"] == op["evidence"]
            assert calls == [0, 1] and len(ep.of(cp.Invoke)) == 1
        finally:
            await client.leases_release(lease.lease_id)


async def test_conformance_fixture_exercises_the_wire_but_leaves_the_inspection_open(native, monkeypatch):
    from bhms.conformance.core import Status
    from bhms.conformance.runner import RunOptions, run

    for simulator, path in native.items():
        monkeypatch.setenv("BHMS_" + simulator.upper(), str(path))
    check = "compact.gateway-measured-effect"
    report = await run(RunOptions("compact-gateway", profiles=("compact",), strict=True, only=(check,), seed=7))
    assert not report.fatal
    result, = [r for r in report.checks if r.name == check]
    assert result.status is Status.PASSED, result.message
    requirement, = [r for r in report.rows if r.id == "BHMS-CMP-036"]
    assert requirement.checks == (check,) and requirement.status is Status.SKIPPED and not requirement.unproven
    assert "BHMS-CMP-036" in report.claims["compact"]["outstanding"]
