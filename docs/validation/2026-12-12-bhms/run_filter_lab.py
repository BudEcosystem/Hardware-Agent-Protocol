"""Measure transmission across twelve simulated benches. The controller sees BHMS agent tools only."""
import argparse
import asyncio
import json
import os
import secrets
import tempfile
from contextlib import AsyncExitStack
from pathlib import Path

from bhms.bridges import AgentBridge
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.gateway.compact_bridge import CompactBridge, CompactUpstream, Timing, gateway_policy
from bhms.runtime.authority import token_digest
from bhms.server import DeviceServer
from bhms.testing.compact_endpoint import TO_DEVICE, NativeEndpoint, Wire
from bhms.transport import compact as cp
from bhms.transport.stdio import spawn_stdio
from node_bridge import NodeBridge

FILTER = Path(__file__).resolve().parents[3] / "sdk/c/tests/host/filter.sidecar.json"
CASES = ("nominal", "upper-edge", "lower-edge", "red-drift", "blue-drift", "unlocked",
         "both", "old-sample", "unknown-age", "invalid", "reported-value", "reported-result")
BANDS = (450, 500, 550, 600, 650)


def photometer(server, station, emitter, acquisitions):
    """Physical coupling in the simulator. The server has no access to the tuning command or its operation result."""
    dev = server.device(station, name=f"Transmission photometer {station}", tags=["simulated"],
                        capabilities=["bhms.test.photometer"], resources=[station])
    dev.report_alive()

    @dev.property(unit="1", evidence="simulated", description="Detector dark count")
    def dark() -> int:
        return 40

    @dev.property(unit="1", evidence="simulated", description="Reference count including dark signal")
    def reference() -> int:
        return 1040

    @dev.property(unit="1", evidence="simulated", description="Transmitted count including dark signal")
    def sample() -> int:
        # A triangular notch with minimum transmittance 0.2 at 550 nm.
        last = [line for line in emitter.effects() if line.startswith("TUNE ")][-1]
        peak, locked = map(int, last.split()[2:])
        acquisitions.append([peak / 10, bool(locked)])
        return 240 + min(700, abs(peak - 5500)) if locked else 40


def unique_minimum(readings):
    """A tied minimum cannot identify one wavelength."""
    minimum = min(v for _, v in readings)
    bands = [nm for nm, v in readings if v == minimum]
    return bands[0] if len(bands) == 1 else None


def agrees(observations, target):
    """Independently check the public readback before triggering a second instrument."""
    peak = observations.get("observed", {})
    lock = observations.get("locked", {})
    return (all(o.get("evidence") == "measured" and o.get("quality") == "valid" for o in (peak, lock))
            and type(peak.get("value")) in (float, int) and abs(peak["value"] - target) <= .5
            and lock.get("value") is True)


def sweep_program(filter_id, meter_id, *, require):
    """One program per station. It can see only its own filter and photometer."""
    steps, triplets = [], []
    for i, target in enumerate(BANDS):
        tune = {"kind": "invoke", "deviceId": filter_id, "action": "tune", "arguments": {"target": target}}
        if require:
            tune["require"] = {"effect": "verified"}
        steps.append(tune)
        triplet = []
        for prop in ("dark", "reference", "sample"):
            var = f"{prop}{i}"
            steps.append({"kind": "read", "deviceId": meter_id, "property": prop, "fresh": True, "saveAs": var})
            triplet.append("${" + var + "}")
        triplets.append(triplet)
    return {"bhmsProgram": "2027-01-15", "name": "sweep", "description": "Tune and measure transmission.",
            "input": {"type": "object", "properties": {}, "additionalProperties": False},
            "maxDurationMs": 30000, "steps": steps, "output": {"counts": triplets}}


