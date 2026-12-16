"""Use BHMS tools to calibrate independent virtual Bluetooth lights to the same measured illuminance."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import tempfile
from pathlib import Path

from bhms.bridges.core import AgentBridge
from bhms.client import Client
from bhms.extensions.discovery import DISCOVERY_EXT_ID, DiscoveryExtension
from bhms.gateway import Gateway, GatewayConfig
from bhms.gateway.ble import BleSettings
from bhms.protocol.errors import BhmsError
from bhms.runtime.authority import token_digest
from bhms.runtime.elicitation import ELICITATION_META_KEY
from bhms.testing.ble import CENTRAL, rack

PROFILE = Path(__file__).resolve().parents[3] / "examples/bhms/ble/optical-tile.json"
COMMISSION = DISCOVERY_EXT_ID + "/candidates/commission"


async def calibrate(agent, target):
    """The controller has only the public tool interface and a target in lux."""
    calls = 0

    async def tool(name, **params):
        nonlocal calls
        calls += 1
        reply = await agent.call(name, params)
        if reply.is_error:
            raise RuntimeError(reply.summary)
        return reply.data

    sequences = {}

    async def light(uid):
        nonce = secrets.token_hex(16)
        obs = (await tool("bhms_read", device_id=uid, property="illuminance",
                          fresh=True, max_age_ms=500, challenge=nonce))["observation"]
        assert obs["quality"] == "valid" and obs["ageMs"] <= 500 and obs["evidence"] == "simulated"
        assert obs["challenge"] == nonce and obs["unit"] == "lx" and obs["acquiredAt"]
        epoch, seq = sequences.get(uid, (obs["epoch"], -1))
        assert obs["epoch"] == epoch and obs["sequence"] > seq
        sequences[uid] = epoch, obs["sequence"]
        return obs["value"]

    async def write(uid, value, stage):
        args = dict(device_id=uid, action="set_level", arguments={"value": value},
                    operation_key=f"{uid.split('/')[0]}-{stage}", wait_ms=2500)
        result = (await tool("bhms_invoke", **args))["operation"]
        assert result["state"] == "completed" and result["result"]["acknowledged"]
        if stage == "target":
            repeated = await tool("bhms_invoke", **args)
            assert repeated["replayed"] and repeated["operation"]["operationId"] == result["operationId"]

    async def adjust(uid):
        baseline = await light(uid)
        try:
            await write(uid, 20, "probe")
            trial = await light(uid)
            assert trial > baseline
            requested = round(20 * (target - baseline) / (trial - baseline), 1)
            assert 0 < requested <= 80
            await write(uid, requested, "target")
            actual = await light(uid)
            assert abs(actual - target) <= 0.7
            row = {"id": uid, "baselineLx": baseline, "probeLx": trial, "commandPercent": requested, "resultLx": actual}
        finally:
            await write(uid, 0, "off")
        row["restoredLx"] = await light(uid)
        assert row["restoredLx"] == baseline
        return row

    devices = sorted(c["deviceId"] for c in (await tool("bhms_find", capability="bhms.test.illumination"))["devices"])
    resources = []
    for uid in devices:
        desc = (await tool("bhms_describe", device_id=uid))["description"]
        assert desc["properties"]["illuminance"]["schema"]["x-bhms-unit"] == "lx"
        assert desc["actions"]["set_level"]["requiresLease"]
        resources.extend(desc["resources"])
    assert devices
    await tool("bhms_lease", operation="acquire", resources=resources, ttl_ms=30000)
    try:
        # Keep the lease until every station, including a failing one, has finished cleanup.
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(adjust(uid)) for uid in devices]
        rows = [task.result() for task in tasks]
    finally:
        await tool("bhms_lease", operation="release")
    return rows, calls


async def run(work, count, target):
    settings = BleSettings.load(dict(hci="usb:0", address=CENTRAL, bonds="bonds",
                                     profiles=[str(PROFILE)], scan_ms=300), work)
    token = secrets.token_hex(24)
    config = GatewayConfig(state_dir=work / "gw", trust_same_uid=False, principals={
        "operator": {"uids": [os.getuid()], "scopes": ["admin"]},
        "agent": {"tokens": [token_digest(token)], "scopes": ["read", "lease", "invoke:light*/tile/set_level"],
                  "bounds": {f"light{i}/tile/set_level": {"value": {"maximum": 80}} for i in range(count)}},
    })
    async with rack(settings, count) as (radio, tiles):
        for tile in tiles:
            await radio.pair(tile.address, tile.compare)
        await radio.close()
        gateway = Gateway(config)
        DiscoveryExtension(ble=radio, usb_serial_dir=work / "empty").attach(gateway)
        async with gateway:
            operator_url = f"unix:{work}/operator.sock"
            await gateway.listen(operator_url)
            ws = await gateway.listen("ws://127.0.0.1:0")
            async with await Client.connect(operator_url) as admin, await Client.connect(
                    f"ws://127.0.0.1:{ws.address[1]}", token=token, strict=True) as client:
                agent = AgentBridge(client, discovery_tool=True, session_lease_tool=True)
                candidates = (await agent.call("bhms_candidates", {"scan": True})).data["candidates"]
                assert len(candidates) == count and all(c["hasBleProfile"] for c in candidates)
                assert not (await client.devices_list()).devices and not any(t.host.connections for t in tiles)
                rows = (await admin.request(DISCOVERY_EXT_ID + "/candidates/list", {}))["candidates"]
                assert len(rows) == count
                for i, row in enumerate(sorted(rows, key=lambda c: c["ble"]["address"])):
                    pin = row["ble"]["bindingFingerprint"]
                    args = {"candidateId": row["candidateId"], "expectedFingerprint": pin,
                            "upstreamName": f"light{i}", "trustTier": "commissioned-bounded"}
                    try:
                        await client.request(COMMISSION, args)
                    except BhmsError as exc:
                        assert exc.bhms_code == "UNAUTHORIZED"
                    else:
                        raise AssertionError("agent could commission a device")
                    form = (await admin.request(COMMISSION, args))["elicitation"]
                    answer = {"action": "accept", "requestState": form["requestState"],
                              "data": {"approved": True, "confirm_fingerprint": pin}}
                    assert (await admin.request(COMMISSION, {**args, "_meta": {ELICITATION_META_KEY: answer}}))["commissioned"]
                results, calls = await calibrate(agent, target)
                assert len(results) == count
                assert all(t.level == 0 and len(t.writes) == 3 and t.reads == 4 for t in tiles)
                assert not (await admin.leases_list()).leases
                return {"targetLx": target, "toolCallsIncludingDiscovery": 1 + calls, "tiles": results,
                        "simulatorWrites": sum(len(t.writes) for t in tiles),
                        "simulatorLightSamples": sum(t.reads for t in tiles), "activeLeases": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, choices=range(1, 9), default=4)
    parser.add_argument("--target", type=int, choices=range(100, 401), default=330, metavar="100..400")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bhms-ble-") as tmp:
        print(json.dumps(asyncio.run(run(Path(tmp), args.count, args.target)), indent=2))
