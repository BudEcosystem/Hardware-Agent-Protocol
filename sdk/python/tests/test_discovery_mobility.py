"""Real local UDP and authenticated WSS. The fixtures never send discovery traffic beyond loopback."""

import asyncio
import json
import socket
import ssl
import struct
import sys
from contextlib import AsyncExitStack, asynccontextmanager

import pytest

from bhms.client import Client
from bhms.extensions import discovery
from bhms.extensions.discovery import (
    DISCOVERY_EXT_ID, DiscoveryBus, DiscoveryExtension, advertise_mdns, decode_mdns_packet, encode_mdns_announcement,
)
from bhms.gateway import ConfigError, Gateway, GatewayConfig
from bhms.gateway.config import DiscoveryConfig
from bhms.protocol.errors import BhmsError
from bhms.runtime.auth_enterprise import generate_test_mtls_pki
from bhms.runtime.authority import Policy, token_digest
from bhms.runtime.elicitation import ELICITATION_META_KEY
from bhms.runtime.store import StoreError
from bhms.server import DeviceServer
from bhms.testing.memory import connect_in_process
from bhms.transport import mdns

SCAN = DISCOVERY_EXT_ID + "/candidates/scan"
LIST = DISCOVERY_EXT_ID + "/candidates/list"
INSPECT = DISCOVERY_EXT_ID + "/candidates/inspect"
COMMISSION = DISCOVERY_EXT_ID + "/candidates/commission"
REMOVE = DISCOVERY_EXT_ID + "/upstreams/remove"
PIN = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64
TOKEN = "disposable-meter-credential"


def reply(challenge, pin):
    return {"bhms/protocolVersion": "2027-01-15", ELICITATION_META_KEY: {
        "requestState": challenge["elicitation"]["requestState"], "action": "accept",
        "data": {"approved": True, "confirm_fingerprint": pin},
    }}


def announce(ext, *, pin=PIN, port=9210, ttl=5, name="meter"):
    pkt = encode_mdns_announcement(name, "sensor.local", port, {"id": name, "fp": pin}, ttl=ttl)
    ext._on_bus_packet(pkt, {"peer": "127.0.0.1"})


async def wait_until(check, timeout=8):
    async with asyncio.timeout(timeout):
        while not check():
            await asyncio.sleep(0.02)


@asynccontextmanager
async def gateway(work, ext):
    gw = Gateway(GatewayConfig(state_dir=work / "gw"))
    ext.attach(gw)
    async with gw, await Client.from_transport(await connect_in_process(gw.rpc), strict=True) as client:
        yield gw, client


def test_dns_lifetimes_and_one_shot_questions():
    query = mdns.encode_mdns_query(query_id=321)
    txt = {"id": "meter", "fp": PIN}
    packet = encode_mdns_announcement("meter", "meter", 8765, txt, legacy_query=(321, query[12:]))
    assert struct.unpack("!HHHHHH", packet[:12]) == (321, 0x8400, 1, 3, 0, 0)
    assert packet[12:len(query)] == query[12:]
    assert decode_mdns_packet(packet)[0]["ttl"] == 10
    assert b"\x80\x01" not in packet
    # The shortest component lifetime wins. An incomplete trailing record invalidates the answer.
    wire = packet.replace(struct.pack("!HHI", 16, 1, 10), struct.pack("!HHI", 16, 1, 3))
    assert decode_mdns_packet(wire)[0]["ttl"] == 3
    assert not decode_mdns_packet(wire[:-1])
    assert not decode_mdns_packet(query)
    assert not decode_mdns_packet(encode_mdns_announcement("meter", "meter", 8765, txt, ttl=0))


def fragments(port=8765, pin=PIN, name="meter", ttl=5):
    wire = encode_mdns_announcement(name, "meter", port, {"id": name, "fp": pin}, ttl=ttl)
    offset = 12
    packets = []
    for kind in (12, 33, 16):
        _, start = mdns._decode_dns_name(wire, offset)
        record_type, _, _, length = struct.unpack_from("!HHIH", wire, start)
        assert record_type == kind
        end = start + 10 + length
        packets.append(struct.pack("!HHHHHH", 1, 0x8400, 0, 1, 0, 0) + wire[offset:end])
        offset = end
    return packets


