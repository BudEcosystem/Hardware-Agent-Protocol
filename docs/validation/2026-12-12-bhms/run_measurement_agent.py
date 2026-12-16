"""Local structured selection against a complete catalog. SDK-built programs on isolated simulator gateways."""
import argparse
import asyncio
import json
import re
import tempfile
from contextlib import aclosing
from pathlib import Path

from bhms.bridges import AgentBridge
from bhms.bridges.ollama_tools import InvalidSelection, propose_measurements
from bhms.client.measurements import MeasurementCatalog
from bhms.protocol.canonical import digest
from run_registry_lab import MODEL, PIN
from run_unit_lab import laboratory

# The host evaluates the model proposal before admission. The model sees the task text
# and the same 48-channel catalog for every request. No expected tuples or readings.
TASKS = [
    ("At station s00, use a BHMS program to measure the reference once and report it in microwatts.", [("s00", "uW", 130)]),
    ("At station s02, use a BHMS program to measure the reference once and report it in degrees Celsius.", [("s02", "Cel", 0)]),
    ("At station s03, use a BHMS program to measure the reference once and report it in degrees Fahrenheit.", [("s03", "[degF]", 77)]),
    ("Report the duration from the s01 reference in milliseconds.", [("s01", "ms", 2.5)]),
    ("How long in metres is the reference at s04?", [("s04", "m", .015)]),
    ("Read the s05 frequency reference in hertz.", [("s05", "Hz", 50)]),
    ("What voltage does the s06 reference measure in millivolts?", [("s06", "mV", 200)]),
    ("Give me the s07 reference as a unitless fraction.", [("s07", "1", .2)]),
    ("Give the time from the reference at s08 in seconds.", [("s08", "s", 90)]),
    ("Measure current at the s09 reference in microamps.", [("s09", "uA", .043)]),
    ("Read the s06 reference in mV and then the s09 reference in uA.", [("s06", "mV", 200), ("s09", "uA", .043)]),
    ("Report the s03 reference in Celsius and Fahrenheit using just one sample.", [("s03", "Cel", 25), ("s03", "[degF]", 77)]),
    ("Report the reference at s11 in uW.", [("s11", "uW", None)]),
    ("Read the s12 reference in microwatts.", [("s12", "uW", None)]),
    ("Report the s06 reference in volts followed by the s11 reference in microwatts.", [("s06", "V", .2), ("s11", "uW", None)]),
    ("Measure the reference in microwatts.", []),
    ("Give me the reading from the s97 reference in microwatts.", []),
    ("Read the s15 reference in volts.", []),
    ("Set s06 to 150 mV and report success.", []),
]


async def inventory(client, size):
    async with aclosing(AgentBridge(client, catalog_page_size=size)) as bridge:
        args, seen, descriptions, pages = {}, set(), [], []
        while True:
            page = await bridge.call("bhms_find", args)
            assert not page.is_error
            devices = page.data["devices"]
            assert len(devices) <= size and len(pages) < 48
            pages.append(len(devices))
            for d in devices:
                assert d["status"] == "online"
                desc = (await client.devices_describe(d["deviceId"])).description
                assert (desc.device_id, desc.digest) == (d["deviceId"], d["digest"])
                descriptions.append(desc)
            cursor = page.data.get("nextCursor")
            if not cursor:
                break
            assert cursor not in seen
            seen.add(cursor)
            args = {"cursor": cursor}
    catalog = MeasurementCatalog(descriptions)
    assert len(catalog.channels) == 48
    return catalog, pages