async def run_sweep(call, slot, filter_id, meter_id, require):
    program = sweep_program(filter_id, meter_id, require=require)
    params = {"program": program, "arguments": {}, "operation_key": f"sweep-{slot}", "wait_ms": 15000}
    reply = await call("bhms_run_program", **params)
    op = reply["operation"]
    replay = await call("bhms_run_program", **params)
    assert replay["replayed"] and replay["operation"]["operationId"] == op["operationId"]
    assert replay["operation"]["state"] == op["state"]
    readings = []
    if op["state"] == "completed":
        for target, counts in zip(BANDS, op["result"]["counts"], strict=True):
            assert all(c["quality"] == "valid" and c["evidence"] == "simulated" for c in counts)
            dark, reference, sample = (c["value"] for c in counts)
            assert reference > dark and dark <= sample <= reference
            readings.append([target, (sample - dark) / (reference - dark)])
    else:
        assert op["state"] == "failed" and "result" not in op, op
    return slot, {"id": op["operationId"], "state": op["state"], "effect": op["effect"],
                  "error": op.get("error", {}).get("bhmsCode"), "replayed": True, "readings": readings,
                  "minimumNm": unique_minimum(readings) if op["effect"] == "verified" and readings else None}


async def inspect_program(client, row, require):
    """Check actual execution against the public journal after the controller has released the lease."""
    parent = (await client.operations_get(row.pop("id"))).operation
    steps = [step for step in parent.history if step.kind == "step"]
    children = [(await client.operations_get(step.child_operation_id)).operation
                for step in steps if step.child_operation_id]
    assert len(children) == len(row["commands"])
    assert all(c.parent_operation_id == parent.operation_id and c.key_origin == "derived" for c in children)
    assert all((c.require is not None and c.require.effect == "verified") == require for c in children)
    row["history"] = [h.step_index for h in steps]
    row["children"] = [[c.state, c.effect] for c in children]
    center = children[2]
    row["center"] = {"state": center.state, "effect": center.effect,
                     "error": center.error.bhms_code if center.error else None,
                     "mayHaveActed": center.error.may_have_acted if center.error else None}
    row["unverifiedSamples"] = sum(c.effect != "verified" for c in children[:len(row["acquired"])])


async def controller(call, programs=None):
    """Run the experiment without access to fault cases, server objects or the simulator's truth log."""
    if programs:
        grammar = await call("bhms_describe", topic="program-grammar")
        assert '"require":{"effect":"verified"}' in grammar["text"]
    devices = (await call("bhms_find"))["devices"]
    filters = {d["deviceId"].split("/")[-2]: d["deviceId"] for d in devices if "bhms.test.filter" in d["capabilities"]}
    meters = {d["deviceId"].split("/")[-1]: d["deviceId"] for d in devices if "bhms.test.photometer" in d["capabilities"]}
    assert len(filters) == len(meters) == 12 and filters.keys() == meters.keys()
    resources = []
    for device_id in filters.values():
        desc = (await call("bhms_describe", device_id=device_id))["description"]
        action = desc["actions"]["tune"]
        assert desc["deviceId"] == device_id and action["requiresLease"] and action["resources"]
        assert action["completionEvidence"] == "measured" and set(action["verifiedBy"]) == {"observed", "locked"}
        assert action["compact"]["checks"] == [{"property": "observed", "argument": "target", "tolerance": .5},
                                              {"property": "locked", "equals": True}]
        assert desc["properties"]["observed"]["schema"]["x-bhms-unit"] == "nm"
        resources.extend(action["resources"])
    await call("bhms_lease", operation="acquire", resources=resources, ttl_ms=30000)

    async def sweep(slot):
        readings = []
        center = None
        for target in BANDS:
            reply = await call("bhms_invoke", device_id=filters[slot], action="tune", require_verified=True,
                               arguments={"target": target}, operation_key=f"band-{slot}-{target}", wait_ms=5000)
            op = reply["operation"]
            obs = op.get("evidence", {}).get("observations", {})
            if target == 550:
                center = {"state": op["state"], "effect": op["effect"],
                          "error": op.get("error", {}).get("bhmsCode"),
                          "measurements": {k: [o["quality"], o["evidence"], o["value"]] for k, o in obs.items()}}
            if (op["state"], op["effect"]) != ("completed", "verified"):
                assert target == 550 and op["state"] == "failed" and op["effect"] == "unverified", op
                return slot, {"center": center, "readings": readings, "minimumNm": None}
            if not agrees(obs, target):
                raise RuntimeError(f"Verified tune disagrees with its evidence at {slot} for {target} nm")
            data = await call("bhms_read", device_id=meters[slot], properties=["dark", "reference", "sample"], fresh=True)
            signals = data["observations"]
            assert all(r["quality"] == "valid" and r["evidence"] == "simulated" for r in signals.values())
            dark, reference, sample = (signals[p]["value"] for p in ("dark", "reference", "sample"))
            assert reference > dark and dark <= sample <= reference
            readings.append([target, (sample - dark) / (reference - dark)])
        return slot, {"center": center, "readings": readings, "minimumNm": unique_minimum(readings)}

    try:
        if programs is not None:
            return dict(await asyncio.gather(*(run_sweep(call, s, filters[s], meters[s], programs)
                                               for s in sorted(filters))))
        return dict(await asyncio.gather(*(sweep(s) for s in sorted(filters))))
    finally:
        await call("bhms_lease", operation="release")


