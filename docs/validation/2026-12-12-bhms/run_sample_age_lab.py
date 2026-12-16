"""Check saved reference ages when transferring a setting after a delay."""
import argparse
import asyncio
import json
import tempfile
from contextlib import AsyncExitStack
from pathlib import Path

from bhms.bridges import AgentBridge
from bhms.protocol.canonical import digest
from node_bridge import NodeBridge
from run_quality_lab import mount, recipe
from run_unit_lab import laboratory


# Each row is a separate reference, source and independent meter.
CASES = [(wait, pause) for wait in (False, True) for pause in (0, 25, 425, 600)]


def transfer(slot, wait, pause, guard):
    program = recipe(slot, True, True)
    first, action, *rest = program["steps"]
    if wait:
        first = dict(kind="waitUntil", deviceId="reference/" + slot, property="sample", saveAs="r",
                     timeoutMs=1000, predicate=dict(op="gt", left="${observed.value}", right=0))
    else:
        first["maxAgeMs"] = 250
    delay = [dict(kind="sleep", durationMs=pause)] if pause else []
    # Deliberately keep the static test in both versions.
    check = dict(kind="assert", predicate=dict(op="le", left="${r.ageMs}", right=250),
                 message="The initial measurement already exceeded the budget.")
    if guard:
        action["maxSampleAgeMs"] = {"r": 250}
    program["steps"] = [first, *delay, check, action, *rest]
    return program


async def experiment(folder, node, node_tools, guard):
    programs = {f"s{i:02d}": transfer(f"s{i:02d}", wait, pause, guard)
                for i, (wait, pause) in enumerate(CASES)}
    scopes = ["read", *("programs:run:" + digest(p) for p in programs.values())]
    setup = [({"quality": "valid"}, True, True)] * len(CASES)
    async with laboratory(folder, node, scopes, cases=setup, setup=mount) as lab, AsyncExitStack() as stack:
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
        if guard:
            grammar = (await bridge.call("bhms_describe", {"topic": "program-grammar"})).structured["text"]
            assert "maxSampleAgeMs" in grammar
            stripped = await bridge.call("bhms_run_program", dict(
                program=transfer("s02", *CASES[2], False), operation_key="stripped", wait_ms=6000))
            assert stripped.is_error and stripped.structured["error"]["bhmsCode"] == "UNAUTHORIZED", stripped
            assert not stripped.structured["error"]["mayHaveActed"] and not traces["s02"]
        records = []
        for i, (slot, program) in enumerate(programs.items()):
            wait, pause = CASES[i]
            request = dict(program=program, operation_key="transfer-" + slot, wait_ms=6000)
            reply = await bridge.call("bhms_run_program", request)
            assert "operation" in reply.structured, reply.summary
            op = reply.structured["operation"]
            uid = op["operationId"]
            retry = (await bridge.call("bhms_run_program", request)).structured
            assert retry["replayed"] and retry["operation"]["operationId"] == uid
            children = (await client.operations_list(parent_operation_id=uid)).operations
            err = op.get("error", {})
            row = dict(step="waitUntil" if wait else "read", pauseMs=pause, state=op["state"],
                       error=err.get("bhmsCode"), acted=err.get("mayHaveActed"), trace=traces[slot],
                       children=len(children), replayed=True)
            print(slot, row, flush=True)
            records.append(row)
            if guard and pause > 250:
                assert op["state"] == "failed" and err["bhmsCode"] == "STALE" and not err["mayHaveActed"], op
                assert "maxSampleAgeMs.r" in err["field"] and not children and traces[slot] == ["read"], op
            else:
                assert op["state"] == "completed" and op["result"] == {"response": 30 + i}, op
                assert len(children) == 1 and children[0].state == "completed"
                assert traces[slot] == ["read", f"set {30 + i}", "measure"]
        return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--node", action="store_true")
    parser.add_argument("--node-tools", action="store_true")
    parser.add_argument("--guard", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bhms-polar-age-", dir="/tmp") as root:
        rows = asyncio.run(experiment(Path(root), args.node, args.node_tools, args.guard))
    args.output.write_text(json.dumps(dict(simulated=True, guarded=args.guard, limitMs=250, records=rows), indent=2) + "\n")