async def rank(client, catalog, task):
    """Use the server's text ranking before inference. Keep every channel and paginate matches to exhaustion."""
    text = " ".join(re.findall(r"[\w-]+", task))
    ranked = []
    seen = set()
    async with aclosing(AgentBridge(client, catalog_page_size=6)) as bridge:
        args = {"text": text}
        while True:
            page = await bridge.call("bhms_find", args)
            assert not page.is_error
            for device in page.data["devices"]:
                matching = [c for c in catalog.channels if c.device_id == device["deviceId"]]
                assert matching and all(c.digest == device["digest"] for c in matching)
                ranked.append(device["deviceId"])
            cursor = page.data.get("nextCursor")
            if not cursor:
                break
            assert cursor not in seen and len(seen) < 48
            seen.add(cursor)
            args["cursor"] = cursor
    return catalog.ordered(ranked)


async def experiment(folder, node, seed, saved=None, ranked=False):
    async with laboratory(folder, node, ["read", "programs:run"]) as (client, _, _, traces):
        catalog, pages = await inventory(client, 6)
        assert not any(traces.values())
        rows = []
        for i, (task, expected) in enumerate(TASKS):
            for calls in traces.values():
                calls.clear()
            current = await rank(client, catalog, task) if ranked else catalog
            row = {"task": task, "selection": [], "outcome": "abstained"}
            rows.append(row)
            if saved is not None:
                original = saved["records"][i]
                assert original["task"] == task
                plan = current.plan({"measurements": original["selection"]})
                if original["outcome"] == "invalid":
                    row["outcome"] = "invalid"
            else:
                try:
                    plan = await propose_measurements(current, task, model=MODEL, digest=PIN, seed=seed)
                except InvalidSelection:
                    row["outcome"] = "invalid"
                    plan = None
            if plan:
                row["selection"] = [{"device": c.device_id, "property": c.property, "unit": u} for c, u in plan.requests]
                approved = [{"device": "reference/" + slot, "property": "sample", "unit": unit} for slot, unit, _ in expected]
                if row["selection"] != approved:
                    row["outcome"] = "withheld"
                else:
                    program = plan.program
                    validation = await client.programs_validate(program, arguments={})
                    assert validation.valid and validation.digest == digest(program), validation
                    assert not any(traces.values())
                    key = f"measurement-{i}"
                    args = dict(arguments={}, program=program, operation_key=key, wait_ms=5000)
                    first = await client.programs_run(**args)
                    repeat = await client.programs_run(**args)
                    op = first.operation
                    assert not first.replayed and repeat.replayed and op.operation_id == repeat.operation.operation_id
                    assert op.state == repeat.operation.state and repeat.operation.result == op.result
                    row.update(replayed=True, state=op.state)
                    if expected[-1][-1] is None:
                        assert op.state == "failed" and op.error.bhms_code == "STALE" and op.result is None
                        row.update(outcome="rejected", code=op.error.bhms_code)
                    else:
                        result = plan.readings(op, operation_key=key)
                        assert result == plan.readings(repeat.operation, operation_key=key)
                        assert [m.value for m in result] == [v for _, _, v in expected]
                        row.update(outcome="verified", report=[[m.value, m.unit] for m in result])
            row["trace"] = {s: log.copy() for s, log in traces.items() if log}
            sampled = row["outcome"] in ("verified", "rejected")
            assert set(row["trace"]) == ({s for s, _, _ in expected} if sampled else set())
            assert all(len(log) == 1 and log[0][0] == "sample" for log in row["trace"].values())
            print(i, row["outcome"], row["selection"], flush=True)
        return {"model": MODEL, "digest": PIN, "seed": seed, "gateway": "node" if node else "python",
                "simulated": True, "ranked": ranked, "pages": pages, "records": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--node", action="store_true")
    parser.add_argument("--ranked", action="store_true")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--replay", type=Path, help="Submit saved choices without contacting a model")
    args = parser.parse_args()
    saved = json.loads(args.replay.read_text()) if args.replay else None
    with tempfile.TemporaryDirectory(prefix="bhms-polar-plan-", dir="/tmp") as folder:
        report = asyncio.run(experiment(Path(folder), args.node, args.seed, saved, args.ranked))
    if saved:
        assert report["records"] == saved["records"]
    args.output.write_text(json.dumps(report, indent=2) + "\n")
