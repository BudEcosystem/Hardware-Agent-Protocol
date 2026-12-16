"""Delay a different required observation while a saved sample's lifetime runs down."""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

from bhms import Range
from bhms.bridges import AgentBridge
from bhms.protocol.canonical import digest
from run_sample_age_lab import laboratory, transfer


def mount(servers, slot, pause, trace):
    instruments = {name: server.device(slot) for name, server in servers.items()}
    monitor = servers["source"].device("status_" + slot)
    for device in [*instruments.values(), monitor]:
        device.report_alive()
    applied = None

    @instruments["reference"].property(unit="mW", evidence="simulated")
    def sample() -> float:
        trace.append("reference")
        return 40

    @monitor.property(unit="1", evidence="simulated")
    async def ready() -> int:
        trace.append("check")
        await asyncio.sleep(pause / 1000)
        return 1

    @instruments["source"].action(effect="reversible", idempotency="absolute", max_duration_ms=2000,
                                  requires_fresh=[dict(deviceId="status_" + slot, property="ready", maxAgeMs=5000)])
    async def set_level(ctx, level: Range(0, 200, unit="mW")):
        nonlocal applied
        applied = level
        trace.append(f"set {level}")
        return {}

    @instruments["meter"].property(unit="mW", evidence="simulated")
    def response() -> float:
        trace.append("measure")
        return applied


async def run(folder, node):
    pauses = [10, 450]
    programs = {f"s{i:02d}": transfer(f"s{i:02d}", False, 0, True) for i in range(len(pauses))}
    scopes = ["read", *("programs:run:" + digest(p) for p in programs.values())]
    async with laboratory(folder, node, scopes, cases=pauses, setup=mount) as (client, _, _, traces):
        bridge = AgentBridge(client)
        rows = []
        try:
            for i, (slot, program) in enumerate(programs.items()):
                request = dict(program=program, operation_key="admission-" + slot, wait_ms=5000)
                reply = await bridge.call("bhms_run_program", request)
                assert "operation" in reply.structured, reply.summary
                op = reply.structured["operation"]
                uid = op["operationId"]
                retry = (await bridge.call("bhms_run_program", request)).structured
                assert retry["replayed"] and retry["operation"]["operationId"] == uid
                children = (await client.operations_list(parent_operation_id=uid)).operations
                err = op.get("error", {})
                row = dict(delayMs=pauses[i], state=op["state"], error=err.get("bhmsCode"),
                           acted=err.get("mayHaveActed"), trace=traces[slot], children=len(children), replayed=True)
                print(node, row, flush=True)
                if pauses[i] > 250:
                    assert op["state"] == "failed" and err["bhmsCode"] == "DEADLINE_EXCEEDED", op
                    assert not err["mayHaveActed"] and not children and traces[slot] == ["reference", "check"], op
                else:
                    assert op["state"] == "completed" and op["result"] == {"response": 40}, op
                    assert len(children) == 1 and traces[slot] == ["reference", "check", "set 40", "measure"]
                rows.append(row)
        finally:
            await bridge.aclose()
    return rows


if __name__ == "__main__":
    results = {}
    for name in ("python", "node"):
        with tempfile.TemporaryDirectory(prefix="bhms-polar-age-", dir="/tmp") as root:
            results[name] = asyncio.run(run(Path(root), name == "node"))
    assert results["python"] == results["node"]
    Path(sys.argv[1]).write_text(json.dumps(dict(simulated=True, limitMs=250, results=results), indent=2) + "\n")
