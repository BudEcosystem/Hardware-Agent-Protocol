"""Interrupt a photometry run through a second gateway. Use isolated fixtures and local sockets only."""
import argparse
import asyncio
import json
import os
import secrets
import sys
import tempfile
from collections import Counter
from contextlib import AsyncExitStack
from copy import deepcopy
from pathlib import Path

from bhms import Policy, token_digest
from bhms.bridges import AgentBridge
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.protocol.canonical import digest
from run_identity_lab import CHANNELS, meter
from run_operator_stop import joined
from run_program_lab import KEY, PROGRAM, inventory

PLAN = deepcopy(PROGRAM)


def qualify(steps):
    for step in steps:
        if "deviceId" in step:
            step["deviceId"] = "rack/" + step["deviceId"]
        for branch in step.get("branches", []):
            qualify(branch)


qualify(PLAN["steps"])
SCOPES = ["read", "programs:run:" + digest(PLAN)]
MODES = ("lost", "spare", "stop", "restore", "both", "gap", "returned", "quiet", "quietGap", "spareGap")
EPOCHS = ("epoch", "savedEpoch", "spareEpoch")


async def serve():
    config = json.loads(sys.stdin.readline())
    role = config["role"]
    assert role in ("rack", "lab")
    mounts = tuple(UpstreamConfig(**item) for item in config["mounts"])
    async with Gateway(GatewayConfig(id=role, state_dir=Path(config["root"]) / role, trust_same_uid=False,
                                     upstreams=mounts, principals=config["policy"])) as gw:
        listener = await gw.listen("ws://127.0.0.1:0")
        print(listener.address[1], flush=True)
        await asyncio.to_thread(sys.stdin.readline)


async def close(child):
    child.stdin.close()
    try:
        if child.returncode is None:
            assert await asyncio.wait_for(child.wait(), 8) == 0
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()


async def launch(root, stack, role, language, mounts):
    token = secrets.token_hex(24)
    principal = {"tokens": [token_digest(token)]}
    if role == "rack":
        policy = {"bridge": dict(principal, gateway=True, scopes=["admin"])}
    else:
        policy = {"agent": dict(principal, scopes=SCOPES)}
    config = {"root": str(root), "role": role, "mounts": mounts, "policy": policy}
    command = (["node", str(Path(__file__).with_name("serve_relay_lab.mjs"))] if language != "python" else
               [sys.executable, __file__, "--serve"])
    if language == "static":
        command.append("--static")
    env = {"PATH": os.environ["PATH"], "PYTHONPATH": os.environ["PYTHONPATH"], "BHMS_STATE_DIR": str(root / "state")}
    child = await asyncio.create_subprocess_exec(
        *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, env=env)
    stack.push_async_callback(close, child)
    child.stdin.write(json.dumps(config).encode() + b"\n")
    await child.stdin.drain()
    port = int(await asyncio.wait_for(child.stdout.readline(), 15))
    endpoint = dict(name=role, url=f"ws://127.0.0.1:{port}", token=token)
    client = await stack.enter_async_context(await Client.connect(endpoint["url"], token=token, strict=True))
    if role == "lab":
        assert client.server.principal.id == "agent" and set(client.server.principal.scopes) == set(SCOPES)
    return child, client, endpoint


async def kill(child):
    child.kill()
    assert await child.wait() == -9


async def observed(client, name, event_type):
    async with asyncio.timeout(4):
        while True:
            page = await client.events_read(device_id=name, types=[event_type])
            if page.events:
                return
            await asyncio.sleep(.01)