def test_reassemble_one_answer_from_only_one_peer_with_the_shortest_lifetime():
    a, b = ("127.0.0.1", 5353), ("127.0.0.2", 5353)
    ptr, srv, txt = fragments()
    parts = mdns._Answers()
    parts.add(txt, a, 1)
    parts.add(srv, b, 1)
    parts.add(fragments(name="other")[1], a, 1)
    parts.add(srv[:-2], a, 1)
    assert parts.resolved(1.1) == []
    parts.add(srv, a, 1.1)
    parts.add(ptr, a, 1.2)
    parts.add(fragments(ttl=2)[0], a, 1.2)
    (item, peer), = parts.resolved(1.4)
    assert peer == a and item["txt"]["fp"] == PIN and item["port"] == 8765
    assert item["ttl"] == pytest.approx(1.8)
    parts.add(fragments(ttl=0)[0], a, 1.5)
    assert parts.resolved(1.6)[0][0]["ttl"] == 0


@pytest.mark.parametrize("mismatch", ["pin", "port"])
def test_ambiguous_service_data_is_not_paired_by_arrival_order(mismatch):
    one = fragments()
    two = fragments(pin="sha256:" + "9" * 64 if mismatch == "pin" else PIN,
                    port=8766 if mismatch == "port" else 8765)
    for sequence in (one + two, two + one):
        parts = mdns._Answers()
        for packet in sequence:
            parts.add(packet, ("127.0.0.1", 5353), 10)
        assert not parts.resolved(10.1)


def test_incomplete_record_storage_is_bounded():
    parts = mdns._Answers()
    for i in range(350):
        parts.add(fragments(name=f"test{i}")[0], ("127.0.0.1", 5353), 0)
    assert len(parts.pending) == 256 and not parts.resolved(0.1)
    assert len(parts.missing(0.1)) == 32
    assert not parts.missing(5.1)


def test_missing_questions_require_live_pointers_and_responses_match_the_expected_peer():
    a, b = ("127.0.0.1", 5353), ("127.0.0.2", 5353)
    name = f"meter.{mdns.BHMS_SERVICE_TYPE}"
    ptr, srv, txt = fragments()
    parts = mdns._Answers()
    parts.add(srv, a, 0)
    assert not parts.missing(0.1)
    parts.add(ptr, a, 0.1)
    parts.add(ptr, a, 0.1)
    parts.add(txt, b, 0.2, expected=name)
    parts.add(txt, a, 0.2, expected="other." + mdns.BHMS_SERVICE_TYPE)
    parts.add(fragments(name="other")[0], a, 0.2, expected=name)
    assert parts.missing(0.2) == [(name, 16)] and not parts.resolved(0.2)
    parts.add(txt, a, 0.3, expected=name)
    assert not parts.missing(0.4) and parts.resolved(0.4)[0][1] == a


def test_complete_announcements_with_same_service_still_flag_conflicting_keys():
    parts = mdns._Answers()
    ext = DiscoveryExtension()
    for key in (PIN, "sha256:" + "9" * 64):
        full = encode_mdns_announcement("meter", "meter", 8765, {"id": "meter", "fp": key})
        parts.add(full, ("127.0.0.1", 5353), 0)
    for record, peer in parts.resolved(0.1):
        ext._observe(record["txt"]["id"], record, peer)
    assert ext.candidates["meter"].conflict


async def test_expiry_withdrawal_goodbye_rescue_and_pool_reuse(tmp_path):
    bus = DiscoveryBus()
    ext = DiscoveryExtension(bus=bus)
    now = 100.0
    ext._clock = lambda: now
    async with gateway(tmp_path, ext) as (_, client):
        bus.advertise("camera")
        assert len((await client.request(LIST, {}))["candidates"]) == 1
        bus.withdraw("camera")
        assert not (await client.request(LIST, {}))["candidates"]
        announce(ext)
        generation = ext.candidates["meter"].generation
        now += 3
        announce(ext)
        assert ext.candidates["meter"].generation == generation
        now += 3
        assert len((await client.request(LIST, {}))["candidates"]) == 1
        announce(ext, ttl=0)
        now += 0.5
        announce(ext)
        now += 1
        assert len((await client.request(LIST, {}))["candidates"]) == 1
        announce(ext, ttl=0)
        now += 1.1
        with pytest.raises(BhmsError) as expired:
            await client.request(INSPECT, {"candidateId": "meter"})
        assert expired.value.bhms_code == "UNKNOWN_DEVICE"
        for i in range(270):
            announce(ext, name=f"d{i}")
        assert len(ext.candidates) == 256
        now += 6
        announce(ext, name="new")
        assert list(ext.candidates) == ["new"]


