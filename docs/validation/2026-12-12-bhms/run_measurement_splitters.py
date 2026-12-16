"""Port-dependent measurement planning and review in a 96-device lab."""
import argparse
import asyncio
import json
import math
from contextlib import aclosing
from pathlib import Path

from bhms import BhmsError
from bhms.bridges import AgentBridge
from bhms.bridges.ollama_tools import propose_measurements
from bhms.client.measurements import MeasurementCatalog
from bhms.protocol.canonical import digest
from bhms.protocol.types import to_wire
from run_changing_lab import ChangingSplitter, plan
from run_registry_lab import MODEL, PIN
from run_splitter_lab import lab

SCENARIOS = [(11, "stable"), (14, "stable"), (17, "stable"), (18, "stable"),
             (11, "switch"), (14, "planning"), (17, "input"), (18, "restore"), (14, "invalid")]


async def run(client, name, record, during_planning, saved):
    # A unique station is identified by an exact tag and the splitter capability contract.
    summaries = [to_wire(d) async for d in client.iter_devices(filter={"tag": name})]
    revision, refs = plan(summaries, name)
    selector, incoming, left, right = refs

    async def configuration():
        group = await client.read_consistent(revision, [selector], max_age_ms=1500, timeout=3)
        selected, = group.at_use()
        if selected.value not in ("left", "right"):
            raise ValueError("unexpected port")
        return group.after.epoch, group.after.value, selected.value

    first = await configuration()
    port = first[2]
    record.update(port=port, revision=first[1])
    # Include distractors. The ranked search matches every station, with three devices per page.
    descriptions = []
    args = {"text": name + " splitter"}
    async with aclosing(AgentBridge(client, catalog_page_size=3)) as bridge:
        for _ in range(3):
            page = await bridge.call("bhms_find", args)
            assert not page.is_error and len(page.data["devices"]) == 3
            for d in page.data["devices"]:
                desc = (await client.devices_describe(d["deviceId"])).description
                assert (desc.device_id, desc.digest) == (d["deviceId"], d["digest"])
                descriptions.append(desc)
            args["cursor"] = page.data["nextCursor"]
    catalog = MeasurementCatalog(descriptions)
    task = f"At the {name} splitter measure input power and then {port} output power, both in microwatts."
    record.update(task=task, choices=len(catalog.channels))
    if saved is None:
        proposal = await propose_measurements(catalog, task, model=MODEL, digest=PIN)
    else:
        proposal = catalog.plan({"measurements": saved["selection"]})
    record["selection"] = [] if not proposal else [
        {"device": c.device_id, "property": c.property, "unit": u} for c, u in proposal.requests]
    expected = (incoming, left if port == "left" else right)
    if not proposal or [(c.device_id, c.digest, c.property, u) for c, u in proposal.requests] != [
            (r.device_id, r.digest, r.property, "uW") for r in expected]:
        return "withheld"
    program = proposal.program
    checked = await client.programs_validate(program, arguments={})
    assert checked.valid and checked.digest == digest(program)
    during_planning()
    if await configuration() != first:
        return "changed-before"
    key = "measure-splitter"
    result = await client.programs_run(program=program, arguments={}, operation_key=key, wait_ms=5000)
    op = result.operation
    record.update(state=op.state)
    if op.state != "completed":
        record["error"] = op.error.bhms_code if op.error else None
        return "failed"
    a, b = proposal.readings(op, operation_key=key)
    if await configuration() != first:
        return "changed-during"
    assert a.unit == b.unit == "uW" and a.value > 0 and 0 <= b.value <= a.value
    record.update(input=a.value, output=b.value, percent=b.value * 100 / a.value)
    return "verified"


async def trial(gateway, seed, fault, saved):
    async with lab(gateway, seed, False, station_type=ChangingSplitter, programs=True) as (c, _, _, target, all_stations):
        target.fault, target.invalid = fault, fault == "invalid"
        record = dict(name=target.name, seed=seed, fault=fault)

        def interrupt():
            if fault == "planning":
                target.change(port="left" if target.active == "right" else "right")

        try:
            record["outcome"] = await run(c, target.name, record, interrupt, saved)
        except BhmsError as exc:
            assert fault == "switch" and exc.bhms_code == "STALE"
            record["outcome"] = "changed-at-selection"
        assert not any(s.trace for s in all_stations if s is not target)
        record.update(trace=target.trace, changes=target.changes)
        samples = [p for p, _ in target.trace if p in ("input_power", "left", "right")]
        if record["outcome"] == "withheld":
            assert not samples
        elif fault == "stable":
            assert record["outcome"] == "verified" and samples == ["input_power", target.active]
            assert math.isclose(record["percent"], target.share if target.active == "left" else 100 - target.share)
        elif fault in ("switch", "planning"):
            assert not samples and record["outcome"] == ("changed-before" if fault == "planning" else "changed-at-selection")
        elif fault == "invalid":
            assert record["outcome"] == "failed" and record["error"] == "STALE" and samples == ["input_power"]
        else:
            assert record["outcome"] == "changed-during" and samples == ["input_power", target.active]
        assert ("percent" in record) == (record["outcome"] == "verified")
        print(gateway, seed, fault, target.name, record["outcome"], record.get("percent"), flush=True)
        return record


async def main(output, replay):
    saved = json.loads(replay.read_text()) if replay else None
    result = {"simulated": True, "model": MODEL, "digest": PIN}
    for gateway in ("python", "node"):
        result[gateway] = [await trial(gateway, seed, fault, saved[gateway][i] if saved else None)
                           for i, (seed, fault) in enumerate(SCENARIOS)]
    if saved:
        assert result == saved
    output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--replay", type=Path)
    args = parser.parse_args()
    asyncio.run(main(args.output, args.replay))