async def experiment(root, binary, node, node_tools, *, programs=None):
    devices, wires, peers, samples, upstreams = {}, {}, [], {}, []
    token = secrets.token_hex(24)
    description = json.loads(FILTER.read_text())
    async with AsyncExitStack() as stack:
        detectors = DeviceServer("photometers", policy=gateway_policy(), state_dir=root / "meters", programs=False)
        for i in range(len(CASES)):
            name = f"slot{i:02}"
            folder = root / name
            folder.mkdir()
            device = NativeEndpoint(binary, folder, "--scenario", str(i))
            wire = Wire(device, str(folder / "wire.sock"))
            stack.push_async_callback(wire.close)
            await wire.start()
            bridge = CompactBridge(name, wire.url, FILTER, require_session_tag=True, state_dir=folder / "bridge",
                                   timing=Timing(probe=.25, reply=.4, hello=.3))
            peers.append(bridge)
            devices[name], wires[name], samples[name] = device, wire, []
            photometer(detectors, name, device, samples[name])
            upstreams.append(UpstreamConfig(name=name, connector=CompactUpstream(bridge)))
        endpoint = f"unix:{root}/meters.sock"
        await detectors.listen(endpoint)
        stack.push_async_callback(detectors.close)
        upstreams.append(UpstreamConfig(name="meters", url=endpoint))
        scopes = ["read", "lease", "invoke:*/filter/tune"]
        if programs is not None and not node:
            scopes.append("programs:run")
        policy = {"controller": {"tokens": [token_digest(token)], "gateway": node,
                                 "scopes": scopes}}
        config = GatewayConfig(state_dir=root / "gateway", trust_same_uid=False,
                               upstreams=tuple(upstreams), principals=policy)
        gw = await stack.enter_async_context(Gateway(config))
        ws = await gw.listen("ws://127.0.0.1:0")
        url = f"ws://127.0.0.1:{ws.address[1]}"
        client = await stack.enter_async_context(await Client.connect(url, token=token, strict=True))
        async with asyncio.timeout(15):
            while not all(p.ready for p in peers) or len((await client.devices_list()).devices) != 24:
                await asyncio.sleep(.02)
        if node:
            io = await spawn_stdio(["node", str(Path(__file__).with_name("serve_compact_gateway.mjs"))],
                                   env={"PATH": os.environ["PATH"], "TEST_SIM_URL": url, "TEST_SIM_TOKEN": token,
                                        "TEST_SIM_FILTER": "1", "TEST_SIM_PROGRAM": str(int(programs is not None))})
            client = await stack.enter_async_context(await Client.from_transport(io, strict=True))
        if node_tools:
            agent = NodeBridge()
            await agent.start(url, token, 30000, None, False)
            stack.push_async_callback(agent.close)
        else:
            agent = AgentBridge(client, session_lease_tool=True)
            stack.push_async_callback(agent.aclose)
        pipe = asyncio.Lock()
        calls = {}

        async def call(tool, **arguments):
            calls[tool] = calls.get(tool, 0) + 1
            if node_tools:
                # One line in flight on the private host pipe. Sweeps interleave between tool calls.
                async with pipe:
                    reply = await agent.call(tool, arguments)
            else:
                reply = await agent.call(tool, arguments)
            assert not reply.is_error or (tool in ("bhms_invoke", "bhms_run_program") and
                                          "operation" in (reply.data or {})), reply.summary
            return reply.data

        results = await controller(call, programs)
        assert not (await client.leases_list()).leases
        for i, (name, row) in enumerate(results.items()):
            row["case"] = CASES[i]
            row["acquired"] = samples[name]
            row["commands"] = [list(map(int, line.split()[1:])) for line in devices[name].effects()
                               if line.startswith("TUNE ")]
            assert [c[0] for c in row["commands"]] == [10 * n for n in BANDS[:len(row["commands"])]]
            if programs is not None:
                await inspect_program(client, row, programs)
                assert row["history"] == list(range(len(row["commands"]) + 3 * len(samples[name])))
                if programs and i >= 3:
                    assert row["state"] == "failed" and row["error"] == "UNVERIFIED"
                    assert row["center"]["mayHaveActed"] is True and len(samples[name]) == 2
            if row.get("state") != "failed":
                assert len(samples[name]) == len(row["readings"])
            assert len(wires[name].sent(cp.Invoke, TO_DEVICE)) == len(row["commands"])
            requests = wires[name].sent(cp.Read, TO_DEVICE)
            assert all(r.message.fresh and r.delivered for r in requests)
            row["verificationReads"] = len(requests)
            row["badSamples"] = sum(not locked or abs(peak - target) > .5
                                    for (peak, locked), target in zip(samples[name], BANDS[:len(samples[name])],
                                                                     strict=True))
        mode = {} if programs is None else {"requireVerified": programs, "unverifiedSamples": sum(
            r["unverifiedSamples"] for r in results.values())}
        return {**mode, "route": "node-tools" if node_tools else "node" if node else "python", "simulated": True,
                "deviceCount": 24, "calls": calls,
                "filterDigest": cp.description_digest(description), "rows": list(results.values()),
                "badSamples": sum(row["badSamples"] for row in results.values()),
                "spectra": sum(row["minimumNm"] is not None for row in results.values())}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sim_filter", type=Path)
    parser.add_argument("report", type=Path)
    routes = parser.add_mutually_exclusive_group()
    routes.add_argument("--node", action="store_true", help="route through a second TypeScript gateway")
    routes.add_argument("--node-tools", action="store_true", help="use the TypeScript agent tool host")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--programs", action="store_true", help="run verified programs across instruments")
    mode.add_argument("--control", action="store_true", help="simulate programs without an effect requirement")
    args = parser.parse_args()
    programs = True if args.programs else False if args.control else None
    with tempfile.TemporaryDirectory(dir="/tmp") as directory:
        report = asyncio.run(experiment(Path(directory), args.sim_filter.resolve(strict=True), args.node, args.node_tools,
                                        programs=programs))
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print({k: v for k, v in report.items() if k != "rows"})
    if args.control:
        assert report["badSamples"] == 6 and report["unverifiedSamples"] == 9 and report["spectra"] == 3
        assert all(row["state"] == "completed" for row in report["rows"])
        raise SystemExit(0)
    if args.programs:
        assert report["unverifiedSamples"] == 0
    assert report["badSamples"] == 0 and report["spectra"] == 3
    assert all(row["minimumNm"] == 550 if i < 3 else row["center"]["error"] == "UNVERIFIED"
               for i, row in enumerate(report["rows"]))