async def test_conflict_blocks_inspection_and_invalidates_approval_even_when_original_returns(tmp_path):
    ext = DiscoveryExtension()
    now = 10.0
    ext._clock = lambda: now
    async with gateway(tmp_path, ext) as (gw, client):
        announce(ext, ttl=6)
        args = {"candidateId": "meter", "expectedFingerprint": PIN}
        prompt = await client.request(COMMISSION, args)
        announce(ext, pin=OTHER, port=9200, ttl=2)
        candidate, = (await client.request(LIST, {}))["candidates"]
        assert candidate["identityConflict"] and candidate["spkiFingerprint"] == PIN
        for method in (INSPECT, COMMISSION):
            with pytest.raises(BhmsError) as denied:
                await client.request(method, args)
            assert denied.value.bhms_code == "PRECONDITION_FAILED"
        now += 3
        with pytest.raises(BhmsError) as stale:
            await client.request(COMMISSION, {**args, "_meta": reply(prompt, PIN)})
        assert stale.value.bhms_code == "PRECONDITION_FAILED"
        assert not gw.upstreams
        prompt = await client.request(COMMISSION, args)
        now += 10
        announce(ext)
        with pytest.raises(BhmsError) as stale:
            await client.request(COMMISSION, {**args, "_meta": reply(prompt, PIN)})
        assert stale.value.bhms_code == "PRECONDITION_FAILED" and not gw.upstreams


def test_interfaces_are_operator_configuration(tmp_path):
    for k, v in [("ipv4", ["name"]), ("ipv4", ["224.0.0.251"]), ("ipv6", ["lo", "lo"]),
                 ("ipv6", "lo"), ("ipv6", ["a/b"]), ("ipv4", [1])]:
        with pytest.raises(ConfigError):
            DiscoveryConfig.from_dict({f"mdns_{k}_interfaces": v}, tmp_path)
    cfg = DiscoveryConfig.from_dict({"enable_udp_mdns": True, "mdns_ipv6_interfaces": ["lo"]}, tmp_path)
    assert DiscoveryExtension.from_config(cfg).capability["mdnsFamilies"] == ["ipv6"]
    assert mdns.endpoint(("::1", 5353, 0, 0), 8999) == "wss://[::1]:8999"
    if "lo" in dict(socket.if_nameindex()).values():
        idx = socket.if_nametoindex("lo")
        assert mdns.endpoint(("fe80::1", 5353, 0, idx), 8999) == "wss://[fe80::1%25lo]:8999"
    with pytest.raises(ValueError):
        mdns.endpoint(("fe80::1", 5353, 0, 0), 8999)


@pytest.fixture
def loopback(monkeypatch, unused_udp_port):
    monkeypatch.setattr(discovery, "MDNS_ADDR", "127.0.0.1")
    monkeypatch.setattr(discovery, "MDNS_ADDR6", "::1")
    monkeypatch.setattr(discovery, "MDNS_PORT", unused_udp_port)


def require_v6():
    if "lo" not in dict(socket.if_nameindex()).values():
        pytest.skip("requires IPv6 loopback on lo")
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as s:
            s.bind(("::1", 0))
    except OSError:
        pytest.skip("requires IPv6 loopback")


def credentials(tmp_path, *, ca="BHMS Test CA", trust=None):
    pytest.importorskip("cryptography")
    pki = generate_test_mtls_pki(tmp_path / "pki", ca_cn=ca)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(pki["server_cert"], pki["server_key"])
    if trust is None:
        trust = ssl.create_default_context(cafile=pki["ca_cert"])
    else:
        trust.load_verify_locations(cafile=pki["ca_cert"])
    return pki["server_spki"], ctx, trust


