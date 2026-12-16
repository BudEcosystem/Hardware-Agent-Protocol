"""Transfer a reference power to a source and verify it on an independent simulated meter."""
import argparse
import asyncio
import json
import tempfile
from contextlib import AsyncExitStack
from pathlib import Path

from bhms import Range, Reading
from bhms.bridges import AgentBridge
from bhms.protocol.canonical import digest
from node_bridge import NodeBridge
from run_unit_lab import laboratory

# The flagged instruments deliberately report plausible numbers, even when unreliable.
# Each row specifies the indicators, whether to use a property and the independent oracle.
CASES = (
    ({"quality": "valid"}, False, True),
    ({"valid": True}, False, True),
    ({"quality": "valid", "valid": True}, False, True),
    ({"quality": "stale"}, False, False),
    ({"quality": "invalid"}, False, False),
    ({"quality": "unknown"}, False, False),
    ({"valid": False}, False, False),
    ({"quality": "invalid", "valid": True}, False, False),
    ({"quality": "valid", "valid": False}, False, False),
    ({"quality": "ok"}, False, False),
    ({"valid": 1}, False, False),
    ({"valid": "true"}, False, False),
    ({}, False, False),
    ({"quality": "valid"}, True, True),
    ({"quality": "stale"}, True, False),
    ({"quality": "invalid"}, True, False),
)


def mount(servers, slot, case, trace):
    flags, property_read, _ = case
    devices = {k: s.device(slot, name=f"{slot} {k}", capabilities=[f"lab.transfer.{k}"])
               for k, s in servers.items()}
    for d in devices.values():
        d.report_alive()
    power = 30 + int(slot[1:])
    applied = None

    if property_read:
        @devices["reference"].property(unit="mW", evidence="simulated")
        def sample() -> float:
            trace.append("read")
            return Reading(None if flags["quality"] == "invalid" else power, quality=flags["quality"])
    else:
        output = {"note": str, "value": "mW", **{k: "1" if type(v) is int else type(v) for k, v in flags.items()}}

        @devices["reference"].action(effect="reversible", idempotency="relative", max_duration_ms=2000,
                                     completion_evidence="reported", output=output)
        async def expose(ctx):
            trace.append("expose")
            return {"note": "diagnostic " * 40, "value": power, **flags}

    @devices["source"].action(effect="reversible", idempotency="absolute", max_duration_ms=2000,
                              completion_evidence="reported")
    async def set_level(ctx, level: Range(0, 200, unit="mW")):
        nonlocal applied
        applied = level
        trace.append(f"set {level}")
        return {}

    @devices["meter"].property(unit="mW", evidence="simulated")
    def response() -> float:
        trace.append("measure")
        return applied


def recipe(slot, read, guard):
    ref = "reference/" + slot
    first = (dict(kind="read", deviceId=ref, property="sample", fresh=True) if read
             else dict(kind="invoke", deviceId=ref, action="expose", arguments={}))
    if guard:
        first["requireQuality"] = "valid"
    return {"bhmsProgram": "2027-01-15", "name": "transfer", "description": "Match power and measure it.",
            "input": {"type": "object", "properties": {}, "additionalProperties": False},
            "maxDurationMs": 10000, "steps": [
                dict(first, saveAs="r"),
                {"kind": "invoke", "deviceId": "source/" + slot, "action": "set_level",
                 "arguments": {"level": "${r.value}"}},
                {"kind": "read", "deviceId": "meter/" + slot, "property": "response", "fresh": True, "saveAs": "m"},
                {"kind": "assert", "predicate": {"all": [
                    {"op": "eq", "left": "${m.quality}", "right": "valid"},
                    {"op": "eq", "left": "${m.value}", "right": "${r.value}"}]},
                 "message": "Source differs from reference."}],
            "output": {"response": "${m.value}"}}


async def experiment(folder, node, node_tools, guard):
    programs = {f"s{i:02d}": recipe(f"s{i:02d}", read, guard) for i, (_, read, _) in enumerate(CASES)}
    scopes = ["read", *("programs:run:" + digest(p) for p in programs.values())]
    async with laboratory(folder, node, scopes, cases=CASES, setup=mount) as lab, AsyncExitStack() as stack:
        client, url, token, traces = lab
        if node_tools:
            bridge = NodeBridge()
            await bridge.start(url, token, 60000, None, False)
            stack.push_async_callback(bridge.close)
        else:
            bridge = AgentBridge(client)
            stack.push_async_callback(bridge.aclose)
        catalog = (await bridge.call("bhms_find", {})).structured["devices"]
        assert {d["deviceId"] for d in catalog} == {role + "/" + s for s in programs for role in
                                                   ("reference", "source", "meter")}
        grammar = (await bridge.call("bhms_describe", {"topic": "program-grammar"})).structured["text"]
        assert "requireQuality" in grammar
        if guard:
            # The agent can run only reviewed digests. Deleting the guard changes that digest.
            for slot, read in (("s04", False), ("s14", True)):
                refused = await bridge.call("bhms_run_program", dict(
                    program=recipe(slot, read, False), operation_key="stripped-" + slot, wait_ms=6000))
                assert refused.is_error and refused.structured["error"]["bhmsCode"] == "UNAUTHORIZED", refused
                assert not refused.structured["error"]["mayHaveActed"] and not traces[slot]
        records = []
        for i, (slot, program) in enumerate(programs.items()):
            flags, read, usable = CASES[i]
            request = dict(program=program, operation_key="transfer-" + slot, wait_ms=6000)
            reply = await bridge.call("bhms_run_program", request)
            assert "operation" in reply.structured, reply.summary
            op = reply.structured["operation"]
            uid = op["operationId"]
            retry = (await bridge.call("bhms_run_program", request)).structured
            assert retry["replayed"] and retry["operation"]["operationId"] == uid
            children = (await client.operations_list(parent_operation_id=uid)).operations
            assert all(c.state == "completed" for c in children)
            warning = None
            if not read:
                child, = (c for c in children if c.action == "expose")
                view = await bridge.call("bhms_operation", {"operation_id": child.operation_id})
                result = view.structured["operation"]["result"]
                assert result == {"note": "diagnostic " * 40, "value": 30 + i, **flags}
                warning = "do not use" in view.summary
                assert warning == (bool(flags) and not usable), view.summary
            err = op.get("error", {})
            row = dict(flags=flags, state=op["state"], error=err.get("bhmsCode"), acted=err.get("mayHaveActed"),
                       trace=traces[slot], replayed=True, warning=warning, children=len(children))
            print(slot, row)
            records.append(row)
            if guard and not usable:
                assert op["state"] == "failed" and err["bhmsCode"] == "STALE", op
                assert err["mayHaveActed"] is (not read)
                assert traces[slot] == ["read" if read else "expose"]
                assert len(children) == int(not read)
            elif not read or flags["quality"] != "invalid":
                assert op["state"] == "completed" and op["result"] == {"response": 30 + i}, op
                assert traces[slot] == ["read" if read else "expose", f"set {30 + i}", "measure"]
                assert len(children) == 1 + int(not read)
            else:
                assert op["state"] == "failed" and traces[slot] == ["read"]
        return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--node", action="store_true")
    parser.add_argument("--node-tools", action="store_true")
    parser.add_argument("--guard", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bhms-polar-quality-", dir="/tmp") as root:
        rows = asyncio.run(experiment(Path(root), args.node, args.node_tools, args.guard))
    args.output.write_text(json.dumps(dict(simulated=True, guarded=args.guard, records=rows), indent=2) + "\n")
