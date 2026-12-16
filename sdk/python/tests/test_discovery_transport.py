"""Authenticated hardware onboarding across real sockets, using only local simulators."""

import asyncio
import ssl

import pytest

from bhms.client import Client
from bhms.extensions.discovery import DISCOVERY_EXT_ID, DiscoveredCandidate, DiscoveryExtension
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.protocol.errors import BhmsError
from bhms.runtime.auth_enterprise import generate_test_mtls_pki
from bhms.runtime.authority import Policy, token_digest
from bhms.runtime.elicitation import ELICITATION_META_KEY
from bhms.server import DeviceServer
from bhms.testing.memory import connect_in_process

COMMISSION = DISCOVERY_EXT_ID + "/candidates/commission"


def sensor(tmp_path):
    server = DeviceServer("sensor", state_dir=tmp_path / "sensor", policy=Policy({
        "bridge": {"gateway": True, "tokens": [token_digest("lab-credential")], "scopes": ["admin"]},
    }, trust_same_uid=False))
    dev = server.device("probe", resources=["probe"])
    dev.event("probe.reset")

    @dev.property(unit="Cel", evidence="simulated")
    def temperature() -> float:
        return 24.5

    @dev.action(effect="reversible", idempotency="absolute", resources=["probe"], max_duration_ms=500)
    async def reset(ctx):
        dev.emit("probe.reset", message="reset")
        return {}

    dev.report_alive()
    return server


def accepted(challenge, pin):
    return {"bhms/protocolVersion": "2027-01-15", ELICITATION_META_KEY: {
        "requestState": challenge["elicitation"]["requestState"], "action": "accept",
        "data": {"approved": True, "confirm_fingerprint": pin},
    }}


async def test_tcp_gateway_authenticates_catalog_operations_and_events(tmp_path):
    server = sensor(tmp_path)
    try:
        listener = await server.listen("tcp://127.0.0.1:0")
        url = f"tcp://127.0.0.1:{listener.address[1]}"
        async with Gateway(GatewayConfig(state_dir=tmp_path / "gw")) as gw:
            with pytest.raises(BhmsError) as denied:
                await gw.add_upstream(UpstreamConfig("lab", url=url, token="wrong"))
            assert denied.value.bhms_code == "DEVICE_UNAVAILABLE"
            assert "lab" not in gw.upstreams and not len(gw.catalog)
            up = await gw.add_upstream(UpstreamConfig("lab", url=url, token="lab-credential"))
            async with await Client.from_transport(await connect_in_process(gw.rpc)) as client:
                assert (await client.properties_read("lab/probe", "temperature")).observation.value == 24.5
                async with await client.subscribe(events={"types": ["probe.reset"]}) as events:
                    result = await client.actions_invoke("lab/probe", "reset", {}, wait_ms=2000)
                    assert result.operation.state == "completed"
                    event = await asyncio.wait_for(anext(events), 3)
                    assert event.params.event.device_id == "lab/probe"
                await up.client.close()
                async with asyncio.timeout(5):
                    while up.connections < 2 or not up.available:
                        await asyncio.sleep(.02)
                assert (await client.properties_read("lab/probe", "temperature", fresh=True)).observation.value == 24.5
    finally:
        await server.close()


async def test_pinned_commission_over_tls_and_bounded_guest_access(tmp_path):
    pytest.importorskip("cryptography")
    pki = generate_test_mtls_pki(tmp_path / "pki")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pki["server_cert"], pki["server_key"])
    server = sensor(tmp_path)
    extension = DiscoveryExtension(tls_context=ssl.create_default_context(cafile=pki["ca_cert"]))
    cfg = GatewayConfig(state_dir=tmp_path / "gw")
    gw = Gateway(cfg)
    extension.attach(gw)
    try:
        listener = await server.listen("wss://127.0.0.1:0", ssl=context)
        url = f"wss://127.0.0.1:{listener.address[1]}"
        pin = pki["server_spki"]
        wrong = "sha256:" + "0" * 64

        def register(fingerprint):
            extension.register_candidate(DiscoveredCandidate(
                "probe", "manual", "probe", url=url, spki_fingerprint=fingerprint, token="lab-credential",
            ))

        await gw.start()
        async with await Client.from_transport(await connect_in_process(gw.rpc)) as client:
            params = {"candidateId": "probe", "upstreamName": "lab", "trustTier": "guest-read"}

            async def approve(fingerprint, **changes):
                form = await client.request(COMMISSION, params)
                return await client.request(COMMISSION, {**params, **changes, "_meta": accepted(form, fingerprint)})

            register(wrong)
            with pytest.raises(BhmsError) as bad_pin:
                await approve(wrong)
            assert bad_pin.value.bhms_code == "DEVICE_UNAVAILABLE"
            assert extension.candidates["probe"].status == "quarantined" and "lab" not in gw.upstreams
            register(pin)
            inspection = await extension.inspect_candidate("probe")
            assert inspection["devices"][0]["deviceId"] == "probe" and not len(gw.catalog)
            for changed in ({"upstreamName": "other"}, {"trustTier": "operator-trusted"}):
                with pytest.raises(BhmsError) as drift:
                    await approve(pin, **changed)
                assert drift.value.bhms_code == "PRECONDITION_FAILED" and not len(gw.catalog)
            challenge = await client.request(COMMISSION, params)
            register(pin)
            with pytest.raises(BhmsError) as changed_endpoint:
                await client.request(COMMISSION, {**params, "_meta": accepted(challenge, pin)})
            assert changed_endpoint.value.bhms_code == "PRECONDITION_FAILED"
            assert (await approve(pin))["commissioned"]
            assert (await client.properties_read("lab/probe", "temperature")).observation.value == 24.5
            with pytest.raises(BhmsError) as guest:
                await client.actions_invoke("lab/probe", "reset", {}, wait_ms=2000)
            assert guest.value.bhms_code == "UNAUTHORIZED"
            with pytest.raises(BhmsError) as reject:
                await client.request(DISCOVERY_EXT_ID + "/candidates/reject", {"candidateId": "probe"})
            assert reject.value.bhms_code == "PRECONDITION_FAILED"
            await client.request(DISCOVERY_EXT_ID + "/upstreams/remove", {"upstreamName": "lab"})
            assert not len(gw.catalog)
        await gw.close()
        gw = Gateway(cfg)
        extension = DiscoveryExtension()
        extension.attach(gw)
        await gw.start()
        register(wrong)
        with pytest.raises(BhmsError) as drift:
            await extension.inspect_candidate("probe")
        assert drift.value.bhms_code == "PRECONDITION_FAILED"
    finally:
        await gw.close()
        await server.close()


