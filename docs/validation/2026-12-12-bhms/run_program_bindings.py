"""Replay reviewed photometry programs after changing instrument units under stable IDs."""
import argparse
import asyncio
import json
import secrets
import tempfile
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from bhms import DeviceServer, Range
from bhms.bridges import AgentBridge
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.gateway.compact_bridge import gateway_policy
from bhms.protocol.canonical import digest
from bhms.protocol.types import to_wire
from bhms.runtime.authority import token_digest
from run_registry_lab import node_gateway

SLOTS = tuple(f"station{i:02d}" for i in range(12))


def mount(servers, slot, changed, trace):
    i = SLOTS.index(slot)
    power = 120 + 10 * i  # independent source, microwatts
    reading_unit = "mW" if changed and i % 3 == 1 else "uW"
    output_unit = "nW" if changed and i % 3 == 2 else "uW"
    meter = servers["meter"].device(slot, name=f"{slot} reference")
    lamp = servers["lamp"].device(slot, name=f"{slot} illuminator")
    meter.report_alive()
    lamp.report_alive()
    emitted = 0.0

    @meter.property(unit=reading_unit, evidence="simulated")
    def reference() -> float:
        value = power / 1000 if reading_unit == "mW" else power
        trace.append(["sample", value, reading_unit])
        return value

    @lamp.property(unit=output_unit, evidence="measured")
    def emission() -> float:
        value = round(emitted * (1000 if output_unit == "nW" else 1), 8)
        trace.append(["monitor", value, output_unit])
        return value

    @lamp.action(effect="reversible", idempotency="absolute", max_duration_ms=2000,
                 completion_evidence="measured", verified_by=["emission"])
    async def match(ctx, level: Range(0, 300, unit=output_unit)):
        nonlocal emitted
        emitted = level / 1000 if output_unit == "nW" else level
        trace.append(["emit", emitted, "uW"])
        await ctx.verify("emission", lambda v: v == level)
        return {}


@asynccontextmanager
async def lab(root, route, principals, changed):
    traces = {s: [] for s in SLOTS}
    async with AsyncExitStack() as stack:
        servers = {n: DeviceServer(n, policy=gateway_policy(), state_dir=root / n, programs=False)
                   for n in ("meter", "lamp")}
        for slot in SLOTS:
            mount(servers, slot, changed, traces[slot])
        mounts = []
        for group, server in servers.items():
            address = f"unix:{root}/{group}.sock"
            await server.listen(address)
            stack.push_async_callback(server.close)
            mounts.append(UpstreamConfig(name=group, url=address))
        if route == "node":
            url = await stack.enter_async_context(node_gateway(root, principals, 100, False, groups=servers))
        else:
            config = GatewayConfig(id="optics", state_dir=root / "gateway", trust_same_uid=False,
                                   upstreams=tuple(mounts), principals=principals)
            gateway = await stack.enter_async_context(Gateway(config))
            listener = await gateway.listen("ws://127.0.0.1:0")
            url = f"ws://127.0.0.1:{listener.address[1]}"
        yield url, traces


async def review(client, slot, pinned):
    meter, lamp = f"meter/{slot}", f"lamp/{slot}"
    instruments = {k: (await client.devices_describe(k)).description for k in (meter, lamp)}
    assert instruments[meter].properties["reference"].schema_["x-bhms-unit"] == "uW"
    assert instruments[lamp].actions["match"].input["properties"]["level"]["x-bhms-unit"] == "uW"
    program = {"bhmsProgram": "2027-01-15", "name": "match_" + slot,
               "description": "Set lamp output to the reference reading in microwatts.",
               "input": {"type": "object", "properties": {}, "additionalProperties": False},
               "maxDurationMs": 5000,
               "steps": [{"kind": "read", "deviceId": meter, "property": "reference", "fresh": True, "saveAs": "r"},
                         {"kind": "invoke", "deviceId": lamp, "action": "match",
                          "arguments": {"level": "${r.value}"}, "require": {"effect": "verified"}}],
               "output": {"target": "${r.value}"}}
    reviewed = {name: d.digest for name, d in instruments.items()}
    if pinned:
        program["descriptionDigests"] = reviewed
    info = (await client.programs_register(program)).info
    assert info.digest == digest(program)
    return info.digest, reviewed


