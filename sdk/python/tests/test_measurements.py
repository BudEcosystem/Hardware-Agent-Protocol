"""Measurement choices never define executable steps. Results must match a reviewed plan."""
from copy import deepcopy

import pytest

from bhms import DeviceServer
from bhms.client.measurements import MeasurementCatalog
from bhms.protocol.errors import BhmsError
from bhms.testing import connect


@pytest.fixture
async def lab():
    server = DeviceServer("lab", store=None)
    panel = server.device("t", name="Thermometer")
    meter = server.device("p", name="Power meter")
    reads = []

    @panel.property(unit="Cel", evidence="simulated")
    def temperature() -> float:
        reads.append("temperature")
        return 25.0

    @panel.property(unit="Cel", evidence="commanded")
    def desired() -> float:
        raise AssertionError

    @panel.property(unit="Cel", read_effect="transaction")
    def consume() -> float:
        raise AssertionError

    @panel.property()
    def label() -> str:
        raise AssertionError

    @meter.property(unit="mW", evidence="simulated", schema={"type": "number", "maximum": 1})
    def power() -> float:
        reads.append("power")
        return .13

    async with connect(server) as c:
        desc = [(await c.devices_describe(uid)).description for uid in ("t", "p")]
        yield c, MeasurementCatalog(desc), reads, desc


TEMP = {"device": "t", "property": "temperature", "unit": "[degF]"}
POWER = {"device": "p", "property": "power", "unit": "uW"}


async def test_only_numeric_passive_measurements_and_compatible_units(lab):
    _, cat, reads, desc = lab
    assert [c.property for c in cat.channels] == ["temperature", "power"]
    assert cat.ordered(["p", "unknown"]).channels == cat.channels[::-1]
    assert cat.choices()[0]["device"] == "t" and "Cel" in cat.choices()[0]["units"]
    assert cat.plan({"measurements": []}) is None
    for bad in (None, [], {}, {"measurements": [], "steps": []},
                *({"measurements": m} for m in [
                    [TEMP, TEMP], [{**TEMP, "property": "desired"}], [{**TEMP, "property": "consume"}],
                    [{**TEMP, "device": "p"}], [{**TEMP, "unit": "uW"}], [{**POWER, "unit": "bogus"}],
                    [{**POWER, "fresh": False}], [{**TEMP, "unit": {}}], [TEMP] * 129])):
        with pytest.raises(ValueError):
            cat.plan(bad)
    with pytest.raises(ValueError):
        MeasurementCatalog([desc[0], desc[0]])
    assert not reads


async def test_shared_samples_distinct_challenges_and_replay(lab):
    c, cat, reads, desc = lab
    choice = {"measurements": [TEMP, POWER, {**TEMP, "unit": "Cel"}]}
    plan = cat.plan(choice)
    assert not reads
    program = plan.program
    assert program["descriptionDigests"] == {d.device_id: d.digest for d in desc}
    steps = program["steps"]
    assert [s["kind"] for s in steps] == ["read", "let", "read", "let", "let"]
    assert steps[0]["challenge"] != steps[2]["challenge"] and steps[0]["fresh"] is True
    assert steps[1]["expr"] == steps[-1]["expr"]
    assert cat.plan(choice).program != program
    assert (await c.programs_validate(program)).valid and not reads
    program["steps"].clear()
    for replayed in (False, True):
        res = await c.programs_run(program=plan.program, arguments={}, operation_key="test", wait_ms=5000)
        assert res.replayed == replayed
        result = plan.readings(res.operation, operation_key="test")
        assert [(m.value, m.unit) for m in result] == [(77, "[degF]"), (130, "uW"), (25, "Cel")]
        assert result[0].observation == result[2].observation
    assert reads == ["temperature", "power"]


async def test_report_checks_operation_and_every_stored_observation(lab):
    c, cat, reads, _ = lab
    plan = cat.plan({"measurements": [TEMP, POWER]})
    op = (await c.programs_run(program=plan.program, arguments={}, operation_key="test", wait_ms=5000)).operation
    assert op.state == "completed"
    for patch in ({"program_digest": "wrong"}, {"state": "running"}, {"operation_key": "another"},
                  {"key_origin": "server"}, {"kind": "action"}, {"result": None}):
        with pytest.raises(BhmsError, match="substantiate"):
            plan.readings(op.model_copy(update=patch), operation_key="test")
    for key, replacement in (("challenge", "wrong"), ("unit", "W"), ("quality", "stale"), ("evidence", "commanded"),
                             ("value", True), ("value", float("inf")), ("value", .23)):
        result = deepcopy(op.result)
        result["r1"][key] = replacement
        with pytest.raises(BhmsError, match="substantiate"):
            plan.readings(op.model_copy(update={"result": result}), operation_key="test")
    forged = deepcopy(op.result)
    forged["r1"]["value"], forged["v1"] = 2, 2000
    with pytest.raises(BhmsError, match="substantiate"):
        plan.readings(op.model_copy(update={"result": forged}), operation_key="test")
    for patch in ({"v0": 78}, {"v1": None}, {"v1": True}, {"v0": float("nan")}, {"extra": 7}):
        with pytest.raises(BhmsError, match="substantiate"):
            plan.readings(op.model_copy(update={"result": {**op.result, **patch}}), operation_key="test")
    assert reads == ["temperature", "power"]
