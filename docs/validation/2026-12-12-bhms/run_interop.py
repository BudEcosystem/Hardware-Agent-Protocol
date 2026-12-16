"""Exercise one Python agent across two independent simulated axis servers. No real device arguments."""
import asyncio
import shlex
import sys
from pathlib import Path

from bhms.bridges import AgentBridge
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.testing.memory import connect_in_process


async def experiment(agent: AgentBridge) -> None:
    async def call(tool, **args):
        reply = await agent.call(tool, args)
        if reply.is_error or not reply.data:
            raise AssertionError(f"{tool} failed: {reply.summary}")
        return reply.data

    found = await call("bhms_find", capability="bhms.axis.linear")
    axes = sorted(d["deviceId"] for d in found["devices"])
    assert axes == ["py/axis-1", "ts/axis-1"]
    resources = []
    for axis in axes:
        desc = (await call("bhms_describe", device_id=axis))["description"]
        fifo = desc["properties"]["fifo"]
        assert fifo["readEffect"] == "transaction" and fifo["requiresLease"]
        assert desc["properties"]["position"]["schema"]["x-bhms-unit"] == "mm"
        assert desc["actions"]["move_to"]["input"]["properties"]["position"]["x-bhms-unit"] == "mm"
        resources.extend(fifo["resources"])
    await call("bhms_lease", operation="acquire", resources=resources, ttl_ms=10000)
    try:
        position = 0
        for index, axis in enumerate(axes):
            data = await call("bhms_read", device_id=axis, properties=["fifo", "fifo", "counter"], fresh=True)
            sample = data["observations"]["fifo"]["value"]
            assert sample == 1 and data["observations"]["counter"]["value"] == 0
            # Each sample represents one synthetic step of 1 mm. The previous encoder sets the origin.
            target = position + sample
            args = dict(device_id=axis, action="move_to", arguments={"position": target}, require_verified=True)
            preview = await call("bhms_invoke", **args, dry_run=True)
            assert preview["admitted"] and "operation" not in preview
            key = f"move-{index}"
            first = await call("bhms_invoke", **args, operation_key=key, wait_ms=2000)
            again = await call("bhms_invoke", **args, operation_key=key, wait_ms=2000)
            op = first["operation"]
            assert op["state"] == "completed" and op["effect"] == "verified"
            assert again["replayed"] and again["operation"]["operationId"] == op["operationId"]
            after = await call("bhms_read", device_id=axis, properties=["position", "counter"], fresh=True)
            position = after["observations"]["position"]["value"]
            assert position == target and after["observations"]["counter"]["value"] == 1
            print(f"{axis}  position={position} mm  verified  one command")
    finally:
        await call("bhms_lease", operation="release")
    print(f"{agent.stats.calls} tool calls")


async def main() -> None:
    js = Path("sdk/typescript/dist/src/testing/conformanceDevice.js").resolve()
    if not js.is_file():
        raise RuntimeError("Build sdk/typescript first and run this script from the repository root.")
    commands = {"py": [sys.executable, "-m", "bhms.testing.conformance_device"], "ts": ["node", str(js)]}
    # TypeScript reports errors by property. An incomplete observation set must not look successful.
    async with await Client.connect("stdio:" + shlex.join([*commands["ts"], "--memory"]), strict=True) as direct:
        bridge = AgentBridge(direct)
        try:
            partial = await bridge.call("bhms_read", {"device_id": "axis-1", "properties": ["counter", "fifo"],
                                                       "fresh": True})
            assert partial.is_error and partial.data and partial.data["errors"]["fifo"]["bhmsCode"] == "LEASE_REQUIRED"
            assert partial.data["observations"]["counter"]["value"] == 0
            assert (await direct.request("x-conformance/counters"))["fifo_reads"] == 0
            print("Unleased batch flagged incomplete, counter preserved, zero samples consumed")
        finally:
            await bridge.aclose()
    mounts = tuple(UpstreamConfig(name=name, stdio=shlex.join([*cmd, "--memory", "--gateway"]))
                   for name, cmd in commands.items())
    print("Python gateway")
    async with Gateway(GatewayConfig(upstreams=mounts), memory=True) as gateway:
        async with await Client.from_transport(await connect_in_process(gateway.rpc), strict=True) as client:
            agent = AgentBridge(client, session_lease_tool=True)
            try:
                await experiment(agent)
            finally:
                await agent.aclose()
        for up in gateway.upstreams.values():
            counters = await up.call("x-conformance/counters", {})
            assert counters["counter"] == counters["fifo_reads"] == 1
            assert not (await up.call("leases/list", {}))["leases"]
    print("TypeScript gateway")
    gateway_script = Path(__file__).with_name("serve_ts_gateway.mjs").resolve()
    async with await Client.connect("stdio:" + shlex.join(["node", str(gateway_script)]), strict=True) as client:
        agent = AgentBridge(client, session_lease_tool=True)
        try:
            await experiment(agent)
        finally:
            await agent.aclose()
        for name in commands:
            counters = await client.request("x-conformance/counters", {"deviceId": f"{name}/axis-1"})
            assert counters["counter"] == counters["fifo_reads"] == 1
        assert not (await client.leases_list())["leases"]


if __name__ == "__main__":
    asyncio.run(main())