async def submit(bridge, address, key):
    result = await bridge.call("bhms_run_program", {"program_digest": address, "arguments": {},
                                                    "operation_key": key, "wait_ms": 5000})
    return result.structured


async def experiment(root, route, pinned):
    admin, token = secrets.token_hex(24), secrets.token_hex(24)
    principals = {"reviewer": {"tokens": [token_digest(admin)], "scopes": ["admin"]}}
    async with lab(root, route, principals, False) as (url, traces):
        async with await Client.connect(url, token=admin, strict=True) as reviewer:
            assert len((await reviewer.devices_list()).devices) == 24
            catalog = {slot: await review(reviewer, slot, pinned) for slot in SLOTS}
        assert not any(traces.values())
    grants = ["programs:run:" + address for address, _ in catalog.values()]
    principals["agent"] = {"tokens": [token_digest(token)], "scopes": ["read", *grants]}
    previous, records = {}, []
    for changed in (False, True):
        async with lab(root, route, principals, changed) as (url, traces):
            async with await Client.connect(url, token=token, strict=True) as agent:
                bridge = AgentBridge(agent)
                try:
                    for slot, (address, reviewed) in catalog.items():
                        assert not traces[slot]
                        saved = (await agent.programs_get(address)).program
                        program = to_wire(saved)
                        assert digest(program) == address
                        actual = {name: (await agent.devices_describe(name)).description.digest for name in reviewed}
                        updates = sorted(name for name in actual if actual[name] != reviewed[name])
                        preview = await agent.programs_validate(program, arguments={})
                        original = await submit(bridge, address, "original-" + slot)
                        op = original.get("operation", {})
                        assert op.get("effect") == "verified" and op["state"] == "completed", original
                        if not changed:
                            assert not updates and preview.valid and len(traces[slot]) == 3
                            previous[slot] = op
                            continue
                        assert original["replayed"] and previous[slot]["operationId"] == op["operationId"]
                        assert op["result"] == previous[slot]["result"] and not traces[slot]
                        reply = await submit(bridge, address, "next-" + slot)
                        error, fresh = reply.get("error", {}), reply.get("operation", {})
                        result = {"slot": slot, "program": address, "reviewed": reviewed, "actual": actual,
                                  "changed": updates, "preflight": preview.valid, "replayed": True,
                                  "referenceUw": op["result"]["target"], "trace": traces[slot],
                                  "effect": fresh.get("effect"), "error": error.get("bhmsCode"),
                                  "field": error.get("field"), "mayHaveActed": error.get("mayHaveActed")}
                        if updates:
                            issue = preview.issues[0] if preview.issues else preview.error
                            expected = "STALE" if pinned else "UNIT_MISMATCH"
                            field = f"program.descriptionDigests.{updates[0]}" if pinned else "program.steps[1].arguments.level"
                            assert not preview.valid and issue["bhmsCode"] == expected, preview
                            assert issue["field"] == error["field"] == field
                            assert not fresh and not traces[slot] and error["bhmsCode"] == expected, reply
                            assert not error["mayHaveActed"]
                        else:
                            assert preview.valid and fresh.get("effect") == "verified" and len(traces[slot]) == 3, reply
                        records.append(result)
                finally:
                    await bridge.aclose()
    mismatches = sum(bool(r["trace"]) and r["trace"][1][1] != r["referenceUw"] for r in records)
    assert mismatches == 0
    return {"simulated": True, "route": route, "pinned": pinned, "mismatches": mismatches, "records": records}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--node", action="store_true")
    parser.add_argument("--control", action="store_true", help="omit descriptionDigests in the reviewed programs")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bhms-polar-", dir="/tmp") as folder:
        report = asyncio.run(experiment(Path(folder), "node" if args.node else "python", not args.control))
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print({k: v for k, v in report.items() if k != "records"})
