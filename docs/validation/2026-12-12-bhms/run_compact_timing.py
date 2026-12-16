"""Compare reported freshness with delayed native C frames and actual writes on a second board."""
import argparse
import asyncio
import json
import os
import secrets
import tempfile
from contextlib import AsyncExitStack
from itertools import product
from pathlib import Path

from bhms.bridges import AgentBridge
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.gateway.compact_bridge import CompactBridge, CompactUpstream, Timing
from bhms.runtime.authority import token_digest
from bhms.testing.compact_endpoint import TO_DEVICE, TO_GATEWAY, NativeEndpoint, Wire
from bhms.transport import compact as cp
from bhms.transport.stdio import spawn_stdio
from node_bridge import NodeBridge
from run_compact_resets import BENCH, until

PUSH = ("delayed", "after", "reverse", "lost")
MATRIX = list(product((*PUSH, "on_time", "late", "retry"), (False, True)))


def level_reads(wire):
    return sum(frame.message.prop == 0 for frame in wire.sent(cp.Read, TO_DEVICE))


async def experiment(root, binary, *, node=False, node_tools=False):
    devices, links, peers, upstreams = {}, {}, {}, []
    token = secrets.token_hex(24)
    async with AsyncExitStack() as stack:
        for i in range(len(MATRIX)):
            for role in ("source", "copy"):
                name = f"{role}{i:02}"
                folder = root / name
                folder.mkdir()
                device = NativeEndpoint(binary, folder, "--publish-level")
                wire = Wire(device, str(folder / "wire.sock"))
                stack.push_async_callback(wire.close)
                await wire.start()
                bridge = CompactBridge(name, wire.url, BENCH, state_dir=folder / "bridge",
                                       require_session_tag=True, timing=Timing(probe=2, reply=.35, hello=.6))
                devices[name], links[name], peers[name] = device, wire, bridge
                upstreams.append(UpstreamConfig(name=name, connector=CompactUpstream(bridge)))
        config = GatewayConfig(state_dir=root / "gateway", trust_same_uid=False, upstreams=tuple(upstreams),
                               principals={"agent": {"tokens": [token_digest(token)], "gateway": node,
                                                     "scopes": ["read", "invoke:*/bench-rig/set_level"]}})
        gw = await stack.enter_async_context(Gateway(config))
        ws = await gw.listen("ws://127.0.0.1:0")
        url = f"ws://127.0.0.1:{ws.address[1]}"
        client = await stack.enter_async_context(await Client.connect(url, token=token, strict=True))
        await until(lambda: all(p.ready for p in peers.values()))
        async with asyncio.timeout(12):
            while len((await client.devices_list()).devices) != len(devices):
                await asyncio.sleep(.02)
        if node:
            transport = await spawn_stdio(["node", str(Path(__file__).with_name("serve_compact_gateway.mjs"))],
                                          env={"PATH": os.environ["PATH"], "TEST_SIM_URL": url, "TEST_SIM_TOKEN": token})
            client = await stack.enter_async_context(await Client.from_transport(transport, strict=True))
        if node_tools:
            agent = NodeBridge()
            await agent.start(url, token, 60000, None, False)
            stack.push_async_callback(agent.close)
        else:
            agent = AgentBridge(client)
            stack.push_async_callback(agent.aclose)
        inventory = (await agent.call("bhms_find", {})).structured["devices"]
        found = {d["deviceId"].split("/")[-2]: d["deviceId"] for d in inventory}
        assert set(found) == set(devices)

        async def write(name, counts, key):
            args = dict(device_id=found[name], action="set_level", arguments={"value": counts / 10},
                        operation_key=key + "-" + name, wait_ms=3000)
            reply = await agent.call("bhms_invoke", args)
            assert not reply.is_error and reply.structured["operation"]["state"] == "completed", reply.summary
            again = await agent.call("bhms_invoke", args)
            assert again.structured.get("replayed")
            assert devices[name].count(f"SET {counts} ") == 1

        async def read(name, prop="level", **params):
            reply = await agent.call("bhms_read", dict(device_id=found[name], property=prop, fresh=True, **params))
            assert not reply.is_error, reply.summary
            return reply.structured["observation"]["value"]

        async def transfer(source, target, batch, bound, fresh):
            # The controller sees only public tools. It must use the time bound and cannot inspect wire state.
            args = dict(device_id=found[source], max_age_ms=bound, fresh=fresh)
            if batch:
                args["properties"] = ["level", "offset"]
            else:
                args["property"] = "level"
            reply = await agent.call("bhms_read", args)
            result = reply.structured
            if reply.is_error:
                errors = result.get("errors") or {"level": result.get("error")}
                assert errors["level"]["bhmsCode"] == "STALE", reply.summary
                return "STALE", None
            obs = result["observations"]["level"] if batch else result["observation"]
            if obs["quality"] != "valid":
                return obs["quality"], None
            assert obs["evidence"] == "reported" and obs["unit"] == "1"
            assert obs["ageMs"] is not None and obs["ageMs"] <= bound
            await write(target, obs["value"], "match")
            return "applied", obs["sequence"]

        async def trial(i, mode, batch):
            source, target = f"source{i:02}", f"copy{i:02}"
            wire = links[source]
            original, final = 220 + i, 740 + i
            await write(source, original, "initial")
            retained = None
            if mode in PUSH:
                # A temperature READ triggers a second, unsolicited level VALUE. Store its exact frame.
                assert await read(source) == original
                wire.drop(TO_GATEWAY, match=lambda m: isinstance(m, cp.Value) and m.request == 0)
                assert await read(source, "temp") == 21.5
                await until(lambda: any(not s.delivered for s in wire.sent(cp.Value, TO_GATEWAY)))
                frame, = (s for s in wire.sent(cp.Value, TO_GATEWAY) if not s.delivered)
                assert frame.kind == cp.TELEMETRY and frame.message.age_ms == 3
                assert int.from_bytes(frame.message.raw, "little") == original
                await asyncio.sleep(.21)
                if mode in ("after", "reverse"):
                    await write(source, final, "change")
                    if mode == "reverse":
                        assert await read(source) == final
                before = level_reads(wire)
                wire.inject(TO_GATEWAY, frame.wire)
                await asyncio.sleep(.015)
                plain = (await client.properties_read(found[source], "level")).observation
                retained = dict(value=plain.value, bounded=plain.age_ms is not None, sequence=plain.sequence)
                if mode == "lost":
                    wire.drop(TO_GATEWAY, 2, match=lambda m: isinstance(m, cp.Value) and m.prop == 0)
                outcome, sequence = await transfer(source, target, batch, 120, False)
            else:
                before = level_reads(wire)
                # Delay a requested sample in transit. For retry, the first reply wins after retransmission.
                wire.hold(TO_GATEWAY)
                bound = 530 if mode == "on_time" else 120 if mode == "late" else 310
                task = asyncio.create_task(transfer(source, target, batch, bound, True))
                try:
                    await until(lambda: any(s.message.prop == 0 for s in wire.sent(cp.Value, TO_GATEWAY)))
                    await asyncio.sleep(.21 if mode != "retry" else .44)
                finally:
                    wire.release(TO_GATEWAY)
                outcome, sequence = await task
            requests = level_reads(wire) - before
            wire.clear_rules()  # independent readback is outside the link fault
            copied, actual = await read(target), await read(source)
            assert actual == (final if mode in ("after", "reverse") else original)
            assert devices[target].count("SET ") == int(outcome == "applied")
            assert devices[source].count("SET ") == 1 + int(actual == final)
            row = dict(mode=mode, batch=batch, retained=retained, requests=requests, outcome=outcome,
                       selected=sequence, copied=copied, actual=actual)
            expected = mode not in ("lost", "late", "retry")
            assert (outcome, copied) == (("applied", actual) if expected else ("STALE", 0)), row
            assert requests == {"lost": 2, "retry": 2, "reverse": 0}.get(mode, 1), row
            if mode in PUSH:
                assert retained["bounded"] is (mode in ("after", "reverse")), row
                assert retained["value"] == actual, row
                if expected:
                    assert sequence == 4, row
            print(i, row, flush=True)
            return row

        return [await trial(i, mode, batch) for i, (mode, batch) in enumerate(MATRIX)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    route = parser.add_mutually_exclusive_group()
    route.add_argument("--node", action="store_true")
    route.add_argument("--node-tools", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bhms-timing-", dir="/tmp") as tmp:
        rows = asyncio.run(experiment(Path(tmp), args.binary.resolve(strict=True), node=args.node,
                                      node_tools=args.node_tools))
    args.report.write_text(json.dumps(dict(simulated=True, records=rows), indent=2) + "\n")