def instrument(root, count, principal="bridge"):
    policy = Policy({principal: {"tokens": [token_digest(TOKEN)], "scopes": ["admin"], "gateway": True}},
                    trust_same_uid=False)
    srv = DeviceServer("optics", state_dir=root, policy=policy)
    dev = srv.device("probe", resources=["probe"])

    @dev.property(unit="Cel", evidence="simulated")
    def temperature() -> float:
        return 24.5

    @dev.action(effect="irreversible", idempotency="relative", resources=["probe"], max_duration_ms=500)
    async def sample(ctx):
        count.append("exposure")
        return {"sample": len(count)}

    dev.report_alive()
    return srv


async def approve(c, pin, follow=True, remember=True, cid="meter", namespace="lab"):
    args = {"candidateId": cid, "upstreamName": namespace, "trustTier": "commissioned-bounded",
            "expectedFingerprint": pin, "remember": remember, "followAddress": follow}
    prompt = await c.request(COMMISSION, args)
    assert ("rediscovery" in prompt["elicitation"]["prompt"]) == follow
    return await c.request(COMMISSION, {**args, "_meta": reply(prompt, pin)})


async def test_udp_dual_stack_one_candidate_even_with_missing_interface(loopback, tmp_path):
    require_v6()
    ext = DiscoveryExtension(enable_udp_mdns=True, mdns_ipv4_interfaces=("127.0.0.1",),
                             mdns_ipv6_interfaces=("lo", "absent-link"), usb_serial_dir=tmp_path)
    async with gateway(tmp_path, ext) as (gw, client), advertise_mdns(
            "meter", "meter", 8831, PIN, ipv4_interfaces=("127.0.0.1",), ipv6_interfaces=("lo",)):
        candidates = (await client.request(SCAN, {}))["candidates"]
        assert len(candidates) == 1 and not gw.catalog
        assert set(ext._advertisements["meter"]) == {(PIN, "wss://127.0.0.1:8831"), (PIN, "wss://[::1]:8831")}
        assert "identityConflict" not in candidates[0]


async def test_verified_move_v4_to_v6_survives_restart_and_does_not_repeat_action(loopback, tmp_path):
    require_v6()
    pin, ctx, trust = credentials(tmp_path)
    count = []
    ext = DiscoveryExtension(enable_udp_mdns=True, mdns_ipv4_interfaces=("127.0.0.1",),
                             mdns_ipv6_interfaces=("lo",), usb_serial_dir=tmp_path / "empty",
                             tokens_by_spki={pin: TOKEN}, tls_context=trust)
    async with instrument(tmp_path / "original", count) as server:
        first = await server.listen("wss://127.0.0.1:0", ssl=ctx)
        second = await server.listen("wss://[::1]:0", ssl=ctx)
        moved = f"wss://[::1]:{second.address[1]}"
        async with gateway(tmp_path, ext) as (gw, client):
            async with advertise_mdns("meter", "meter", first.address[1], pin):
                found, = (await client.request(SCAN, {}))["candidates"]
                assert found["status"] == "quarantined"
                args = {"candidateId": "meter", "remember": True}
                prompt = await client.request(COMMISSION, args)
                with pytest.raises(BhmsError) as changed:
                    await client.request(COMMISSION, {**args, "followAddress": True, "_meta": reply(prompt, pin)})
                assert changed.value.bhms_code == "PRECONDITION_FAILED"
                assert (await approve(client, pin))["candidate"]["followAddress"]
            op = (await client.actions_invoke("lab/probe", "sample", {}, operation_key="image-1", wait_ms=2500)).operation
            assert op.state == "completed" and count == ["exposure"]
            lease = (await client.leases_acquire(["lab/probe"], 30000)).lease
            async with advertise_mdns("meter", "meter", second.address[1], pin, ipv6_interfaces=("lo",)):
                await first.close()
                await wait_until(lambda: ext.candidates["meter"].url == moved and gw.upstreams["lab"].available)
                saved = gw.store.meta_get("discovery:mount:v1:meter")
                assert TOKEN not in saved and json.loads(saved)["url"] == moved
                assert (await client.properties_read("lab/probe", "temperature")).observation.value == 24.5
                assert len((await client.events_read(types=["discovery.address_changed"])).events) == 1
                with pytest.raises(BhmsError):
                    await client.leases_renew(lease.lease_id, 30000)
                await wait_until(lambda: not gw.store.meta_prefix("uplease:lab:"))
        # No further scan, no advertiser. Reopen the last verified address without changing identity.
        restored = DiscoveryExtension(tokens_by_spki={pin: TOKEN}, tls_context=trust)
        async with gateway(tmp_path, restored) as (gw, client):
            assert gw.upstreams["lab"].available and restored.candidates["meter"].url == moved
            repeat = await client.actions_invoke("lab/probe", "sample", {}, operation_key="image-1", wait_ms=2500)
            assert repeat.replayed and repeat.operation.operation_id == op.operation_id and count == ["exposure"]
            assert (await client.actions_invoke("lab/probe", "sample", {}, operation_key="image-2",
                                                wait_ms=2500)).operation.state == "completed"
            assert count == ["exposure", "exposure"]
            assert (await client.request(REMOVE, {"upstreamName": "lab"}))["removed"]
            assert not (await client.request(LIST, {}))["candidates"]


