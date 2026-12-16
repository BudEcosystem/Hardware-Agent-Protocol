"""Calibrate independent reference, source and meter triples using the public agent tools on loopback."""
import argparse
import asyncio
import json
import secrets
import tempfile
from contextlib import AsyncExitStack, asynccontextmanager
from fractions import Fraction
from pathlib import Path

from bhms import DeviceServer, Range, Reading
from bhms.bridges import AgentBridge
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.gateway.compact_bridge import gateway_policy
from bhms.protocol.canonical import canonical
from bhms.runtime.authority import token_digest
from node_bridge import NodeBridge
from run_registry_lab import node_gateway

# Input unit, source unit, reference, independently specified conversion slope and offset, fault.
# The meter is calibrated in the original unit. Its oracle never calls either SDK's converter.
CASES = (
    ("mW", "uW", .13, 1000, 0, ""),
    ("us", "ms", 2500, ".001", 0, ""),
    ("[degF]", "Cel", 32, "5/9", "-160/9", ""),
    ("Cel", "[degF]", 25, "9/5", 32, ""),
    ("mm", "m", 15, ".001", 0, ""),
    ("kHz", "Hz", .05, 1000, 0, ""),
    ("V", "mV", .2, 1000, 0, ""),
    ("%", "1", 20, ".01", 0, ""),
    ("min", "s", 1.5, 60, 0, ""),
    ("nA", "uA", 43, ".001", 0, ""),
    ("mW", "uW", .8, 1000, 0, "limit"),
    ("mW", "uW", .14, 1000, 0, "invalid"),
    ("mW", "uW", .15, 1000, 0, "stale"),
    ("mW", "uW", .16, 1000, 0, "feedback"),
    ("mW", "uW", .17, 1000, 0, "meter"),
    ("ms", "V", 8, None, None, "dimension"),
)


def mount(servers, slot, case, trace):
    original, target, actual, factor, offset, fault = case
    devices = {k: s.device(slot, name=f"{slot} {k}", capabilities=[f"lab.calibration.{k}"],
                           resources=[f"{slot}/source"] if k == "source" else []) for k, s in servers.items()}
    for d in devices.values():
        d.report_alive()
    applied = None

    @devices["reference"].property(unit=original, evidence="simulated")
    def sample() -> float:
        trace.append(["sample", actual])
        if fault in ("invalid", "stale"):
            return Reading(None if fault == "invalid" else actual, quality=fault)
        return actual

    @devices["source"].property(unit=target, evidence="measured")
    def feedback() -> float:
        trace.append(["feedback", applied])
        return applied

    @devices["source"].action(effect="reversible", idempotency="absolute", max_duration_ms=2000,
                              requires_lease=True, resources=[f"{slot}/source"],
                              completion_evidence="measured", verified_by=["feedback"])
    async def set_level(ctx, level: Range(0, 200, unit=target)):
        nonlocal applied
        trace.append(["set", level])
        applied = level + int(fault == "feedback")
        await ctx.verify("feedback", lambda v: v == level)
        return {}

    @devices["meter"].property(unit=original, evidence="simulated")
    def response() -> float:
        observed = float((Fraction(str(applied)) - Fraction(offset)) / Fraction(factor))
        observed += int(fault == "meter")
        trace.append(["meter", observed])
        return observed


async def calibrate(bridge):
    """Build each recipe from descriptions. The agent sees neither CASES nor the instrument traces."""
    pipe = asyncio.Lock()

    async def call(name, **args):
        if isinstance(bridge, NodeBridge):
            async with pipe:
                result = await bridge.call(name, args)
        else:
            result = await bridge.call(name, args)
        assert not result.is_error or name == "bhms_run_program", result.summary
        return result.structured

    grammar = await call("bhms_describe", topic="program-grammar")
    assert "convertTo" in grammar["text"]
    catalog = (await call("bhms_find"))["devices"]
    stations = {}
    resources = []
    for device in catalog:
        role, = [c.split(".")[-1] for c in device["capabilities"] if c.startswith("lab.calibration.")]
        name = device["deviceId"]
        view = (await call("bhms_describe", device_id=name))["description"]
        stations.setdefault(name.rsplit("/", 1)[1], {})[role] = view
        if role == "source":
            resources.extend(view["actions"]["set_level"]["resources"])

    async def run(slot, instruments):
        ref, src, meter = (instruments[r] for r in ("reference", "source", "meter"))
        action = src["actions"]["set_level"]
        unit = ref["properties"]["sample"]["schema"]["x-bhms-unit"]
        target = action["input"]["properties"]["level"]["x-bhms-unit"]
        assert action["completionEvidence"] == "measured" and target != unit
        assert meter["properties"]["response"]["schema"]["x-bhms-unit"] == unit
        pins = {d["deviceId"]: d["digest"] for d in instruments.values()}
        program = {"bhmsProgram": "2027-01-15", "name": "match", "description": "Match and check the reference.",
                   "input": {"type": "object", "properties": {}, "additionalProperties": False},
                   "maxDurationMs": 10000, "descriptionDigests": pins,
                   "steps": [
                       {"kind": "read", "deviceId": ref["deviceId"], "property": "sample", "fresh": True, "saveAs": "r"},
                       {"kind": "invoke", "deviceId": src["deviceId"], "action": "set_level",
                        "arguments": {"level": "${r.value}"}, "require": {"effect": "verified"}},
                       {"kind": "read", "deviceId": meter["deviceId"], "property": "response", "fresh": True, "saveAs": "m"},
                       {"kind": "assert", "predicate": {"all": [
                           {"op": "eq", "left": "${m.quality}", "right": "valid"},
                           {"op": "eq", "left": "${m.value}", "right": "${r.value}"}]},
                        "message": "External meter disagrees with the reference."}],
                   "output": {"response": "${m.value}"}}
        control = await call("bhms_run_program", program=program, operation_key=f"plain-{slot}", wait_ms=5000)
        assert "operation" not in control and control["error"]["bhmsCode"] == "UNIT_MISMATCH", control
        assert control["error"]["field"] == "program.steps[1].arguments.level"
        assert not control["error"]["mayHaveActed"]
        program["steps"][1]["arguments"]["level"] = "${goal}"
        program["steps"].insert(1, {"kind": "let", "expr": "${r}", "convertTo": target, "saveAs": "goal"})
        program["output"]["goal"] = "${goal}"
        args = dict(program=program, operation_key=f"converted-{slot}", wait_ms=5000)
        answer = await call("bhms_run_program", **args)
        op = answer.get("operation", {})
        error = op.get("error") or answer.get("error") or {}
        again = await call("bhms_run_program", **args)
        if op:
            assert again.get("replayed") and again["operation"]["operationId"] == op["operationId"], again
        else:
            assert again["error"]["bhmsCode"] == error["bhmsCode"]
        return slot, {"units": [unit, target], "control": control["error"]["bhmsCode"], "state": op.get("state", "refused"),
                      "effect": op.get("effect"), "error": error.get("bhmsCode"), "result": op.get("result"),
                      "replayed": bool(op)}

    assert len(stations) == len(resources) == len(set(resources))
    await call("bhms_lease", operation="acquire", resources=sorted(resources), ttl_ms=60000)
    try:
        return dict(await asyncio.gather(*(run(slot, desc) for slot, desc in stations.items())))
    finally:
        await call("bhms_lease", operation="release")