async def experiment(root, outer, inner, mode):
    counts, instruments, endpoints = Counter(), {}, {}
    (root / "stops").touch()
    bridge, operator = secrets.token_hex(24), secrets.token_hex(24)
    policy = Policy({"bridge": {"tokens": [token_digest(bridge)], "scopes": ["admin"], "gateway": True},
                     "operator": {"tokens": [token_digest(operator)], "scopes": ["stop:meter"]}}, trust_same_uid=False)

    async with AsyncExitStack() as stack:
        async def start(name, port=0):
            instance = instruments[name] = meter(root, name, policy, counts, with_stop=True)
            stack.push_async_callback(instance.close)
            server = await instance.listen(f"ws://127.0.0.1:{port}")
            endpoints[name] = dict(name=name, url=f"ws://127.0.0.1:{server.address[1]}", token=bridge)

        async def mount(servers):
            process, client, _ = await launch(root, stack, "lab", outer, [servers])
            agent = AgentBridge(client)
            stack.push_async_callback(agent.aclose)
            return process, client, agent

        def counters():
            return {name: counts[name] for name in CHANNELS}

        for name in [*CHANNELS, "spare"]:
            await start(name)
        rack, relay, url = await launch(root, stack, "rack", inner, list(endpoints.values()))
        lab, client, agent = await mount(url)
        found = await inventory(agent)
        assert found == sorted("rack/" + name + "/meter" for name in endpoints), (outer, inner, found)
        # Establish an observable, durable cursor on the control channel before admission.
        if mode not in ("quiet", "quietGap"):
            marker = "spare" if mode == "spareGap" else "control"
            instruments[marker].events.append("device.fault", device_id="meter", data={"code": "TEST_MARKER"})
            await observed(client, "rack/" + marker + "/meter", "device.fault")
        request = {"program": PLAN, "operation_key": KEY, "wait_ms": 0}
        initial = await agent.call("bhms_run_program", request)
        assert not initial.is_error, initial.summary
        uid = initial.data["operation"]["operationId"]
        await joined(client, uid)
        before = counters()
        assert before == {"dark": 1, "blank": 1, "control": 0, "sample": 0}
        both = mode in ("restore", "both", "gap", "quiet", "quietGap", "spareGap")
        stop = mode in ("stop", "both", "gap", "quiet", "quietGap")
        restart = both or mode in ("returned", "savedEpoch")
        if restart:
            await kill(lab)
        if both:
            await kill(rack)
        if mode in EPOCHS:
            name = "spare" if mode == "spareEpoch" else "dark"
            instruments[name].events.append("device.epoch", device_id="meter", data={"epoch": 2, "persistent": True})
            await observed(relay, name + "/meter", "device.epoch")
            if not restart:
                await observed(client, "rack/" + name + "/meter", "device.epoch")
        if mode in ("lost", "spare", "returned"):
            name = "spare" if mode == "spare" else "dark"
            await instruments[name].close()
            await observed(relay, name + "/meter", "device.offline")
            if mode == "returned":
                await start(name, int(endpoints[name]["url"].rsplit(":", 1)[-1]))
                async with asyncio.timeout(5):
                    while not any(d.device_id == "dark/meter" and d.status == "online"
                                  for d in (await relay.devices_list()).devices):
                        await asyncio.sleep(.02)
            else:
                await observed(client, "rack/" + name + "/meter", "device.offline")
        if mode == "spareGap":
            instruments["spare"].events.append("device.fault", device_id="meter", data={"code": "SPARE"})
            assert instruments["spare"].store.prune_events(2**63 - 1) >= 2
        if stop:
            async with await Client.connect(endpoints["control"]["url"], token=operator, strict=True) as person:
                assert person.server.principal.scopes == ["stop:meter"]
                report, = (await person.stop("stop photometry", device_ids=["meter"], wait_ms=500)).stops
                assert report.outcome == "confirmed"
            if mode in ("gap", "quietGap"):
                assert instruments["control"].store.prune_events(2**63 - 1) >= 2
        if both:
            rack, relay, url = await launch(root, stack, "rack", inner, list(endpoints.values()))
        if restart:
            lab, client, agent = await mount(url)
        reply = await agent.call("bhms_operation", {"operation_id": uid, "wait_ms": 7500})
        operation = reply.data["operation"]
        assert operation["state"] in ("completed", "failed", "canceled", "unknown"), operation
        after = counters()
        retry = await agent.call("bhms_run_program", request)
        assert retry.data["replayed"] and retry.data["operation"]["operationId"] == uid and counters() == after
        children = (await client.operations_list(parent_operation_id=uid)).operations
        assert all(c.state == "completed" for c in children)
        assert counts["spare"] == 0
        callbacks = (root / "stops").read_text().splitlines()
        assert callbacks == (["control"] if stop else [])
        return dict(lab=outer, rack=inner, mode=mode, before=before, after=after, callbacks=callbacks, replayed=True,
                    children=len(children), steps=operation["progress"]["stepsCompleted"], state=operation["state"],
                    error=operation.get("error", {}).get("bhmsCode"), result=operation.get("result"))


async def run(report, modes, hosts, racks):
    async def cases(lab, rack):
        results = []
        for mode in modes:
            # An externally mounted client has no reconnect loop of its own.
            if rack == "static" and mode == "returned":
                continue
            with tempfile.TemporaryDirectory(prefix="bhms-relay-", dir="/tmp") as folder:
                record = await experiment(Path(folder), lab, rack, mode)
                print(lab, rack, mode, record["state"], record["after"], flush=True)
                results.append(record)
        return results

    trials = await asyncio.gather(*(cases(lab, rack) for lab in hosts for rack in (racks or hosts)))
    report.write_text(json.dumps({"simulated": True, "records": sum(trials, [])}, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, nargs="?")
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--modes", nargs="+", choices=MODES + EPOCHS, default=MODES)
    parser.add_argument("--hosts", nargs="+", choices=("python", "node"), default=("python", "node"))
    parser.add_argument("--racks", nargs="+", choices=("python", "node", "static"))
    args = parser.parse_args()
    if not args.serve and not args.report:
        parser.error("the report path is required")
    asyncio.run(serve() if args.serve else run(args.report, args.modes, args.hosts, args.racks))