def mobile(tmp_path, pin, trust):
    return DiscoveryExtension(enable_udp_mdns=True, mdns_ipv4_interfaces=("127.0.0.1",),
                              usb_serial_dir=tmp_path / "empty", tokens_by_spki={pin: TOKEN}, tls_context=trust)


@pytest.mark.parametrize("resolve", [False, True])
async def test_split_responses_over_loopback_through_commission_and_one_effect(loopback, tmp_path, resolve):
    pin, ctx, trust = credentials(tmp_path)
    effects = []
    ext = mobile(tmp_path, pin, trust)
    loop = asyncio.get_running_loop()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.bind(("127.0.0.1", discovery.MDNS_PORT))
        udp.setblocking(False)

        async def answer(chunks):
            while True:
                request, peer = await asyncio.wait_for(loop.sock_recvfrom(udp, 512), 2)
                _, offset = mdns._decode_dns_name(request, 12)
                if struct.unpack_from("!H", request, offset)[0] == 12:
                    break  # ignore unanswered follow-ups from earlier scans
            for chunk in chunks:
                await loop.sock_sendto(udp, request[:2] + chunk[2:], peer)
            if resolve and chunks == [ptr]:
                seen = {request[:2]}
                records = {33: srv, 16: txt}
                for _ in range(2):
                    follow, source = await asyncio.wait_for(loop.sock_recvfrom(udp, 512), 2)
                    name, offset = mdns._decode_dns_name(follow, 12)
                    kind, cls = struct.unpack_from("!HH", follow, offset)
                    assert source == peer and name == f"meter.{mdns.BHMS_SERVICE_TYPE}" and cls == 1
                    assert follow[:2] not in seen
                    seen.add(follow[:2])
                    await loop.sock_sendto(udp, follow[:2] + records.pop(kind)[2:], peer)

        async with instrument(tmp_path / "meter", effects) as server:
            listener = await server.listen("wss://127.0.0.1:0", ssl=ctx)
            ptr, srv, txt = fragments(listener.address[1], pin, ttl=10)
            async with gateway(tmp_path, ext) as (gw, client):
                for chunks in ([ptr, srv], [txt]):
                    result, _ = await asyncio.gather(client.request(SCAN, {}), answer(chunks))
                    assert not result["candidates"] and not gw.catalog
                result, _ = await asyncio.gather(client.request(SCAN, {}), answer([ptr] if resolve else [txt, ptr, srv]))
                found, = result["candidates"]
                assert found["status"] == "quarantined" and not gw.catalog and effects == []
                await approve(client, pin)
                sample = await client.actions_invoke("lab/probe", "sample", {}, operation_key="split-1", wait_ms=2500)
                assert sample.operation.state == "completed" and effects == ["exposure"]
                replay = await client.actions_invoke("lab/probe", "sample", {}, operation_key="split-1", wait_ms=2500)
                assert replay.replayed and effects == ["exposure"]


