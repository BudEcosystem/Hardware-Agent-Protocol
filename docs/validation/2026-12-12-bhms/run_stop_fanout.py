"""Stop a heterogeneous simulated positioning lab over the public agent tools."""
import argparse
import asyncio
import json
import os
import secrets
import tempfile
from collections import Counter
from contextlib import AsyncExitStack
from pathlib import Path

from bhms import DeviceServer
from bhms.bridges import AgentBridge
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.gateway.compact_bridge import gateway_policy
from bhms.runtime.authority import token_digest
from bhms.runtime.topology import ResourceTopology
from node_bridge import NodeBridge
from run_registry_lab import node_gateway

LIMITS = {"zero": 0, "small": 40, "medium": 300, "large": 12000}


def station(server, name, local, calls, ready, *, chain=False):
    pair = local.replace("carriage", "table")
    edges = {local: (pair,)} if local != pair else {}
    if chain and local.startswith("table"):
        index = int(local[5:])
        if index < 129:
            edges[local] = (f"carriage{index + 1}",)
    device = server.device(local, name=f"{name} {local}", resources=[local],
                           topology=ResourceTopology(stop_coupled_with=edges))
    device.report_alive()
    uid = name + "/" + local

    @device.on_stop(evidence="reported", max_duration_ms=10000)
    async def park(ctx):
        calls.append(uid)
        if name == "small" and local == "carriage0":
            await ready.wait()
        elif name == "medium":
            await asyncio.sleep(.015)


async def experiment(folder, node, node_tools, mode):
    calls, wire, servers, batches = [], {}, {}, []
    rack = mode in {"rack", "chain"}
    ready = asyncio.Event()
    async with AsyncExitStack() as stack:
        mounts = []
        for name, limit in LIMITS.items():
            if rack and name != "large":
                continue
            srv = DeviceServer(name, state_dir=folder / name, programs=False, policy=gateway_policy(), max_wait_ms=limit)
            if mode == "legacy":
                srv._extensions.pop("io.bhms/stop-scope.v1", None)
            servers[name] = srv
            for i in range(130 if rack else 6):
                for role in ("carriage", "table"):
                    station(srv, name, f"{role}{i}", calls, ready, chain=mode == "chain")
            socket = "inner" if mode == "nested" and name == "large" else name
            address = f"unix:{folder}/{socket}.sock"
            await srv.listen(address)
            stack.push_async_callback(srv.close)

            async def record(principal, params, ns=name, stop=srv.stopper.stop):
                wire.setdefault(ns, []).append(params.wait_ms)
                if rack:
                    batches.append(len(params.device_ids or []))
                rows = await stop(principal, params)
                if mode == "damaged":
                    # One missing, one contradictory and one well-formed report in the same reply.
                    rows = [s for s in rows if s["deviceId"] != "table0"]
                    axis = next(s for s in rows if s["deviceId"] == "carriage1")
                    rows.append(dict(axis, outcome="initiated", evidence="none"))
                return rows

            srv.stopper.stop = record
            if socket == "inner":
                hop = {"hop": {"scopes": ["admin"], "uids": [os.getuid()], "gateway": True}}
                middle = await stack.enter_async_context(Gateway(GatewayConfig(
                    id="relay", state_dir=folder / "hop", trust_same_uid=False, principals=hop,
                    upstreams=(UpstreamConfig(name="inner", url=address),))))
                address = f"unix:{folder}/{name}.sock"
                await middle.listen(address)
            mounts.append(UpstreamConfig(name=name, url=address))
        token = secrets.token_hex(24)
        grants = {"scoped": ["stop:large/*"], "partial": ["stop:large/carriage0", "stop:large/table1", "stop:large/carriage1"]}
        grants["nested"] = [scope.replace("large/", "large/inner/") for scope in grants["partial"]]
        scopes = ["read", *grants.get("partial" if mode == "legacy" else mode, ["stop"])]
        policy = {"observer": {"tokens": [token_digest(token)], "scopes": scopes}}
        if node:
            url = await stack.enter_async_context(node_gateway(folder, policy, 100, False, groups=servers))
        else:
            gw = await stack.enter_async_context(Gateway(GatewayConfig(id="fanout", state_dir=folder / "gateway",
                                                   trust_same_uid=False, principals=policy, upstreams=tuple(mounts))))
            listener = await gw.listen("ws://127.0.0.1:0")
            url = f"ws://127.0.0.1:{listener.address[1]}"
        client = await stack.enter_async_context(await Client.connect(url, token=token, strict=True))
        if node_tools:
            bridge = NodeBridge()
            await bridge.start(url, token, 60000, None, False)
        else:
            bridge = AgentBridge(client)
        stack.push_async_callback(bridge.close if node_tools else bridge.aclose)
        stack.callback(ready.set)
        ids = []
        query = {}
        while True:
            found = await bridge.call("bhms_find", query)
            ids.extend(d["deviceId"] for d in found.data["devices"])
            if not found.data.get("nextCursor"):
                break
            query = {"cursor": found.data["nextCursor"]}
        ids.sort()
        assert len(set(ids)) == len(ids) == (260 if rack else 48), len(ids)
        if mode == "damaged":
            args = {"device_ids": ["large/carriage0", "large/carriage1"]}
        elif mode == "chain":
            args = {"device_ids": ["large/carriage0"]}
        elif mode in {"all", "rack", "scoped", "partial", "legacy", "nested"}:
            args = {"all": True}
        else:
            args = {"device_ids": [d for d in ids if d.endswith("carriage0")
                                   and (mode == "mixed" or d.startswith("large/"))]}
        result = await bridge.call("bhms_stop", dict(reason="pause experiment", **args))
        ready.set()
        data = result.data or {}
        stops = {s["deviceId"]: s["outcome"] for s in data.get("stops", [])}
        assert len(stops) == len(data.get("stops", []))
        later = {}
        for device_id, outcome in stops.items():
            if outcome != "initiated":
                continue
            async with asyncio.timeout(3):
                for _ in range(60):
                    page = await client.events_read(device_id=device_id, types=["stop"])
                    later[device_id] = [e.data.get("outcome") for e in page.events if e.data]
                    if "confirmed" in later[device_id]:
                        break
                    await asyncio.sleep(.02)
        errors = {s["deviceId"]: [s["error"]["bhmsCode"], s["error"]["mayHaveActed"]]
                  for s in data.get("stops", []) if "error" in s}
        return {"mode": mode, "devices": len(ids), "request": args, "waits": wire, "later": later, "errors": errors,
                "outcomes": stops, "handlers": dict(Counter(calls)), "error": result.is_error,
                "summary": result.summary, **({"batches": batches} if rack else {})}


async def main(output, modes):
    report = {"simulated": True, "limits": LIMITS, "records": []}
    for node in (False, True):
        for tools in (False, True):
            for mode in modes:
                with tempfile.TemporaryDirectory(prefix="bhms-polar-stops-", dir="/tmp") as root:
                    row = await experiment(Path(root), node, tools, mode)
                row.update(gateway="node" if node else "python", tools="node" if tools else "python")
                print(row["gateway"], row["tools"], mode, len(row["handlers"]), Counter(row["outcomes"].values()),
                      row["error"], row["summary"], flush=True)
                report["records"].append(row)
    output.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--modes", nargs="+", choices=("mixed", "pair", "all", "rack", "chain", "scoped", "partial", "legacy", "nested", "damaged"),
                        default=("mixed", "pair", "all"))
    options = parser.parse_args()
    asyncio.run(main(options.output, options.modes))
