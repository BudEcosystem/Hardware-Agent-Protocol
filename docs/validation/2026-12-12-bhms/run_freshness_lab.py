"""Route two simulated optical standards from measured transmission. Run both SDK gateways over stdio."""
import asyncio
import json
import shlex
import sys
from pathlib import Path

from bhms import DeviceServer, Range
from bhms.bridges import AgentBridge
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.gateway.compact_bridge import gateway_policy
from bhms.testing.memory import connect_in_process

NODE = str(Path(__file__).with_name("freshness_lab.mjs").resolve())


async def station():
    server = DeviceServer("reference-filter", store=None, policy=gateway_policy())
    meter = server.device("meter", resources=["lamp"])
    stage = server.device("stage", resources=["wheel"])
    meter.property(name="light", schema=Range(0, 1000, unit="lx"), evidence="simulated")
    action = dict(effect="reversible", idempotency="absolute", max_duration_ms=2000)
    count, accepted = 0, False

    @meter.action(**action)
    async def expose(ctx, illuminated: bool):
        await meter.publish("light", 400 if illuminated else None, quality="valid" if illuminated else "invalid")

    @stage.property(unit="1", evidence="simulated")
    def moves() -> int:
        return count

    @stage.property(evidence="simulated")
    def passed() -> bool:
        return accepted

    @stage.action(**action, requires_lease=True,
                  requires_fresh=[{"deviceId": "meter", "property": "light", "maxAgeMs": 10000}])
    def route(ctx, accept: bool):
        nonlocal count, accepted
        count += 1
        accepted = accept

    stage.report_alive()
    meter.report_alive()
    await server.serve()


async def experiment(client):
    agent = AgentBridge(client, session_lease_tool=True)
    refusals = 0

    async def call(tool, *, stale=False, **params):
        nonlocal refusals
        result = await agent.call(tool, params)
        if stale:
            assert result.is_error and result.error["bhmsCode"] == "STALE", result.summary
            assert result.error["field"] == "requiresFresh[0]" and not result.error["mayHaveActed"]
            refusals += 1
        else:
            assert not result.is_error and result.data, result.summary
        return result.data

    names = ("ref", "test")
    meters, resources, readings, routes = {}, [], {}, {}
    try:
        inventory = await call("bhms_find")
        assert len(inventory["devices"]) == 4
        for name in names:
            stage = f"{name}/stage"
            desc = (await call("bhms_describe", device_id=stage))["description"]
            route = desc["actions"]["route"]
            resources.extend(route["resources"])
            req, = route["requiresFresh"]
            assert req["deviceId"] == f"{name}/meter"
            meters[name] = dict(device_id=req["deviceId"], property=req["property"])
            routes[name] = dict(device_id=stage, action="route", arguments={"accept": True})
        await call("bhms_lease", operation="acquire", resources=resources, ttl_ms=30000)
        for name in names:
            # The second stage cannot use the first station's identically named reading.
            await call("bhms_invoke", **routes[name], dry_run=True, stale=True)
            await call("bhms_invoke", **routes[name], operation_key=f"route-{name}", stale=True)
            await call("bhms_invoke", device_id=meters[name]["device_id"], action="expose",
                       arguments={"illuminated": True}, operation_key=f"on-{name}", wait_ms=2000)
            obs = (await call("bhms_read", **meters[name], max_age_ms=10000))["observation"]
            assert obs["quality"] == "valid" and obs["unit"] == "lx" and obs["evidence"] == "simulated"
            readings[name] = obs["value"]
        for name in names:
            route = routes[name]
            accept = readings[name] / readings["ref"] >= 0.8
            route["arguments"]["accept"] = accept
            assert (await call("bhms_invoke", **route, dry_run=True))["admitted"]
            invocation = dict(**route, operation_key=f"route-{name}", wait_ms=2000)
            first = await call("bhms_invoke", **invocation)
            assert first["operation"]["state"] == "completed"
            await call("bhms_invoke", device_id=meters[name]["device_id"], action="expose",
                       arguments={"illuminated": False}, operation_key=f"off-{name}", wait_ms=2000)
            await call("bhms_invoke", **route, operation_key=f"next-{name}", stale=True)
            replay = await call("bhms_invoke", **invocation)
            assert replay["replayed"] and replay["operation"]["operationId"] == first["operation"]["operationId"]
            status = await call("bhms_read", device_id=route["device_id"], properties=["moves", "passed"], fresh=True)
            assert status["observations"]["moves"]["value"] == 1
            assert status["observations"]["passed"]["value"] is accept
        await call("bhms_lease", operation="release")
        assert not (await client.leases_list()).leases
        assert readings == {"ref": 400, "test": 160} and refusals == 6
        return {"lux": readings, "testTransmission": readings["test"] / readings["ref"],
                "accepted": [k for k in names if routes[k]["arguments"]["accept"]],
                "moves": 2, "staleRefusals": refusals, "replays": 2, "leasesRemaining": 0, "calls": agent.stats.calls}
    finally:
        await agent.aclose()


async def main():
    peers = {"ref": [sys.executable, str(Path(__file__).resolve())], "test": ["node", NODE]}
    mounts = tuple(UpstreamConfig(name=name, stdio=shlex.join([*args, "--station"])) for name, args in peers.items())
    async with Gateway(GatewayConfig(upstreams=mounts), memory=True) as gateway:
        async with await Client.from_transport(await connect_in_process(gateway.rpc), strict=True) as client:
            python = await experiment(client)
    async with await Client.connect("stdio:" + shlex.join(["node", NODE, "--gateway"]), strict=True) as client:
        node = await experiment(client)
    assert python == node
    print(json.dumps({"python": python, "node": node}, indent=2))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    asyncio.run(station() if sys.argv[1:] == ["--station"] else main())