@pytest.mark.parametrize("case", ["key", "certificate", "epoch", "principal", "contract", "fixed", "journal"])
async def test_refuse_unverified_or_uncommitted_move(case, loopback, tmp_path, monkeypatch):
    pin, ctx, trust = credentials(tmp_path)
    ext = mobile(tmp_path, pin, trust)
    count = []
    replacement = instrument(tmp_path / "other", count)
    replacement.extension("org.example/replacement", {"version": 1}, {})
    async with instrument(tmp_path / "original", count) as server, replacement as other:
        first = await server.listen("wss://127.0.0.1:0", ssl=ctx)
        alternate = ctx
        if case == "certificate":
            _, alternate, _ = credentials(tmp_path / "different", ca="Other lab", trust=trust)
        second = await (other if case == "epoch" else server).listen("wss://127.0.0.1:0", ssl=alternate)
        async with gateway(tmp_path, ext) as (gw, client):
            async with advertise_mdns("meter", "meter", first.address[1], pin):
                await client.request(SCAN, {})
                await approve(client, pin, follow=case != "fixed")
            key = "discovery:mount:v1:meter"
            saved = gw.store.meta_get(key)
            up = gw.upstreams["lab"]
            write = gw.store.meta_set

            def broken(k, *args, **kwargs):
                if k == key:
                    raise StoreError("simulated write failure")
                return write(k, *args, **kwargs)

            async with advertise_mdns("meter", "meter", second.address[1], OTHER if case == "key" else pin):
                await first.close()
                if case == "principal":
                    server.set_policy(Policy({"replacement": {"tokens": [token_digest(TOKEN)], "scopes": ["admin"],
                                                               "gateway": True}}, trust_same_uid=False))
                if case == "contract":
                    server.device("extra").report_alive()
                if case == "journal":
                    monkeypatch.setattr(gw.store, "meta_set", broken)
                if case == "fixed":
                    await wait_until(lambda: "ConnectionRefused" in up.cause)
                    assert ext._scan_number == 1
                elif case == "key":
                    await wait_until(lambda: ext._scan_number > 1 and "no new address" in up.cause)
                elif case == "certificate":
                    await wait_until(lambda: "does not match its pin" in up.cause)
                elif case == "journal":
                    await wait_until(lambda: "simulated write failure" in up.cause)
                else:
                    await wait_until(lambda: "contract changed" in up.cause)
                assert not up.available and up.connections == 1
                assert "org.example/replacement" not in gw._aggregated_extensions()
                assert gw.store.meta_get(key) == saved
                assert ext.candidates["meter"].url == json.loads(saved)["url"]
                with pytest.raises(BhmsError):
                    await client.actions_invoke("lab/probe", "sample", {}, operation_key="unapproved", wait_ms=500)
                assert not count and not (await client.events_read(types=["discovery.address_changed"])).events
                if case == "journal":
                    monkeypatch.setattr(gw.store, "meta_set", write)
                    await wait_until(lambda: up.available)
                    assert json.loads(gw.store.meta_get(key))["url"] == f"wss://127.0.0.1:{second.address[1]}"
                assert (await client.request(REMOVE, {"upstreamName": "lab"}))["removed"]
                assert gw.store.meta_get(key) is None


@pytest.mark.parametrize("incident", ["live", "offline", "pruned"])
async def test_replacement_or_history_gap_requires_new_approval(incident, loopback, tmp_path):
    pin, ctx, trust = credentials(tmp_path)
    ext = mobile(tmp_path, pin, trust)
    count = []
    async with instrument(tmp_path / "original", count) as server:
        listener = await server.listen("wss://127.0.0.1:0", ssl=ctx)
        server.events.append("device.replaced", device_id="probe")  # predates operator approval
        async with gateway(tmp_path, ext) as (gw, client):
            async with advertise_mdns("meter", "meter", listener.address[1], pin):
                await client.request(SCAN, {})
                await approve(client, pin)
            assert gw.upstreams["lab"].available and gw.store.meta_get("cursor:lab")
            old_identity = gw.upstreams["lab"].commissioned_identity
            if incident == "live":
                server.events.append("device.replaced", device_id="probe")
                await wait_until(lambda: ext.candidates["meter"].status == "suspended")
                assert not gw.upstreams["lab"].available
                with pytest.raises(BhmsError):
                    await client.actions_invoke("lab/probe", "sample", {}, operation_key="after-swap", wait_ms=500)
        if incident != "live":
            server.events.append("device.replaced", device_id="probe")
            if incident == "pruned":
                assert server.store.prune_events(2**63 - 1) > 0
            ext = DiscoveryExtension(tokens_by_spki={pin: TOKEN}, tls_context=trust)
            async with gateway(tmp_path, ext) as (gw, client):
                assert ext.candidates["meter"].status == "suspended"
                assert not gw.catalog and not gw.upstreams["lab"].available
                assert json.loads(gw.store.meta_get("discovery:mount:v1:meter"))["suspended"]
        # Even with the original server still running, the suspended grant stays offline after reboot.
        ext = mobile(tmp_path, pin, trust)
        async with gateway(tmp_path, ext) as (gw, client):
            assert not count and not gw.upstreams and not gw.catalog
            candidate, = (await client.request(LIST, {}))["candidates"]
            assert candidate["status"] == "suspended"
            assert (await client.request(REMOVE, {"upstreamName": "lab"}))["removed"]
            async with advertise_mdns("meter", "meter", listener.address[1], pin):
                await client.request(SCAN, {})
                await approve(client, pin)
            assert gw.upstreams["lab"].available
            assert gw.upstreams["lab"].commissioned_identity != old_identity


