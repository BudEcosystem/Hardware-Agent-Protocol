"""A caller's authority at the gateway is independent of the gateway's upstream credential."""

import pytest

from bhms.client import Client
from bhms.extensions.discovery import DISCOVERY_EXT_ID, DiscoveredCandidate, DiscoveryExtension
from bhms.extensions.frames import FRAMES_EXT_ID, FramesExtension
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.protocol.errors import BhmsError
from bhms.runtime.authority import token_digest
from bhms.server import DeviceServer
from bhms.testing.memory import connect_in_process
from bhms.transport.base import Peer


async def client(gw, token=None):
    peer = Peer("ws", token=token) if token else None
    return await Client.from_transport(await connect_in_process(gw.rpc, peer=peer))


async def test_discovery_permissions_apply_at_each_gateway():
    async with Gateway(GatewayConfig(), memory=True) as inner:
        extension = DiscoveryExtension()
        extension.register_candidate(DiscoveredCandidate("probe", "manual", "probe"))
        extension.attach(inner)
        up = UpstreamConfig(name="cell", connector=lambda: connect_in_process(inner.rpc))
        policy = {"observer": {"tokens": [token_digest("read-only")], "scopes": ["discovery:read"]},
                  "stopper": {"tokens": [token_digest("stop-only")], "scopes": ["stop"]}}
        async with Gateway(GatewayConfig(principals=policy, upstreams=(up,)), memory=True) as outer:
            listing = DISCOVERY_EXT_ID + "/candidates/list"
            async with await client(outer, "read-only") as observer:
                assert (await observer.request(listing, {}))["candidates"][0]["candidateId"] == "probe"
                with pytest.raises(BhmsError) as denied:
                    await observer.request(DISCOVERY_EXT_ID + "/candidates/reject", {"candidateId": "probe"})
                assert denied.value.bhms_code == "UNAUTHORIZED" and denied.value.may_have_acted is False
                assert extension.candidates["probe"].status == "quarantined"
            async with await client(outer, "stop-only") as stopper:
                with pytest.raises(BhmsError) as denied:
                    await stopper.request(listing, {})
                assert denied.value.bhms_code == "UNAUTHORIZED"


@pytest.mark.parametrize("guest", [False, True])
async def test_extension_proxy_requires_delegation_even_with_a_visible_device(guest):
    sink = DeviceServer("sink", store=None)
    sink.device("meter").report_alive()
    FramesExtension().attach(sink)
    calls = []

    async def record(params, ctx):
        calls.append(params["deviceId"])
        return {"deviceId": params["deviceId"]}

    method = "org.example/calibration/new"
    sink.extension("org.example/calibration", {"version": 1}, {method: record})
    await sink.start()
    try:
        up = UpstreamConfig(name="bench", connector=lambda: connect_in_process(sink.rpc), read_only=guest)
        policy = {"reader": {"tokens": [token_digest("read")], "scopes": ["read"]}}
        async with Gateway(GatewayConfig(principals=policy, upstreams=(up,)), memory=True) as gw:
            params = {"deviceId": "bench/meter"}
            async with await client(gw, "read") as reader:
                assert (await reader.devices_list()).devices
                if not guest:
                    await reader.request(FRAMES_EXT_ID + "/frames/list", {})
                for rpc, args in [(method, params), (FRAMES_EXT_ID + "/frames/set", {})]:
                    with pytest.raises(BhmsError) as denied:
                        await reader.request(rpc, args)
                    assert denied.value.bhms_code == "UNAUTHORIZED" and not calls
            async with await client(gw) as admin:
                if guest:
                    with pytest.raises(BhmsError) as denied:
                        await admin.request(method, params)
                    assert denied.value.bhms_code == "UNAUTHORIZED" and not calls
                else:
                    assert (await admin.request(method, params))["deviceId"] == params["deviceId"]
                    assert calls == ["meter"]
    finally:
        await sink.close()