async def test_udp_scan_quarantine_inspect_commission_and_command(tmp_path, monkeypatch, unused_udp_port):
    """Run both discovery and WSS on loopback. Never query a real LAN during a test."""
    pytest.importorskip("cryptography")
    from bhms.extensions import discovery

    monkeypatch.setattr(discovery, "MDNS_ADDR", "127.0.0.1")
    monkeypatch.setattr(discovery, "MDNS_PORT", unused_udp_port)
    pki = generate_test_mtls_pki(tmp_path / "pki")
    pin = pki["server_spki"]
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pki["server_cert"], pki["server_key"])
    server = sensor(tmp_path)
    ext = DiscoveryExtension(enable_udp_mdns=True, tokens_by_spki={pin: "lab-credential"},
                             tls_context=ssl.create_default_context(cafile=pki["ca_cert"]),
                             usb_serial_dir=tmp_path / "empty")
    gw = Gateway(GatewayConfig(state_dir=tmp_path / "gw"))
    ext.attach(gw)
    try:
        await gw.start()
        listener = await server.listen("wss://127.0.0.1:0", ssl=context)
        port = listener.address[1]
        async with discovery.advertise_mdns("meter", "meter.local", port, pin), \
                await Client.from_transport(await connect_in_process(gw.rpc)) as client:
            scanned = await client.request(DISCOVERY_EXT_ID + "/candidates/scan", {})
            candidate, = scanned["candidates"]
            assert candidate["url"] == f"wss://127.0.0.1:{port}"
            assert candidate["status"] == "quarantined"
            assert "lab-credential" not in str(scanned) and not len(gw.catalog)
            report = await client.request(DISCOVERY_EXT_ID + "/candidates/inspect", {"candidateId": "meter"})
            assert report["devices"][0]["deviceId"] == "probe" and not len(gw.catalog)
            params = {"candidateId": "meter", "trustTier": "commissioned-bounded", "remember": True}
            form = await client.request(COMMISSION, params)
            assert not len(gw.catalog)
            assert (await client.request(COMMISSION, {**params, "_meta": accepted(form, pin)}))["commissioned"]
            assert (await client.properties_read("meter/probe", "temperature")).observation.value == 24.5
            assert (await client.actions_invoke("meter/probe", "reset", {}, wait_ms=2000)).operation.state == "completed"
        await gw.close()
        # Neither the advertiser nor the scanner is running during restart.
        gw = Gateway(GatewayConfig(state_dir=tmp_path / "gw"))
        DiscoveryExtension(tokens_by_spki={pin: "lab-credential"},
                           tls_context=ssl.create_default_context(cafile=pki["ca_cert"])).attach(gw)
        await gw.start()
        async with await Client.from_transport(await connect_in_process(gw.rpc)) as client:
            assert (await client.properties_read("meter/probe", "temperature")).observation.value == 24.5
            assert (await client.actions_invoke("meter/probe", "reset", {}, wait_ms=2000)).operation.state == "completed"
    finally:
        await gw.close()
        await server.close()


def test_scan_filters_unrelated_records_and_uses_only_local_credentials(tmp_path):
    import json

    from bhms.extensions.discovery import decode_mdns_packet, encode_mdns_announcement

    pin = "sha256:" + "a" * 64
    registry = tmp_path / "bhms-server.json"
    registry.write_text(json.dumps({"servers": [
        {"id": "meter", "spkiFingerprint": pin, "url": "wss://meter.local:5678"},
    ]}))
    ext = DiscoveryExtension(registry_path=registry, tokens_by_spki={pin: "local-secret"})
    txt = {"id": "meter", "fp": pin, "token": "untrusted", "url": "ws://bogus:1234"}
    packet = encode_mdns_announcement("meter", "another", 1234, txt)
    ext._on_bus_packet(packet, {"peer": "127.0.0.1"})
    assert ext.candidates["meter"].url == "wss://meter.local:5678"
    assert "local-secret" not in str(ext.candidates["meter"].wire())
    assert not decode_mdns_packet(packet[:-1])
    assert not decode_mdns_packet(encode_mdns_announcement("meter", "host", 8000, txt, ttl=0))
    assert not decode_mdns_packet(encode_mdns_announcement("meter", "host", 8000, txt, service="_bhms._tcp.local.invalid"))
    ext._on_bus_packet(encode_mdns_announcement("sensor", "host", 1234, {**txt, "id": "sensor", "fp": "sha256:" + "0"*64}),
                       {"peer": "127.0.0.1"})
    assert ext.candidates["sensor"].token is None
    assert "untrusted" not in str(ext.candidates["sensor"].wire())