@pytest.fixture
def multicast_rack(monkeypatch):
    # Keep the UDP port allocated across TLS setup and responder replacement. A released
    # unused_udp_port can be assigned to another socket before the wildcard listener binds.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as reservation:
        reservation.bind(("", 0))
        reservation.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        monkeypatch.setattr(discovery, "MDNS_ADDR", "239.255.73.41")
        monkeypatch.setattr(discovery, "MDNS_PORT", reservation.getsockname()[1])
        yield


@pytest.mark.skipif(sys.platform != "linux", reason="uses Linux loopback multicast fan-out")
async def test_multicast_rack_rediscovery_fences_work_and_coalesces_scans(tmp_path, multicast_rack):
    # Private group and port, both sender and responders explicitly assigned to the IPv4 loopback interface.
    iface = ("127.0.0.1",)
    names = [f"meter-{n}" for n in range(4)]
    counts = {name: [] for name in names}
    pins, old, new = {}, {}, {}
    trust = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    async with AsyncExitStack() as rack:
        for name in names:
            pin, ctx, _ = credentials(tmp_path / name, ca=name, trust=trust)
            pins[name] = pin
            srv = await rack.enter_async_context(instrument(tmp_path / name / "state", counts[name]))
            old[name] = await srv.listen("wss://127.0.0.1:0", ssl=ctx)
            new[name] = await srv.listen("wss://127.0.0.1:0", ssl=ctx)
        ext = DiscoveryExtension(enable_udp_mdns=True, mdns_ipv4_interfaces=iface, usb_serial_dir=tmp_path / "empty",
                                 tokens_by_spki={pin: TOKEN for pin in pins.values()}, tls_context=trust)
        async with gateway(tmp_path, ext) as (gw, client):
            async with AsyncExitStack() as advertising:
                for name in names:
                    await advertising.enter_async_context(advertise_mdns(
                        name, name, old[name].address[1], pins[name], ipv4_interfaces=iface))
                candidates = (await client.request(SCAN, {}))["candidates"]
                assert {row["candidateId"] for row in candidates} == set(names)
                await asyncio.gather(*(approve(client, pins[n], cid=n, namespace=n) for n in names))
            ids = [f"{name}/probe" for name in names]
            held = (await client.leases_acquire(ids, 30000)).lease
            original = {n: gw.upstreams[n].commissioned_identity for n in names}
            for name in names[:-1]:
                await rack.enter_async_context(advertise_mdns(
                    name, name, new[name].address[1], pins[name], ipv4_interfaces=iface))
            # Simulate saturation. One call waits for a slot and one remains in the queue.
            first = gw.upstreams[names[0]]
            for _ in range(first.cfg.max_inflight):
                await first._slots.acquire()
            pending = [asyncio.create_task(first.call("actions/invoke", {
                "deviceId": "probe", "name": "sample", "arguments": {}, "operationKey": f"queued-{n}"}))
                for n in range(2)]
            await wait_until(lambda: first._waiting_slot is not None and first._queue.qsize() == 1)
            await asyncio.gather(*(old[n].close() for n in names[:-1]))
            await wait_until(lambda: all(t.done() for t in pending))
            for result in await asyncio.gather(*pending, return_exceptions=True):
                assert isinstance(result, BhmsError) and result.bhms_code == "DEVICE_UNAVAILABLE"
                assert result.may_have_acted is False
            for _ in range(first.cfg.max_inflight):
                first._slots.release()
            await wait_until(lambda: all(gw.upstreams[n].connections == 2 and gw.upstreams[n].available
                                         for n in names[:-1]))
            assert gw.upstreams[names[-1]].connections == 1
            assert ext._scan_number == 2 and all(not c for c in counts.values())
            assert original == {n: gw.upstreams[n].commissioned_identity for n in names}
            with pytest.raises(BhmsError):
                await client.leases_renew(held.lease_id, 30000)
            await wait_until(lambda: not gw.store.meta_prefix("uplease:"))
            lease = (await client.leases_acquire(ids, 30000)).lease
            results = await asyncio.gather(*(client.actions_invoke(
                uid, "sample", {}, lease_id=lease.lease_id, operation_key=f"capture-{n}", wait_ms=3000)
                for n, uid in enumerate(ids)))
            assert all(r.operation.state == "completed" for r in results)
            assert all(c == ["exposure"] for c in counts.values())
            await client.leases_release(lease.lease_id)
            assert len((await client.events_read(types=["discovery.address_changed"])).events) == 3