@asynccontextmanager
async def laboratory(folder, node, scopes, *, cases=CASES, setup=mount):
    async with AsyncExitStack() as stack:
        servers = {k: DeviceServer(k, state_dir=folder / k, programs=False, policy=gateway_policy())
                   for k in ("reference", "source", "meter")}
        traces = {f"s{i:02d}": [] for i in range(len(cases))}
        for slot, case in zip(traces, cases, strict=True):
            setup(servers, slot, case, traces[slot])
        mounts = []
        for name, server in servers.items():
            address = f"unix:{folder}/{name}.sock"
            await server.listen(address)
            stack.push_async_callback(server.close)
            mounts.append(UpstreamConfig(name=name, url=address))
        token = secrets.token_hex(24)
        policy = {"agent": {"tokens": [token_digest(token)], "scopes": scopes}}
        if node:
            url = await stack.enter_async_context(node_gateway(folder, policy, 100, False, groups=servers))
        else:
            config = GatewayConfig(id="calibrate", state_dir=folder / "gateway", trust_same_uid=False,
                                   principals=policy, upstreams=tuple(mounts))
            gateway = await stack.enter_async_context(Gateway(config))
            listener = await gateway.listen("ws://127.0.0.1:0")
            url = f"ws://127.0.0.1:{listener.address[1]}"
        client = await stack.enter_async_context(await Client.connect(url, token=token, strict=True))
        yield client, url, token, traces
        assert not any(s.leases.active() for s in servers.values())


async def experiment(folder, node, node_tools):
    scopes = ["read", "lease", "programs:run", "invoke:source/*/set_level"]
    async with laboratory(folder, node, scopes) as (client, url, token, traces), AsyncExitStack() as stack:
        if node_tools:
            bridge = NodeBridge()
            await bridge.start(url, token, 60000, None, False)
            stack.push_async_callback(bridge.close)
        else:
            bridge = AgentBridge(client, session_lease_tool=True)
            stack.push_async_callback(bridge.aclose)
        rows = await calibrate(bridge)
        assert not (await client.leases_list()).leases
        for slot, case in zip(traces, CASES, strict=True):
            rows[slot].update(trace=traces[slot], case=case[-1] or "match")
            print(slot, rows[slot])
        return dict(sorted(rows.items()))


def verify(rows):
    for row, case in zip(rows.values(), CASES, strict=True):
        unit, target, value, factor, offset, fault = case
        assert row["units"] == [unit, target]
        if fault == "dimension":
            assert (row["state"], row["error"], row["trace"]) == ("refused", "UNIT_MISMATCH", [])
            continue
        trace = [["sample", value]]
        expected = float(Fraction(str(value)) * Fraction(factor) + Fraction(offset))
        if fault not in ("limit", "invalid", "stale"):
            trace.extend([["set", expected], ["feedback", expected + int(fault == "feedback")]])
            if fault != "feedback":
                trace.append(["meter", value + int(fault == "meter")])
        assert row["trace"] == trace and row["replayed"], row
        if fault:
            code, effect = {"invalid": ("STALE", "none"), "stale": ("STALE", "none"),
                            "limit": ("OUT_OF_RANGE", "none"), "meter": ("STALE", "verified"),
                            "feedback": ("UNVERIFIED", "unverified")}[fault]
            assert (row["state"], row["error"], row["effect"]) == ("failed", code, effect), row
        else:
            assert row["state"] == "completed" and row["effect"] == "verified"
            assert row["result"] == {"goal": expected, "response": value}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--node", action="store_true")
    parser.add_argument("--node-tools", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bhms-polar-units-", dir="/tmp") as root:
        records = asyncio.run(experiment(Path(root), args.node, args.node_tools))
    verify(records)
    report = json.loads(canonical({"simulated": True, "records": records}))
    args.output.write_text(json.dumps(report, indent=2) + "\n")