async def test_cli_refresh_during_operator_review(loopback, tmp_path, monkeypatch):
    monkeypatch.delenv("BHMS_URL", raising=False)
    monkeypatch.delenv("BHMS_TOKEN", raising=False)
    pin, ctx, trust = credentials(tmp_path)
    ext = mobile(tmp_path, pin, trust)
    now = 100.0
    ext._clock = lambda: now
    async with instrument(tmp_path / "meter", []) as server, gateway(tmp_path, ext) as (gw, client):
        listener = await server.listen("wss://127.0.0.1:0", ssl=ctx)
        url = f"unix:{tmp_path}/gw.sock"
        await gw.listen(url)
        async with advertise_mdns("meter", "meter", listener.address[1], pin):
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "bhms", "commission", url, "meter", "--as", "lab",
                "--fingerprint", pin, "--remember", "--follow-address",
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                # Include interpreter and CLI startup only in the first wait.
                await wait_until(lambda: ext._scan_number == 1 and not ext._scanning.locked(), timeout=30)
                now += 7
                await wait_until(lambda: ext._scan_number == 2 and not ext._scanning.locked())
                now += 6  # the original ten-second answer has expired
                stdout, stderr = await asyncio.wait_for(proc.communicate(b"y\n"), 12)
                assert proc.returncode == 0, stderr
                assert TOKEN.encode() not in stdout + stderr
                assert b"Allow rediscovery" in stderr
                cand = json.loads(stdout)["candidate"]
                assert cand["remembered"] and cand["followAddress"] and cand["trustTier"] == "guest-read"
                assert (await client.properties_read("lab/probe", "temperature")).observation.value == 24.5
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()


@pytest.mark.parametrize("follow", [True, False])
async def test_live_scope_change_stops_session_only_mount(loopback, tmp_path, follow):
    pin, ctx, trust = credentials(tmp_path)
    ext = mobile(tmp_path, pin, trust)
    async with instrument(tmp_path / "original", []) as server:
        listener = await server.listen("wss://127.0.0.1:0", ssl=ctx)
        async with gateway(tmp_path, ext) as (gw, client):
            async with advertise_mdns("meter", "meter", listener.address[1], pin):
                await client.request(SCAN, {})
                await approve(client, pin, follow=follow, remember=False)
                up = gw.upstreams["lab"]
                assert up.available and not gw.store.meta_prefix("discovery:mount:")
                before = server.policy
                server.set_policy(Policy({"bridge": {"tokens": [token_digest(TOKEN)], "scopes": ["read"],
                                                      "gateway": True}}, trust_same_uid=False))
                await wait_until(lambda: "contract changed" in up.cause)
                assert not up.available and up.connections == 1
                server.set_policy(before)
                await wait_until(lambda: up.available)
                assert (await client.properties_read("lab/probe", "temperature")).observation.value == 24.5
        async with gateway(tmp_path, mobile(tmp_path, pin, trust)) as (gw, _):
            assert not gw.upstreams and not gw.catalog
